"""In-house club Elo: as-of discipline, a skill check against naive baselines, and a cross-league check.

Every test runs on the pinned snapshot with the module defaults (K, home advantage, no-league gap).
"""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd
import pytest

from backend.data import elo

TOP5 = ["GB1", "ES1", "IT1", "L1", "FR1"]


@pytest.fixture(scope="module")
def ratings_2020(con):
    return elo.club_elo(con, date(2020, 7, 1))


def test_columns_and_types(ratings_2020):
    assert list(ratings_2020.columns) == ["club_id", "elo", "games"]
    assert ratings_2020["club_id"].is_unique
    assert ratings_2020["elo"].notna().all()
    assert (ratings_2020["games"] > 0).all()
    assert len(ratings_2020) > 500


def test_deterministic_for_fixed_as_of(con, ratings_2020):
    again = elo.club_elo(con, date(2020, 7, 1))
    pd.testing.assert_frame_equal(ratings_2020, again, check_exact=True)
    elo._clear_cache()
    fresh = elo.club_elo(con, date(2020, 7, 1))
    pd.testing.assert_frame_equal(ratings_2020, fresh, check_exact=True)


@pytest.mark.parametrize("as_of", [date(2016, 1, 2), date(2018, 7, 25)])
def test_slice_equals_a_run_on_only_earlier_rows(con, as_of):
    """The cached full history sliced at as_of matches a pass whose only input is rows dated before
    as_of: games and, since membership is built from the same stream, league rows too. 2016-01-02 has
    27 games (so side="left" vs "right" matters); 2018-07-25 is mid-window, with qualifiers played and
    some leagues a matchday or two into the new season."""
    sliced = elo.club_elo(con, as_of)
    truncated = elo.club_elo(con, as_of, use_cache=False)
    pd.testing.assert_frame_equal(sliced, truncated, check_exact=True)


def test_no_games_before_as_of_means_empty(con):
    out = elo.club_elo(con, date(2012, 7, 1))
    assert out.empty
    assert list(out.columns) == ["club_id", "elo", "games"]


def test_club_without_games_before_as_of_is_absent(con):
    # A club whose first rated game is well inside the history: absent on that day, present the day after.
    club_id, first = con.execute(
        """
        with g as (
            select date, home_club_id as club_id from games
            where competition_type is distinct from 'national_team_competition'
            union all
            select date, away_club_id from games
            where competition_type is distinct from 'national_team_competition'
        )
        select club_id, min(date) as first from g group by club_id
        having min(date) > date '2016-01-01' order by first, club_id limit 1
        """
    ).fetchone()
    on_day = elo.club_elo(con, first)
    assert club_id not in set(on_day["club_id"])
    day_after = elo.club_elo(con, first + pd.Timedelta(days=1))
    row = day_after.loc[day_after["club_id"] == club_id]
    assert len(row) == 1
    assert row["games"].iloc[0] >= 1


def test_elo_beats_home_always_wins_on_2016(con):
    """Calendar year 2016. The draw parameter is fitted on games before 2016; K and home advantage are in-sample."""
    hist = elo._elo_history(con)
    nu = elo._fit_draw(hist, date(2013, 7, 1), date(2016, 1, 1))
    start, end = date(2016, 1, 1), date(2017, 1, 1)
    elo_ll = elo._elo_log_loss(hist, start, end, nu)
    home_ll = elo._home_always_wins_log_loss(hist, start, end)
    base_ll = elo._base_rate_log_loss(hist, start, end, fit_start=date(2013, 7, 1))
    assert np.isfinite(elo_ll)
    assert elo_ll < home_ll
    assert elo_ll < base_ll


def test_top5_mean_exceeds_danish_mean_at_2020_07_01(con):
    by_league = elo.league_elo(con, date(2020, 7, 1)).set_index("competition_id")
    top5 = elo.club_elo(con, date(2020, 7, 1)).merge(
        elo._club_league(con, date(2020, 7, 1)), on="club_id"
    )
    top5_mean = top5.loc[top5["competition_id"].isin(TOP5), "elo"].mean()
    assert top5_mean > by_league.loc["DK1", "elo"]


@pytest.mark.parametrize("as_of", [date(2018, 7, 1), date(2020, 7, 1)])
def test_elo_rel_columns_on_the_snapshot(con, as_of):
    rel = elo.club_elo_rel(con, as_of)
    assert list(rel.columns) == ["club_id", "elo", "elo_rel", "games"]
    pd.testing.assert_frame_equal(rel[["club_id", "elo", "games"]], elo.club_elo(con, as_of), check_exact=True)
    covered = elo._club_league(con, as_of)
    covered = covered.loc[covered["competition_id"].isin(elo.COVERED_LEAGUES), "club_id"]
    assert len(covered) > 200
    assert rel["club_id"].isin(covered).sum() == len(covered)


def test_new_season_counts_only_from_three_quarters_of_its_clubs(con):
    """DK1's 2018 season began on 2018-07-13; on the 14th only a few clubs had played, so the league
    is still its 2017 season (14 clubs), the same set as on 1 July."""
    early = con.execute(
        """
        select count(distinct c) from (
            select home_club_id as c from games where competition_id = 'DK1' and season = 2018 and date < '2018-07-14'
            union all
            select away_club_id from games where competition_id = 'DK1' and season = 2018 and date < '2018-07-14'
        )
        """
    ).fetchone()[0]
    assert 0 < early < 0.75 * 14
    july1 = elo._club_league(con, date(2018, 7, 1))
    july14 = elo._club_league(con, date(2018, 7, 14))
    dk1 = sorted(july1.loc[july1["competition_id"] == "DK1", "club_id"])
    assert len(dk1) == 14
    assert sorted(july14.loc[july14["competition_id"] == "DK1", "club_id"]) == dk1


# A five-game snapshot small enough to compute by hand (K 20, home advantage 60, gap 300, league K 25).
TINY = elo.Params(k=20.0, home_adv=60.0, no_league_gap=300.0, k_league=25.0)


def _e(d: float) -> float:
    return 1.0 / (1.0 + 10.0 ** (-d / 400.0))


@pytest.fixture(scope="module")
def tiny():
    c = duckdb.connect(":memory:")
    c.execute(
        """
        create table games as select * from (values
            (1, date '2015-08-01', 2015, 'DK1', 'domestic_league', 1, 2, 1, 0),
            (2, date '2015-08-02', 2015, 'DKP', 'domestic_cup',    1, 5, 2, 0),
            (3, date '2015-08-03', 2015, 'DK1', 'domestic_league', 6, 2, 0, 1),
            (4, date '2015-08-04', 2015, 'SC1', 'domestic_league', 3, 4, 1, 1),
            (5, date '2015-08-05', 2015, 'CL',  'international_cup', 1, 3, 0, 1)
        ) t(game_id, date, season, competition_id, competition_type, home_club_id, away_club_id,
            home_club_goals, away_club_goals)
        """
    )
    c.execute(
        """
        create table competitions as select * from (values
            ('DK1', 'domestic_league', 'DK1'), ('SC1', 'domestic_league', 'SC1'),
            ('DKP', 'domestic_cup', 'DK1'), ('CL', 'international_cup', null)
        ) t(competition_id, type, domestic_league_code)
        """
    )
    c.execute("create table meta as select 'data_version' as key, 'tiny-hand-check' as value")
    yield c
    c.close()
    elo._clear_cache()


def _ratings(c, as_of) -> dict[int, float]:
    df = elo.club_elo(c, as_of, TINY)
    return dict(zip(df["club_id"], df["elo"]))


def test_update_rule_by_hand(tiny):
    # Game 1, DK1: club 1 (home) beats club 2. Both new; no rated club anywhere yet, so both start at 1500.
    g1 = _ratings(tiny, date(2015, 8, 2))
    step1 = 20 * (1 - _e(60))
    assert g1[1] == pytest.approx(1500 + step1, abs=1e-9)
    assert g1[2] == pytest.approx(1500 - step1, abs=1e-9)
    assert g1[1] + g1[2] == pytest.approx(3000, abs=1e-9)  # the club update is zero-sum

    # Game 2, Danish cup: club 5 has no league, so it enters 300 below the DK1 mean (1500); club 1 wins.
    r1, r2 = g1[1], g1[2]
    r5 = (r1 + r2) / 2 - 300
    assert r5 == pytest.approx(1200, abs=1e-9)
    step2 = 20 * (1 - _e(r1 + 60 - r5))
    r1, r5 = r1 + step2, r5 - step2
    g2 = _ratings(tiny, date(2015, 8, 3))
    assert g2[1] == pytest.approx(r1, abs=1e-9) and g2[5] == pytest.approx(r5, abs=1e-9)

    # Game 3, DK1: new club 6 enters at the DK1 mean of rated clubs 1 and 2 (not a flat 1500); it loses at home.
    r6 = (r1 + r2) / 2
    assert r6 != pytest.approx(1500, abs=1.0)
    step3 = 20 * (0 - _e(r6 + 60 - r2))
    r6, r2 = r6 + step3, r2 - step3
    g3 = _ratings(tiny, date(2015, 8, 4))
    assert g3[6] == pytest.approx(r6, abs=1e-9) and g3[2] == pytest.approx(r2, abs=1e-9)

    # Game 4, SC1: no SC1 club is rated, so club 3 enters at the mean of every rated league club
    # (1, 2, 6; club 5 has no league); club 4 then enters at the SC1 mean, club 3's rating. A draw.
    r3 = (r1 + r2 + r6) / 3
    r4 = r3
    step4 = 20 * (0.5 - _e(60))
    r3, r4 = r3 + step4, r4 - step4
    g4 = _ratings(tiny, date(2015, 8, 5))
    assert g4[3] == pytest.approx(r3, abs=1e-9) and g4[4] == pytest.approx(r4, abs=1e-9)

    # Game 5, Champions League: club 1 (DK1, home) loses to club 3 (SC1). Both clubs take the club
    # update, and every rated club of DK1 moves by +25(S - E), every rated club of SC1 by the opposite.
    surprise = 0 - _e(r1 + 60 - r3)
    g5 = _ratings(tiny, date(2015, 8, 6))
    assert g5[1] == pytest.approx(r1 + 20 * surprise + 25 * surprise, abs=1e-9)
    assert g5[3] == pytest.approx(r3 - 20 * surprise - 25 * surprise, abs=1e-9)
    assert g5[2] - g4[2] == pytest.approx(25 * surprise, abs=1e-9)
    assert g5[6] - g4[6] == pytest.approx(25 * surprise, abs=1e-9)
    assert g5[4] - g4[4] == pytest.approx(-25 * surprise, abs=1e-9)
    assert g5[5] == g4[5]  # no league, no coupling

    games = elo.club_elo(tiny, date(2015, 8, 6), TINY).set_index("club_id")["games"].to_dict()
    assert games == {1: 3, 2: 2, 3: 2, 4: 1, 5: 1, 6: 1}


def test_elo_rel_by_hand(tiny):
    """elo_rel subtracts the mean of the covered-league clubs (DK1: 1, 2, 6; SC1: 3, 4), not club 5."""
    r = _ratings(tiny, date(2015, 8, 6))
    ref = (r[1] + r[2] + r[6] + r[3] + r[4]) / 5
    rel = elo.club_elo_rel(tiny, date(2015, 8, 6), TINY).set_index("club_id")["elo_rel"]
    assert rel[5] == pytest.approx(r[5] - ref, abs=1e-9)
    assert rel[1] == pytest.approx(r[1] - ref, abs=1e-9)
