"""The simulated clock, stored in `meta.sim_clock` as an ISO date.

With no `sim_clock` the app runs live and `get()` is today's date. A set clock makes the app decide as
of that past date (the UI shows a "SIMULATED CLOCK" banner whenever `is_simulated()`), and the replay
advances it through real dated rows. The clock never runs past today and never before the start of the
supported data window (`settings.data_start`).
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date
from typing import Iterator

from backend.config import settings
from backend.store import repo
from backend.store.db import connect

KEY = "sim_clock"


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


def get(*, db: sqlite3.Connection | None = None) -> date:
    """The simulated date when one is set, else today."""
    with _conn(db) as con:
        v = repo.get_meta(con, KEY)
    return date.fromisoformat(v) if v else date.today()


def is_simulated(*, db: sqlite3.Connection | None = None) -> bool:
    with _conn(db) as con:
        return bool(repo.get_meta(con, KEY))


def set(d: date, *, db: sqlite3.Connection | None = None) -> date:  # noqa: A001 (the brief names it clock.set)
    """Set the simulated clock. Raises ValueError outside [settings.data_start, today]."""
    start = date.fromisoformat(settings.data_start)
    if not start <= d <= date.today():
        raise ValueError(f"the clock must be between {start.isoformat()} and today; got {d.isoformat()}")
    with _conn(db) as con:
        repo.set_meta(con, KEY, d.isoformat())
    return d


def clear(*, db: sqlite3.Connection | None = None) -> None:
    """Return to the live clock (today). Stored as an empty value: repo has no meta delete."""
    with _conn(db) as con:
        repo.set_meta(con, KEY, "")
