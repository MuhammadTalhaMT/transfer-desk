"""Clubs to choose from in Queue > Club profile. Read-only over DuckDB.

- Leagues. Only leagues with player appearances in the snapshot (the 14 whose players can enter the candidate
  pool). The snapshot lists 17 more domestic leagues with games from 2024 or 2025 but no appearances, so a club
  there could be saved but no question about it could be backed by minutes or the backtest.
- Season. The season the panel's clock date falls in (from 1 July, else the year before), the Transfermarkt
  numbering where 2023 is 2023/24. A league whose games stop earlier uses its latest season in the snapshot. A
  club's league in a season is where it played that season's domestic league games, as in
  backend/data/adaptation.py; promoted clubs are listed from the summer they go up.
- What it is for. A profile setting, like the league select beside it. It never feeds a model feature: the
  value and fit models read clubs only through as-of rows (backend/data/asof.py).

Cached per (data version, season), 32 entries.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import date

from backend.data.duck import data_version_of
from backend.tools import registry

_SQL = """
with covered as (
    select distinct competition_id from appearances
),
latest as (
    select g.competition_id, max(g.season) as last_season
    from games g join covered using (competition_id)
    where g.competition_type = 'domestic_league'
    group by 1
),
picked as (
    select competition_id, least($season, last_season) as season from latest
),
sides as (
    select g.competition_id, g.home_club_id as club_id
    from games g join picked p on g.competition_id = p.competition_id and g.season = p.season
    where g.competition_type = 'domestic_league'
    union
    select g.competition_id, g.away_club_id
    from games g join picked p on g.competition_id = p.competition_id and g.season = p.season
    where g.competition_type = 'domestic_league'
)
select s.competition_id, p.season, s.club_id, c.name
from sides s join picked p using (competition_id) join clubs c on c.club_id = s.club_id
where c.name is not null
order by s.competition_id, c.name
"""


def season_of(d: date) -> int:
    """Transfermarkt season number of a date: the year it starts in, with seasons turning on 1 July."""
    return d.year if d.month >= 7 else d.year - 1


_CACHE_MAX = 32
_cache: OrderedDict[tuple[str, int], dict] = OrderedDict()
_cache_lock = threading.Lock()


def clubs_by_league(as_of: date) -> dict:
    """{version, season, leagues: {league_id: {season, clubs: [(club_id, name)]}}} for the season of `as_of`."""
    season = season_of(as_of)
    con = registry.duck()
    try:
        version = data_version_of(con)
        key = (version, season)
        with _cache_lock:
            hit = _cache.get(key)
            if hit is not None:
                _cache.move_to_end(key)
                return hit
        rows = con.execute(_SQL, {"season": season}).fetchall()
    finally:
        con.close()
    leagues: dict[str, dict] = {}
    for lid, s, cid, name in rows:
        leagues.setdefault(str(lid), {"season": int(s), "clubs": []})["clubs"].append((int(cid), str(name)))
    out = {"version": version, "season": season, "leagues": leagues}
    with _cache_lock:
        _cache[key] = out
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return out


def league_of(club_id: int, as_of: date) -> str | None:
    """The league a listed club plays in for the season of `as_of`, or None when it is not listed."""
    for lid, v in clubs_by_league(as_of)["leagues"].items():
        if any(cid == int(club_id) for cid, _ in v["clubs"]):
            return lid
    return None


def club_preference(value: str, as_of: date | None) -> dict:
    """The value to store for a "Your club" save: {"club_id"} plus the league the club is listed under for the
    season of `as_of`. A club not listed that season (or no date) keeps only the id, and memory falls back to the
    club's latest league game. Raises ValueError with a plain message for an id that is not a number."""
    try:
        club_id = int(str(value).strip())
    except ValueError:
        raise ValueError(f"a club is chosen by its numeric id, not {value!r}") from None
    league_id = league_of(club_id, as_of) if as_of is not None else None
    return {"club_id": club_id, "league_id": league_id} if league_id else {"club_id": club_id}


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
