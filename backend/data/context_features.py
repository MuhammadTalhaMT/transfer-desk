"""Context features: club context, value trajectory and competition for places at a target club.

`context_features(con, player_ids, as_of, target_club_id=None)` returns one row per requested
player, columns exactly `COLUMNS`. Every input is read strictly before `as_of`.

Reference population: the as-of valued set, `candidate_pool(con, as_of, [], None, 0)`, i.e. every
player whose latest valuation dated before as_of is within the last 365 days and positive, with his
as-of club, sub_position, age, value (mv_eur) and 12-month slope as asof.py defines them. Club
medians, slope medians and target-club rosters always come from this whole set, never from the
requested ids, so a player's values do not depend on who else is asked about. A requested player
outside the set (no valuation in the last 365 days) gets NaN for every value-based feature and his
club from `mv_as_of` for the club features.

No club: the as-of club ids 515 (Without Club), 75 (Unknown), 123 (Retired) and 2113 (Career
break) are not clubs. Club features are NaN for them and they are never a club median.

Family 1, club context (his as-of club):
- rel_club_mv: his mv_eur over the median mv_eur of the club's squad: valued players whose as-of
  club is his club and who played for it (`appearances.player_club_id`) in the 365 days before
  as_of. The appearance condition keeps out the loan returnees and stale transfer rows that land on
  a club around 1 July (at 2021-07-01 Inter has 51 valued players by as-of club and 26 squad
  players: medians 3.5m and 9.0m). NaN when the squad has fewer than
  MIN_CLUB_PLAYERS players (the median would be mostly himself).
- club_ppg: points per game (3 win, 1 draw, 0 loss, on goals) of his as-of club in its
  domestic_league games dated in the 365 days before as_of.
- club_euro_games: the club's games in UEFA club competitions (EURO_COMPETITIONS: Champions League,
  Europa League, Conference League, their qualifiers and the Super Cup) dated in the same window.
  Both are NaN when the club played no domestic_league game in the window (outside the covered
  leagues, or promoted from an uncovered one): no evidence, not zero.

Family 2, trajectory:
- mv_slope_rel: his mv_slope_12m (ln of his value over his latest valuation dated more than 365
  days before as_of) minus the median mv_slope_12m of valued players of the same sub_position and
  age band. Age band: whole years of age, clipped to [AGE_BAND_MIN, AGE_BAND_MAX] so the thin tails
  share a band. NaN when the band has fewer than MIN_BAND_PLAYERS slopes or his own slope is NaN.

Family 3, the target club (NaN for every player when target_club_id is None):
- peers_richer: valued players whose as-of club is the target, at his sub_position, with mv_eur
  above his, himself excluded. NaN when the target has no valued player at all (no roster to read).
- incumbent_minutes_share: of all minutes played for the target club (`appearances.player_club_id`)
  in the 365 days before as_of by players of his sub_position, the share played by players who are
  still at the target at as_of (their as-of club) and valued above him, himself excluded. NaN when
  the target logged no minutes at his position in the window.

Two rosters, on purpose. rel_club_mv's median uses the squad (valued players at the club who
played for it in the window): it describes the level of the team that plays. peers_richer and the
"still at the target" test in incumbent_minutes_share use the whole as-of roster (valued players
whose as-of club is the target, appearances or not): a loan returnee or a June signing who has not
yet played for the club still competes for places next season. At 2021-07-01 Real Madrid has 35
valued players by as-of club and 30 squad players; Inter 51 and 26.

`club_context_for(con, clubs, as_of)` gives family 1 measured at any club per player (a frame of
player_id, club_id), e.g. a destination club. `target_club_features(con, targets, as_of)` gives family 3 for a different target per player (a
frame of player_id, target_club_id); `context_features` with one target calls it.

Assumptions: sub_position is the players-table value, assumed stable over a career (as in asof.py).
A loanee counts at his loan club, as in the pool.
"""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd

from backend.data.asof import candidate_pool, mv_as_of

COLUMNS = [
    "player_id",
    "rel_club_mv",
    "club_ppg",
    "club_euro_games",
    "mv_slope_rel",
    "peers_richer",
    "incumbent_minutes_share",
]
FAMILIES: dict[str, list[str]] = {
    "club_context": ["rel_club_mv", "club_ppg", "club_euro_games"],
    "trajectory": ["mv_slope_rel"],
    "target_club": ["peers_richer", "incumbent_minutes_share"],
}
NON_CLUBS = (515, 75, 123, 2113)  # Without Club, Unknown, Retired, Career break
EURO_COMPETITIONS = ("CL", "CLQ", "EL", "ELQ", "UCOL", "ECLQ", "USC")
WINDOW_DAYS = 365
MIN_CLUB_PLAYERS = 5
MIN_BAND_PLAYERS = 20
AGE_BAND_MIN = 17
AGE_BAND_MAX = 35


def _valued(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """The as-of valued set (reference population), one row per player."""
    v = candidate_pool(con, as_of, [], None, 0)
    v = v[["player_id", "sub_position", "age", "club_id", "mv_eur", "mv_slope_12m"]].copy()
    v["player_id"] = v["player_id"].astype("int64")
    v["club_id"] = pd.to_numeric(v["club_id"], errors="coerce").astype("Int64")
    v.loc[v["club_id"].isin(NON_CLUBS), "club_id"] = pd.NA
    v["mv_eur"] = v["mv_eur"].astype(float)
    v["mv_slope_12m"] = v["mv_slope_12m"].astype(float)
    return v


_CLUB_SQL = """
with g as (
    select home_club_id as club_id, competition_id, competition_type,
           home_club_goals as gf, away_club_goals as ga
    from games where date < $as_of and date >= $as_of - interval {window} day
    union all
    select away_club_id, competition_id, competition_type, away_club_goals, home_club_goals
    from games where date < $as_of and date >= $as_of - interval {window} day
)
select club_id,
       count(*) filter (where competition_type = 'domestic_league') as league_games,
       avg(case when gf > ga then 3 when gf = ga then 1 else 0 end)
           filter (where competition_type = 'domestic_league' and gf is not null and ga is not null) as club_ppg,
       count(*) filter (where list_contains($euro, competition_id)) as club_euro_games
from g where club_id is not null
group by club_id
"""


def _club_table(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    sql = _CLUB_SQL.format(window=WINDOW_DAYS)
    df = con.execute(sql, {"as_of": as_of, "euro": list(EURO_COMPETITIONS)}).df()
    df["club_id"] = df["club_id"].astype("int64")
    known = df["league_games"] > 0
    df["club_ppg"] = df["club_ppg"].astype(float).where(known)
    df["club_euro_games"] = df["club_euro_games"].astype(float).where(known)
    return df[["club_id", "club_ppg", "club_euro_games"]]


def _played_for(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """Distinct (player_id, club_id) pairs with an appearance for that club in the window."""
    cur = con.cursor()
    try:
        df = cur.execute(
            f"""
            select distinct player_id, player_club_id as club_id from appearances
            where date < $as_of and date >= $as_of - interval {WINDOW_DAYS} day and player_club_id is not null
            """,
            {"as_of": as_of},
        ).df()
    finally:
        cur.close()
    return df.astype({"player_id": "int64", "club_id": "Int64"})


def _requested(con: duckdb.DuckDBPyConnection, ids: list[int], as_of: date, valued: pd.DataFrame) -> pd.DataFrame:
    """Requested ids with their valued-set row; club from mv_as_of for ids outside the valued set."""
    req = pd.DataFrame({"player_id": pd.Series(ids, dtype="int64")}).drop_duplicates()
    req = req.merge(valued, on="player_id", how="left", validate="one_to_one")
    missing = req["mv_eur"].isna()
    if missing.any():
        other = mv_as_of(con, req.loc[missing, "player_id"].tolist(), as_of)[["player_id", "club_id"]]
        other["player_id"] = other["player_id"].astype("int64")
        club = req["player_id"].map(other.set_index("player_id")["club_id"])
        req.loc[missing, "club_id"] = pd.to_numeric(club[missing], errors="coerce").astype("Int64")
        req.loc[req["club_id"].isin(NON_CLUBS), "club_id"] = pd.NA
    return req


def _age_band(age: pd.Series) -> pd.Series:
    return np.floor(age.astype(float)).clip(AGE_BAND_MIN, AGE_BAND_MAX)


def _club_context(
    con: duckdb.DuckDBPyConnection, frame: pd.DataFrame, as_of: date, valued: pd.DataFrame
) -> pd.DataFrame:
    """Family 1 for `frame` (player_id, club_id, mv_eur): his value against that club's squad, its results."""
    squad = valued.merge(_played_for(con, as_of), on=["player_id", "club_id"], how="inner")
    club_n = squad.groupby("club_id")["mv_eur"].agg(["median", "size"])
    club_median = club_n["median"].where(club_n["size"] >= MIN_CLUB_PLAYERS)
    clubs = _club_table(con, as_of).set_index("club_id")
    club = pd.to_numeric(frame["club_id"], errors="coerce").astype("Int64")
    club = club.where(~club.isin(NON_CLUBS))
    out = frame[["player_id"]].copy()
    out["rel_club_mv"] = (frame["mv_eur"].astype(float) / club.map(club_median).astype(float)).astype(float)
    out["club_ppg"] = club.map(clubs["club_ppg"]).astype(float)
    out["club_euro_games"] = club.map(clubs["club_euro_games"]).astype(float)
    return out


def club_context_for(con: duckdb.DuckDBPyConnection, clubs: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Family 1 measured at a given club per player. `clubs`: player_id, club_id (NaN allowed).

    rel_club_mv is his as-of value over that club's squad median (he need not be in the squad),
    club_ppg and club_euro_games are that club's. With his as-of club this equals `context_features`.
    Returns player_id and the three columns, one row per distinct player_id.
    """
    valued = _valued(con, as_of)
    f = clubs[["player_id", "club_id"]].copy()
    f["player_id"] = f["player_id"].astype("int64")
    f = f.drop_duplicates("player_id").merge(valued[["player_id", "mv_eur"]], on="player_id", how="left")
    return _club_context(con, f, as_of, valued).reset_index(drop=True)


def target_club_features(con: duckdb.DuckDBPyConnection, targets: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Family 3 for a target club per player. `targets`: player_id, target_club_id (NaN allowed).

    Returns player_id, peers_richer, incumbent_minutes_share, one row per distinct player_id.
    """
    return _target_features(con, targets, as_of, _valued(con, as_of))


def _target_features(
    con: duckdb.DuckDBPyConnection, targets: pd.DataFrame, as_of: date, valued: pd.DataFrame
) -> pd.DataFrame:
    t = targets[["player_id", "target_club_id"]].copy()
    t["player_id"] = t["player_id"].astype("int64")
    t["target_club_id"] = pd.to_numeric(t["target_club_id"], errors="coerce").astype("Int64")
    t = t.drop_duplicates("player_id")
    t.loc[t["target_club_id"].isin(NON_CLUBS), "target_club_id"] = pd.NA
    q = t.merge(valued[["player_id", "sub_position", "mv_eur"]], on="player_id", how="left")
    out = q[["player_id"]].copy()
    out["peers_richer"] = np.nan
    out["incumbent_minutes_share"] = np.nan
    ok = q["target_club_id"].notna() & q["mv_eur"].notna() & q["sub_position"].notna()
    if not ok.any():
        return out.reset_index(drop=True)
    qk = q[ok].rename(columns={"mv_eur": "my_mv"})
    qk["target_club_id"] = qk["target_club_id"].astype("int64")
    clubs = sorted(set(qk["target_club_id"]))

    # peers_richer: target roster at his position valued above him
    roster = valued[valued["club_id"].isin(clubs)].copy()
    roster["club_id"] = roster["club_id"].astype("int64")
    has_roster = set(roster["club_id"])
    m = qk.merge(
        roster[["player_id", "club_id", "sub_position", "mv_eur"]].rename(
            columns={"player_id": "peer_id", "club_id": "target_club_id"}
        ),
        on=["target_club_id", "sub_position"],
        how="left",
    )
    m["richer"] = (m["mv_eur"] > m["my_mv"]) & (m["peer_id"] != m["player_id"])
    peers = m.groupby("player_id")["richer"].sum().astype(float)
    no_roster = qk.loc[~qk["target_club_id"].isin(has_roster), "player_id"]
    peers[peers.index.isin(no_roster)] = np.nan

    # incumbent_minutes_share: the target's minutes at his position in the window
    cur = con.cursor()
    try:
        mins = cur.execute(
            f"""
            select a.player_club_id as club_id, a.player_id, p.sub_position, sum(a.minutes_played) as minutes
            from appearances a join players p using (player_id)
            where a.date < $as_of and a.date >= $as_of - interval {WINDOW_DAYS} day
              and list_contains($clubs, a.player_club_id)
            group by 1, 2, 3
            """,
            {"as_of": as_of, "clubs": [int(c) for c in clubs]},
        ).df()
    finally:
        cur.close()
    mins["club_id"] = mins["club_id"].astype("int64")
    mins["player_id"] = mins["player_id"].astype("int64")
    mins["minutes"] = mins["minutes"].astype(float)
    still = valued[["player_id", "club_id", "mv_eur"]].rename(columns={"club_id": "now_club", "mv_eur": "peer_mv"})
    mins = mins.merge(still, on="player_id", how="left")
    mm = qk.merge(
        mins.rename(columns={"club_id": "target_club_id", "player_id": "peer_id"}),
        on=["target_club_id", "sub_position"],
        how="inner",
    )
    mm["held"] = (
        (mm["now_club"] == mm["target_club_id"]) & (mm["peer_mv"] > mm["my_mv"]) & (mm["peer_id"] != mm["player_id"])
    )
    mm["held_minutes"] = mm["minutes"].where(mm["held"], 0.0)
    agg = mm.groupby("player_id").agg(total=("minutes", "sum"), held=("held_minutes", "sum"))
    share = (agg["held"] / agg["total"].where(agg["total"] > 0)).astype(float)

    out["peers_richer"] = out["player_id"].map(peers).astype(float)
    out["incumbent_minutes_share"] = out["player_id"].map(share).astype(float)
    return out.reset_index(drop=True)


def context_features(
    con: duckdb.DuckDBPyConnection,
    player_ids: list[int],
    as_of: date,
    target_club_id: int | None = None,
) -> pd.DataFrame:
    """One row per distinct requested player, columns `COLUMNS`. See the module docstring."""
    ids = [int(i) for i in player_ids]
    if not ids:
        return pd.DataFrame({c: pd.Series(dtype="int64" if c == "player_id" else float) for c in COLUMNS})
    valued = _valued(con, as_of)
    req = _requested(con, ids, as_of, valued)

    # family 1: club context
    fam1 = _club_context(con, req[["player_id", "club_id", "mv_eur"]], as_of, valued)
    req = req.merge(fam1, on="player_id", how="left")

    # family 2: trajectory
    vb = valued.assign(band=_age_band(valued["age"]))
    slopes = vb.dropna(subset=["mv_slope_12m", "sub_position"]).groupby(["sub_position", "band"])["mv_slope_12m"]
    band_med = slopes.median().where(slopes.size() >= MIN_BAND_PLAYERS)
    keys = pd.MultiIndex.from_arrays([req["sub_position"], _age_band(req["age"])])
    req["mv_slope_rel"] = req["mv_slope_12m"].to_numpy(dtype=float) - band_med.reindex(keys).to_numpy(dtype=float)

    # family 3: target club
    if target_club_id is None:
        req["peers_richer"] = np.nan
        req["incumbent_minutes_share"] = np.nan
    else:
        tf = _target_features(con, req[["player_id"]].assign(target_club_id=int(target_club_id)), as_of, valued)
        req = req.merge(tf, on="player_id", how="left")

    out = req[COLUMNS].copy()
    for c in COLUMNS[1:]:
        out[c] = out[c].astype(float)
    return out.reset_index(drop=True)
