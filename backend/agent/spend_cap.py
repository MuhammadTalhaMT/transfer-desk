"""A daily cap on Claude spend, so a public deployment cannot run up an open-ended bill.

`TDA_DAILY_CAP_USD` sets the cap in US dollars per UTC day; unset (or blank) means no cap and no database read.
Today's spend is the sum over today's `runs` rows (`created_at` is SQLite's `datetime('now')`, so UTC). A follow-up
writes its own run, so it is counted like any question.

The cap trips `CALL_MARGIN_USD` early: a model call is only started while today's spend is at least that far below
the cap, so the call that starts last cannot carry the day far past it. The check runs before each call
(`offline_parse.use_offline`), so a call already in flight finishes; it is never cut off mid-answer.

A run's cost is `runs.cost_usd` when every model it names has a price row (`settings.prices` or
`cost.NO_CALL_PRICES`). The orchestrator stores an unpriced model at cost 0 (orchestrator `_Meter.row`), so such a
run is re-priced here: its four token columns at the highest rate per column across `settings.prices`. That
over-states the spend of an unknown model rather than ignoring it.

Assumptions and what breaks them:
- `runs.created_at` is written by the database default. A row with a hand-written timestamp in another format
  falls outside the day's string bounds and is not counted.
- The state database is read read-only (`mode=ro`). A missing file or a missing `runs` table counts as 0 spent;
  any other read error trips the cap (`cap_reached` fails closed), as does a cap value that is not a number.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Mapping

from backend.agent.cost import NO_CALL_PRICES
from backend.config import settings
from backend.store.db import state_db_path

log = logging.getLogger(__name__)

CALL_MARGIN_USD = 0.20
CAP_ENV = "TDA_DAILY_CAP_USD"
_COLUMNS = ("input", "output", "cache_read", "cache_write")
_warned: set[str] = set()  # cap values already warned about


def cap_usd(env: Mapping[str, str] | None = None) -> float | None:
    """The daily cap from `TDA_DAILY_CAP_USD`, or None when it is unset or blank. A value that is not a finite,
    non-negative number gives 0.0 (every call goes to the offline reader), with a warning logged once per value."""
    env = os.environ if env is None else env
    raw = (env.get(CAP_ENV) or "").strip()
    if not raw:
        return None
    try:
        cap = float(raw)
    except ValueError:
        cap = float("nan")
    if not (cap >= 0.0 and cap != float("inf")):
        if raw not in _warned:  # once per value: this runs before every model call
            _warned.add(raw)
            log.warning("%s=%r is not a non-negative number of US dollars; treating the cap as 0", CAP_ENV, raw)
        return 0.0
    return cap


def _priced(model: str | None) -> bool:
    names = [m.strip() for m in (model or "").split(",") if m.strip()]
    return all(m in settings.prices or m in NO_CALL_PRICES for m in names)


def _max_rate_cost(tokens: tuple[int, int, int, int]) -> float:
    rates = [max(p[c] for p in settings.prices.values()) for c in _COLUMNS]
    return sum((t or 0) * r for t, r in zip(tokens, rates, strict=True)) / 1_000_000


def spent_today_usd(db_path: str | Path | None = None, *, now: datetime | None = None) -> float:
    """Estimated USD spent on model calls today (UTC), summed over today's `runs` rows. `db_path` None reads the
    state database the store uses (`TDA_STATE_DB` at call time, else `settings.state_db`). A missing database or
    `runs` table counts as 0. `now` (default: the current time) is read in UTC; a naive value is taken as UTC."""
    path = Path(db_path) if db_path else state_db_path()
    if not path.is_file():
        return 0.0
    now = datetime.now(UTC) if now is None else now
    now = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    day = now.date()
    lo, hi = f"{day.isoformat()} 00:00:00", f"{(day + timedelta(days=1)).isoformat()} 00:00:00"
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT model, cost_usd, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens "
            "FROM runs WHERE created_at >= ? AND created_at < ?", (lo, hi)).fetchall()  # fmt: skip
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0.0
        raise
    finally:
        con.close()
    total = 0.0
    for model, cost, *tokens in rows:
        total += (cost or 0.0) if _priced(model) else _max_rate_cost(tuple(tokens))
    return total


def cap_reached(env: Mapping[str, str] | None = None, *, now: datetime | None = None,
                db_path: str | Path | None = None) -> bool:  # fmt: skip
    """True when a cap is set and today's spend is within `CALL_MARGIN_USD` of it (or past it). No cap: False,
    without reading the database. A database that cannot be read (other than missing) counts as reached."""
    cap = cap_usd(env)
    if cap is None:
        return False
    try:
        spent = spent_today_usd(db_path, now=now)
    except sqlite3.Error:
        log.exception("could not read today's spend; treating the daily cap as reached")
        return True
    return spent + CALL_MARGIN_USD >= cap
