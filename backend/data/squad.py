"""The buying club's squad on a date, and who in it holds a registration place.

Squad (`squad_as_of`): columns `CANDIDATE_COLUMNS` plus `minutes_share`, one row per player.
- A player is in the squad when his as-of club (the candidate pool's rule, `asof.candidate_pool`: the latest
  transfer or appearance before as_of) is the club, AND he made an appearance for the club or moved to it in
  the 365 days before as_of. The second test drops players the as-of club rule still places at the club years
  after they left (measured: Real Betis on 2022-07-01 has 53 as-of rows and 27 squad players; Rubén Castro,
  last at Betis in 2018, is one of the 26 dropped).
- The other columns are the candidate pool's (min_prev_minutes 0), so an own player is valued exactly like a
  candidate: same price proxy, same as-of value, same model inputs. A player with no valuation in the 365 days
  before as_of is not in the pool and so not in the squad.
- minutes_share: the player's minutes for the club in domestic league games dated in the 365 days before
  as_of, over 90 times the club's domestic league games in the same window, capped at 1; 0 when the club played
  no league game in the window. It stands for the season's playing contribution a sale or a loan gives up.
Every row read is dated strictly before as_of.

Registration places (`holds_place`, `places`):
- GB1 (Premier League): 25-man squad list; a player born on or after 1 January of (season start year minus 21)
  is under-21, is not on the list and holds no place, for own players and signings alike. The season starts
  1 July: its start year is as_of.year from July, as_of.year - 1 before. Source:
  https://www.premierleague.com/en/news/4097471/premier-league-squad-lists-explained ("Under-21 players are not
  included on the 25-man squad lists"; for 2025/26 the cut is born on or after 1 January 2004). The pool has
  age, not birth date: birth is taken as as_of minus round(age x 365.25) days, which inverts the pool's own
  age formula (days / 365.25).
- ES1 (LaLiga): first-team numbers are 1 to 25 and filial (B-team) players wear 26 and up
  (https://laligaupdate.com/clubs-and-squads/laliga-squad-registration-rules/). A filial player must be under 23
  (RFEF Reglamento General art. 251, "menores de veintitres anos",
  https://proliga.es/proliga-informa-sobre-los-aspectos-destacados-en-los-cambios-del-reglamento-general-de-la-rfef/).
  So an own player under 23 on as_of is treated as filial and holds no place: loaning or selling him frees
  nothing. A signing always holds a place (he gets a first-team number). The data cannot see who actually holds
  a filial licence.
- Any other league: everyone holds a place; no exemption rule is on file.
A player of unknown age holds a place (he cannot be shown to be exempt).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import duckdb
import pandas as pd

from backend.data.asof import PREV_WINDOW_DAYS, candidate_pool, cite
from backend.data.citation import Citation
from backend.data.schema import CANDIDATE_COLUMNS

SQUAD_WINDOW_DAYS = PREV_WINDOW_DAYS  # minutes_share and prev_minutes describe the same 365 days
SQUAD_COLUMNS: list[str] = [*CANDIDATE_COLUMNS, "minutes_share"]

PL_SQUAD_LISTS_URL = "https://www.premierleague.com/en/news/4097471/premier-league-squad-lists-explained"
RFEF_ART_251_URL = (
    "https://proliga.es/proliga-informa-sobre-los-aspectos-destacados-en-los-cambios-del-reglamento-general-de-la-rfef/"
)
LALIGA_NUMBERS_URL = "https://laligaupdate.com/clubs-and-squads/laliga-squad-registration-rules/"
PL_U21_AGE = 21
LALIGA_FILIAL_AGE = 23


def season_start_year(as_of: date) -> int:
    return as_of.year if as_of.month >= 7 else as_of.year - 1


def _known(age) -> bool:
    return age is not None and not (isinstance(age, float) and math.isnan(age)) and not pd.isna(age)


def _birth_from_age(age: float, as_of: date) -> date:
    return as_of - timedelta(days=round(float(age) * 365.25))


def holds_place(league_id: str | None, as_of: date, age: float | None, *, own: bool,
                date_of_birth: date | None = None) -> bool:  # fmt: skip
    """Whether a player takes one of the club's registration places (rules and sources in the module docstring).

    `own` is True for a player already at the club, False for a signing. `age` is the pool's age at as_of
    (days / 365.25); `date_of_birth`, when given, is used instead of it for the Premier League cut.
    """
    if league_id == "GB1":
        if date_of_birth is None:
            if not _known(age):
                return True
            date_of_birth = _birth_from_age(age, as_of)
        return date_of_birth < date(season_start_year(as_of) - PL_U21_AGE, 1, 1)
    if league_id == "ES1":
        if not own or not _known(age):
            return True
        return float(age) >= LALIGA_FILIAL_AGE
    return True


def places(df: pd.DataFrame, league_id: str | None, as_of: date, *, own: bool) -> pd.Series:
    """`holds_place` for every row of a frame with an `age` column (and `date_of_birth`, if present)."""
    dob = df["date_of_birth"] if "date_of_birth" in df.columns else pd.Series([None] * len(df), index=df.index)
    out = [
        holds_place(league_id, as_of, None if pd.isna(a) else float(a), own=own,
                    date_of_birth=None if d is None or pd.isna(d) else pd.Timestamp(d).date())
        for a, d in zip(df["age"], dob)
    ]  # fmt: skip
    return pd.Series(out, index=df.index, dtype=bool)


def exemption_rule(league_id: str | None) -> str:
    """One sentence naming the registration rule applied for the club's league."""
    if league_id == "GB1":
        return ("Premier League 25-man squad list: a player born on or after 1 January of the season's start year "
                "minus 21 is under-21 and holds no place, own players and signings alike (birth taken from age at "
                "the decision date when no birth date is given).")  # fmt: skip
    if league_id == "ES1":
        return ("LaLiga: own players under 23 on the decision date are treated as filial (B-team, numbers 26 and up) "
                "and hold no place, so moving one on frees nothing; every signing takes a first-team place (numbers "
                "1 to 25).")  # fmt: skip
    return f"Every player holds a registration place: no exemption rule on file for {league_id or 'an unknown league'}."


def exemption_sources(league_id: str | None) -> list[str]:
    if league_id == "GB1":
        return [PL_SQUAD_LISTS_URL]
    if league_id == "ES1":
        return [RFEF_ART_251_URL, LALIGA_NUMBERS_URL]
    return []


_RECENT_SQL = """
select distinct player_id from (
    select player_id from appearances
    where player_club_id = $club and date < $as_of and date >= $as_of - interval {window} day
    union all
    select player_id from transfers
    where to_club_id = $club and transfer_date < $as_of and transfer_date >= $as_of - interval {window} day
)
"""

_SHARE_SQL = """
with games_w as (
    select game_id from games
    where competition_type = 'domestic_league' and (home_club_id = $club or away_club_id = $club)
      and date < $as_of and date >= $as_of - interval {window} day
)
select a.player_id, sum(a.minutes_played) as league_minutes
from appearances a join games_w g using (game_id)
where a.player_club_id = $club and a.date < $as_of and a.date >= $as_of - interval {window} day
group by a.player_id
"""


def squad_as_of(con: duckdb.DuckDBPyConnection, club_id: int, as_of: date, league_hint: str | None = None) -> pd.DataFrame:
    """The club's squad on as_of with `SQUAD_COLUMNS` (definitions in the module docstring), sorted by player_id."""
    club = int(club_id)
    pool = candidate_pool(con, as_of, [], league_hint, 0)
    params = {"club": club, "as_of": as_of}
    recent = con.execute(_RECENT_SQL.format(window=SQUAD_WINDOW_DAYS), params).df()
    df = pool[(pool["club_id"] == club) & pool["player_id"].isin(recent["player_id"])].copy()
    (n_games,) = con.execute(
        """select count(*) from games where competition_type = 'domestic_league'
           and (home_club_id = $club or away_club_id = $club) and date < $as_of
           and date >= $as_of - interval {window} day""".format(window=SQUAD_WINDOW_DAYS),
        params,
    ).fetchone()
    mins = con.execute(_SHARE_SQL.format(window=SQUAD_WINDOW_DAYS), params).df()
    by_id = dict(zip(mins["player_id"].astype(int), mins["league_minutes"].astype(float)))
    if n_games:
        share = [min(1.0, by_id.get(int(p), 0.0) / (90.0 * n_games)) for p in df["player_id"]]
    else:
        share = [0.0] * len(df)
    df["minutes_share"] = pd.Series(share, index=df.index, dtype=float)
    return df[SQUAD_COLUMNS].sort_values("player_id").reset_index(drop=True)


def squad_citations(club_id: int, as_of: date, data_version: str) -> list[Citation]:
    d, c = as_of.isoformat(), int(club_id)
    return [
        cite("appearances", f"player_club_id={c} (club_id={c}); date in [{d} - {SQUAD_WINDOW_DAYS} days, {d}) "
                            "(squad membership; league minutes for minutes_share)", as_of, data_version),
        cite("transfers", f"to_club_id={c} (club_id={c}); transfer_date in [{d} - {SQUAD_WINDOW_DAYS} days, {d}) "
                          "(arrivals in the squad window)", as_of, data_version),
        cite("games", f"club_id={c}; competition_type=domestic_league; date in [{d} - {SQUAD_WINDOW_DAYS} days, {d}) "
                      "(club league games for minutes_share)", as_of, data_version),
    ]  # fmt: skip
