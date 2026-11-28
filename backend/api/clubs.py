"""Clubs to choose from in the club profile (Approvals and the sidebar's club drawer). Read-only over DuckDB.

- Leagues. Only leagues with player appearances in the snapshot (the 14 whose players can enter the candidate
  pool). The snapshot lists 17 more domestic leagues with games from 2024 or 2025 but no appearances, so a club
  there could be saved but no question about it could be backed by minutes or the backtest.
- Season. The season the panel's clock date falls in (from 1 July, else the year before), the Transfermarkt
  numbering where 2023 is 2023/24. A league whose games stop earlier uses its latest season in the snapshot. A
  club's league in a season is where it played that season's domestic league games, as in
  backend/data/adaptation.py; promoted clubs are listed from the summer they go up.
- What it is for. A profile setting, like the league select beside it. It never feeds a model feature: the
  value and fit models read clubs only through as-of rows (backend/data/asof.py).

- Players used. `players_used` counts, per club, the distinct players with minutes in that league's domestic
  games dated before the decision date, for the listed season, or the season before it when the listed season
  has no game before the date yet (on 1 July 2022 the list is 2022/23 and the count is 2021/22's). No game on
  or after the date is read, so the count never shows the future. A club with no games in that league that
  season (promoted since) has no count.

Cached per (data version, season), 32 entries; the counts per (data version, date), 32 entries.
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


_USED_SQL = """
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
seasons as (
    select competition_id, season from picked
    union all
    select competition_id, season - 1 from picked
)
select g.competition_id, g.season, a.player_club_id, count(distinct a.player_id)
from appearances a
join games g using (game_id)
join seasons s on s.competition_id = g.competition_id and s.season = g.season
where g.competition_type = 'domestic_league' and a.minutes_played > 0 and a.date < $as_of
group by 1, 2, 3
"""

_used_cache: OrderedDict[tuple[str, date], dict] = OrderedDict()


def players_used(as_of: date) -> dict:
    """{league_id: {"season": int, "counts": {club_id: players}}}: distinct players with minutes for each club in
    the league's domestic games dated before `as_of`. The season is the one `clubs_by_league` lists for the league,
    or the one before it when the listed season has no game before `as_of` yet."""
    season = season_of(as_of)
    con = registry.duck()
    try:
        version = data_version_of(con)
        key = (version, as_of)
        with _cache_lock:
            hit = _used_cache.get(key)
            if hit is not None:
                _used_cache.move_to_end(key)
                return hit
        rows = con.execute(_USED_SQL, {"season": season, "as_of": as_of}).fetchall()
    finally:
        con.close()
    by: dict[str, dict[int, dict[int, int]]] = {}
    for lid, s, cid, n in rows:
        if cid is not None:
            by.setdefault(str(lid), {}).setdefault(int(s), {})[int(cid)] = int(n)
    out = {}
    for lid, seasons in by.items():
        s = max(seasons)  # the listed season when it has begun, else the one before
        out[lid] = {"season": s, "counts": seasons[s]}
    with _cache_lock:
        _used_cache[key] = out
        while len(_used_cache) > _CACHE_MAX:
            _used_cache.popitem(last=False)
    return out


def club_list(groups: list[dict], as_of: date | None) -> dict:
    """What the club drawer's list adds to `context.club_groups`: per league, `used_season` (the season label the
    counts cover) and per club id `used` (players with minutes, from `players_used`) and `crest` (the
    API-Football crest URL from the pinned id map, display only, or absent). Empty without a date or a snapshot."""
    from backend.data.photos import api_football_ids

    if as_of is None or not groups:
        return {}
    try:
        used = players_used(as_of)
    except Exception:  # the list still shows the clubs without their counts
        used = {}
    out = {}
    for g in groups:
        u = used.get(g["league_id"]) or {}
        season = u.get("season")
        counts = u.get("counts") or {}
        clubs_out = {}
        for cid, _name in g["clubs"]:
            crest = api_football_ids.crest_for(cid)
            clubs_out[cid] = {"used": counts.get(cid), "crest": crest.url if crest else None}
        out[g["league_id"]] = {"used_season": f"{season}/{str(season + 1)[-2:]}" if season is not None else None,
                               "clubs": clubs_out}  # fmt: skip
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
        _used_cache.clear()
