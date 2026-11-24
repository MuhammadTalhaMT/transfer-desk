"""The real trigger: poll the upstream dataset and re-solve watches when it changes.

`check()`:
1. HEAD every table file the current data_version pins (`fetch.head_upstream`) and compare ETag and
   Last-Modified with that version's entry in `data/manifest.json`. All equal: return False.
2. Otherwise download with `fetch_snapshot(..., "latest")`. If the bytes equal a version already known
   (same content hash), only the new headers are recorded in the manifest, so the next check does not
   download again, and the result is False: the data did not change.
3. A new data_version: record it in `meta.current_data_version`, mark pending proposals made on any
   other version `stale` (`approvals.mark_stale`), re-solve every watch (trigger "schedule"), return True.

Limit: the decision tools read the snapshot `registry.duck()` opens, which is the manifest's pinned
version. Until the registry reads `meta.current_data_version` (a change outside this module), a
re-solve would still run on the pinned snapshot and its proposals would be stale on arrival, so
step 3 skips the re-solve, logs a warning and records the version in `meta.upstream_pending_switch`.
The backtest stays on the pinned snapshot by design.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from backend.agent.orchestrator import ExplainFn
from backend.approvals import approvals
from backend.config import settings
from backend.data.fetch import LATEST, default_manifest_path, fetch_snapshot, head_upstream, load_manifest, save_manifest
from backend.scheduler import replay
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

log = logging.getLogger(__name__)

LAST_CHECK = "upstream_last_check"
LAST_RESULT = "upstream_last_result"
PENDING_SWITCH = "upstream_pending_switch"


@contextmanager
def _conn(db: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
    if db is not None:
        yield db
        return
    con = connect()
    try:
        yield con
    finally:
        con.close()


def _differs(pinned: dict, heads: dict) -> list[str]:
    out = []
    for name, spec in pinned.items():
        h = heads.get(name, {})
        if spec.get("etag") != h.get("etag") or spec.get("last_modified") != h.get("last_modified"):
            out.append(name)
    return out


def check(
    *,
    db: sqlite3.Connection | None = None,
    manifest_path: Path | None = None,
    dest: Path | None = None,
    explain: ExplainFn | None = None,
) -> bool:
    """True when upstream holds a new data_version (and it has been fetched). See the module docstring."""
    mpath = Path(manifest_path or default_manifest_path())
    with _conn(db) as con:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        repo.set_meta(con, LAST_CHECK, now)
        manifest = load_manifest(mpath)
        current = approvals.current_data_version(db=con)
        if current not in manifest["versions"]:
            current = manifest["pinned"]
        files = manifest["versions"][current]["files"]
        heads = head_upstream(manifest.get("upstream_base") or settings.upstream_base, sorted(files))
        changed = _differs(files, heads)
        if not changed:
            repo.set_meta(con, LAST_RESULT, f"{now} unchanged ({current})")
            return False

        new = fetch_snapshot(Path(dest or settings.raw_dir), LATEST, manifest_path=mpath)
        if new == current:
            manifest = load_manifest(mpath)
            for name, h in heads.items():
                manifest["versions"][current]["files"][name].update({k: v for k, v in h.items() if v})
            save_manifest(manifest, mpath)
            repo.set_meta(con, LAST_RESULT, f"{now} headers changed, content unchanged ({current})")
            return False

        repo.set_meta(con, approvals.CURRENT_DATA_VERSION, new)
        stale = approvals.mark_stale(new, db=con)
        repo.set_meta(con, LAST_RESULT, f"{now} new data_version {new}; {len(stale)} proposal(s) marked stale")
        if registry.data_version() == new:
            replay.resolve_all("schedule", db=con, explain=explain, why=f"on the new data version {new}")
        else:
            log.warning("upstream data_version %s fetched but the tools still read %s; watches not re-solved",
                        new, registry.data_version())  # fmt: skip
            repo.set_meta(con, PENDING_SWITCH, new)
        return True
