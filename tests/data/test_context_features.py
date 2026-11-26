"""Context features: as-of discipline, target-club NaNs, and one player checked by hand-written SQL."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.data.asof import candidate_pool
from backend.data.context_features import (
    COLUMNS,
    FAMILIES,
    club_context_for,
    context_features,
    target_club_features,
)
import duckdb

from backend.data.duck import EXTERNAL_TABLES, TABLES, data_version_of, snapshot_db_path
from tests.data.test_asof import POISON, _poisoned

REAL_MADRID = 418
CAMAVINGA = 640428  # Stade Rennais, Central Midfield, 18 at 2021-07-01
RENNES = 273


@pytest.fixture(scope="module")
def pool_2021(con):
    return candidate_pool(con, date(2021, 7, 1), [], None, 900)


def test_columns_one_row_per_player(con, pool_2021):
    ids = pool_2021["player_id"].tolist()
    cf = context_features(con, ids + ids[:5], date(2021, 7, 1))
    assert list(cf.columns) == COLUMNS
    assert cf["player_id"].is_unique and set(cf["player_id"]) == set(ids)
    assert sorted(sum(FAMILIES.values(), [])) == sorted(COLUMNS[1:])
    assert cf["club_ppg"].dropna().between(0, 3).all()
    assert (cf["rel_club_mv"].dropna() > 0).all()
    assert cf["club_euro_games"].notna().mean() > 0.95


def test_empty_request(con):
    cf = context_features(con, [], date(2021, 7, 1), REAL_MADRID)
    assert list(cf.columns) == COLUMNS and cf.empty


def test_target_features_nan_without_target(con, pool_2021):
    ids = pool_2021["player_id"].tolist()[:300]
    cf = context_features(con, ids, date(2021, 7, 1))
    assert cf["peers_richer"].isna().all()
    assert cf["incumbent_minutes_share"].isna().all()
    with_target = context_features(con, ids, date(2021, 7, 1), REAL_MADRID)
    assert with_target["peers_richer"].notna().mean() > 0.95
    # the target does not touch the other families
    pd.testing.assert_frame_equal(cf[COLUMNS[:5]], with_target[COLUMNS[:5]])


def test_per_player_targets_match_single_target(con, pool_2021):
    ids = pool_2021["player_id"].tolist()[:200]
    one = context_features(con, ids, date(2021, 7, 1), REAL_MADRID)
    per = target_club_features(con, pd.DataFrame({"player_id": ids, "target_club_id": REAL_MADRID}), date(2021, 7, 1))
    pd.testing.assert_frame_equal(
        one[["player_id", "peers_richer", "incumbent_minutes_share"]], per, check_dtype=False
    )
    none = target_club_features(con, pd.DataFrame({"player_id": ids[:3], "target_club_id": [np.nan] * 3}), date(2021, 7, 1))
    assert none[["peers_richer", "incumbent_minutes_share"]].isna().all().all()


def test_club_context_for_own_club_matches(con, pool_2021):
    """Family 1 at an arbitrary club per player equals context_features when the club is his as-of club."""
    as_of = date(2021, 7, 1)
    sub = pool_2021.head(300)
    own = context_features(con, sub["player_id"].tolist(), as_of)
    got = club_context_for(con, sub[["player_id", "club_id"]], as_of)
    pd.testing.assert_frame_equal(own[["player_id"] + FAMILIES["club_context"]], got, check_dtype=False)


def test_club_context_for_other_club(con, pool_2021):
    """Camavinga measured against Real Madrid: Real Madrid's results, his value over their squad median."""
    as_of = date(2021, 7, 1)
    at_rm = club_context_for(con, pd.DataFrame({"player_id": [CAMAVINGA], "club_id": [REAL_MADRID]}), as_of).iloc[0]
    rm_id = int(pool_2021.loc[pool_2021["club_id"] == REAL_MADRID, "player_id"].iloc[0])
    rm = context_features(con, [rm_id], as_of).iloc[0]
    own = context_features(con, [CAMAVINGA], as_of).iloc[0]
    assert at_rm["club_ppg"] == rm["club_ppg"] and at_rm["club_euro_games"] == rm["club_euro_games"]
    assert at_rm["club_ppg"] != own["club_ppg"] and at_rm["rel_club_mv"] < own["rel_club_mv"]
    none = club_context_for(con, pd.DataFrame({"player_id": [CAMAVINGA], "club_id": [515]}), as_of)
    assert none[FAMILIES["club_context"]].isna().all().all()


def test_player_outside_valued_set(con, pool_2021):
    """A player with no valuation in the last 365 days: NaN value features, his mv_as_of club's results."""
    as_of = date(2021, 7, 1)
    pid = 2514  # last valuation 2019-11-18, as-of club Manchester United (985)
    assert pid not in set(candidate_pool(con, as_of, [], None, 0)["player_id"])
    got = context_features(con, [pid], as_of, REAL_MADRID).iloc[0]
    for c in ("rel_club_mv", "mv_slope_rel", "peers_richer", "incumbent_minutes_share"):
        assert np.isnan(got[c]), c
    mu_id = int(pool_2021.loc[pool_2021["club_id"] == 985, "player_id"].iloc[0])
    mu = context_features(con, [mu_id], as_of).iloc[0]
    assert np.isfinite(got["club_ppg"]) and got["club_ppg"] == mu["club_ppg"]
    assert got["club_euro_games"] == mu["club_euro_games"]


def test_club_with_no_league_games_is_nan(con):
    """A club with no domestic league game in the window gets NaN club features, never 0."""
    as_of = date(2019, 7, 1)
    pool = candidate_pool(con, as_of, [], None, 0)
    cf = context_features(con, pool["player_id"].tolist(), as_of).merge(pool[["player_id", "league_id"]], on="player_id")
    outside = cf[cf["league_id"].isna()]
    assert len(outside) > 100
    assert outside["club_ppg"].isna().all() and outside["club_euro_games"].isna().all()
    inside = cf[cf["league_id"].notna()]
    assert inside["club_euro_games"].notna().all() and (inside["club_euro_games"] == 0).any()


@pytest.mark.parametrize("as_of", [date(2019, 7, 1), date(2021, 7, 1), date(2021, 10, 16)])
def test_only_rows_before_as_of(con, as_of):
    """2021-10-16 is a match day (47 games, 1,275 appearances dated that day), so a `<=` at the cutoff
    would read rewritten rows; 1 July has no games or appearances on the day itself. Every later transfer, valuation, appearance and game rewritten (moves into Real Madrid, values
    x1000, +5000 minutes for Real Madrid, every game a LaLiga game): nothing changes."""
    ids = candidate_pool(con, as_of, [], None, 900)["player_id"].tolist()
    poisoned = _poisoned(con, as_of)
    try:
        for target in (None, REAL_MADRID):
            a = context_features(poisoned, ids, as_of, target)
            b = context_features(con, ids, as_of, target)
            pd.testing.assert_frame_equal(a, b)
    finally:
        poisoned.close()


def _truncated(con, as_of: date) -> duckdb.DuckDBPyConnection:
    """Same snapshot with every dated row on or after `as_of` removed (the poisoned connection keeps
    goals and dates, so a `<=` on games would read identical rows from both)."""
    t = duckdb.connect()
    t.execute(f"attach '{snapshot_db_path(data_version_of(con))}' as snap (read_only)")
    present = {r[0] for r in t.execute("select table_name from duckdb_tables() where database_name = 'snap'").fetchall()}
    for name in TABLES + [x for x in EXTERNAL_TABLES if x in present] + ["meta"]:  # the pool reads Wikidata
        where = f"where {POISON[name][0]} < date '{as_of.isoformat()}'" if name in POISON else ""
        t.execute(f"create view {name} as select * from snap.{name} {where}")
    return t


def test_match_day_cutoff_is_strict(con):
    """At a match day, deleting the day's rows changes nothing: no read reaches `date = as_of`."""
    as_of = date(2021, 10, 16)
    ids = candidate_pool(con, as_of, [], None, 900)["player_id"].tolist()
    trunc = _truncated(con, as_of)
    try:
        pd.testing.assert_frame_equal(
            context_features(trunc, ids, as_of, REAL_MADRID), context_features(con, ids, as_of, REAL_MADRID)
        )
    finally:
        trunc.close()


# Hand-written check: one player, every feature recomputed from the raw tables in plain SQL, with no
# code shared with the module (own as-of value, own as-of club, own windows).
HAND_SQL = """
with
lv as (  -- latest valuation before as_of, any player
    select player_id, date as vdate, market_value_in_eur as mv
    from player_valuations where date < $as_of
    qualify row_number() over (partition by player_id order by date desc) = 1
),
valued as (
    select * from lv where vdate >= $as_of - interval 365 day and mv > 0
),
ev as (
    select player_id, transfer_date as date, to_club_id as club_id, 1 as prio
    from transfers where transfer_date < $as_of and to_club_id is not null
    union all
    select player_id, date, player_club_id, 0 from appearances where date < $as_of and player_club_id is not null
),
club as (
    select player_id, club_id from ev
    qualify row_number() over (partition by player_id order by date desc, prio desc) = 1
),
v as (
    select valued.player_id, valued.mv, club.club_id, p.sub_position,
           date_diff('day', p.date_of_birth, $as_of) / 365.25 as age,
           ln(valued.mv / nullif((select market_value_in_eur from player_valuations pv
                                  where pv.player_id = valued.player_id and pv.date < $as_of - interval 365 day
                                  order by pv.date desc limit 1), 0)) as slope12
    from valued join players p using (player_id) left join club using (player_id)
),
me as (select * from v where player_id = $pid),
squad as (
    select v.mv from v, me
    where v.club_id = me.club_id and exists (
        select 1 from appearances a where a.player_id = v.player_id and a.player_club_id = me.club_id
          and a.date < $as_of and a.date >= $as_of - interval 365 day)
),
lg as (
    select case when (home_club_id = me.club_id and home_club_goals > away_club_goals)
                  or (away_club_id = me.club_id and away_club_goals > home_club_goals) then 3
                when home_club_goals = away_club_goals then 1 else 0 end as pts
    from games, me
    where competition_type = 'domestic_league' and date < $as_of and date >= $as_of - interval 365 day
      and me.club_id in (home_club_id, away_club_id)
),
eu as (
    select count(*) as n from games, me
    where competition_id in ('CL', 'CLQ', 'EL', 'ELQ', 'UCOL', 'ECLQ', 'USC')
      and date < $as_of and date >= $as_of - interval 365 day and me.club_id in (home_club_id, away_club_id)
),
band as (
    select median(v.slope12) as med from v, me
    where v.sub_position = me.sub_position and v.slope12 is not null
      and least(greatest(floor(v.age), 17), 35) = least(greatest(floor(me.age), 17), 35)
),
peers as (
    select count(*) as n from v, me
    where v.club_id = $target and v.sub_position = me.sub_position and v.mv > me.mv and v.player_id <> me.player_id
),
tmin as (
    select a.player_id, sum(a.minutes_played) as minutes
    from appearances a join players p using (player_id), me
    where a.player_club_id = $target and p.sub_position = me.sub_position
      and a.date < $as_of and a.date >= $as_of - interval 365 day
    group by a.player_id
),
share as (
    select sum(case when v.club_id = $target and v.mv > me.mv and t.player_id <> me.player_id then t.minutes else 0 end)
           / sum(t.minutes) as s
    from tmin t left join v using (player_id), me
)
select me.club_id,
       me.mv / (select median(mv) from squad) as rel_club_mv,
       (select avg(pts) from lg) as club_ppg,
       (select n from eu) as club_euro_games,
       me.slope12 - (select med from band) as mv_slope_rel,
       (select n from peers) as peers_richer,
       (select s from share) as incumbent_minutes_share
from me
"""


def test_hand_checked_player_2021(con):
    as_of = date(2021, 7, 1)
    hand = con.execute(HAND_SQL, {"as_of": as_of, "pid": CAMAVINGA, "target": REAL_MADRID}).df().iloc[0]
    assert int(hand["club_id"]) == RENNES
    got = context_features(con, [CAMAVINGA], as_of, REAL_MADRID).iloc[0]
    for c in COLUMNS[1:]:
        assert np.isfinite(got[c]), c
        assert got[c] == pytest.approx(float(hand[c]), rel=1e-9), c
    # every feature is non-trivial for this player and target
    assert got["peers_richer"] >= 1 and 0 < got["incumbent_minutes_share"] < 1
    assert got["club_euro_games"] > 0 and got["mv_slope_rel"] != 0
