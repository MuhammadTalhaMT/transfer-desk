"""Where the tactics package keeps derived tables, and how it reads the raw Transfermarkt files.

Derived tables are parquet files under `state/tactics/<data_version>/<code hash>/` (gitignored), where the code
hash is a digest of every `backend/data/tactics/*.py` source, so a change to a definition (formation parse, role
table, matcher) never reads a table built by older code. A table derived from
the API-Football cache also carries a digest of the complete league-seasons on disk in its file name, so a
new page set never reuses an older table. Raw Transfermarkt files are read with DuckDB `read_csv_auto` on
explicit column lists, from the snapshot's own raw directory (`duck.raw_dir_for`).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path

import duckdb
import pandas as pd

from backend.config import settings
from backend.data.duck import data_version_of, raw_dir_for


def data_version(con: duckdb.DuckDBPyConnection) -> str:
    cur = con.cursor()
    try:
        return data_version_of(cur)
    finally:
        cur.close()


PACKAGE_DIR = Path(__file__).resolve().parent


def code_hash() -> str:
    """Digest of the tactics package's Python sources (names and contents), 12 hex characters."""
    h = hashlib.sha256()
    for f in sorted(PACKAGE_DIR.glob("*.py")):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def cache_dir(con: duckdb.DuckDBPyConnection) -> Path:
    return settings.state_dir / "tactics" / data_version(con) / code_hash()


def raw_file(con: duckdb.DuckDBPyConnection, name: str) -> str:
    """Path of a raw Transfermarkt file of this connection's snapshot, as a posix string for SQL."""
    return (raw_dir_for(data_version(con)) / name).as_posix()


def cached(path: Path, build: Callable[[], pd.DataFrame]) -> pd.DataFrame:
    """Read `path` when it exists, else build the frame, write it atomically and return it."""
    if path.exists():
        return pd.read_parquet(path)
    df = build()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return pd.read_parquet(path)
