"""Role map, league starts, two-season history and system and role familiarity on synthetic lineups."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.data.tactics.games import club_games_from, club_system, league_seasons
from backend.data.tactics.lineups import ROLE_MAP, SPECIFIC_POSITIONS, familiarity, history, role_of, starts_from


def test_role_map_is_one_explicit_table():
    assert len(ROLE_MAP) == len(SPECIFIC_POSITIONS) * 3
    # the design's two examples
    assert role_of("Left Midfield", 3) == role_of("Left Midfield", 5) == "left_wing_back"
    assert role_of("Left-Back", 4) == "left_full_back"
    assert role_of("Left-Back", 5) == "left_wing_back" and role_of("Right Midfield", 4) == "right_wide_midfielder"
    assert role_of("Centre-Back", 3) == role_of("Sweeper", 5) == "centre_back_in_three"
    assert role_of("Centre-Back", 4) == "centre_back_in_two"
    assert role_of("Centre-Forward", 3) == role_of("Centre-Forward", 4) == "centre_forward"


@pytest.mark.parametrize("pos, line", [("Attack", 4), ("Defender", 3), ("midfield", 4), ("Midfield", 5),
                                       (None, 4), ("Left-Back", np.nan), ("Left-Back", 6)])
def test_generic_positions_and_unknown_lines_have_no_role(pos, line):
    assert role_of(pos, line) is None


def _game(gid, comp, season, d, home, away, hf, af):
    return dict(game_id=gid, competition_id=comp, season=season, date=pd.Timestamp(d), home_club_id=home,
                away_club_id=away, home_club_name=f"club{home}", away_club_name=f"club{away}",
                home_club_formation=hf, away_club_formation=af, home_club_manager_name="H",
                away_club_manager_name="A")  # fmt: skip


@pytest.fixture
def world():
    """Club 1 (back four) and club 2 (back three) over three ES1 seasons; player 10 plays for club 1 then 2."""
    games, lineups = [], []
    gid = 0
    for season, year in [(2017, 2017), (2018, 2018), (2019, 2019)]:
        for k in range(4):
            gid += 1
            games.append(_game(gid, "ES1", season, f"{year}-09-{10 + k}", 1, 2, "4-2-3-1", "3-5-2"))
            lineups.append(dict(game_id=gid, player_id=20, club_id=2, position="Left Midfield"))
            if season == 2017:
                lineups.append(dict(game_id=gid, player_id=10, club_id=1, position="Left-Back"))
            elif season == 2018 and k < 3:
                lineups.append(dict(game_id=gid, player_id=10, club_id=1, position="Left-Back"))
            elif season == 2018:
                lineups.append(dict(game_id=gid, player_id=10, club_id=1, position="Attack"))  # generic: no role
            else:
                lineups.append(dict(game_id=gid, player_id=10, club_id=2, position="Left-Back"))
        gid += 1
        games.append(_game(gid, "ES1", season, f"{year + 1}-05-20", 2, 1, None, "4-4-2"))  # club 2 formation unknown
        lineups.append(dict(game_id=gid, player_id=20, club_id=2, position="Left Midfield"))
    cg = club_games_from(pd.DataFrame(games))
    lu = pd.DataFrame(lineups)
    lu = pd.concat([lu, lu.iloc[[0]]])  # a duplicated row is kept once
    mins = lu.drop_duplicates(["game_id", "player_id"])[["game_id", "player_id"]].assign(minutes=90.0)
    return cg, league_seasons(cg), starts_from(lu, cg, mins)


def test_starts_join_formation_role_and_minutes(world):
    cg, ls, st = world
    assert not st.duplicated(["game_id", "player_id"]).any()
    p10 = st[st["player_id"] == 10]
    assert set(p10.loc[p10["club_id"] == 1, "role"].dropna()) == {"left_full_back"}
    assert set(p10.loc[p10["club_id"] == 2, "role"]) == {"left_wing_back"}
    assert (st["minutes"] == 90.0).all()


def test_history_is_the_two_latest_completed_seasons_and_excludes_as_of(world):
    cg, ls, st = world
    h = history(st, ls, date(2019, 7, 1))  # 2017/18 and 2018/19 completed; 2019/20 not started
    assert set(h["season"]) == {2017, 2018}
    h2 = history(st, ls, date(2020, 7, 1))
    assert set(h2["season"]) == {2018, 2019}
    # inside 2019/20, on the day of a game: the game on as_of is not read, and 2019/20 is not completed
    h3 = history(st, ls, date(2019, 9, 12))
    assert set(h3["season"]) == {2017, 2018}


def test_familiarity_shares(world):
    cg, ls, st = world
    as_of = date(2019, 7, 1)
    h = history(st, ls, as_of)
    sysf = club_system(cg, ls, as_of).set_index("club_id")
    assert sysf.loc[2, "main_family"] == "back3_2cf" and sysf.loc[2, "def_line"] == 3.0
    tg = pd.DataFrame({"player_id": [10, 10, 20, 99], "main_family": [sysf.loc[1, "main_family"], sysf.loc[2, "main_family"],
                                                                     sysf.loc[1, "main_family"], "back4_1cf"],
                       "def_line": [4.0, 3.0, 4.0, 4.0]}, index=[5, 6, 7, 8])  # fmt: skip
    f = familiarity(h, tg)
    assert list(f.index) == [5, 6, 7, 8]
    # player 10: 8 starts for club 1 in 4-2-3-1 over 2017/18 and 2018/19, all with a known family
    assert f.loc[5, "starts"] == 8 and f.loc[5, "family_known"] == 8
    assert f.loc[5, "system_familiarity"] == pytest.approx(1.0)
    assert f.loc[6, "system_familiarity"] == pytest.approx(0.0)
    # his position is Left-Back (7 specific starts; the "Attack" start is generic)
    assert f.loc[5, "position"] == "Left-Back"
    assert f.loc[5, "target_role"] == "left_full_back" and f.loc[6, "target_role"] == "left_wing_back"
    assert f.loc[5, "role_known"] == 7 and f.loc[5, "in_role"] == 7
    assert f.loc[5, "role_familiarity"] == pytest.approx(1.0) and f.loc[6, "role_familiarity"] == pytest.approx(0.0)
    # player 20: 8 starts in 3-5-2 plus 2 in a game with no formation (left out of both counts)
    assert f.loc[7, "starts"] == 10 and f.loc[7, "family_known"] == 8
    assert f.loc[7, "system_familiarity"] == pytest.approx(0.0)
    # a Left Midfield in a back four is a left wide midfielder, not his wing-back role
    assert f.loc[7, "target_role"] == "left_wide_midfielder" and f.loc[7, "role_familiarity"] == pytest.approx(0.0)
    # no history: NaN, not zero
    assert np.isnan(f.loc[8, "system_familiarity"]) and np.isnan(f.loc[8, "role_familiarity"])


def test_unknown_buyer_family_or_line_gives_nan(world):
    cg, ls, st = world
    h = history(st, ls, date(2019, 7, 1))
    f = familiarity(h, pd.DataFrame({"player_id": [10], "main_family": [None], "def_line": [np.nan]}))
    assert np.isnan(f["system_familiarity"].iloc[0]) and np.isnan(f["role_familiarity"].iloc[0])
    assert f["starts"].iloc[0] == 8


def test_history_keeps_his_own_two_latest_league_seasons():
    """Review M4: a player who changed competition carries two league-seasons, not four."""
    ls = pd.DataFrame([
        dict(competition_id=c, season=y, first_date=pd.Timestamp(f"{y}-08-01"), last_date=pd.Timestamp(f"{y + 1}-05-{d}"))
        for c, d in (("NL1", 10), ("GB1", 20)) for y in (2016, 2017)])  # fmt: skip
    starts = pd.DataFrame([
        dict(game_id=k, player_id=1, competition_id=c, season=y, date=pd.Timestamp(f"{y}-10-01") + pd.Timedelta(days=k),
             position="Centre-Back", family="back4_1cf", role="centre_back_in_two", minutes=90.0)
        for k, (c, y) in enumerate([("NL1", 2016), ("NL1", 2017), ("GB1", 2016), ("GB1", 2017)])])  # fmt: skip
    h = history(starts, ls, date(2018, 7, 1))
    assert set(zip(h["competition_id"], h["season"])) == {("GB1", 2017), ("NL1", 2017)}
