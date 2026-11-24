"""Pinned snapshot of the Transfermarkt dataset (dcaribou/transfermarkt-datasets).

`data/manifest.json` pins every table file by sha256. Layout:

    {
      "pinned": "<data_version used by the backtest and by default>",
      "upstream_base": "<URL the files were fetched from>",
      "versions": {
        "<data_version>": {
          "raw_dir": "data/raw",            # relative to the repo root
          "max_valuation_date": "YYYY-MM-DD",
          "files": {"<table>.csv.gz": {"sha256", "bytes", "etag", "last_modified"}}
        }
      }
    }

data_version format: `<max(player_valuations.date)>-<h8>`, for example `2026-06-12-1a2b3c4d`.
The date says how far the snapshot reaches; `h8` is the first 8 hex digits of the sha256 of the
sorted `name:sha256` lines of the table files, so the id is a pure function of file content
(never of the clock) and two different downloads can never share an id.

`game_lineups` is not fetched: nothing in the data layer reads it (starts come from
substitution events), and it is the largest file by far.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
import shutil
from datetime import date
from pathlib import Path

import httpx

from backend.config import settings

TABLE_FILES: list[str] = [
    "appearances.csv.gz",
    "club_games.csv.gz",
    "clubs.csv.gz",
    "competitions.csv.gz",
    "game_events.csv.gz",
    "games.csv.gz",
    "player_valuations.csv.gz",
    "players.csv.gz",
    "transfers.csv.gz",
]

LATEST = "latest"


class SnapshotMismatch(RuntimeError):
    """A file's sha256 does not match the manifest (upstream changed, or a corrupt download)."""


def default_manifest_path() -> Path:
    return settings.data_dir / "manifest.json"


def load_manifest(path: Path | None = None) -> dict:
    return json.loads(Path(path or default_manifest_path()).read_text())


def save_manifest(manifest: dict, path: Path | None = None) -> None:
    path = Path(path or default_manifest_path())
    tmp = path.with_suffix(f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def content_hash(files: dict[str, dict]) -> str:
    lines = "\n".join(f"{name}:{files[name]['sha256']}" for name in sorted(files))
    return hashlib.sha256(lines.encode()).hexdigest()[:8]


def max_valuation_date(raw_dir: Path) -> str:
    """Max `date` in player_valuations.csv.gz, read with the stdlib so fetch has no DuckDB dependency."""
    with gzip.open(raw_dir / "player_valuations.csv.gz", "rt", newline="") as f:
        rows = csv.reader(f)
        i = next(rows).index("date")
        best = max(row[i] for row in rows)
    return best[:10]


def make_version(raw_dir: Path, files: dict[str, dict]) -> str:
    return f"{max_valuation_date(raw_dir)}-{content_hash(files)}"


def _download(url: str, out: Path) -> dict:
    """Stream `url` to `out` (via a .part file). Returns the upstream ETag and Last-Modified."""
    part = out.with_name(out.name + ".part")
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60.0, read=600.0)) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
        headers = {"etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified")}
    os.replace(part, out)
    return headers


def head_upstream(base_url: str | None = None, names: list[str] | None = None) -> dict[str, dict]:
    """ETag and Last-Modified per file, from HEAD requests. Used to pin and to detect upstream changes."""
    base = base_url or settings.upstream_base
    out = {}
    with httpx.Client(follow_redirects=True, timeout=60.0) as c:
        for name in names or TABLE_FILES:
            r = c.head(base + name)
            r.raise_for_status()
            out[name] = {"etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified")}
    return out


def _ensure_file(dest: Path, name: str, spec: dict, base: str) -> dict | None:
    """Make dest/name match spec['sha256'], downloading only when absent or different.

    Returns the upstream headers when a download happened, else None.
    """
    path = dest / name
    if path.exists() and sha256_file(path) == spec["sha256"]:
        return None
    headers = _download(base + name, path)
    got = sha256_file(path)
    if got != spec["sha256"]:
        path.unlink(missing_ok=True)
        raise SnapshotMismatch(
            f"{name}: downloaded sha256 {got[:12]} does not match the manifest {spec['sha256'][:12]}. "
            "Upstream has changed; fetch with version='latest' to create a new data_version."
        )
    return headers


def fetch_snapshot(
    dest: Path,
    version: str | None = None,
    *,
    manifest_path: Path | None = None,
    base_url: str | None = None,
) -> str:
    """Make `dest` hold the table files of `version` and return its data_version.

    - `version=None`: the pinned version. Files already in `dest` whose sha256 matches are kept,
      so a complete local copy costs no network traffic. Missing or different files are
      downloaded and must match the manifest, else `SnapshotMismatch`.
    - a known version id: same, for that version.
    - `version="latest"`: download every table from upstream into a staging directory, pin it
      as a new version (recording ETag and Last-Modified) unless its content equals a known
      version, and return its id. New versions live in `data/raw-<data_version>/`; `dest` is
      used as the parent of the staging directory. The pinned version is never changed here.
    """
    mpath = Path(manifest_path) if manifest_path else default_manifest_path()
    manifest = load_manifest(mpath)
    base = base_url or manifest.get("upstream_base") or settings.upstream_base
    dest = Path(dest)

    if version == LATEST:
        return _fetch_latest(dest, manifest, mpath, base)

    version = version or manifest["pinned"]
    if version not in manifest["versions"]:
        raise KeyError(f"unknown data_version {version!r}; known: {sorted(manifest['versions'])}")
    entry = manifest["versions"][version]
    dest.mkdir(parents=True, exist_ok=True)
    changed = False
    for name, spec in entry["files"].items():
        headers = _ensure_file(dest, name, spec, base)
        if headers:
            spec.update({k: v for k, v in headers.items() if v})
            changed = True
    if changed:
        save_manifest(manifest, mpath)
    return version


def _fetch_latest(dest: Path, manifest: dict, mpath: Path, base: str) -> str:
    staging = dest.parent / f".staging-{os.getpid()}"
    staging.mkdir(parents=True, exist_ok=True)
    try:
        files = {}
        for name in TABLE_FILES:
            headers = _download(base + name, staging / name)
            p = staging / name
            files[name] = {"sha256": sha256_file(p), "bytes": p.stat().st_size, **headers}
        version = make_version(staging, files)
        if version in manifest["versions"]:
            return version
        raw_dir = settings.data_dir / f"raw-{version}"
        os.replace(staging, raw_dir)
        manifest["versions"][version] = {
            "raw_dir": _rel(raw_dir),
            "max_valuation_date": version[:10],
            "files": files,
        }
        save_manifest(manifest, mpath)
        return version
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(settings.root))
    except ValueError:
        return str(p)


def pin_local(raw_dir: Path | None = None, *, with_headers: bool = True, manifest_path: Path | None = None) -> str:
    """Pin the files already in `raw_dir` as the pinned version (one-off, run when the snapshot is chosen)."""
    raw_dir = Path(raw_dir or settings.raw_dir)
    files = {}
    for name in TABLE_FILES:
        p = raw_dir / name
        files[name] = {"sha256": sha256_file(p), "bytes": p.stat().st_size, "etag": None, "last_modified": None}
    if with_headers:
        for name, h in head_upstream().items():
            files[name].update(h)
    version = make_version(raw_dir, files)
    manifest = {
        "pinned": version,
        "pinned_on": date.today().isoformat(),
        "upstream_base": settings.upstream_base,
        "versions": {version: {"raw_dir": _rel(raw_dir), "max_valuation_date": version[:10], "files": files}},
    }
    save_manifest(manifest, manifest_path)
    return version
