"""Per-90 profiles, level removal, readiness (as-of), role templates with leave-one-out, team pass rates."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.data.tactics.style import (
    PROFILE,
    VECTOR,
    cosine,
    season_profiles,
    season_ready,
    standardise,
    team_pass_rates,
    templates,
)


def _e(pid, minutes, position="Midfielder", league=39, season=2017, team=1, **stats):
    base = dict(passes=40.0 * minutes / 90, key_passes=1.0 * minutes / 90, tackles=2.0 * minutes / 90,
                interceptions=1.0 * minutes / 90, duels=10.0 * minutes / 90, duels_won=5.0 * minutes / 90,
                dribbles=2.0 * minutes / 90, dribbles_won=1.0 * minutes / 90)  # fmt: skip
    base.update(stats)
    return dict(api_player_id=pid, api_league_id=league, api_season=season, team_id=team, minutes=float(minutes),
                position=position, **base)


READY = pd.DataFrame([dict(api_league_id=39, api_season=2017, ready=pd.Timestamp("2018-05-13"))])


def test_per90_rates_null_handling_and_minimum_minutes():
    ent = pd.DataFrame([
        _e(1, 1800),
        _e(2, 600, team=1), _e(2, 600, team=2, passes=np.nan),  # passes recorded on 600 minutes only
        _e(3, 800),                                              # under 900 minutes: no profile
        _e(4, 1800, position="Goalkeeper"),                      # goalkeepers: no profile
    ])  # fmt: skip
    p = season_profiles(ent, READY).set_index("api_player_id")
    assert set(p.index) == {1, 2}
    assert p.loc[1, "passes_p90"] == pytest.approx(40.0)
    assert p.loc[1, "duels_won_share"] == pytest.approx(0.5) and p.loc[1, "dribble_success_share"] == pytest.approx(0.5)
    assert p.loc[2, "minutes"] == 1200
    assert np.isnan(p.loc[2, "passes_p90"])  # 600 recorded minutes < 900
    assert p.loc[2, "tackles_p90"] == pytest.approx(2.0)
    assert p.loc[1, "ready"] == pd.Timestamp("2018-05-13")


def test_unknown_league_season_is_ready_on_1_july_next_year():
    ent = pd.DataFrame([_e(1, 1800, league=999, season=2018)])
    p = season_profiles(ent, READY)
    assert p["ready"].iloc[0] == pd.Timestamp("2019-06-30")
    assert standardise(p, date(2019, 6, 30)).empty
    assert len(standardise(p, date(2019, 7, 1))) == 1


def _ls(comp, season, first, last):
    return dict(competition_id=comp, season=season, first_date=pd.Timestamp(first), last_date=pd.Timestamp(last))


def test_season_ready_is_the_later_of_the_last_game_and_the_season_end():
    """Review I4: Transfermarkt stops at the regular season in split leagues, API totals include the play-offs."""
    keys = pd.DataFrame([dict(api_league_id=119, api_season=2019, competition_id="DK1", season=2019),
                         dict(api_league_id=119, api_season=2017, competition_id="DK1", season=2017),
                         dict(api_league_id=39, api_season=2019, competition_id="GB1", season=2019),
                         dict(api_league_id=71, api_season=2018, competition_id="BRA1", season=2017)])  # fmt: skip
    ls = pd.DataFrame([_ls("DK1", 2019, "2019-07-12", "2020-06-07"),  # regular season only; play-offs to late July
                       _ls("DK1", 2017, "2017-07-14", "2018-03-18"),
                       _ls("GB1", 2019, "2019-08-09", "2020-07-26"),  # last game after the floor
                       _ls("BRA1", 2017, "2018-04-14", "2018-12-02")])  # calendar-year season  # fmt: skip
    seasons = pd.DataFrame(dict(api_league_id=[119, 119, 39, 71, 999], api_season=[2019, 2017, 2019, 2018, 2018]))
    r = season_ready(seasons, keys, ls).set_index(["api_league_id", "api_season"])["ready"]
    assert r[(119, 2019)] == pd.Timestamp("2020-06-30")  # not 7 June: the split rounds count
    assert r[(119, 2017)] == pd.Timestamp("2018-06-30")
    assert r[(39, 2019)] == pd.Timestamp("2020-07-26")
    assert r[(71, 2018)] == pd.Timestamp("2018-12-31")  # calendar-year: usable from 1 January
    assert r[(999, 2018)] == pd.Timestamp("2019-06-30")  # no Transfermarkt games
    # a profile from a split league-season is not usable on 8 June 2020, before its play-offs end
    p = season_profiles(pd.DataFrame([_e(1, 1800, league=119, season=2019)]), season_ready(seasons, keys, ls))
    assert standardise(p, date(2020, 6, 8)).empty and len(standardise(p, date(2020, 7, 1))) == 1


def test_missing_components_stay_missing_and_the_cosine_uses_shared_ones():
    """Review M6: no fill; the cosine is over the values present in both, and needs four."""
    a = np.array([1.0, -1.0, 0.5, -0.5, np.nan, np.nan, 2.0, -1.5])
    b = np.array([2.0, -2.0, 1.0, -1.0, 7.0, np.nan, np.nan, np.nan])
    assert cosine(a, b)[0] == pytest.approx(1.0)  # the four shared values have the same shape
    c = np.array([1.0, np.nan, np.nan, np.nan, 3.0, np.nan, 2.0, 5.0])
    assert np.isnan(cosine(c, b)[0])  # two shared values
    rows = [_e(i, 1800) for i in range(10, 16)]
    rows.append(_e(1, 1800, passes=np.nan, key_passes=np.nan))  # six values
    s = standardise(season_profiles(pd.DataFrame(rows), READY), date(2018, 7, 1)).set_index("api_player_id")
    assert s.loc[1, "has_profile"] and s.loc[1, VECTOR].isna().sum() == 2
    assert np.nansum(s.loc[1, VECTOR].to_numpy()) == pytest.approx(0.0)  # own mean over present values


def test_level_removal_same_shape_scores_one():
    """Two players with the same shape at different levels get the same vector; a different shape does not."""
    rows = [_e(i, 1800) for i in range(10, 20)]  # a population around the base profile
    rng = np.random.default_rng(0)
    for r in rows:
        for c in ["passes", "tackles", "key_passes", "interceptions", "duels", "dribbles"]:
            r[c] *= float(rng.uniform(0.6, 1.4))
    rows.append(_e(1, 1800, passes=60.0 * 20, tackles=1.0 * 20))      # passer
    rows.append(_e(2, 1800, passes=60.0 * 20 * 1.0, tackles=1.0 * 20))  # same shape
    rows.append(_e(3, 1800, passes=20.0 * 20, tackles=4.0 * 20))      # opposite shape
    s = standardise(season_profiles(pd.DataFrame(rows), READY), date(2018, 7, 1)).set_index("api_player_id")
    v = s[VECTOR]
    assert np.allclose(v.loc[1].to_numpy().sum(), 0.0)  # own mean removed
    assert cosine(v.loc[1].to_numpy(), v.loc[2].to_numpy())[0] == pytest.approx(1.0)
    assert cosine(v.loc[1].to_numpy(), v.loc[3].to_numpy())[0] < 0


def test_profile_is_not_used_before_its_season_is_completed():
    p = season_profiles(pd.DataFrame([_e(1, 1800), _e(2, 1800)]), READY)
    assert standardise(p, date(2018, 5, 13)).empty  # last game on as_of itself: not completed
    assert len(standardise(p, date(2018, 5, 14))) == 2


def test_missing_values_and_nan_propagation():
    rows = [_e(i, 1800) for i in range(10, 15)]
    rows.append(_e(1, 1800, passes=np.nan, key_passes=np.nan, tackles=np.nan, interceptions=np.nan,
                   duels=np.nan, duels_won=np.nan))  # only dribbles left: 2 values < 4
    s = standardise(season_profiles(pd.DataFrame(rows), READY), date(2018, 7, 1)).set_index("api_player_id")
    assert s.loc[1, VECTOR].isna().all()
    assert np.isnan(cosine(s.loc[1, VECTOR].to_numpy(), s.loc[10, VECTOR].to_numpy())[0])
    assert np.isnan(cosine(np.zeros(len(VECTOR)), np.ones(len(VECTOR)))[0])


def _vec(pid, *vals):
    v = np.zeros(len(VECTOR))
    v[: len(vals)] = vals
    return dict(player_id=pid, **dict(zip(VECTOR, v)))


def _start(pid, club, minutes, family="back4_1cf", position="Left-Back", game=1):
    return dict(player_id=pid, club_id=club, competition_id="ES1", season=2017, position=position,
                family=family, minutes=minutes, game_id=game)  # fmt: skip


def test_templates_weighting_leave_one_out_and_league_fallback():
    starts = pd.DataFrame([
        _start(1, 100, 900), _start(1, 100, 900, game=2),  # 1,800 minutes
        _start(2, 100, 600),
        _start(3, 200, 1000, family="back3_2cf"),
        _start(4, 300, 2000), _start(5, 300, 500, family="back3_2cf"),
    ])  # fmt: skip
    vec = pd.DataFrame([_vec(1, 1.0, 0.0), _vec(2, 0.0, 1.0), _vec(3, -1.0, 0.0), _vec(4, 0.5, 0.5), _vec(5, 9.0, 9.0)])
    tg = pd.DataFrame([
        dict(player_id=9, club_id=100, competition_id="ES1", season=2017, position="Left-Back", main_family="back4_1cf"),
        dict(player_id=1, club_id=100, competition_id="ES1", season=2017, position="Left-Back", main_family="back4_1cf"),
        dict(player_id=9, club_id=200, competition_id="ES1", season=2017, position="Left-Back", main_family="back3_2cf"),
        dict(player_id=9, club_id=200, competition_id="ES1", season=2017, position="Left-Back", main_family="back5_1cf"),
    ], index=[10, 11, 12, 13])  # fmt: skip
    t = templates(tg, pd.DataFrame(starts), vec)
    assert list(t.index) == [10, 11, 12, 13]
    # club 100: (1800 * [1, 0] + 600 * [0, 1]) / 2400
    assert t.loc[10, VECTOR[0]] == pytest.approx(0.75) and t.loc[10, VECTOR[1]] == pytest.approx(0.25)
    assert t.loc[10, "template_source"] == "club" and t.loc[10, "template_minutes"] == 2400
    # player 1 is left out of his own club's template: 600 minutes remain, so the league template is used
    # (back4_1cf starts in ES1 2017 without him: player 2 at 600 and player 4 at 2000)
    assert t.loc[11, "template_source"] == "league"
    assert t.loc[11, VECTOR[0]] == pytest.approx(1000 / 2600) and t.loc[11, VECTOR[1]] == pytest.approx(1600 / 2600)
    assert t.loc[12, "template_source"] == "club" and t.loc[12, VECTOR[0]] == pytest.approx(-1.0)
    # club 200 has 1,000 minutes, so its club template is used whatever the family; a family with no starts
    # and a club under 900 minutes gives NaN
    assert t.loc[13, "template_source"] == "club"
    tg2 = tg.iloc[[3]].assign(club_id=999)
    t2 = templates(tg2, pd.DataFrame(starts), vec)
    assert t2["template_source"].iloc[0] is None and t2[VECTOR].isna().all(axis=None)


def test_template_values_are_weighted_over_the_players_who_have_them():
    starts = pd.DataFrame([_start(1, 100, 1800), _start(2, 100, 600)])
    v2 = _vec(2, 0.0, 1.0)
    v2[VECTOR[0]] = np.nan  # player 2 has no first value
    vec = pd.DataFrame([_vec(1, 1.0, 0.0), v2])
    tg = pd.DataFrame([dict(player_id=9, club_id=100, competition_id="ES1", season=2017, position="Left-Back",
                            main_family="back4_1cf")])  # fmt: skip
    t = templates(tg, starts, vec)
    assert t[VECTOR[0]].iloc[0] == pytest.approx(1.0)  # player 1 only
    assert t[VECTOR[1]].iloc[0] == pytest.approx(600 / 2400)


def test_team_pass_rate_relative_to_league_and_coverage():
    ent = pd.DataFrame([
        _e(1, 20000, team=1, passes=20000 * 400 / 990), _e(2, 20000, team=2, passes=20000 * 600 / 990),
        _e(3, 20000, team=3, passes=np.nan),                            # no passes recorded: no rate
        _e(4, 12000, team=4, passes=12000 * 500 / 990), _e(5, 13000, team=4, passes=np.nan),  # under half
    ])  # fmt: skip
    t = team_pass_rates(ent).set_index("team_id")
    assert t.loc[1, "team_pass_rate"] == pytest.approx(400) and t.loc[2, "team_pass_rate"] == pytest.approx(600)
    assert t.loc[1, "team_pass_rel"] == pytest.approx(0.8) and t.loc[2, "team_pass_rel"] == pytest.approx(1.2)
    assert np.isnan(t.loc[3, "team_pass_rel"]) and np.isnan(t.loc[4, "team_pass_rel"])


def test_profile_columns_are_the_designs_eight():
    assert len(PROFILE) == 8 and "pass_accuracy" not in " ".join(PROFILE)
