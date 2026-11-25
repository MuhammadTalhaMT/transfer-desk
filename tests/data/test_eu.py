"""EU/EEA/Swiss registration status as of the decision date, and the pool columns that carry it."""

from __future__ import annotations

from datetime import date

import pytest

from backend.data.asof import candidate_pool
from backend.data.eu import EU_EEA_SWISS, is_eu


@pytest.mark.parametrize("nation", ["England", "Scotland", "Wales", "Northern Ireland", "Gibraltar"])
def test_uk_nations_are_eu_until_the_end_of_the_brexit_transition(nation):
    assert is_eu(nation, date(2020, 12, 31)) is True
    assert is_eu(nation, date(2021, 1, 1)) is False
    assert is_eu(nation, date(2019, 7, 1)) is True


def test_croatia_joins_on_1_july_2013():
    assert is_eu("Croatia", date(2013, 6, 30)) is False
    assert is_eu("Croatia", date(2013, 7, 1)) is True


@pytest.mark.parametrize("c", ["Norway", "Iceland", "Liechtenstein", "Switzerland", "Spain", "Curacao", "Guadeloupe"])
def test_eea_swiss_and_territories_count_as_eu(c):
    assert is_eu(c, date(2022, 7, 1)) is True


@pytest.mark.parametrize("c", ["Brazil", "Korea, South", "Türkiye", "Turkey", "Serbia", "Andorra", "Faroe Islands"])
def test_others_are_non_eu(c):
    assert is_eu(c, date(2022, 7, 1)) is False


@pytest.mark.parametrize("c", [None, "", "  ", float("nan")])
def test_unknown_citizenship_is_none(c):
    assert is_eu(c, date(2022, 7, 1)) is None


def test_every_table_key_is_spelled_as_in_the_snapshot(con):
    """A key the snapshot never uses would silently read a member state as non-EU."""
    seen = {r[0] for r in con.execute("select distinct country_of_citizenship from players").fetchall()}
    assert sorted(set(EU_EEA_SWISS) - seen) == []


def test_pool_carries_citizenship_and_is_eu_at_its_date(con):
    before = candidate_pool(con, date(2020, 7, 1), ["Centre-Back"], None, 900)
    after = candidate_pool(con, date(2021, 7, 1), ["Centre-Back"], None, 900)
    for pool, uk in ((before, True), (after, False)):
        eng = pool[pool["citizenship"] == "England"]
        assert len(eng) > 5 and (eng["is_eu"] == uk).all()
        unknown = pool[pool["citizenship"].isna()]
        assert unknown["is_eu"].isna().all()
        assert set(pool["is_eu"].dropna().unique()) <= {True, False}
