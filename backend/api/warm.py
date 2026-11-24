"""Model bundle warm-up, so the first question of a month does not block for 40 to 100 s.

A bundle is trained per decision month (`registry.bundle_test_date`). The app warms the month an ask
would use (the simulated clock when set, else the live default date) in a daemon thread at startup and
after every clock change. While a month is training, `/ask` answers 503 with a plain message instead
of blocking the request on the same lock.

State is keyed by (data_version, month), the same key the registry caches bundles under: when the
scheduler switches the active snapshot, the next `pending()` sees a key it has not warmed, starts
warming it and answers pending, so an ask never trains a new snapshot's bundle inline.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date

from backend.tools import registry

log = logging.getLogger(__name__)


class Warmer:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._lock = threading.Lock()
        self._state: dict[tuple[str, date], dict] = {}  # (data_version, month) -> {status, started, finished, error}

    @staticmethod
    def _key(as_of: date) -> tuple[str, date]:
        return registry.data_version(), registry.bundle_test_date(as_of)

    @staticmethod
    def _bundle_on_disk(key: tuple[str, date]) -> bool:
        """Fast path: a cached bundle file loads in about a second, so it counts as ready."""
        dv, month = key
        try:
            name = f"agent-bundle-{dv}-{registry.model_code_hash()}-{month.isoformat()}.joblib"
            return (registry.BUNDLE_DIR / name).exists()
        except Exception:
            return False

    def start(self, as_of: date) -> None:
        """Warm the bundle for as_of's month in a daemon thread (no-op when disabled or already started)."""
        if not self.enabled:
            return
        key = self._key(as_of)
        with self._lock:
            st = self._state.get(key)
            if st and st["status"] in ("warming", "ready"):
                return
            self._state[key] = {"status": "warming", "started": time.time(), "finished": None, "error": None}
        threading.Thread(target=self._run, args=(key, as_of), name=f"warm-{key[1]}", daemon=True).start()

    def _run(self, key: tuple[str, date], as_of: date) -> None:
        month = key[1]
        cur = None
        try:
            cur = registry.duck()
            registry.bundle_for(cur, as_of)
            status, error = "ready", None
        except Exception as exc:  # too-early dates and data problems surface on the ask itself
            log.warning("warming the %s model bundle failed: %s", month, exc)
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            if cur is not None:
                cur.close()
        with self._lock:
            self._state[key].update(status=status, error=error, finished=time.time())

    def pending(self, as_of: date) -> dict | None:
        """The warm state when as_of's month is still training, else None (the ask may run).

        A month never warmed and without a cached file starts warming here and counts as pending.
        """
        if not self.enabled:
            return None
        key = self._key(as_of)
        with self._lock:
            st = self._state.get(key)
        if st is None:
            if self._bundle_on_disk(key):
                return None
            self.start(as_of)
            with self._lock:
                st = self._state.get(key)
        if st and st["status"] == "warming":
            return {"month": key[1], "data_version": key[0], **st}
        return None

    def snapshot(self) -> list[dict]:
        with self._lock:
            items = sorted(self._state.items())
        now = time.time()
        return [
            {"data_version": dv, "month": m.isoformat(), "status": s["status"], "error": s["error"],
             "seconds": round((s["finished"] or now) - s["started"], 1)}
            for (dv, m), s in items
        ]  # fmt: skip
