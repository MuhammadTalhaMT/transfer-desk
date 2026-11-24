"""Adaptation proxy: how often summer movers from a source league reach 900 target-league minutes.

Definition (one row per player and summer):

- Club league by season. A club's league in season s is the `games.competition_id` of its
  `competition_type = 'domestic_league'` games with `games.season = s` (most frequent, ties
  alphabetical). A club with no such games that season (outside the covered leagues, or in a
  division below them) has no league and maps to source "NONE". Neither the club columns of
  `player_valuations` nor the present-day club table are used: both carry one static league
  per club.
- Mover. A `transfers` row dated 1 June to 30 September of year Y whose to-club plays target
  league games in season Y, and whose from-club played in a different league (or "NONE") in
  season Y-1. Loans and loan returns count: a player who arrives on 30 June to play in the target
  league is a mover. If a player has several qualifying rows in one summer, the latest is kept.
- Outcome. Reached 900 minutes: the sum of `appearances.minutes_played` over games with
  `games.competition_id = target` and `games.season = Y` is at least 900.
- As-of. Only seasons that finished before `as_of` count (1 July Y+1 <= as_of), every transfer
  has `transfer_date < as_of`, and every game and appearance read is dated before `as_of`.
- Shrinkage. rate = (k + PRIOR_STRENGTH * p0) / (n + PRIOR_STRENGTH), where k of n movers from
  the source reached 900 minutes and p0 is the pooled rate over all movers into the target.

Reference figures. The design's 173 / 58% (GB1 into ES1, 2015 to 2023) came from a static
club-league map in which a club keeps one league for ever, so 402 of 1,452 ES1 movers joined
clubs that played no ES1 games that season (almost none reached 900 minutes). With per-season
leagues from games, measured with as_of = 2024-07-01, summers 2015 to 2023, into ES1 (n / share
reaching 900 minutes): GB1 141 / 0.660, IT1 79 / 0.671, L1 54 / 0.537, FR1 80 / 0.512,
PO1 73 / 0.507, NONE 698 / 0.341; all sources 1,216 / 0.433. The controller's independent
recount gives GB1 141 / 0.66.
"""

from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd

from backend.config import settings

PRIOR_STRENGTH = 20
MIN_MINUTES = 900
NONE_LEAGUE = "NONE"

_MOVERS_SQL = """
with dl as (
    select home_club_id as club, season, competition_id as lg from games
    where competition_type = 'domestic_league' and date < $as_of
    union all
    select away_club_id, season, competition_id from games
    where competition_type = 'domestic_league' and date < $as_of
),
clg as (
    select club, season, lg from (select club, season, lg, count(*) as n from dl group by all)
    qualify row_number() over (partition by club, season order by n desc, lg) = 1
),
t as (
    select player_id, transfer_date, from_club_id, to_club_id, year(transfer_date) as season
    from transfers
    where transfer_date < $as_of
      and month(transfer_date) between 6 and 9
      and year(transfer_date) >= $first_season
      and make_date(year(transfer_date) + 1, 7, 1) <= $as_of
),
mv as (
    select t.season, t.player_id, t.transfer_date, t.from_club_id, t.to_club_id,
           coalesce(cf.lg, 'NONE') as source_league
    from t
    join clg ct on ct.club = t.to_club_id and ct.season = t.season
    left join clg cf on cf.club = t.from_club_id and cf.season = t.season - 1
    where ct.lg = $target and coalesce(cf.lg, 'NONE') <> $target
    qualify row_number() over (partition by t.season, t.player_id order by t.transfer_date desc, t.from_club_id) = 1
),
mins as (
    select g.season, a.player_id, sum(a.minutes_played) as minutes
    from appearances a
    join games g on g.game_id = a.game_id
    join (select distinct season, player_id from mv) m on m.season = g.season and m.player_id = a.player_id
    where g.competition_id = $target and a.date < $as_of
    group by all
)
select mv.*, coalesce(mins.minutes, 0) as minutes, coalesce(mins.minutes, 0) >= $min_minutes as reached_900
from mv left join mins using (season, player_id)
order by mv.season, mv.player_id
"""


def adaptation_movers(con: duckdb.DuckDBPyConnection, target_league: str, as_of: date) -> pd.DataFrame:
    """Every counted mover into `target_league` with its outcome.

    Columns: season, player_id, transfer_date, from_club_id, to_club_id, source_league, minutes, reached_900.
    """
    first_season = date.fromisoformat(settings.data_start).year
    return con.execute(
        _MOVERS_SQL,
        {"as_of": as_of, "target": target_league, "first_season": first_season, "min_minutes": MIN_MINUTES},
    ).df()


def adaptation_table(con: duckdb.DuckDBPyConnection, target_league: str, as_of: date) -> tuple[pd.DataFrame, float]:
    """Per source league: n, k, raw_rate and shrunk rate. Also returns the pooled rate p0 (NaN if no movers)."""
    m = adaptation_movers(con, target_league, as_of)
    if m.empty:
        return pd.DataFrame(columns=["source_league", "n", "k", "raw_rate", "rate"]), float("nan")
    p0 = float(m["reached_900"].mean())
    t = m.groupby("source_league")["reached_900"].agg(n="size", k="sum").reset_index()
    t["k"] = t["k"].astype(int)
    t["raw_rate"] = t["k"] / t["n"]
    t["rate"] = (t["k"] + PRIOR_STRENGTH * p0) / (t["n"] + PRIOR_STRENGTH)
    return t, p0


def shrunk_lookup(table: pd.DataFrame, p0: float, source_league: str | None) -> tuple[float, int]:
    src = source_league or NONE_LEAGUE
    row = table[table["source_league"] == src]
    if row.empty:
        return p0, 0
    return float(row["rate"].iloc[0]), int(row["n"].iloc[0])


def adaptation_rate(
    con: duckdb.DuckDBPyConnection, source_league: str | None, target_league: str, as_of: date
) -> tuple[float, int]:
    """Shrunk rate of reaching 900 target-league minutes for movers from `source_league`, and the sample n.

    A source with no movers returns the pooled rate with n = 0. `None` means outside covered leagues.
    """
    table, p0 = adaptation_table(con, target_league, as_of)
    return shrunk_lookup(table, p0, source_league)
