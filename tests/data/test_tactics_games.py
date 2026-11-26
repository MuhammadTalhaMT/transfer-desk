"""Formation parsing (every string in the pinned snapshot), the completed-season rule, club systems and managers."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.data.tactics.games import (
    club_games_from,
    club_system,
    completed_seasons,
    family_code,
    family_words,
    league_seasons,
    manager_table,
    parse_formation,
)

N = np.nan
# Every formation string in games.csv of the pinned snapshot (all competitions), with its parse:
# (defensive line, central strikers).
EVERY_FORMATION = {
    "0-10-0": (N, N), "0-7-3": (N, 1), "1-4-5": (N, N), "1-5-4": (N, 2), "1-6-3": (N, 1), "1-7-2": (N, 2),
    "1-8-1": (N, 1), "1-9-0": (N, N), "2-2-6": (N, N), "2-3-5": (N, N), "2-4-4": (N, 2), "2-5-3": (N, 1),
    "2-6-2": (N, 2), "2-7-1": (N, 1), "2-8-0": (N, N),
    "3-1-4-2": (3, 2), "3-1-6": (3, N), "3-2-5": (3, N), "3-3-3-1": (3, 1), "3-3-4": (3, 2),
    "3-4-1-2": (3, 2), "3-4-2-1": (3, 1), "3-4-3": (3, 1), "3-4-3 Diamond": (3, 1), "3-5-2": (3, 2),
    "3-5-2 Attacking": (3, 2), "3-5-2 flat": (3, 2), "3-6-1": (3, 1), "3-7-0": (3, N),
    "4-1-3-2": (4, 2), "4-1-4-1": (4, 1), "4-1-5": (4, N), "4-2-3-1": (4, 1), "4-2-4": (4, 2),
    "4-3-1-2": (4, 2), "4-3-2-1": (4, 1), "4-3-3": (4, 1), "4-3-3 Attacking": (4, 1), "4-3-3 Defending": (4, 1),
    "4-4-1-1": (4, 1), "4-4-2": (4, 2), "4-4-2 Diamond": (4, 2), "4-4-2 double 6": (4, 2), "4-5-1": (4, 1),
    "4-5-1 flat": (4, 1), "4-6-0": (4, N),
    "5-1-4": (5, 2), "5-2-3": (5, 1), "5-3-2": (5, 2), "5-4-1": (5, 1), "5-4-1 Diamond": (5, 1), "5-5-0": (5, N),
    "6-0-4": (N, 2), "6-1-3": (N, 1), "6-2-2": (N, 2), "6-3-1": (N, 1), "6-4-0": (N, N),
    "7-1-2": (N, 2), "7-2-1": (N, 1), "7-3-0": (N, N),
    "Starting Line-up: 3-4-3": (3, 1), "Starting Line-up: 3-5-2": (3, 2), "Starting Line-up: 3-5-2 flat": (3, 2),
    "Starting Line-up: 4-1-4-1": (4, 1), "Starting Line-up: 4-2-3-1": (4, 1),
    "Starting Line-up: 4-3-3 Attacking": (4, 1), "Starting Line-up: 4-3-3 Defending": (4, 1),
    "Starting Line-up: 4-4-1-1": (4, 1), "Starting Line-up: 4-4-2": (4, 2),
    "Starting Line-up: 4-4-2 double 6": (4, 2), "Starting Line-up: 4-5-1 flat": (4, 1),
    "Starting Line-up: 5-4-1": (5, 1),
}  # fmt: skip


def _same(a: float, b: float) -> bool:
    return (np.isnan(a) and np.isnan(b)) or a == b


@pytest.mark.parametrize("s, want", sorted(EVERY_FORMATION.items()))
def test_every_formation_string(s, want):
    line, st = parse_formation(s)
    assert _same(line, float(want[0])) and _same(st, float(want[1])), (s, line, st)


@pytest.mark.parametrize("s", [None, np.nan, "", "Formation unknown", "4-4", "4-4-3", "x-4-2"])
def test_unknown_formations_are_nan(s):
    line, st = parse_formation(s)
    assert np.isnan(line) and np.isnan(st)


def test_family_codes_and_words():
    assert family_code(*parse_formation("4-2-3-1")) == "back4_1cf"
    assert family_code(*parse_formation("3-5-2 flat")) == "back3_2cf"
    assert family_code(*parse_formation("4-6-0")) is None
    assert family_words("back5_2cf") == "a back five with two central strikers"
    assert family_words(None) is None


def test_snapshot_strings_are_all_listed(con):
    """The test list above is every formation string the pinned snapshot holds."""
    from backend.data.tactics.cache import raw_file

    src = raw_file(con, "games.csv.gz")
    seen = con.execute(
        f"select distinct f from (select home_club_formation f from read_csv_auto('{src}') "
        f"union all select away_club_formation from read_csv_auto('{src}')) where f is not null"
    ).fetchall()
    assert {s for (s,) in seen} == set(EVERY_FORMATION)


# ---------------------------------------------------------------- synthetic games


def _game(gid, comp, season, d, home, away, hf="4-2-3-1", af="4-4-2", hm="A Coach", am="B Coach"):
    return dict(game_id=gid, competition_id=comp, season=season, date=pd.Timestamp(d), home_club_id=home,
                away_club_id=away, home_club_name=f"club{home}", away_club_name=f"club{away}",
                home_club_formation=hf, away_club_formation=af, home_club_manager_name=hm,
                away_club_manager_name=am)  # fmt: skip


def _cg(rows):
    return club_games_from(pd.DataFrame(rows))


def test_completed_rule_european_and_calendar_year():
    rows = [
        _game(1, "GB1", 2017, "2017-08-12", 1, 2), _game(2, "GB1", 2017, "2018-05-13", 2, 1),
        _game(3, "GB1", 2018, "2018-08-11", 1, 2), _game(4, "GB1", 2018, "2019-05-12", 2, 1),
        # calendar-year league: Transfermarkt season 2017 is played in 2018
        _game(5, "MLS1", 2017, "2018-03-03", 7, 8), _game(6, "MLS1", 2017, "2018-12-08", 8, 7),
        _game(7, "MLS1", 2018, "2019-03-02", 7, 8), _game(8, "MLS1", 2018, "2019-11-10", 8, 7),
    ]
    ls = league_seasons(_cg(rows))
    assert ls.set_index(["competition_id", "season"]).loc[("MLS1", 2017), "season_year"] == 2018
    assert ls.set_index(["competition_id", "season"]).loc[("MLS1", 2017), "label"] == "2018"
    assert ls.set_index(["competition_id", "season"]).loc[("GB1", 2017), "label"] == "2017/18"

    def done(as_of):
        d = completed_seasons(ls, as_of)
        return {(c, s, r) for c, s, r in zip(d["competition_id"], d["season"], d["rank"])}

    # 1 July 2018: GB1 2017/18 is done; MLS 2018 (season 2017) is still being played
    assert done(date(2018, 7, 1)) == {("GB1", 2017, 1)}
    # 1 January 2019: the calendar-year season ended in December
    assert done(date(2019, 1, 1)) == {("GB1", 2017, 1), ("MLS1", 2017, 1)}
    # a season whose last game is on as_of itself is not completed
    assert ("GB1", 2018, 1) not in done(date(2019, 5, 12))
    assert done(date(2019, 5, 13)) >= {("GB1", 2018, 1), ("GB1", 2017, 2)}


def _round_robin(comp, season, clubs, start, rounds=2, first_id=0, played=None):
    """Every pair meets `rounds` times, a game a week from `start`; `played` keeps only the first n games."""
    pairs = [(a, b) for a in clubs for b in clubs if a < b]
    games = [(a, b) if r % 2 == 0 else (b, a) for r in range(rounds) for a, b in pairs]
    games = games[:played] if played is not None else games
    d0 = pd.Timestamp(start)
    return [_game(first_id + k, comp, season, d0 + pd.Timedelta(days=7 * k), h, a) for k, (h, a) in enumerate(games)]


def test_serving_after_the_snapshot_end_uses_the_latest_full_season():
    """Review I3: past the snapshot end a shrunk league keeps its latest season; an in-progress one does not."""
    rows = (
        _round_robin("FR1", 2024, [1, 2, 3, 4, 5, 6], "2024-08-10", first_id=0)          # 6 clubs, 10 games each
        + _round_robin("FR1", 2025, [1, 2, 3, 4], "2025-08-10", first_id=100)             # shrank to 4 clubs
        + _round_robin("MLS1", 2024, [7, 8, 9, 10], "2025-03-01", first_id=200)          # calendar year 2025
        + _round_robin("MLS1", 2025, [7, 8, 9, 10], "2026-02-21", first_id=300, played=5)  # in progress
        + _round_robin("C1", 2024, [11, 12, 13], "2024-08-01", first_id=400)
        + _round_robin("C1", 2025, [11, 12, 13], "2025-08-01", rounds=3, first_id=500)    # 3 rounds: split format
    )  # fmt: skip
    cg = _cg(rows)
    ls = league_seasons(cg)
    end = cg["date"].max()
    later = completed_seasons(ls, date(2026, 11, 26), snapshot_end=end)
    r1 = later[later["rank"] == 1].set_index("competition_id")["season"].to_dict()
    assert r1 == {"FR1": 2025, "MLS1": 2024, "C1": 2025}
    # a season with a later one in the data counts whatever its shape
    assert ("FR1", 2024) in set(zip(later["competition_id"], later["season"]))
    # inside the snapshot the plain date rule applies
    inside = completed_seasons(ls, end.date(), snapshot_end=end)
    assert ("MLS1", 2025) not in set(zip(inside["competition_id"], inside["season"]))  # its last game is on as_of
    assert len(completed_seasons(ls, date(2026, 3, 1), snapshot_end=end)) == len(ls[ls["last_date"] < "2026-03-01"])


def test_club_system_main_family_share_and_as_of():
    rows = [_game(i, "ES1", 2020, f"2020-09-{10 + i}", 1, 2, hf="4-2-3-1" if i < 3 else "3-5-2") for i in range(4)]
    rows += [_game(10, "ES1", 2020, "2021-05-20", 2, 1, af="Starting Line-up: 4-3-3 Attacking")]
    rows += [_game(11, "ES1", 2021, "2021-08-15", 1, 2, hf="3-4-3")]  # next season: not completed on 1 July 2021
    cg = _cg(rows)
    s = club_system(cg, league_seasons(cg), date(2021, 7, 1)).set_index("club_id")
    assert s.loc[1, "main_family"] == "back4_1cf"
    assert s.loc[1, "main_family_games"] == 4 and s.loc[1, "family_known"] == 5
    assert s.loc[1, "family_share"] == pytest.approx(0.8)
    assert s.loc[1, "def_line"] == 4.0
    assert s.loc[1, "label"] == "2020/21"
    # club 2: 4-4-2 in four games, 4-2-3-1 in one
    assert s.loc[2, "main_family"] == "back4_2cf"


def test_club_without_a_last_completed_season_is_missing():
    rows = [_game(1, "ES1", 2019, "2019-09-01", 1, 2), _game(2, "ES1", 2019, "2020-05-01", 2, 1),
            _game(3, "ES1", 2020, "2020-09-01", 1, 3), _game(4, "ES1", 2020, "2021-05-01", 3, 1)]  # fmt: skip
    cg = _cg(rows)
    s = club_system(cg, league_seasons(cg), date(2021, 7, 1))
    # club 2 was relegated after 2019/20: its last covered season is not ES1's last completed season
    assert set(s["club_id"]) == {1, 3}


def test_formation_ties_go_to_the_most_recent():
    rows = [_game(1, "ES1", 2020, "2020-09-01", 1, 2, hf="3-5-2"), _game(2, "ES1", 2020, "2021-05-01", 1, 2, hf="4-4-2")]
    cg = _cg(rows)
    s = club_system(cg, league_seasons(cg), date(2021, 7, 1)).set_index("club_id")
    assert s.loc[1, "main_family"] == "back4_2cf"


def test_manager_continuity_and_new_manager_previous_family():
    rows = []
    # 2019/20: club 1 under Old (4-2-3-1); club 3 under New (3-5-2)
    for i in range(6):
        rows.append(_game(i, "ES1", 2019, f"2019-09-{10 + i}", 1, 3, hf="4-2-3-1", af="3-5-2", hm="Old", am="New"))
    # 2020/21: club 1 under Old for 5 games, then New takes over for the last 2; club 3 under Other
    for i in range(7):
        hm = "Old" if i < 5 else " new  "  # case and spacing differ; same person
        rows.append(_game(100 + i, "ES1", 2020, f"2020-10-{10 + i}", 1, 3, hf="4-2-3-1", hm=hm, am="Other"))
    cg = _cg(rows)
    ls = league_seasons(cg)
    m = manager_table(cg, ls, date(2021, 7, 1)).set_index("club_id")
    assert m.loc[1, "manager_main"] == "Old"
    assert m.loc[1, "continuity"] == 0.0 and bool(m.loc[1, "new_manager"])
    assert m.loc[1, "prev_club_id"] == 3 and m.loc[1, "prev_family"] == "back3_2cf"
    assert m.loc[1, "prev_games"] == 6 and m.loc[1, "new_manager_same_family"] == 0.0
    assert m.loc[3, "continuity"] == 1.0 and np.isnan(m.loc[3, "new_manager_same_family"])
    # as of a date inside 2020/21 before the change, Old is the manager and the last completed season is 2019/20
    m2 = manager_table(cg, ls, date(2020, 10, 15)).set_index("club_id")
    assert m2.loc[1, "manager_now"] == "Old" and m2.loc[1, "continuity"] == 1.0
    # a game on as_of itself is not read: on 2020-10-15 New's first game (2020-10-15) is excluded
    assert m2.loc[1, "manager_now_date"] == pd.Timestamp("2020-10-14")


def test_new_managers_previous_family_uses_all_his_games_there():
    """Review M5: his games at the previous club before as_of, not only his last season there."""
    rows = []
    for i in range(6):  # 2018/19 at club 3: a back three
        rows.append(_game(i, "ES1", 2018, f"2018-09-{10 + i}", 3, 4, hf="3-5-2", hm="New", am="X"))
    for i in range(2):  # 2019/20 at club 3: two games in a back four
        rows.append(_game(10 + i, "ES1", 2019, f"2019-09-{10 + i}", 3, 4, hf="4-4-2", hm="New", am="X"))
    for i in range(4):  # 2019/20 club 1 under Old, then 2020/21 New takes over club 1
        rows.append(_game(20 + i, "ES1", 2019, f"2020-03-{10 + i}", 1, 5, hf="4-2-3-1", hm="Old", am="Y"))
    rows.append(_game(30, "ES1", 2020, "2020-09-12", 1, 5, hf="4-2-3-1", hm="New", am="Y"))
    cg = _cg(rows)
    m = manager_table(cg, league_seasons(cg), date(2020, 10, 1)).set_index("club_id")
    assert m.loc[1, "prev_club_id"] == 3 and m.loc[1, "prev_games"] == 8
    assert m.loc[1, "prev_family"] == "back3_2cf"  # 6 of his 8 games there


def test_unknown_manager_gives_nan_continuity():
    rows = [_game(1, "ES1", 2019, "2019-09-01", 1, 2, hm=None), _game(2, "ES1", 2019, "2020-05-01", 2, 1, am=None)]
    cg = _cg(rows)
    m = manager_table(cg, league_seasons(cg), date(2020, 7, 1)).set_index("club_id")
    assert np.isnan(m.loc[1, "continuity"])
