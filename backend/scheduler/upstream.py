"""The real trigger: poll the upstream dataset and switch the app to a new snapshot when it changes.

`check()`:
1. HEAD every table file and compare ETag and Last-Modified with the headers of the active version.
   Those live in `state/upstream.json` (`files`) once a check has recorded them, else in the pinned
   entry of the tracked `data/manifest.json`. All equal: return False, no download.
2. Otherwise download with `fetch_snapshot(..., "latest")` against a scratch manifest in `state/`
   (the tracked `data/manifest.json` is never rewritten). If the bytes equal a version already known,
   only the new headers are recorded in `state/upstream.json`, so the next check does not download
   again, and the result is False.
3. A new data_version: its raw files move to `state/snapshots/raw-<v>/`, its DuckDB is built at
   `state/snapshots/<v>.duckdb`, and the version and headers are recorded in `state/upstream.json`.
   Then `meta.current_data_version` is set and this process's tools switch to it
   (`registry.set_active_data_version`), pending proposals made on any other version are marked
   `stale`, and every watch is re-solved on the new data (trigger "schedule"). A watch whose draft was
   just staled gets a fresh proposal on the new version even when its picks are the same. Returns True.

The backtest stays on the pinned snapshot by design.
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from backend.agent.orchestrator import ExplainFn
from backend.approvals import approvals
from backend.config import settings
from backend.data import fetch
from backend.data.fetch import LATEST, default_manifest_path, fetch_snapshot, head_upstream, load_manifest, save_manifest
from backend.scheduler import replay
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

log = logging.getLogger(__name__)

LAST_CHECK = "upstream_last_check"
LAST_RESULT = "upstream_last_result"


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


def _differs(baseline: dict, heads: dict) -> list[str]:
    out = []
    for name, spec in baseline.items():
        h = heads.get(name, {})
        if spec.get("etag") != h.get("etag") or spec.get("last_modified") != h.get("last_modified"):
            out.append(name)
    return out


def _headers(files: dict) -> dict:
    return {n: {"etag": f.get("etag"), "last_modified": f.get("last_modified")} for n, f in files.items()}


def _fetch_new(manifest: dict, state: dict, state_path: Path, dest: Path | None) -> tuple[str, dict]:
    """Download upstream through a scratch manifest. Returns (version, its manifest entry)."""
    scratch_dir = state_path.parent
    scratch_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=scratch_dir, prefix=".fetch-manifest-", suffix=".json")
    os.close(fd)  # an open descriptor blocks os.replace and unlink on Windows
    scratch = Path(name)
    try:
        merged = {**manifest, "versions": {**manifest["versions"], **state.get("versions", {})}}
        save_manifest(merged, scratch)
        new = fetch_snapshot(Path(dest or scratch_dir / "snapshots" / "raw"), LATEST, manifest_path=scratch)
        return new, load_manifest(scratch)["versions"][new]
    finally:
        scratch.unlink(missing_ok=True)


def _install(version: str, entry: dict, snapshots: Path) -> dict:
    """Move a freshly fetched version's raw files under state/snapshots and build its DuckDB."""
    src = Path(entry["raw_dir"])
    if not src.is_absolute():
        src = fetch.settings.root / src
    raw = snapshots / f"raw-{version}"
    if src.resolve() != raw.resolve():
        if raw.exists():
            shutil.rmtree(raw)
        raw.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, raw)
    db_path = registry.materialise_version(version, raw, snapshots / f"{version}.duckdb")
    return {"raw_dir": str(raw), "duckdb": str(db_path), "max_valuation_date": entry.get("max_valuation_date"),
            "files": entry["files"]}  # fmt: skip


def check(
    *,
    db: sqlite3.Connection | None = None,
    manifest_path: Path | None = None,
    state_path: Path | None = None,
    dest: Path | None = None,
    explain: ExplainFn | None = None,
) -> bool:
    """True when upstream held a new data_version and the app switched to it. See the module docstring.

    `manifest_path` is read only. `state_path` defaults to `registry.UPSTREAM_STATE` (state/upstream.json).
    Network and download errors are recorded in `meta.upstream_last_result`, then re-raised.
    """
    mpath = Path(manifest_path or default_manifest_path())
    spath = Path(state_path or registry.UPSTREAM_STATE)
    with _conn(db) as con:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        repo.set_meta(con, LAST_CHECK, now)
        try:
            manifest = load_manifest(mpath)
            state = registry.upstream_state(spath)
            current = approvals.current_data_version(db=con)
            pinned_files = manifest["versions"][manifest["pinned"]]["files"]
            baseline = state.get("files") or _headers(pinned_files)
            heads = head_upstream(manifest.get("upstream_base") or settings.upstream_base, sorted(baseline))
            if not _differs(baseline, heads):
                repo.set_meta(con, LAST_RESULT, f"{now} unchanged ({current})")
                return False

            new, entry = _fetch_new(manifest, state, spath, dest)
        except Exception as exc:
            repo.set_meta(con, LAST_RESULT, f"{now} failed: {type(exc).__name__}: {exc}")
            raise

        state = registry.upstream_state(spath)
        state["files"] = heads  # the bytes these headers describe are now on disk
        if new == current:
            registry.save_upstream_state(state, spath)
            repo.set_meta(con, LAST_RESULT, f"{now} headers changed, content unchanged ({current})")
            return False

        known = new in manifest["versions"] or new in state.get("versions", {})
        if not known:
            state.setdefault("versions", {})[new] = _install(new, entry, spath.parent / "snapshots")
        state["active"] = new
        registry.save_upstream_state(state, spath)

        repo.set_meta(con, approvals.CURRENT_DATA_VERSION, new)
        registry.set_active_data_version(new)
        stale = approvals.mark_stale(new, db=con)
        proposals = replay.resolve_all("schedule", db=con, explain=explain, why=f"on the new data version {new}",
                                       refresh=stale)  # fmt: skip
        repo.set_meta(con, LAST_RESULT, f"{now} switched to data_version {new}; {len(stale)} proposal(s) marked stale, "
                                        f"{len(proposals)} new from watches")  # fmt: skip
        return True

