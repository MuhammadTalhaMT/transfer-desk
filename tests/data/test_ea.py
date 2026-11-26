"""EA FC as-of join: edition dating, ambiguity, match rate, and a poisoned-snapshot leak check."""

from __future__ import annotations

import time
from datetime import date

import duckdb
import numpy as np
import pandas as pd
import pytest

from backend.data.asof import candidate_pool
from backend.data.citation import EXTERNAL_SOURCES
from backend.data.duck import EA_ATTRIBUTES, EXTERNAL_TABLES, TABLES, data_version_of, snapshot_db_path
from backend.data.fetch import pins_digest
from backend.data import ea as ea_module
from backend.data.ea import (
    AMBIGUOUS,
    ATTR_COLUMNS,
    cache_key,
    EA_COLUMNS,
    MATCHED,
    NO_MATCH,
    ea_as_of,
    ea_citations,
    name_tokens,
)
from tests.data.test_asof import POISON
from tests.poison import POISON_OPEN, poisoned_view_sql

PEDRI = 683840  # EA sofifa 251854, first in FIFA 21 (update 2020-09-23)
MBAPPE = 342229  # EA sofifa 231747, FIFA 17 to 23
FIFA20 = date(2019, 9, 19)
FIFA21 = date(2020, 9, 23)


def _row(df: pd.DataFrame, pid: int) -> pd.Series:
    return df.set_index("player_id").loc[pid]


def test_columns():
    assert len(EA_ATTRIBUTES) == 35
    assert ATTR_COLUMNS == [f"attr_{a}" for a in EA_ATTRIBUTES]
    for c in ["ea_overall", "ea_potential", "ea_headroom", "contract_years_left", "release_clause_eur",
              "wage_eur", "ea_positions", "ea_update_date"]:  # fmt: skip
        assert c in EA_COLUMNS
    assert set(ATTR_COLUMNS) <= set(EA_COLUMNS)


def test_one_row_per_requested_id(con):
    ids = [MBAPPE, PEDRI, 999_999_999, MBAPPE]
    df = ea_as_of(con, ids, date(2021, 7, 1))
    assert list(df.columns) == EA_COLUMNS
    assert df["player_id"].tolist() == [MBAPPE, PEDRI, 999_999_999]
    unknown = _row(df, 999_999_999)
    assert unknown["ea_match"] == NO_MATCH
    assert unknown[["ea_overall", "ea_potential", "wage_eur"] + ATTR_COLUMNS].isna().all()


def test_pedri_never_reads_a_later_edition(con):
    """Pedri has no FIFA 20 row: on 2020-07-01 (and on FIFA 21's own update day) he is unmatched, never FIFA 21."""
    for d in [date(2020, 7, 1), FIFA21]:
        r = _row(ea_as_of(con, [PEDRI], d), PEDRI)
        assert r["ea_match"] == NO_MATCH, d
        assert np.isnan(r["ea_overall"]) and np.isnan(r["ea_potential"]), d
    for d in [date(2020, 9, 24), date(2021, 7, 1)]:
        r = _row(ea_as_of(con, [PEDRI], d), PEDRI)
        assert r["ea_match"] == MATCHED
        assert pd.Timestamp(r["ea_update_date"]).date() == FIFA21
        assert (r["ea_overall"], r["ea_potential"], r["ea_headroom"]) == (72, 88, 16)  # FIFA 21, not FIFA 22's 81/91
        assert r["ea_positions"] is not None


def test_fifa20_row_at_2020_07_01(con):
    """Mbappe is in FIFA 20 and 21: on 2020-07-01 every column comes from FIFA 20 (update 2019-09-19)."""
    r = _row(ea_as_of(con, [MBAPPE], date(2020, 7, 1)), MBAPPE)
    want = con.execute(
        "select overall, potential, wage_eur, release_clause_eur, club_contract_valid_until_year, player_positions, "
        "attacking_finishing from ea_players where sofifa_id = 231747 and fifa_update_date = ?",
        [FIFA20],
    ).fetchone()
    assert pd.Timestamp(r["ea_update_date"]).date() == FIFA20
    assert (r["ea_overall"], r["ea_potential"]) == (want[0], want[1]) == (89, 95)
    assert r["ea_headroom"] == 6
    assert (r["wage_eur"], r["release_clause_eur"]) == (want[2], want[3])
    assert r["contract_years_left"] == want[4] - 2020
    assert r["ea_positions"] == want[5]
    assert r["attr_attacking_finishing"] == want[6]
    assert int(r["sofifa_id"]) == 231747


def test_nothing_before_the_first_edition(con):
    df = ea_as_of(con, [MBAPPE, PEDRI], date(2014, 9, 18))  # FIFA 15 is dated 2014-09-18: strictly before
    assert (df["ea_match"] == NO_MATCH).all()
    assert df["ea_overall"].isna().all()


def test_name_tokens():
    assert name_tokens("Pedro González López", "Pedri") == {"pedro", "gonzalez", "lopez", "pedri"}
    assert name_tokens("Martin Ødegaard") == {"martin", "odegaard"}
    assert name_tokens("L. Messi") == {"messi"}
    assert name_tokens("Virgil van Dijk", None) == {"virgil", "dijk"}  # particles and short tokens dropped
    assert name_tokens(None, float("nan")) == set()


# ---- synthetic ambiguity ---------------------------------------------------------------------------------


def _synthetic() -> duckdb.DuckDBPyConnection:
    """A tiny snapshot: Transfermarkt players with valuations, and EA rows dated 2016-09-20 or 2019-09-19.

    - 1 Alpha Uno: one EA row (sofifa 10) -> matched.
    - 2 Bravo Ocho: EA "Bravo Ocho" (20, current edition) and an unrelated namesake "Xavi Ocho" (21, last seen
      in the 2016 edition) share his birth date; 20 shares two tokens, 21 one -> matched to 20.
    - 3 Carlos Tres and 4 Carlos Cuatro, same birth date, both known: one EA row "Carlos" (30) shares one
      token with each -> tie on the EA side, both ambiguous.
    - 5 Delta Cinco (known) and 6 Delta Seis (first valued after as_of, so not known): EA "Delta Cinco" (50)
      -> 5 matched; 6 never takes a row a known player is a candidate for -> ambiguous.
    - 7 Echo Siete: an EA row with his birth date and no shared token -> no match.
    - 8 Foxtrot Nueve Diez: EA "Foxtrot Nueve" (80) and "Foxtrot Diez" (81) share two tokens each -> a true
      tie, ambiguous.
    - 9 Hotel Lima and 11 India Lima, twins: EA "Hotel Lima" (90) and "India Lima" (91) -> each his own row.
    - 12 Juliet Kilo, not known on as_of: EA "Juliet Kilo" (120), which no known player is a candidate for
      -> matched.
    """
    c = duckdb.connect()
    c.execute("create table players(player_id bigint, name varchar, first_name varchar, last_name varchar, date_of_birth date)")
    c.execute(
        """insert into players values
        (1, 'Alpha Uno', 'Alpha', 'Uno', '2000-01-01'), (2, 'Bravo Ocho', 'Bravo', 'Ocho', '2000-02-02'),
        (3, 'Carlos Tres', 'Carlos', 'Tres', '2000-03-03'), (4, 'Carlos Cuatro', 'Carlos', 'Cuatro', '2000-03-03'),
        (5, 'Delta Cinco', 'Delta', 'Cinco', '2000-05-05'), (6, 'Delta Seis', 'Delta', 'Seis', '2000-05-05'),
        (7, 'Echo Siete', 'Echo', 'Siete', '2000-07-07'), (8, 'Foxtrot Nueve Diez', 'Foxtrot', 'Nueve Diez', '2000-08-08'),
        (9, 'Hotel Lima', 'Hotel', 'Lima', '2000-09-09'), (11, 'India Lima', 'India', 'Lima', '2000-09-09'),
        (12, 'Juliet Kilo', 'Juliet', 'Kilo', '2000-12-12')"""
    )
    c.execute("create table player_valuations(player_id bigint, date date, market_value_in_eur bigint)")
    c.execute(
        "insert into player_valuations select player_id, case when player_id in (6, 12) then date '2021-01-01' "
        "else date '2019-01-01' end, 1 from players"
    )
    c.execute("create table appearances(player_id bigint, date date)")
    ea = pd.DataFrame(
        [
            (10, "Alpha Uno", "A. Uno", "2000-01-01", "2019-09-19"),
            (20, "Bravo Ocho", "B. Ocho", "2000-02-02", "2019-09-19"),
            (21, "Xavi Ocho", "X. Ocho", "2000-02-02", "2016-09-20"),
            (30, "Carlos", "Carlos", "2000-03-03", "2019-09-19"),
            (50, "Delta Cinco", "D. Cinco", "2000-05-05", "2019-09-19"),
            (70, "Zulu Zeta", "Z. Zeta", "2000-07-07", "2019-09-19"),
            (80, "Foxtrot Nueve", "F. Nueve", "2000-08-08", "2019-09-19"),
            (81, "Foxtrot Diez", "F. Diez", "2000-08-08", "2019-09-19"),
            (90, "Hotel Lima", "H. Lima", "2000-09-09", "2019-09-19"),
            (91, "India Lima", "I. Lima", "2000-09-09", "2019-09-19"),
            (120, "Juliet Kilo", "J. Kilo", "2000-12-12", "2019-09-19"),
        ],
        columns=["sofifa_id", "long_name", "short_name", "dob", "fifa_update_date"],
    )
    ea["dob"], ea["fifa_update_date"] = pd.to_datetime(ea["dob"]), pd.to_datetime(ea["fifa_update_date"])
    ea["overall"], ea["potential"] = 70, 80
    ea["wage_eur"], ea["release_clause_eur"], ea["club_contract_valid_until_year"] = 1000.0, 5e6, 2023.0
    ea["player_positions"] = "CM"
    for a in EA_ATTRIBUTES:
        ea[a] = 50.0
    c.register("ea_src", ea)
    c.execute("create table ea_players as select * replace (cast(dob as date) as dob, cast(fifa_update_date as date) "
              "as fifa_update_date) from ea_src")  # fmt: skip
    c.unregister("ea_src")
    return c


SYNTHETIC_IDS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12]


def test_mutual_best_overlap():
    c = _synthetic()
    df = ea_as_of(c, SYNTHETIC_IDS, date(2020, 7, 1)).set_index("player_id")
    assert df["ea_match"].to_dict() == {
        1: MATCHED, 2: MATCHED, 3: AMBIGUOUS, 4: AMBIGUOUS, 5: MATCHED, 6: AMBIGUOUS, 7: NO_MATCH,
        8: AMBIGUOUS, 9: MATCHED, 11: MATCHED, 12: MATCHED,
    }  # fmt: skip
    assert df["sofifa_id"].dropna().astype(int).to_dict() == {1: 10, 2: 20, 5: 50, 9: 90, 11: 91, 12: 120}
    nan = [3, 4, 6, 7, 8]
    assert df.loc[nan, ["ea_overall", "ea_potential", "wage_eur"]].isna().all().all()
    assert df.loc[nan, "sofifa_id"].isna().all()


def test_stale_namesake_loses_to_the_true_match():
    """Bravo Ocho's current row wins over an older-edition namesake sharing only his surname."""
    r = _row(ea_as_of(_synthetic(), [2], date(2020, 7, 1)), 2)
    assert (r["ea_match"], int(r["sofifa_id"])) == (MATCHED, 20)
    assert pd.Timestamp(r["ea_update_date"]).date() == date(2019, 9, 19)


def test_true_tie_stays_nan():
    r = _row(ea_as_of(_synthetic(), [8], date(2020, 7, 1)), 8)
    assert r["ea_match"] == AMBIGUOUS and pd.isna(r["sofifa_id"]) and np.isnan(r["ea_overall"])


def test_ambiguity_does_not_depend_on_who_is_asked():
    """Every player alone gets the same row as with all the others: 3 is still tied with 4 (known on as_of),
    6 still yields sofifa 50 to 5, and 12 still takes the row no known player wants."""
    c = _synthetic()
    d = date(2020, 7, 1)
    every = ea_as_of(c, SYNTHETIC_IDS, d).set_index("player_id")
    for pid in SYNTHETIC_IDS:
        alone = ea_as_of(c, [pid], d).set_index("player_id")
        pd.testing.assert_series_equal(alone.loc[pid], every.loc[pid])


# ---- snapshot: match rate, request independence, citations ---------------------------------------------


@pytest.fixture(scope="module")
def pool_2021(con):
    return candidate_pool(con, date(2021, 7, 1), [], None, 900)


def test_match_rate_2021(con, pool_2021):
    df = ea_as_of(con, pool_2021["player_id"].tolist(), date(2021, 7, 1))
    assert len(df) == pool_2021["player_id"].nunique()
    rate = float((df["ea_match"] == MATCHED).mean())
    assert rate >= 0.80, rate
    assert df.loc[df["ea_match"] == MATCHED, "ea_overall"].notna().all()
    assert df.loc[df["ea_match"] != MATCHED, "ea_overall"].isna().all()


def test_same_row_alone_and_in_the_pool(con, pool_2021):
    d = date(2021, 7, 1)
    ids = pool_2021["player_id"].tolist()
    every = ea_as_of(con, ids, d).set_index("player_id")
    for pid in [PEDRI, MBAPPE, *ids[:: max(1, len(ids) // 25)]]:
        alone = ea_as_of(con, [pid], d).set_index("player_id")
        pd.testing.assert_series_equal(alone.loc[pid], every.loc[pid])


def test_citations(con):
    d = date(2021, 7, 1)
    df = ea_as_of(con, [PEDRI, 999_999_999], d)
    cites = ea_citations(df, d, data_version_of(con))
    assert len(cites) == 1
    (c,) = cites
    assert c.table == "ea_players" and c.as_of == d
    assert c.key == "sofifa_id=251854;fifa_update_date=2020-09-23"
    assert c.url == EXTERNAL_SOURCES["ea_players"].url
    assert c.licence == EXTERNAL_SOURCES["ea_players"].licence


def test_namesakes_and_twins_resolve(con):
    """At 2021-07-01: Rakitic beats an unrelated "Ivan" born the same day; the Bender twins get their own rows."""
    df = ea_as_of(con, [32467, 29993, 30059], date(2021, 7, 1)).set_index("player_id")
    assert (df["ea_match"] == MATCHED).all()
    assert df["sofifa_id"].astype(int).to_dict() == {32467: 168651, 29993: 177458, 30059: 177457}


def test_cache_is_keyed_and_skips_in_memory(con):
    d = date(2021, 7, 1)
    key = cache_key(con, d)
    assert key is not None and key[2] == d and key[1] == pins_digest()
    assert cache_key(_synthetic(), d) is None
    first = ea_as_of(con, [MBAPPE, PEDRI], d)
    assert key in ea_module._cache
    t0 = time.perf_counter()
    again = ea_as_of(con, [MBAPPE, PEDRI], d)
    assert time.perf_counter() - t0 < 0.5
    pd.testing.assert_frame_equal(first, again)


# ---- leak check --------------------------------------------------------------------------------------------

# Every EA edition dated on or after as_of is rewritten in every column the join reads: ratings 99, wages and
# release clauses x1000, contract +20 years, positions GK, every attribute 1, birth date moved a day, and
# names that share tokens with Pedri and Mbappe. A later edition that reached the candidate set, the
# ambiguity decision or the returned values would change the output.
EA_POISON = {
    **POISON,
    "ea_players": (
        "fifa_update_date",
        "overall * 0 + 99 as overall, potential * 0 + 99 as potential, wage_eur * 1000 + 1 as wage_eur, "
        "release_clause_eur * 1000 + 1 as release_clause_eur, "
        "club_contract_valid_until_year + 20 as club_contract_valid_until_year, 'GK' as player_positions, "
        "dob + 1 as dob, 'Pedri Kylian Mbappe ' || long_name as long_name, 'Pedri' as short_name, "
        + ", ".join(f"{a} * 0 + 1 as {a}" for a in EA_ATTRIBUTES),
    ),
}


def _poisoned(con, as_of: date, mode: str) -> duckdb.DuckDBPyConnection:
    path = snapshot_db_path(data_version_of(con))
    p = duckdb.connect()
    p.execute(f"attach '{path}' as snap (read_only)")
    present = {r[0] for r in p.execute("select table_name from duckdb_tables() where database_name = 'snap'").fetchall()}
    for t in TABLES + [t for t in EXTERNAL_TABLES if t in present] + ["meta"]:
        p.execute(poisoned_view_sql(t, as_of.isoformat(), EA_POISON, POISON_OPEN, mode))
    return p


LEAKY_READ = "select overall, potential from ea_players where sofifa_id = 251854 order by fifa_update_date desc limit 1"


@pytest.mark.parametrize("mode", ["rewrite", "delete"])
@pytest.mark.parametrize("as_of", [date(2020, 7, 1), date(2018, 1, 15)])
def test_later_editions_do_not_leak(con, as_of, mode):
    pool = candidate_pool(con, as_of, [], None, 900)
    ids = [PEDRI, MBAPPE, *pool["player_id"].tolist()]
    clean = ea_as_of(con, ids, as_of)
    p = _poisoned(con, as_of, mode)
    try:
        dirty = ea_as_of(p, ids, as_of)
        assert p.execute(LEAKY_READ).fetchone() != con.execute(LEAKY_READ).fetchone()  # the poison is live
    finally:
        p.close()
    pd.testing.assert_frame_equal(clean, dirty)
    assert (clean["ea_match"] == MATCHED).mean() > 0.7
