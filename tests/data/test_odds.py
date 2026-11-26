"""Odds-implied team strength: de-vig, the rating fit, the 365-day as-of window, the club-name map, and a
leak test on a poisoned snapshot."""

from __future__ import annotations

import math
from datetime import date, timedelta

import duckdb
import numpy as np
import pandas as pd
import pytest

from backend.data import elo, odds
from backend.data.duck import EXTERNAL_TABLES, TABLES, data_version_of, snapshot_db_path
from backend.data.football_data import ODDS_COLUMNS
from tests.data.test_asof import POISON
from tests.poison import POISON_OPEN, poisoned_view_sql

AS_OF = date(2019, 7, 1)


# --- de-vig and source order -------------------------------------------------------------------------------


def _row(**kw) -> dict:
    r = {c: None for c in ODDS_COLUMNS}
    r.update(kw)
    return r


def test_devig_is_proportional_and_sums_to_one():
    df = pd.DataFrame([_row(ps_close_home=2.0, ps_close_draw=3.5, ps_close_away=4.0)])
    out = odds.devig(df)
    inv = np.array([1 / 2.0, 1 / 3.5, 1 / 4.0])
    want = inv / inv.sum()
    assert out[["p_home", "p_draw", "p_away"]].to_numpy()[0] == pytest.approx(want)
    assert out["source"].iloc[0] == "ps_close"


def test_source_order_closing_first_then_market_closing_then_pre_closing():
    df = pd.DataFrame(
        [
            _row(ps_close_home=2.0, ps_close_draw=3.0, ps_close_away=4.0, avg_close_home=9.0, avg_close_draw=9.0,
                 avg_close_away=1.1, avg_home=1.1, avg_draw=9.0, avg_away=9.0),
            _row(ps_close_home=2.0, ps_close_draw=None, ps_close_away=4.0, avg_close_home=3.0, avg_close_draw=3.0,
                 avg_close_away=3.0, avg_home=1.1, avg_draw=9.0, avg_away=9.0),
            _row(avg_home=3.0, avg_draw=3.0, avg_away=3.0),
            _row(ps_close_home=1.0, ps_close_draw=3.0, ps_close_away=4.0),  # odds of 1.0 are not a price
            _row(),
        ]
    )  # fmt: skip
    out = odds.devig(df)
    assert out["source"].tolist()[:3] == ["ps_close", "avg_close", "avg_pre"]
    assert out["source"].iloc[3:].isna().all()
    assert out["p_home"].iloc[3:].isna().all()
    assert out["p_home"].iloc[0] == pytest.approx((1 / 2) / (1 / 2 + 1 / 3 + 1 / 4))
    assert out["p_home"].iloc[1] == pytest.approx(1 / 3)


# --- the rating fit on a synthetic league --------------------------------------------------------------------

TRUE = {101: 0.9, 102: 0.5, 103: 0.1, 104: -0.2, 105: -0.5, 106: -0.8}
TRUE_H = 0.35
NU = 0.8


def _davidson(rh: float, ra: float) -> tuple[float, float, float]:
    a, b = rh + TRUE_H, ra
    s = np.array([a, math.log(NU) + (a + b) / 2, b])
    e = np.exp(s - s.max())
    return tuple(e / e.sum())


def _synthetic_odds(as_of: date, margin: float = 1.05) -> list[dict]:
    """A double round robin of six clubs in the 300 days before as_of, priced from a Davidson model with a margin."""
    rows, day = [], as_of - timedelta(days=300)
    names = {c: f"Club {c}" for c in TRUE}
    for h in TRUE:
        for a in TRUE:
            if h == a:
                continue
            ph, pd_, pa = _davidson(TRUE[h], TRUE[a])
            rows.append(_row(competition_id="XX1", fd_div="X1", season=2018, date=day, home_team=names[h],
                             away_team=names[a], ps_close_home=1 / (ph * margin), ps_close_draw=1 / (pd_ * margin),
                             ps_close_away=1 / (pa * margin)))  # fmt: skip
            day += timedelta(days=9)
    return rows


SYN_MAP = pd.DataFrame(
    {
        "competition_id": "XX1",
        "fd_team": [f"Club {c}" for c in TRUE] + ["Stray"],
        "from_season": 2018,
        "to_season": 2018,
        "club_id": pd.array(list(TRUE) + [107], dtype="Int64"),
        "tm_name": [f"Club {c}" for c in TRUE] + ["Stray"],
        "matched_games": 30,
        "share": 1.0,
    }
)


def _con_with(rows: list[dict]) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    df = pd.DataFrame(rows, columns=ODDS_COLUMNS)
    df["date"] = pd.to_datetime(df["date"])
    c.register("src", df)
    c.execute("create table odds as select * replace (cast(date as date) as date) from src")
    return c


def test_fit_recovers_known_ratings_in_elo_points():
    as_of = date(2019, 7, 1)
    out = odds.odds_strength(_con_with(_synthetic_odds(as_of)), as_of, club_map=SYN_MAP)
    assert list(out.columns) == ["club_id", "implied_rating"]
    got = out.set_index("club_id")["implied_rating"]
    true = pd.Series(TRUE)
    want = (true - true.mean()) * 400 / math.log(10)
    pd.testing.assert_series_equal(got.sort_index(), want.sort_index(), check_names=False, check_index_type=False,
                                   atol=1e-6)  # fmt: skip
    assert got.mean() == pytest.approx(0, abs=1e-9)


def test_window_is_365_days_before_as_of_and_excludes_as_of():
    as_of = date(2019, 7, 1)
    base = odds.odds_strength(_con_with(_synthetic_odds(as_of)), as_of, club_map=SYN_MAP)
    noise = []
    for d in [as_of, as_of + timedelta(days=30), as_of - timedelta(days=366)]:
        for h, a in [(101, 106), (106, 101)]:
            noise.append(_row(competition_id="XX1", fd_div="X1", season=2018, date=d, home_team=f"Club {a}",
                              away_team=f"Club {h}", ps_close_home=1.01, ps_close_draw=30.0, ps_close_away=50.0))
    again = odds.odds_strength(_con_with(_synthetic_odds(as_of) + noise), as_of, club_map=SYN_MAP)
    pd.testing.assert_frame_equal(base, again)
    inside = [dict(r, date=as_of - timedelta(days=365)) for r in noise]
    moved = odds.odds_strength(_con_with(_synthetic_odds(as_of) + inside), as_of, club_map=SYN_MAP)
    assert not np.allclose(moved["implied_rating"], base["implied_rating"])


def test_club_with_few_matches_is_absent_and_does_not_set_the_mean():
    as_of = date(2019, 7, 1)
    rows = _synthetic_odds(as_of)
    rows.append(_row(competition_id="XX1", fd_div="X1", season=2018, date=as_of - timedelta(days=5),
                     home_team="Stray", away_team="Club 101", ps_close_home=9.0, ps_close_draw=5.0, ps_close_away=1.3))
    out = odds.odds_strength(_con_with(rows), as_of, club_map=SYN_MAP)
    assert 107 not in set(out["club_id"])
    assert out["implied_rating"].mean() == pytest.approx(0, abs=1e-9)


def test_no_odds_before_as_of_means_empty():
    out = odds.odds_strength(_con_with(_synthetic_odds(date(2019, 7, 1))), date(2018, 1, 1), club_map=SYN_MAP)
    assert out.empty and list(out.columns) == ["club_id", "implied_rating"]


def test_snapshot_without_odds_table_means_empty():
    """duck.py leaves `odds` out when a football-data file is missing or differs (meta.odds_status)."""
    c = duckdb.connect()
    out = odds.odds_strength(c, date(2019, 7, 1), club_map=SYN_MAP)
    assert out.empty and list(out.columns) == ["club_id", "implied_rating"]
    assert out.dtypes.tolist() == [np.dtype("int64"), np.dtype("float64")]
    assert odds.source_shares(c, date(2019, 7, 1)) == {"ps_close": 0.0, "avg_close": 0.0, "avg_pre": 0.0, "none": 0.0}


# --- the pinned snapshot -------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def strength(con):
    return odds.odds_strength(con, AS_OF)


def test_snapshot_ratings_shape_and_league_means(con, strength):
    assert list(strength.columns) == ["club_id", "implied_rating"]
    assert strength["club_id"].is_unique
    assert strength["implied_rating"].notna().all()
    lg = odds.club_leagues(con, AS_OF)
    m = strength.merge(lg, on="club_id", validate="one_to_one")
    assert len(m) == len(strength)
    assert set(m["competition_id"]) == set(odds.ODDS_LEAGUES)
    assert m.groupby("competition_id")["implied_rating"].mean().abs().max() < 1e-6
    assert m.groupby("competition_id").size().between(12, 24).all()  # Scotland 12, Denmark 14


@pytest.mark.parametrize("club_id,comp", [(281, "GB1"), (27, "L1"), (583, "FR1"), (506, "IT1")])
def test_champions_rate_top_of_their_league(con, strength, club_id, comp):
    m = strength.merge(odds.club_leagues(con, AS_OF), on="club_id")
    top = m[m["competition_id"] == comp].sort_values("implied_rating").iloc[-1]
    assert top["club_id"] == club_id


def test_agrees_with_elo_within_league(con, strength):
    """Two independent reads of club strength: the in-house Elo minus its league mean, and the odds rating."""
    e = elo.club_elo(con, AS_OF).merge(odds.club_leagues(con, AS_OF), on="club_id")
    e["elo_lg"] = e["elo"] - e.groupby("competition_id")["elo"].transform("mean")
    m = e.merge(strength, on="club_id")
    rho = m.groupby("competition_id")[["elo_lg", "implied_rating"]].apply(
        lambda g: g["elo_lg"].corr(g["implied_rating"], method="spearman")
    )
    assert rho.min() > 0.6 and rho.median() > 0.85


def test_source_shares_are_reported(con):
    s = odds.source_shares(con, AS_OF)
    assert set(s) == {"ps_close", "avg_close", "avg_pre", "none"}
    assert sum(s.values()) == pytest.approx(1.0)
    assert s["ps_close"] > 0.95


# --- leak test ------------------------------------------------------------------------------------------------

# The shared POISON rewrites ps_close_home only; this one rewrites every price column a fallback could read.
ODDS_POISON = dict(POISON)
ODDS_POISON["odds"] = (
    "date",
    "home_goals + 9 as home_goals, ps_close_home * 0 + 1.01 as ps_close_home, ps_close_away * 0 + 40 as ps_close_away, "
    "avg_close_home * 0 + 1.01 as avg_close_home, avg_close_away * 0 + 40 as avg_close_away, "
    "avg_home * 0 + 1.01 as avg_home, avg_away * 0 + 40 as avg_away",
)


def _poisoned(con, as_of: date) -> duckdb.DuckDBPyConnection:
    path = snapshot_db_path(data_version_of(con))
    p = duckdb.connect()
    p.execute(f"attach '{path}' as snap (read_only)")
    present = {r[0] for r in p.execute("select table_name from duckdb_tables() where database_name = 'snap'").fetchall()}
    for t in TABLES + [t for t in EXTERNAL_TABLES if t in present] + ["meta"]:
        p.execute(poisoned_view_sql(t, as_of.isoformat(), ODDS_POISON, POISON_OPEN))
    return p


@pytest.mark.parametrize("as_of", [date(2018, 7, 1), date(2021, 1, 15)])
def test_poisoned_future_odds_do_not_move_ratings(con, as_of):
    p = _poisoned(con, as_of)
    try:
        pd.testing.assert_frame_equal(odds.odds_strength(con, as_of), odds.odds_strength(p, as_of), check_exact=True)
        later = as_of + timedelta(days=120)  # the poison is visible to a later as_of, so the check has teeth
        assert not odds.odds_strength(con, later).equals(odds.odds_strength(p, later))
    finally:
        p.close()


@pytest.mark.parametrize("as_of", [date(2018, 7, 1), date(2019, 1, 15)])
def test_club_map_built_before_as_of_gives_the_same_ratings(con, as_of):
    """The committed map reads every season's games, which the poisoned connection cannot reach (it loads the
    CSV). A map built only from odds and games dated before as_of must give the same ratings. 15 January is
    where a play-off season borrowing a later season's club matters most (a promoted club's play-off and
    top-flight games share the window)."""
    p = duckdb.connect()
    p.execute(f"attach '{snapshot_db_path(data_version_of(con))}' as snap (read_only)")
    d = as_of.isoformat()
    p.execute(f"create view odds as select * from snap.odds where date < date '{d}'")
    p.execute(f"create view games as select * from snap.games where date < date '{d}'")
    p.execute("create view clubs as select * from snap.clubs")
    try:
        asof_map = odds.build_club_map(p)
    finally:
        p.close()
    pd.testing.assert_frame_equal(odds.odds_strength(con, as_of, club_map=asof_map), odds.odds_strength(con, as_of),
                                  check_exact=True)  # fmt: skip


# --- club-name map ---------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def club_map():
    return odds.load_club_map()


def test_committed_map_equals_a_rebuild_from_games(con, club_map):
    pd.testing.assert_frame_equal(club_map, odds.build_club_map(con))


def test_every_odds_team_season_resolves(con, club_map):
    ts = con.execute(
        "select distinct competition_id, season, t as fd_team from "
        "(select competition_id, season, home_team t from odds union all select competition_id, season, away_team from odds)"
    ).df()
    by_season = odds.club_map_by_season(club_map)
    m = ts.merge(by_season, on=["competition_id", "season", "fd_team"], how="left", indicator=True)
    assert (m["_merge"] == "both").all(), m[m["_merge"] != "both"]
    assert m.groupby(["competition_id", "season", "fd_team"]).size().max() == 1


def test_unmapped_names_have_no_game_in_the_snapshot(con, club_map):
    """A null club_id is allowed only for a team none of whose odds rows matches a snapshot game of that league
    on date (one day either way) and score: a lower-tier club seen only in relegation play-offs."""
    nulls = club_map[club_map["club_id"].isna()]
    assert len(nulls) <= 5
    for r in nulls.itertuples():
        (n,) = con.execute(
            """
            select count(*) from odds o join games g on g.competition_id = o.competition_id
              and g.home_club_goals = o.home_goals and g.away_club_goals = o.away_goals and abs(g.date - o.date) <= 1
            where o.competition_id = $c and (o.home_team = $t or o.away_team = $t)
            """,
            {"c": r.competition_id, "t": r.fd_team},
        ).fetchone()
        assert n == 0, r


def test_every_league_club_in_an_odds_season_is_mapped(con, club_map):
    """Covered clubs: every club with domestic league games in a league-season the odds table holds."""
    clubs = con.execute(
        """
        with o as (select distinct competition_id, season from odds)
        select distinct g.competition_id, g.season, c.club_id from games g join o using (competition_id, season),
          lateral (select unnest([g.home_club_id, g.away_club_id]) as club_id) c
        where g.competition_type = 'domestic_league'
        """
    ).df()
    mapped = odds.club_map_by_season(club_map).dropna(subset=["club_id"])
    m = clubs.merge(mapped, on=["competition_id", "season", "club_id"], how="left", indicator=True)
    assert (m["_merge"] == "both").all(), m[m["_merge"] != "both"]


def test_no_two_names_share_a_club_in_a_league_season(club_map):
    s = odds.club_map_by_season(club_map).dropna(subset=["club_id"])
    assert not s.duplicated(["competition_id", "season", "club_id"]).any()


def test_votes_are_clear(club_map):
    mapped = club_map.dropna(subset=["club_id"])
    assert (mapped["share"] >= 0.9).all()
    assert (mapped["matched_games"] >= 10).all()


def test_belenenses_follows_the_split(club_map):
    b = club_map[(club_map["competition_id"] == "PO1") & (club_map["fd_team"] == "Belenenses")]
    assert b.sort_values("from_season")["club_id"].tolist() == [68608, 2457]
