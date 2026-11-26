"""tactical_features and tactical_description on a small real slice: shape, NaN propagation, no-cache fallback,
and API pages of later seasons leaving earlier features unchanged."""

from __future__ import annotations

import json
import os
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.data.tactics import apif, features
from backend.data.tactics.features import (
    DESCRIPTION_ONLY,
    PART_FLAGS,
    TAC_FEATURES,
    TAC_PARTS,
    api_at,
    load_data,
    tactical_description,
    tactical_features,
)

AS_OF = date(2018, 7, 1)
ARSENAL, UNKNOWN_CLUB = 11, 99999999


@pytest.fixture(scope="module")
def some_players(con):
    """Three players who started league games for Arsenal in 2017/18."""
    ids = con.execute(
        """select a.player_id from appearances a join games g on g.game_id = a.game_id
           where a.player_club_id = 11 and g.competition_type = 'domestic_league' and g.season = 2017
           group by 1 order by sum(a.minutes_played) desc limit 3"""
    ).fetchall()
    return [int(i) for (i,) in ids]


def test_parts_and_columns():
    assert TAC_FEATURES == [c for p in TAC_PARTS.values() for c in p]
    assert all(c.startswith("tac_") for c in TAC_FEATURES)
    assert set(PART_FLAGS) == set(TAC_PARTS)
    # review I5: these two are described, never model columns
    assert not set(DESCRIPTION_ONLY) & set(TAC_FEATURES)
    assert TAC_PARTS["system"] == ["tac_system_familiarity"] and TAC_PARTS["manager"] == ["tac_manager_continuity"]


def test_one_numeric_row_per_input_row_and_nan_for_an_unknown_club(con, some_players):
    p = some_players
    rows = pd.DataFrame({"player_id": [p[0], p[1], p[0], p[2]], "buyer_club_id": [ARSENAL, ARSENAL, UNKNOWN_CLUB, np.nan]},
                        index=[7, 3, 9, 1])  # fmt: skip
    f = tactical_features(con, rows, AS_OF)
    assert list(f.index) == [7, 3, 9, 1]
    assert list(f["player_id"]) == rows["player_id"].tolist()
    for c in TAC_FEATURES:
        assert pd.api.types.is_float_dtype(f[c]), c
    assert f.loc[[7, 3], ["has_system", "has_role", "has_manager"]].all(axis=None)
    assert f.loc[7, "tac_system_familiarity"] > 0  # he played for Arsenal in its own system
    # a club with no games, or no club: every club-dependent column missing, nothing imputed (his own pass
    # rate relative to his position does not depend on the buyer)
    club_dependent = [c for c in TAC_FEATURES if c != "tac_player_pass_rel"]
    assert f.loc[[9, 1], club_dependent].isna().all(axis=None)
    assert f.loc[9, "tac_player_pass_rel"] == f.loc[7, "tac_player_pass_rel"] or np.isnan(f.loc[7, "tac_player_pass_rel"])
    assert not f.loc[[9, 1], list(PART_FLAGS.values())].any(axis=None)
    # a share is a share
    for c in ["tac_system_familiarity", "tac_role_familiarity", "club_family_share"]:
        assert f[c].dropna().between(0, 1).all()


def test_as_of_moves_the_window(con, some_players):
    """The 2017/18 season is not completed before its last game: on 1 May 2018 the club's season is 2016/17."""
    rows = pd.DataFrame({"player_id": [some_players[0]], "buyer_club_id": [ARSENAL]})
    d_may = tactical_description(con, rows, date(2018, 5, 1))[0]["parts"]["system"]
    d_jul = tactical_description(con, rows, AS_OF)[0]["parts"]["system"]
    assert d_may["club_season"] == "2016/17" and d_jul["club_season"] == "2017/18"
    assert d_jul["dates"][1] < str(AS_OF)


def test_without_api_cache_style_is_missing_and_described_as_not_fetched(con, some_players, monkeypatch):
    empty_status = pd.DataFrame(columns=["api_league_id", "api_season", "pages_on_disk", "pages_total", "complete", "entries"])
    monkeypatch.setattr(apif, "load", lambda con, cache=None: (apif.empty_entries(), empty_status, "empty"))
    monkeypatch.setattr(features, "_DATA", {})
    rows = pd.DataFrame({"player_id": [some_players[0]], "buyer_club_id": [ARSENAL]})
    f = tactical_features(con, rows, AS_OF)
    assert f[TAC_PARTS["style"]].isna().all(axis=None) and not f["has_style"].any()
    assert f["has_system"].all()
    d = tactical_description(con, rows, AS_OF)[0]["parts"]
    assert d["style"]["text"] == "API-Football statistics not fetched."
    assert "Arsenal" in d["system"]["text"]
    assert chr(0x2014) not in str(d)  # no em dashes in panel text


API_CACHE = apif.CACHE
LEAGUE = 39  # Premier League in API-Football


def _link_seasons(dst, seasons):
    (dst / str(LEAGUE)).mkdir(parents=True)
    for y in seasons:
        os.symlink(API_CACHE / str(LEAGUE) / str(y), dst / str(LEAGUE) / str(y))


@pytest.mark.skipif(not all((API_CACHE / str(LEAGUE) / str(y) / "page-1.json").exists() for y in (2016, 2017)),
                    reason="API-Football pages for the Premier League 2016 and 2017 not on disk")  # fmt: skip
def test_a_later_season_page_leaves_2018_features_unchanged(con, some_players, tmp_path, monkeypatch):
    """Review I1: a page of a later season, here a second API player claiming one of these players with a
    higher-or-equal name score, must not change any feature at 1 July 2018, but does change the match where
    that season is usable."""
    cache = tmp_path / "players"
    _link_seasons(cache, (2016, 2017))
    monkeypatch.setattr(apif, "CACHE", cache)
    monkeypatch.setattr(features, "_DATA", {})
    monkeypatch.setattr(features, "RESCAN_SECONDS", None)
    rows = pd.DataFrame({"player_id": some_players, "buyer_club_id": [ARSENAL] * len(some_players)})
    before = tactical_features(con, rows, AS_OF)
    d0 = load_data(con)
    a0 = api_at(con, d0, AS_OF)
    assert before["has_style"].any()  # the slice does reach part 4

    # a 2019/20 page with a claimant on the first player: his full Transfermarkt name and birth date
    pid = some_players[0]
    name, first, last, dob = con.execute(
        "select name, first_name, last_name, date_of_birth from players where player_id = ?", [pid]).fetchone()
    page = dict(paging=dict(current=1, total=1), response=[dict(
        player=dict(id=999_000_001, name=name, firstname=first, lastname=last, birth=dict(date=str(dob)[:10])),
        statistics=[dict(team=dict(id=42, name="Arsenal"), league=dict(id=LEAGUE, season=2019),
                         games=dict(appearences=8, lineups=5, minutes=500, position="Midfielder"))])])
    (cache / str(LEAGUE) / "2019").mkdir()
    (cache / str(LEAGUE) / "2019" / "page-1.json").write_text(json.dumps(page))

    d1 = load_data(con, refresh=True)
    assert d1.digest != d0.digest  # the page set did change
    after = tactical_features(con, rows, AS_OF)
    pd.testing.assert_frame_equal(before, after)
    assert api_at(con, d1, AS_OF).digest == a0.digest

    # where 2019/20 is usable, the new page does take part in the match
    later = api_at(con, d1, date(2021, 7, 1))
    assert later.digest != a0.digest
    claim = later.players[later.players["api_player_id"] == 999_000_001]
    assert len(claim) == 1
    real = a0.players[a0.players["player_id"] == pid]["api_player_id"]
    moved = later.players[later.players["api_player_id"].isin(real)]
    assert claim["player_id"].notna().all() or (moved["method"] == "conflict").all()
