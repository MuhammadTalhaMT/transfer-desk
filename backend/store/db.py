"""SQLite connection for app state (WAL mode so the scheduler and web app can share it).

The database is `TDA_STATE_DB` when that variable is set (read at call time), else `settings.state_db`,
so the web app, the six-hour job, the replay and `tda mcp` all open the same file (review B-I5).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from backend.config import settings

_SCHEMA = Path(__file__).with_name("schema.sql")


def state_db_path() -> Path:
    """`TDA_STATE_DB` when set, else `settings.state_db`."""
    return Path(os.environ.get("TDA_STATE_DB") or settings.state_db)


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open (and create) the state database; an explicit `path` wins over `TDA_STATE_DB`."""
    db_path = Path(path) if path else state_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(_SCHEMA.read_text())
    return con
