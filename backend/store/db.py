"""SQLite connection for app state (WAL mode so the scheduler and web app can share it)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.config import settings

_SCHEMA = Path(__file__).with_name("schema.sql")


def connect(path: Path | None = None) -> sqlite3.Connection:
    db_path = Path(path) if path else settings.state_db
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(_SCHEMA.read_text())
    return con
