"""The question set: summer movers into covered clubs (the default) or the old fee-paid signings."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest.windows import (
    DEFAULT_YEARS,
    QUESTION_TAGS,
    SUB_POSITIONS,
    covered_clubs,
    loans_made_permanent,
    question_tags,
    real_signings,
    window_as_of,
    window_end,
)
from backend.data.duck import open_duck
from backend.data.movers import summer_movers

TODAY_COLUMNS = ["player_id", "name", "sub_position", "transfer_date", "from_club_id", "from_club_name",
                 "to_club_id", "to_club_name", "fee_eur"]


@pytest.fixture(scope="module")
def con():
    c = open_duck()
    yield c
    c.close()


def _todays_fee_paid(con, as_of: date) -> pd.DataFrame:
    """The fee-paid question set as it stood before the movers set (frozen copy of the old function)."""
    df = con.execute(
        """
        select distinct t.player_id, p.name, p.sub_position, t.transfer_date,
               t.from_club_id, t.from_club_name, t.to_club_id, t.to_club_name,
               cast(t.transfer_fee as double) as fee_eur
        from transfers t join players p using (player_id)
        where t.transfer_fee > 0 and t.transfer_date >= $start and t.transfer_date < $end
          and t.to_club_id is not null
        order by t.transfer_date, t.player_id, t.to_club_id
        """,
        {"start": as_of, "end": window_end(as_of)},
    ).df()
    df = df[df["sub_position"].isin(SUB_POSITIONS)].reset_index(drop=True)
    df["player_id"] = df["player_id"].astype("int64")
    df["to_club_id"] = df["to_club_id"].astype("int64")
    df["transfer_date"] = pd.to_datetime(df["transfer_date"])
    return df


@pytest.mark.parametrize("year", [2020, 2021])
def test_fee_paid_source_returns_todays_rows(con, year):
    as_of = window_as_of(year)
    got = real_signings(con, as_of, source="fee_paid")
    pd.testing.assert_frame_equal(got[TODAY_COLUMNS], _todays_fee_paid(con, as_of))
    assert (got["question_source"] == "fee_paid").all()
    assert got["has_transfer_row"].all()
    assert set(QUESTION_TAGS) <= set(got.columns)


def test_movers_2020_is_larger_than_fee_paid(con):
    as_of = window_as_of(2020)
    assert len(real_signings(con, as_of)) > len(real_signings(con, as_of, source="fee_paid"))


@pytest.mark.parametrize("year", list(DEFAULT_YEARS))
def test_fee_paid_with_a_covered_buyer_mostly_in_movers(con, year):
    """At least 85% of fee-paid questions whose buyer is in the covered leagues are also movers questions.

    Matched on (player, buying club) within the window.
    """
    as_of = window_as_of(year)
    fee = real_signings(con, as_of, source="fee_paid")
    fee = fee[fee["to_club_id"].isin(covered_clubs(con, as_of))]
    movers = real_signings(con, as_of, source="movers")
    keys = set(zip(movers["player_id"], movers["to_club_id"]))
    hit = np.mean([(p, c) in keys for p, c in zip(fee["player_id"], fee["to_club_id"])])
    assert hit >= 0.85, f"{year}: {hit:.3f} of {len(fee)} covered fee-paid questions are in the movers set"


@pytest.mark.parametrize("year", [2020, 2021])
def test_movers_rows(con, year):
    as_of = window_as_of(year)
    got = real_signings(con, as_of)
    assert list(got.columns[: len(TODAY_COLUMNS)]) == TODAY_COLUMNS
    assert set(QUESTION_TAGS) <= set(got.columns)
    assert set(got["question_source"]) == {"movers", "loan_made_permanent"}
    # one question per mover, every buyer in the covered leagues, every position known
    assert got["player_id"].is_unique
    assert got["to_club_id"].isin(covered_clubs(con, as_of)).all()
    assert got["sub_position"].isin(SUB_POSITIONS).all()
    # exactly the summer movers, then the loans made permanent, into covered clubs with a known position
    pos = con.execute("select player_id, sub_position from players").df()
    for source, frame in [("movers", summer_movers(con, year)), ("loan_made_permanent", loans_made_permanent(con, as_of))]:
        mv = frame.merge(pos, on="player_id", how="left")
        mv = mv[mv["to_club_id"].isin(covered_clubs(con, as_of)) & mv["sub_position"].isin(SUB_POSITIONS)]
        mine = got[got["question_source"] == source]
        assert set(zip(mine["player_id"], mine["to_club_id"])) == set(zip(mv["player_id"], mv["to_club_id"])), source
    # fee is NaN without a transfers row; the date comes from the row when there is one
    assert got.loc[~got["has_transfer_row"], "fee_eur"].isna().all()
    assert (got["move_date_source"] == np.where(got["has_transfer_row"], "transfers", "first_appearance")).all()
    assert got["transfer_date"].notna().all()
    assert got["to_club_name"].notna().all()
    assert set(got["detected_by"]) <= {"appearance", "both", "transfer_row"}
    # free transfers, loans and fee-less rows are questions too
    assert (got["fee_eur"].isna() | (got["fee_eur"] == 0)).any()
    # deterministic order, so a `limit` is stable
    order = got.sort_values(["transfer_date", "player_id", "to_club_id"]).index
    assert (order == got.index).all()


def test_movers_transfer_date_matches_the_summer_row(con):
    """A mover's transfer_date is the latest 1 June to 30 September row into his buying club."""
    as_of = window_as_of(2021)
    got = real_signings(con, as_of)
    rows = got[got["has_transfer_row"]]
    t = con.execute(
        "select player_id, to_club_id, max(transfer_date) as d from transfers "
        "where transfer_date >= '2021-06-01' and transfer_date <= '2021-09-30' group by all"
    ).df()
    t["d"] = pd.to_datetime(t["d"])
    m = rows.merge(t, on=["player_id", "to_club_id"], how="left")
    assert (m["transfer_date"] == m["d"]).all()


def test_loans_made_permanent_are_stayers_movers_leave_out(con):
    """A loan made permanent: his latest summer row goes, for a fee, to a club he played for in the 12 months before as_of."""
    as_of = window_as_of(2021)
    lmp = loans_made_permanent(con, as_of)
    assert len(lmp) > 50
    assert (lmp["fee_eur"] > 0).all()  # fee-less rows cannot be told apart from renewed loans
    assert not set(lmp["player_id"]) & set(summer_movers(con, 2021)["player_id"])
    assert (lmp["from_club_id"] != lmp["to_club_id"]).all()
    played = con.execute(
        "select distinct player_id, player_club_id as to_club_id from appearances "
        "where date >= '2020-07-01' and date < '2021-07-01'"
    ).df()
    m = lmp.merge(played.assign(played=True), on=["player_id", "to_club_id"], how="left")
    assert m["played"].fillna(False).all()
    latest = con.execute(
        "select player_id, max(transfer_date) as d from transfers "
        "where transfer_date >= '2021-06-01' and transfer_date <= '2021-09-30' group by all"
    ).df()
    got = real_signings(con, as_of)
    rows = got[got["question_source"] == "loan_made_permanent"].merge(latest, on="player_id")
    assert len(rows) > 30 and (rows["transfer_date"] == pd.to_datetime(rows["d"])).all()
    assert rows["has_transfer_row"].all() and (rows["move_date_source"] == "transfers").all()


def test_question_tags():
    s = pd.Series({"has_transfer_row": True, "detected_by": "both", "question_source": "movers",
                   "move_date_source": "transfers", "fee_eur": 1.0})
    assert question_tags(s) == {"has_transfer_row": True, "detected_by": "both", "question_source": "movers",
                                "move_date_source": "transfers"}
