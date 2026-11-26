"""repo helpers behind the editable club profile: one active row per profile kind, and the typed club's line."""

from __future__ import annotations

import pytest

from backend.store import repo
from backend.store.db import connect


@pytest.fixture
def con(tmp_path):
    c = connect(tmp_path / "app.db")
    yield c
    c.close()


def test_replace_keeps_one_active_row_and_clear_removes_it(con):
    repo.replace_preference(con, repo.PROFILE_BUDGET, 3_000_000)
    repo.replace_preference(con, repo.PROFILE_BUDGET, 4_000_000)
    rows = repo.list_preferences(con, repo.PROFILE_BUDGET)
    assert [r.value for r in rows] == [4_000_000]
    assert len(repo.list_preferences(con, repo.PROFILE_BUDGET, active_only=False)) == 2
    repo.clear_preferences(con, repo.PROFILE_BUDGET)
    assert repo.list_preferences(con, repo.PROFILE_BUDGET) == []


def test_typed_club_line_and_real_club_line(con):
    repo.set_own_club(con, "Robert'); drop table preferences; --", "ES1", "LaLiga")
    assert repo.club_profile_line(con) == "Our club, Robert'); drop table preferences; --, plays in LaLiga (ES1)"
    assert len(repo.list_preferences(con, repo.CLUB_PROFILE)) == 1  # the name is a bound value, never SQL
    repo.set_club_profile(con, "ES1", "LaLiga")
    assert repo.club_profile_line(con) == "Our club plays in LaLiga (ES1)"
    assert len(repo.list_preferences(con, repo.CLUB_PROFILE)) == 1
