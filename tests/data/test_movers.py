"""Appearance-detected summer movers (backend/data/movers.py) on the pinned snapshot."""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd
import pytest

from backend.data.duck import TABLES, data_version_of, snapshot_db_path
from backend.data.movers import MOVER_COLUMNS, summer_movers, summer_movers_between

SEASON = 2019


@pytest.fixture(scope="module")
def m2019(con):
    return summer_movers(con, SEASON)


def _by_appearance(m: pd.DataFrame) -> pd.DataFrame:
    return m[m["detected_by"] != "transfer_row"]


def test_columns_and_one_row_per_player(m2019):
    assert list(m2019.columns) == MOVER_COLUMNS
    assert m2019["player_id"].is_unique
    assert (m2019["season"] == SEASON).all()
    assert (m2019["from_club_id"] != m2019["to_club_id"]).all()
    assert m2019["to_league"].notna().all()
    assert set(m2019["detected_by"]) == {"appearance", "both", "transfer_row"}
    # "both" is an appearance mover with a transfers row into the same club; transfer-only rows have one by definition
    app = _by_appearance(m2019)
    assert ((app["detected_by"] == "both") == app["has_transfer_row"]).all()
    assert m2019.loc[m2019["detected_by"] == "transfer_row", "has_transfer_row"].all()


def test_2019_count(m2019):
    # union of appearance movers and transfer-row arrivals, measured on the pinned snapshot
    assert len(m2019) == 1793
    # the appearance subset is the research figure (the research notes' appearance-mover count)
    assert len(_by_appearance(m2019)) == 1047


def test_2019_transfer_row_share(m2019):
    # research measured 0.602 for appearance movers: a `transfers` row into the same club dated 1 June to 30 September
    share = _by_appearance(m2019)["has_transfer_row"].mean()
    assert share == pytest.approx(0.602, abs=0.001)
    assert m2019.loc[~m2019["has_transfer_row"], "fee_eur"].isna().all()


def test_first_appearance_by_15_october(m2019):
    d = pd.to_datetime(m2019["first_app_date"])
    assert d.max() <= pd.Timestamp(date(SEASON, 10, 15))
    assert d.min() >= pd.Timestamp(date(SEASON, 7, 1)) - pd.Timedelta(days=60)
    assert d[m2019["detected_by"] != "transfer_row"].notna().all()


def test_loan_made_permanent_is_not_a_mover(con, m2019):
    """Kovacic: on loan at Chelsea in 2018/19, bought on 1 July 2019. He was already there, so no move."""
    kovacic, chelsea = 51471, 631
    row = con.execute(
        "select count(*) from transfers where player_id = $p and to_club_id = $c and transfer_date = date '2019-07-01'",
        {"p": kovacic, "c": chelsea},
    ).fetchone()[0]
    prior = con.execute(
        "select count(*) from appearances where player_id = $p and player_club_id = $c "
        "and date >= date '2018-07-01' and date < date '2019-07-01'",
        {"p": kovacic, "c": chelsea},
    ).fetchone()[0]
    assert row == 1 and prior > 10
    assert kovacic not in set(m2019["player_id"])


def test_transfer_only_arrival_without_a_league_game_is_a_mover(con, m2019):
    """Tierney: Celtic to Arsenal on 8 August 2019, first league game for Arsenal on 27 October."""
    tierney, arsenal = 300716, 11
    league_apps = con.execute(
        """
        select count(*) from appearances a join games g on g.game_id = a.game_id
        where a.player_id = $p and a.player_club_id = $c and g.competition_type = 'domestic_league'
          and g.season = 2019 and a.date < date '2019-10-16'
        """,
        {"p": tierney, "c": arsenal},
    ).fetchone()[0]
    assert league_apps == 0
    r = m2019[m2019["player_id"] == tierney].iloc[0]
    assert r["detected_by"] == "transfer_row" and pd.isna(r["first_app_date"])
    assert (r["to_club_id"], r["to_league"], r["from_league"]) == (arsenal, "GB1", "SC1")
    assert r["fee_eur"] > 0


def test_latest_summer_row_is_picked_before_the_league_filter(con, m2019):
    """Gerson: loan return Fiorentina to Roma on 30 June 2019, sold to Flamengo on 12 July 2019.

    Flamengo plays no covered league in 2019, so the latest row gives no arrival. The Roma row must not
    stand in for it: he never appeared for Roma in 2018/19, so the loan-made-permanent rule would not drop it.
    """
    gerson, roma, flamengo = 341705, 12, 614
    rows = con.execute(
        "select transfer_date, to_club_id from transfers where player_id = $p "
        "and transfer_date between date '2019-06-01' and date '2019-09-30' order by transfer_date",
        {"p": gerson},
    ).fetchall()
    assert [c for _, c in rows] == [roma, flamengo]
    roma_apps = con.execute(
        "select count(*) from appearances where player_id = $p and player_club_id = $c "
        "and date >= date '2018-07-01' and date < date '2019-07-01'",
        {"p": gerson, "c": roma},
    ).fetchone()[0]
    assert roma_apps == 0
    assert gerson not in set(m2019["player_id"])


def test_from_club_falls_back_to_the_row_when_he_has_no_recent_appearance(con, m2019):
    """Mangala: last appearance February 2018, Manchester City to Valencia on 12 August 2019.

    With no appearance in the 12 months before 1 July, the origin is the transfers row's from-club."""
    mangala, man_city, valencia = 90681, 281, 1049
    recent = con.execute(
        "select count(*) from appearances where player_id = $p and date >= date '2018-07-01' and date < date '2019-07-01'",
        {"p": mangala},
    ).fetchone()[0]
    assert recent == 0
    r = m2019[m2019["player_id"] == mangala].iloc[0]
    assert r["detected_by"] == "transfer_row"
    assert (r["from_club_id"], r["from_league"], r["to_club_id"], r["to_league"]) == (man_city, "GB1", valencia, "ES1")


def test_one_club_player_is_never_an_appearance_mover(con, m2019):
    """A player who only ever appeared for one club cannot be detected from appearances in any season.

    He can still be a transfer-row arrival (sold, then no recorded game for the new club)."""
    one_club = con.execute(
        """
        select player_id from appearances
        group by player_id having count(distinct player_club_id) = 1 and count(*) >= 30
        """
    ).df()["player_id"]
    assert len(one_club) > 1000
    assert not _by_appearance(m2019)["player_id"].isin(one_club).any()
    many = summer_movers_between(con, 2014, 2023)
    assert not _by_appearance(many)["player_id"].isin(one_club).any()


def test_range_equals_single_season(con, m2019):
    many = summer_movers_between(con, 2018, 2020)
    pd.testing.assert_frame_equal(many[many["season"] == SEASON].reset_index(drop=True), m2019)


POISON = {
    "appearances": ("date", "418 as player_club_id, minutes_played + 5000 as minutes_played"),
    "games": ("date", "'ES1' as competition_id, 'domestic_league' as competition_type, season - 1 as season"),
    "transfers": ("transfer_date", "transfer_fee * 1000 + 1e9 as transfer_fee, 418 as to_club_id"),
    "player_valuations": ("date", "market_value_in_eur * 1000 + 1 as market_value_in_eur"),
    "game_events": ("date", "null as player_in_id"),
}


def _poisoned(con, cutoff: date, mode: str) -> duckdb.DuckDBPyConnection:
    """Same snapshot with every row dated on or after `cutoff` rewritten (`rewrite`) or deleted (`delete`)."""
    path = snapshot_db_path(data_version_of(con))
    p = duckdb.connect()
    p.execute(f"attach '{path}' as snap (read_only)")
    d = cutoff.isoformat()
    for t in TABLES + ["meta"]:
        if t in POISON:
            col, repl = POISON[t]
            later = "" if mode == "delete" else f"union all select * replace ({repl}) from snap.{t} where {col} >= date '{d}'"
            p.execute(f"create view {t} as select * from snap.{t} where {col} < date '{d}' {later}")
        else:
            p.execute(f"create view {t} as select * from snap.{t}")
    return p


# Which mode guards which cutoff (measured by removing each cutoff in turn):
# - rewrite catches the to_lg and from_lg cutoffs: later games rewritten to season - 1 land in a counted
#   season. delete never does, because the deleted games are outside the window anyway. Keep rewrite.
# - both modes catch the first_app and tr_only_app cutoffs (later appearances added or removed).
# - the transfers poison is inert today: every transfers read is bounded to June to September Y. It
#   guards a future read that drops that bound.
@pytest.mark.parametrize("mode", ["rewrite", "delete"])
def test_nothing_dated_from_16_october_is_used(con, m2019, mode):
    poisoned = _poisoned(con, date(SEASON, 10, 16), mode)
    try:
        p = summer_movers(poisoned, SEASON)
    finally:
        poisoned.close()
    pd.testing.assert_frame_equal(p, m2019)


def test_fee_comes_from_the_matched_row(con, m2019):
    paid = m2019[m2019["fee_eur"] > 0].head(20)
    assert len(paid) == 20
    for r in paid.itertuples():
        fees = con.execute(
            """
            select transfer_fee from transfers
            where player_id = $p and to_club_id = $c and transfer_date between $a and $b
            """,
            {"p": int(r.player_id), "c": int(r.to_club_id), "a": date(SEASON, 6, 1), "b": date(SEASON, 9, 30)},
        ).df()["transfer_fee"]
        assert np.isclose(fees, r.fee_eur).any()
