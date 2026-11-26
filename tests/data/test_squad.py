"""Squad as of a date, and who holds a registration place (backend/data/squad.py)."""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import pandas as pd
import pytest

from backend.data import squad
from backend.data.schema import CANDIDATE_COLUMNS

BETIS, AS_OF = 150, date(2022, 7, 1)


def age_at(born: date, as_of: date) -> float:
    """The pool's age column: days from birth to as_of over 365.25."""
    return (as_of - born).days / 365.25


# ---------------------------------------------------------------- registration places


def test_premier_league_under_21_cut_is_1_january_of_season_start_minus_21():
    as_of = date(2025, 8, 1)  # season 2025/26: born on or after 1 January 2004 is under-21
    on_cut, day_before = date(2004, 1, 1), date(2003, 12, 31)
    for own in (True, False):  # own players and signings alike
        assert squad.holds_place("GB1", as_of, age_at(on_cut, as_of), own=own) is False
        assert squad.holds_place("GB1", as_of, age_at(day_before, as_of), own=own) is True
    # a decision in spring belongs to the season that started the previous July
    spring = date(2026, 3, 1)
    assert squad.holds_place("GB1", spring, age_at(date(2004, 1, 1), spring), own=True) is False
    assert squad.holds_place("GB1", spring, age_at(date(2003, 12, 31), spring), own=True) is True


def test_premier_league_birth_date_wins_over_age_when_given():
    as_of = date(2025, 8, 1)
    assert squad.holds_place("GB1", as_of, 30.0, own=True, date_of_birth=date(2004, 1, 1)) is False


def test_laliga_own_under_23_is_filial_and_holds_no_place():
    born_23 = date(1999, 7, 1)  # turns 23 on the decision date
    assert squad.holds_place("ES1", AS_OF, age_at(born_23, AS_OF), own=True) is True
    assert squad.holds_place("ES1", AS_OF, age_at(born_23 + timedelta(days=1), AS_OF), own=True) is False
    assert squad.holds_place("ES1", AS_OF, 22.9, own=True) is False


def test_laliga_signing_always_holds_a_place():
    assert squad.holds_place("ES1", AS_OF, 18.0, own=False) is True
    assert squad.holds_place("ES1", AS_OF, 22.9, own=False) is True


def test_other_league_everyone_holds_a_place_and_the_note_says_so():
    for own in (True, False):
        assert squad.holds_place("IT1", AS_OF, 17.0, own=own) is True
    assert "no exemption rule on file for IT1" in squad.exemption_rule("IT1")
    assert squad.holds_place(None, AS_OF, 17.0, own=True) is True


def test_unknown_age_holds_a_place():
    assert squad.holds_place("GB1", AS_OF, float("nan"), own=True) is True
    assert squad.holds_place("ES1", AS_OF, None, own=True) is True


def test_places_vectorised_matches_scalar():
    df = pd.DataFrame({"age": [19.0, 22.99, 23.0, 30.0, float("nan")]})
    for league in ("GB1", "ES1", "FR1"):
        for own in (True, False):
            got = squad.places(df, league, AS_OF, own=own).tolist()
            assert got == [squad.holds_place(league, AS_OF, a, own=own) for a in df["age"]]


# ---------------------------------------------------------------- squad_as_of on the snapshot


@pytest.fixture(scope="module")
def betis(con):
    return squad.squad_as_of(con, BETIS, AS_OF, league_hint="ES1")


def test_betis_summer_2022_squad(betis):
    assert len(betis) == 27
    assert list(betis.columns) == [*CANDIDATE_COLUMNS, "minutes_share"]
    names = set(betis["name"])
    assert {"Sergio Canales", "Nabil Fekir"} <= names
    assert "Rubén Castro" not in names  # last played for Betis years before; the as-of club rule alone keeps him
    assert (betis["club_id"] == BETIS).all()
    assert betis["minutes_share"].between(0, 1).all()
    assert betis["player_id"].is_unique


def test_summer_2022_arrivals_are_not_in_the_squad(con, betis):
    # players whose first Betis event (appearance or arrival) is on or after as_of were not yet in the squad
    late = con.execute(
        """with ev as (
               select player_id, date from appearances where player_club_id = $c
               union all select player_id, transfer_date from transfers where to_club_id = $c)
           select player_id from ev group by player_id
           having min(date) >= $d and min(date) < $d + interval 120 day""",
        {"c": BETIS, "d": AS_OF},
    ).df()
    assert len(late) > 0  # the summer 2022 arrivals exist in the snapshot
    assert not set(late["player_id"]) & set(betis["player_id"])


DATED = {"appearances": "date", "transfers": "transfer_date", "games": "date", "player_valuations": "date",
         "game_events": "date"}  # fmt: skip


def _cut_at(con, as_of: date) -> duckdb.DuckDBPyConnection:
    """An in-memory connection whose views hold only the snapshot's rows dated before `as_of`."""
    path = con.execute("select path from duckdb_databases() where database_name = current_database()").fetchone()[0]
    cols: dict[str, list[str]] = {}
    for t, c in con.execute("select table_name, column_name from information_schema.columns").fetchall():
        cols.setdefault(t, []).append(c)
    cut = duckdb.connect()
    cut.execute(f"attach '{path}' as src (read_only)")
    d = as_of.isoformat()
    for t in cols:
        if t in DATED:
            cut.execute(f"create view {t} as select * from src.{t} where {DATED[t]} < DATE '{d}'")
        elif t == "club_games":
            cut.execute(f"create view {t} as select * from src.{t} where game_id in "
                        f"(select game_id from src.games where date < DATE '{d}')")  # fmt: skip
        else:
            cut.execute(f"create view {t} as select * from src.{t}")
    return cut


def test_squad_is_the_same_on_a_snapshot_cut_at_as_of(con, betis):
    """squad_as_of over views holding only rows dated before as_of returns the same frame: its SQL reads
    nothing on or after the decision date."""
    cut = _cut_at(con, AS_OF)
    try:
        (n_after,) = cut.execute("select count(*) from src.appearances where date >= $d", {"d": AS_OF}).fetchone()
        assert n_after > 0  # the full snapshot does hold later rows, so the cut is a real test
        pd.testing.assert_frame_equal(squad.squad_as_of(cut, BETIS, AS_OF, league_hint="ES1"), betis)
    finally:
        cut.close()


def test_cut_snapshot_fits_its_own_fee_model(con, monkeypatch):
    """Under the fee model the cut connection fits its own model (it shares the snapshot's meta and so
    its data_version, but not its database file) and still prices the squad the same."""
    from tests.data.test_fee_model import assert_fits_its_own

    cut = _cut_at(con, AS_OF)
    try:
        clean, got = assert_fits_its_own(con, cut, AS_OF, lambda c: squad.squad_as_of(c, BETIS, AS_OF, league_hint="ES1"),
                                         monkeypatch)
    finally:
        cut.close()
    pd.testing.assert_frame_equal(got, clean)


def test_minutes_share_is_league_minutes_over_club_league_games(con, betis):
    row = betis[betis["name"] == "Nabil Fekir"].iloc[0]
    (mins,) = con.execute(
        """select coalesce(sum(a.minutes_played), 0) from appearances a join games g using (game_id)
           where a.player_id = $p and a.player_club_id = $c and g.competition_type = 'domestic_league'
           and a.date < $d and a.date >= $d - interval 365 day""",
        {"p": int(row["player_id"]), "c": BETIS, "d": AS_OF},
    ).fetchone()
    (games,) = con.execute(
        """select count(*) from games where competition_type = 'domestic_league' and (home_club_id = $c or away_club_id = $c)
           and date < $d and date >= $d - interval 365 day""",
        {"c": BETIS, "d": AS_OF},
    ).fetchone()
    assert games > 30
    assert row["minutes_share"] == pytest.approx(min(1.0, mins / (90 * games)))


def test_squad_citations_name_appearances_and_transfers():
    cites = squad.squad_citations(BETIS, AS_OF, "v1")
    tables = {c.table for c in cites}
    assert {"appearances", "transfers"} <= tables
    assert all(c.as_of == AS_OF and c.data_version == "v1" for c in cites)
    assert all(f"club_id={BETIS}" in c.key or "to_club_id" in c.key for c in cites if c.table in {"appearances", "transfers"})
