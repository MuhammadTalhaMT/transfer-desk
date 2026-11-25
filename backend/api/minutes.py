"""Evidence behind "N minutes in the last 12 months": the same minutes, month by month. Read-only over DuckDB.

- Rows. `appearances.minutes_played` for one player with `date < as_of and date >= as_of - 365 days`, the exact
  window and table of `prev_minutes` in the candidate pool (backend/data/asof.py, PREV_WINDOW_DAYS), so the
  months add up to the figure the page prints. All recorded competitions, as there.
- Months. Every calendar month the window touches, in order, a month with no appearance included at 0. A window
  that starts mid-month touches 13 months: the first and last are part months (`part`, with `first` and `last`
  the days inside the window). On the 1st it is 12 whole months, except when the year before as_of holds a
  29 February, where the first month starts one day late.
- What it cannot say: a month at 0 has no recorded minutes. The snapshot does not say whether he was injured, on
  the bench, on international duty or between seasons.

Cached per (data version, player, as_of). The data version and the rows are read through one cursor, so
`version` names the snapshot the figures came from; the caller shows the strip only when that is the run's own.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import date, timedelta

from backend.data.asof import PREV_WINDOW_DAYS
from backend.data.duck import data_version_of
from backend.tools import registry

_SQL = f"""
select year(a.date) as y, month(a.date) as m, sum(a.minutes_played) as minutes, count(*) as apps
from appearances a
where a.player_id = $pid and a.date < $as_of and a.date >= $as_of - interval {PREV_WINDOW_DAYS} day
group by all
order by y, m
"""


def _month_end(y: int, m: int) -> date:
    return (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)


def window(as_of: date) -> tuple[date, date]:
    """First and last day inside the window (both inclusive)."""
    return as_of - timedelta(days=PREV_WINDOW_DAYS), as_of - timedelta(days=1)


def _months(start: date, end: date, got: dict[tuple[int, int], tuple[int, int]]) -> list[dict]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        first, last = max(date(y, m, 1), start), min(_month_end(y, m), end)
        mins, apps = got.get((y, m), (0, 0))
        out.append({"year": y, "month": m, "first": first, "last": last, "minutes": mins, "apps": apps,
                    "part": first.day != 1 or last != _month_end(y, m)})  # fmt: skip
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


_CACHE_MAX = 256
_cache: OrderedDict[tuple[str, int, date], dict] = OrderedDict()
_cache_lock = threading.Lock()
cache_stats = {"hits": 0, "misses": 0}


def monthly_minutes(player_id: int, as_of: date) -> dict:
    """{version, start, end, months [{year, month, first, last, minutes, apps, part}], total} for one player's
    appearances in the 365 days before as_of."""
    con = registry.duck()
    try:
        version = data_version_of(con)
        key = (version, int(player_id), as_of)
        with _cache_lock:
            hit = _cache.get(key)
            if hit is not None:
                _cache.move_to_end(key)
                cache_stats["hits"] += 1
                return hit
        rows = con.execute(_SQL, {"pid": int(player_id), "as_of": as_of}).fetchall()
    finally:
        con.close()
    start, end = window(as_of)
    got = {(int(y), int(m)): (int(mins or 0), int(apps)) for y, m, mins, apps in rows}
    months = _months(start, end, got)
    out = {"version": version, "start": start, "end": end, "months": months, "total": sum(mo["minutes"] for mo in months)}
    with _cache_lock:
        cache_stats["misses"] += 1
        _cache[key] = out
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return out


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
