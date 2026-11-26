"""Adaptation proxy: how often summer movers from a source league reach 900 target-league minutes.

Definition (one row per player and summer):

- Mover. A row of `movers.summer_movers` for season Y (appearance-detected or transfer-row arrival,
  see movers.py) whose to_league is the target and whose from_league is known and is a different
  league. Loans and loan returns count. A move inside the target league is not an adaptation move,
  and an arrival whose origin club played no covered league games carries no source and is left out.
- Club league by season. As in movers.py: a club's league in season s is the most frequent
  `games.competition_id` of its `domestic_league` games of season s (ties alphabetical). The
  source is the origin club's league in season Y-1. No static club league is read.
- Outcome. Reached 900 minutes: the sum of `appearances.minutes_played` over games with
  `games.competition_id = target` and `games.season = Y` is at least 900.
- As-of. Only seasons that finished before `as_of` count (1 July Y+1 <= as_of). The mover table
  for Y reads rows dated before 16 October Y, and every appearance summed is dated before `as_of`.
- Shrinkage. rate = (k + PRIOR_STRENGTH * p0) / (n + PRIOR_STRENGTH), where k of n movers from
  the source reached 900 minutes and p0 is the pooled rate over all movers into the target.
  A candidate whose league is unknown ("NONE") gets p0 with n = 0.

Reference figures, measured with as_of = 2024-07-01, summers 2015 to 2023, into ES1 (n / share
reaching 900 minutes): GB1 99 / 0.737, FR1 83 / 0.554, IT1 75 / 0.720, PO1 61 / 0.623,
L1 46 / 0.565; all sources 460 / 0.635. The transfer-row definition this replaces gave GB1
141 / 0.660 and all sources 1,216 / 0.433, of which 698 / 0.341 came from uncovered origins
("NONE"), now left out. Appearance-detected movers alone gave GB1 82 / 0.768, all 379 / 0.668.
"""

from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd

from backend.config import settings
from backend.data.movers import summer_movers_between

PRIOR_STRENGTH = 20
MIN_MINUTES = 900
NONE_LEAGUE = "NONE"

_MINUTES_SQL = """
select m.season, m.player_id, sum(a.minutes_played) as minutes
from _adapt_movers m
join appearances a on a.player_id = m.player_id
join games g on g.game_id = a.game_id and g.season = m.season
where g.competition_id = $target and a.date < $as_of
group by all
"""

MOVER_OUT_COLUMNS = [
    "season", "player_id", "first_app_date", "from_club_id", "to_club_id", "source_league", "minutes", "reached_900"
]


def last_finished_season(as_of: date) -> int:
    """The latest season Y counted as finished at as_of: 1 July Y+1 <= as_of.

    A rule on dates, not on the fixtures: 2019/20 ran into August 2020, so at a 1 July 2020 as_of
    its minutes are counted only up to as_of (`_MINUTES_SQL` reads appearances before as_of), a
    small downward bias on 2020 rates. Nothing after as_of is read.
    """
    return as_of.year - 1 if (as_of.month, as_of.day) >= (7, 1) else as_of.year - 2


def adaptation_movers(con: duckdb.DuckDBPyConnection, target_league: str, as_of: date) -> pd.DataFrame:
    """Every counted mover into `target_league` with its outcome.

    Columns: season, player_id, first_app_date, from_club_id, to_club_id, source_league, minutes, reached_900.
    """
    first_season = date.fromisoformat(settings.data_start).year
    final_season = last_finished_season(as_of)
    if final_season < first_season:
        return pd.DataFrame(columns=MOVER_OUT_COLUMNS)
    m = summer_movers_between(con, first_season, final_season)
    # covered origin only: an arrival whose origin club played no covered league games carries no source
    m = m[m["from_league"].notna() & (m["to_league"] == target_league) & (m["from_league"] != target_league)]
    m = m.assign(source_league=m["from_league"])
    m = m[["season", "player_id", "first_app_date", "from_club_id", "to_club_id", "source_league"]]
    cur = con.cursor()  # own cursor: the temp registration never touches the caller's connection state
    cur.register("_adapt_movers", m[["season", "player_id"]])
    try:
        mins = cur.execute(_MINUTES_SQL, {"as_of": as_of, "target": target_league}).df()
    finally:
        cur.close()
    out = m.merge(mins, on=["season", "player_id"], how="left", validate="one_to_one")
    out["minutes"] = out["minutes"].fillna(0).astype(float)
    out["reached_900"] = out["minutes"] >= MIN_MINUTES
    return out.sort_values(["season", "player_id"])[MOVER_OUT_COLUMNS].reset_index(drop=True)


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
