"""EU/EEA/Swiss registration status as of the decision date, and the pool columns that carry it."""

from __future__ import annotations

from datetime import date

import pytest

from backend.data.asof import candidate_pool
from backend.data.eu import ACP_START, ACP_STATES, EU_EEA_SWISS, cap_status, is_acp, is_eu, is_eu_any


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


# Names no Transfermarkt row uses, produced only by the Wikidata map (backend/data/wikidata_p27.csv).
NOT_IN_SNAPSHOT = {"United Kingdom"}


def test_every_table_key_is_spelled_as_in_the_snapshot(con):
    """A key the snapshot never uses would silently read a member state as non-EU. The one exception is the UK as a
    whole, which Wikidata records and Transfermarkt splits into its home nations."""
    seen = {r[0] for r in con.execute("select distinct country_of_citizenship from players").fetchall()}
    assert sorted(set(EU_EEA_SWISS) - seen - NOT_IN_SNAPSHOT) == []


def test_united_kingdom_has_the_home_nations_dates():
    assert EU_EEA_SWISS["United Kingdom"] == EU_EEA_SWISS["England"]
    assert is_eu("United Kingdom", date(2020, 12, 31)) is True
    assert is_eu("United Kingdom", date(2021, 1, 1)) is False


@pytest.mark.parametrize(
    "cits, d, want",
    [
        (["Argentina", "Italy"], date(2019, 7, 1), True),
        (["Argentina"], date(2019, 7, 1), False),
        (["Scotland", "Brazil"], date(2020, 12, 31), True),
        (["Scotland", "Brazil"], date(2021, 1, 1), False),
        (["Scotland", "Ireland"], date(2021, 1, 1), True),
        (["Senegal"], date(2022, 7, 1), False),  # ACP is not EU; see cap_status
        ([], date(2022, 7, 1), None),
        ([None, " ", float("nan")], date(2022, 7, 1), None),
        (None, date(2022, 7, 1), None),
    ],
)
def test_is_eu_any(cits, d, want):
    assert is_eu_any(cits, d) is want


def test_acp_applies_from_the_rfef_change():
    assert ACP_START == date(2007, 10, 6)
    assert is_acp("Senegal", date(2007, 10, 5)) is False
    assert is_acp("Senegal", ACP_START) is True
    assert is_acp("Jamaica", date(2022, 7, 1)) is True
    assert is_acp("Cote d'Ivoire", date(2022, 7, 1)) is True


@pytest.mark.parametrize("c", ["Cuba", "Spain", "Brazil", "Morocco", "Southern Sudan"])
def test_acp_excludes_non_parties(c):
    assert is_acp(c, date(2022, 7, 1)) is False


def test_acp_and_eu_tables_do_not_overlap():
    assert set(ACP_STATES).isdisjoint(EU_EEA_SWISS)


@pytest.mark.parametrize(
    "cits, league, want",
    [
        (["Senegal"], "ES1", (True, "Senegal")),
        (["Senegal"], "GB1", (False, "Senegal")),
        (["Senegal"], None, (False, "Senegal")),
        (["Argentina", "Italy"], "GB1", (True, "Italy")),
        (["Brazil", "Senegal", "Italy"], "ES1", (True, "Italy")),  # an EU passport is named before an ACP one
        (["Brazil", "Senegal"], "ES1", (True, "Senegal")),
        (["Brazil", "Uruguay"], "ES1", (False, "Brazil")),
        ([], "ES1", (None, None)),
    ],
)
def test_cap_status_names_the_deciding_citizenship(cits, league, want):
    assert cap_status(cits, date(2022, 7, 1), league) == want


def test_pool_carries_citizenship_and_is_eu_at_its_date(con):
    before = candidate_pool(con, date(2020, 7, 1), ["Centre-Back"], None, 900)
    after = candidate_pool(con, date(2021, 7, 1), ["Centre-Back"], None, 900)
    for pool, uk in ((before, True), (after, False)):
        eng = pool[pool["citizenship"] == "England"]
        assert len(eng) > 5 and (eng["is_eu"] == uk).all()
        unknown = pool[pool["citizenship"].isna()]
        assert unknown["is_eu"].isna().all()
        assert set(pool["is_eu"].dropna().unique()) <= {True, False}


def test_pool_reads_a_second_passport(con):
    """Vinicius Junior: Transfermarkt Brazil, Wikidata Brazil and Spain, so he counts as EU and the pool names Spain.
    The Spanish passport is carried back in time (citizenship is static), a stated limit."""
    pool = candidate_pool(con, date(2022, 7, 1), ["Left Winger"], "ES1", 900)
    row = pool[pool["player_id"] == 371998].iloc[0]
    assert row["is_eu"] is True and row["citizenship"] == "Spain"
    assert row["citizenship_source"] == "Wikidata"  # the shown citizenship names where it came from


def test_pool_names_the_player_row_as_source(con):
    """A citizenship that Transfermarkt records is credited to the player row, even when Wikidata agrees."""
    pool = candidate_pool(con, date(2022, 7, 1), ["Left Winger"], "ES1", 900)
    shown = pool[pool["citizenship"].notna()]
    assert set(shown["citizenship_source"]) <= {"Transfermarkt", "Wikidata"}
    assert (shown["citizenship_source"] == "Transfermarkt").mean() > 0.8
    assert pool.loc[pool["citizenship"].isna(), "citizenship_source"].isna().all()


def test_pool_applies_acp_only_for_laliga(con):
    es = candidate_pool(con, date(2022, 7, 1), ["Centre-Back"], "ES1", 900)
    gb = candidate_pool(con, date(2022, 7, 1), ["Centre-Back"], "GB1", 900)
    acp_es = es[es["citizenship"].isin(ACP_STATES)]
    assert len(acp_es) > 5 and (acp_es["is_eu"] == True).all()  # noqa: E712
    acp_gb = gb[gb["player_id"].isin(acp_es["player_id"])]
    assert len(acp_gb) == len(acp_es) and (acp_gb["is_eu"] == False).all()  # noqa: E712
