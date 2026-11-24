"""Adaptation proxy: how often summer movers from a source league reach 900 target-league minutes.

Definition (one row per player and summer):

- Club league by season. A club's league in season s (1 July s to 30 June s+1) is the most
  frequent `player_valuations.player_club_domestic_competition_id` among valuation rows of its
  players in that season (ties broken alphabetically). Clubs outside the covered leagues have no
  league and map to source "NONE". Present-day club tables are not used.
- Mover. A `transfers` row dated 1 June to 30 September of year Y whose to-club plays in the
  target league in season Y, and whose from-club played in a different league (or "NONE") in
  season Y-1. Loans and loan returns count: a player who arrives on 30 June to play in the target
  league is a mover. If a player has several qualifying rows in one summer, the latest is kept.
- Outcome. Reached 900 minutes: the sum of `appearances.minutes_played` over games with
  `games.competition_id = target` and `games.season = Y` is at least 900.
- As-of. Only seasons that finished before `as_of` count (1 July Y+1 <= as_of), every transfer
  has `transfer_date < as_of`, and every valuation and appearance read is dated before `as_of`.
- Shrinkage. rate = (k + PRIOR_STRENGTH * p0) / (n + PRIOR_STRENGTH), where k of n movers from
  the source reached 900 minutes and p0 is the pooled rate over all movers into the target.

Note: the reference figures were described as "the player's valuation-row league changes across
a summer". Applied literally (several window variants tried) it gives 84 to 154 GB1 to ES1
movers at 64% to 70% for 2015 to 2023, outside the tolerance. The transfer-anchored definition above reproduces them. Measured with
as_of = 2024-07-01, summers 2015 to 2023, into ES1:
GB1 173 / 0.578, IT1 100 / 0.560, L1 62 / 0.484, FR1 94 / 0.436, PO1 93 / 0.398, NONE 706 / 0.197
(reference: 173 / 58%, 100 / 56%, 62 / 48%, 94 / 44%, 95 / 39%, 707 / 20%).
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
with vr as (
    select current_club_id as club,
           player_club_domestic_competition_id as lg,
           case when month(date) >= 7 then year(date) else year(date) - 1 end as season
    from player_valuations
    where date < $as_of and player_club_domestic_competition_id is not null
),
clg as (
    select club, season, lg from (select club, season, lg, count(*) as n from vr group by all)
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
