"""Clubs listed in Queue > Club profile (backend/api/clubs.py): grouped by the league they play in for the season
of the decision date, only for leagues whose players have minutes in the snapshot. Checked against real rows of
the pinned snapshot: Elche played LaLiga 2022/23 and went down; Alavés and Granada came up for 2023/24."""

from __future__ import annotations

from datetime import date

import pytest

from backend.api import clubs
from backend.api import context as cx
from backend.tools import registry

BETIS = 150
ELCHE = 1531
ALAVES = 1108
GRANADA = 16795


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


def _covered() -> set[str]:
    con = registry.duck()
    try:
        return {r[0] for r in con.execute(
            "select distinct a.competition_id from appearances a join competitions k using (competition_id) "
            "where k.type = 'domestic_league'"
        ).fetchall()}
    finally:
        con.close()


def test_season_turns_on_1_july():
    assert clubs.season_of(date(2023, 6, 30)) == 2022
    assert clubs.season_of(date(2023, 7, 1)) == 2023


def test_only_leagues_with_minutes_are_listed():
    got = clubs.clubs_by_league(date(2023, 7, 1))
    covered = _covered()
    assert set(got["leagues"]) == covered and len(covered) == 14
    assert "BRA1" not in covered and "MLS1" not in covered  # games but no appearances


def test_clubs_follow_the_season_of_the_date():
    before = {cid for cid, _ in clubs.clubs_by_league(date(2022, 7, 1))["leagues"]["ES1"]["clubs"]}
    after = {cid for cid, _ in clubs.clubs_by_league(date(2023, 7, 1))["leagues"]["ES1"]["clubs"]}
    assert len(before) == len(after) == 20
    assert BETIS in before and BETIS in after
    assert ELCHE in before and ELCHE not in after
    assert {ALAVES, GRANADA} <= after and not {ALAVES, GRANADA} & before


def test_a_date_past_the_data_uses_each_leagues_latest_season():
    """The clamp itself; the clock never goes past the data end, so the panel only reaches it through a league
    whose games stop before the others'."""
    got = clubs.clubs_by_league(date(2030, 7, 1))
    assert got["season"] == 2030
    con = registry.duck()
    try:
        latest = dict(con.execute(
            "select competition_id, max(season) from games where competition_type = 'domestic_league' group by 1"
        ).fetchall())
    finally:
        con.close()
    for lid, v in got["leagues"].items():
        assert v["season"] == latest[lid] and v["clubs"]


def test_the_data_end_reads_the_latest_season_everywhere():
    """The latest date the clock reaches: every league is read for 2025/26, so no group needs its own label."""
    end = registry.vocab().data_end
    groups, season = cx.club_groups(end)
    assert season == clubs.season_of(end) == 2025
    assert {g["season_label"] for g in groups} == {"2025/26"}


def test_club_preference():
    assert clubs.club_preference("150", date(2023, 7, 1)) == {"club_id": 150, "league_id": "ES1"}
    assert clubs.club_preference("1531", date(2023, 7, 1)) == {"club_id": 1531}  # Elche, down in 2023
    assert clubs.club_preference(" 150 ", None) == {"club_id": 150}
    with pytest.raises(ValueError, match="numeric id"):
        clubs.club_preference("Betis", date(2023, 7, 1))


def test_league_of_reads_the_listed_league():
    assert clubs.league_of(BETIS, date(2023, 7, 1)) == "ES1"
    assert clubs.league_of(ELCHE, date(2023, 7, 1)) is None
    assert clubs.league_of(ELCHE, date(2022, 7, 1)) == "ES1"


def test_club_groups_are_named_and_sorted():
    groups, season = cx.club_groups(date(2023, 7, 1))
    assert season == 2023 and len(groups) == 14
    names = [g["name"] for g in groups]
    assert names == sorted(names, key=str.casefold)
    es = next(g for g in groups if g["league_id"] == "ES1")
    assert es["label"] == "LaLiga (ES1)" and (BETIS, "Real Betis Balompié") in es["clubs"]


def test_cache_returns_the_same_object():
    clubs.clear_cache()
    a = clubs.clubs_by_league(date(2023, 8, 15))
    b = clubs.clubs_by_league(date(2024, 3, 1))  # same season, 2023/24
    assert a is b
