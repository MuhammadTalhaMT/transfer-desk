"""Value, fit and beat-pool models: leakage, output contract, calibration and persistence.

All tests run on the pinned snapshot. The 2022 bundle is trained once per session.
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import numpy as np
import pandas as pd
import pytest

from backend.data.adaptation import adaptation_table, shrunk_lookup
from backend.data.asof import candidate_pool
from backend.data.duck import EXTERNAL_TABLES, TABLES, data_version_of, snapshot_db_path
from backend.data.schema import CANDIDATE_COLUMNS, SCORED_COLUMNS
from backend.models.beat import beat_label
from backend.models.cohorts import GROWTH_HORIZON_DAYS, GROWTH_WINDOW_DAYS, build_cohort
from backend.models.fit import fit_rows
from backend.models.score import ModelBundle, training_cohorts, train_models

from tests.poison import POISON_OPEN, poisoned_view_sql
from tests.models.conftest import TEST_AS_OF


def _pool(con, as_of=TEST_AS_OF, positions=("Left-Back",), hint="ES1"):
    return candidate_pool(con, as_of, list(positions), hint, 900)


def _score(bundle, con, pool, as_of=TEST_AS_OF):
    return bundle.score(pool, as_of, con=con)


def test_train_window_no_leak(con):
    train, cal = training_cohorts(con, TEST_AS_OF)
    assert len(train) > 10_000 and len(cal) > 2_000
    # calibration sits 3 years back at 24 months (calibration_offset_years, 3a69e45), so its whole growth window
    # ends before the test date; training ends a year before that
    assert pd.to_datetime(train["as_of"]).max() <= pd.Timestamp(date(2018, 7, 1))
    assert set(pd.to_datetime(cal["as_of"]).dt.date) == {date(2019, 7, 1)}
    for df in (train, cal):
        assert pd.to_datetime(df["mv_24m_date"]).max() < pd.Timestamp(TEST_AS_OF)
        assert pd.to_datetime(df["fit_last_date"]).max() < pd.Timestamp(TEST_AS_OF)
        # every outcome is dated on or after its own cohort as_of, never before
        assert (pd.to_datetime(df["mv_24m_date"]).dropna() >= pd.to_datetime(df.loc[df["mv_24m_date"].notna(), "as_of"])).all()


def test_bundle_records_outcome_bound(bundle_2022):
    assert bundle_2022.test_as_of == TEST_AS_OF
    assert bundle_2022.outcome_max_date < TEST_AS_OF


def test_scored_columns(con, bundle_2022):
    pool = _pool(con)
    scored = _score(bundle_2022, con, pool)
    assert list(scored.columns) == SCORED_COLUMNS
    assert SCORED_COLUMNS[-1] == "p_left"  # same column order as before p_left joined the contract
    assert len(scored) == len(pool)
    assert scored[["growth_q10", "growth_q50", "growth_q90"]].notna().all().all()
    assert (scored["growth_q10"] <= scored["growth_q50"]).all()
    assert (scored["growth_q50"] <= scored["growth_q90"]).all()
    assert np.allclose(scored["ev_eur"], scored["mv_eur"] * np.exp(scored["growth_q50"]))
    assert (scored["downside_eur"] >= 0).all()
    assert scored.attrs["data_version"] == data_version_of(con)


def test_coverage_reasonable(bundle_2022):
    assert 0.70 <= bundle_2022.coverage_80 <= 0.90
    # out-of-fold CQR coverage is about 0.80 for any model, so also check what can fail: the raw
    # (pre-CQR) 10-90 interval is in a sane band, and q50 beats a constant forecast out of sample
    d = bundle_2022.diagnostics
    assert 0.55 <= d["coverage_80_raw"] <= 0.90
    assert d["pinball_q50_model"] < 0.95 * d["pinball_q50_constant"]
    assert abs(bundle_2022.cqr_offset) < 0.5


def test_probabilities_bounded(con, bundle_2022):
    scored = _score(bundle_2022, con, _pool(con, positions=()))
    for col in ("p_fit", "p_beat_pool", "p_left"):
        assert scored[col].notna().all()
        assert scored[col].between(0, 1).all()


def test_cohort_sizes(bundle_2022):
    sizes = bundle_2022.cohort_sizes
    assert sizes["train_rows"] > 10_000
    assert sizes["calibration_rows"] > 2_000
    assert sizes["calibration_growth_rows"] > 2_000
    assert set(sizes["per_cohort"]) >= {"2013-07-01", "2018-07-01", "2019-07-01"}
    # stayers whose label club plays no target-league game in season Y are not fit rows (cohorts.py)
    assert sizes["per_cohort"]["2018-07-01"]["fit_stayers_dropped_club_off_league"] == 368


def test_cohort_definitions(con):
    as_of = date(2018, 7, 1)
    c = build_cohort(con, as_of)
    assert len(c) > 3_000 and c["player_id"].is_unique
    lo = pd.Timestamp(as_of + timedelta(days=GROWTH_HORIZON_DAYS - GROWTH_WINDOW_DAYS))
    hi = pd.Timestamp(as_of + timedelta(days=GROWTH_HORIZON_DAYS + GROWTH_WINDOW_DAYS))
    has = c["y_growth"].notna()
    d = pd.to_datetime(c.loc[has, "mv_24m_date"])
    assert d.between(lo, hi).all()
    assert np.allclose(c.loc[has, "y_growth"], np.log(c.loc[has, "mv_24m"] / c.loc[has, "mv_eur"]))
    # unclipped cohort: every row is either valued in the window or left, never censored
    assert (has == ~c["y_left"]).all()
    assert not c["y_censored"].any()
    assert c["y_fit"].dropna().isin([0, 1]).all()
    # beat label: undefined for left players (their own outcome); about half of the rest beat the position median
    assert c.loc[c["y_left"], "y_beat"].isna().all()
    positioned = c["sub_position"].notna()
    assert c.loc[has & positioned, "y_beat"].notna().all()
    assert c.loc[~positioned, "y_beat"].isna().all()
    assert 0.4 < c.loc[has, "y_beat"].mean() < 0.6
    # a mover is a player whose target league differs from his as-of league; only movers carry a rate
    assert (c.loc[c["moved"], "fit_target"] != c.loc[c["moved"], "league_id"]).all()
    assert c.loc[~c["moved"], "adaptation_rate"].isna().all()


def test_clipped_cohort_censors_rather_than_leaves(con):
    as_of = date(2020, 7, 1)
    c = build_cohort(con, as_of, outcome_before=TEST_AS_OF)
    assert pd.to_datetime(c["mv_24m_date"]).max() < pd.Timestamp(TEST_AS_OF)
    assert not (c["y_censored"] & c["y_left"]).any()
    assert c.loc[c["y_censored"], "y_growth"].isna().all()
    assert c.loc[c["y_censored"], "y_beat"].isna().all()


def test_score_rejects_earlier_as_of(con, bundle_2022):
    pool = _pool(con, as_of=date(2021, 7, 1))
    with pytest.raises(ValueError, match="as_of"):
        bundle_2022.score(pool, date(2021, 7, 1), con=con)


def test_p_fit_uses_target_league(con, bundle_2022):
    with_hint = _score(bundle_2022, con, _pool(con, hint="ES1")).set_index("player_id")
    no_hint = _score(bundle_2022, con, _pool(con, hint=None)).set_index("player_id")
    movers = with_hint.index[with_hint["adaptation_rate"].notna()]
    assert len(movers) > 100
    diff = (with_hint.loc[movers, "p_fit"] - no_hint.loc[movers, "p_fit"]).abs()
    assert (diff > 1e-6).mean() > 0.5
    # value and beat models do not read the adaptation rate
    assert np.allclose(with_hint.loc[movers, "growth_q50"], no_hint.loc[movers, "growth_q50"])
    assert np.allclose(with_hint.loc[movers, "p_beat_pool"], no_hint.loc[movers, "p_beat_pool"])


def test_save_load_roundtrip(con, bundle_2022, tmp_path):
    path = tmp_path / "bundle.joblib"
    bundle_2022.save(path)
    loaded = ModelBundle.load(path)
    pool = _pool(con)
    pd.testing.assert_frame_equal(_score(loaded, con, pool), _score(bundle_2022, con, pool))
    assert loaded.coverage_80 == bundle_2022.coverage_80
    assert loaded.cohort_sizes == bundle_2022.cohort_sizes


def _poisoned(con, cutoff: date, mode: str = "rewrite") -> duckdb.DuckDBPyConnection:
    """Same snapshot, but every row dated on or after `cutoff` in the dated football tables is
    rewritten (`mode="rewrite"`, values change, rows and dates stay) or deleted (`mode="delete"`,
    a truncated copy of the snapshot, so leaks driven by row existence or dates also show)."""
    path = snapshot_db_path(data_version_of(con))
    p = duckdb.connect()
    p.execute(f"attach '{path}' as snap (read_only)")
    d = cutoff.isoformat()
    poison = {
        "player_valuations": ("date", "market_value_in_eur * 1000 + 1 as market_value_in_eur"),
        "appearances": ("date", "minutes_played * 0 + 90 as minutes_played, goals + 5 as goals"),
        "transfers": ("transfer_date", "transfer_fee * 1000 + 1e9 as transfer_fee, 418 as to_club_id"),
        "games": ("date", "'ES1' as competition_id"),
        "game_events": ("date", "'Substitutions' as type"),
        # external tables, so a model that reads them is covered too (wikidata_citizenship is undated)
        "ea_players": ("fifa_update_date", "overall * 0 + 99 as overall, value_eur * 1000 + 1 as value_eur"),
        "injuries": ("from_date", "days_missed + 1000 as days_missed, games_missed + 100 as games_missed"),
        "odds": ("date", "home_goals + 9 as home_goals, ps_close_home * 0 + 1.01 as ps_close_home"),
    }
    present = {r[0] for r in p.execute("select table_name from duckdb_tables() where database_name = 'snap'").fetchall()}
    for t in TABLES + [t for t in EXTERNAL_TABLES if t in present] + ["meta"]:
        # injuries still open on the cutoff are rewritten in both modes: their start was knowable, their end not
        p.execute(poisoned_view_sql(t, d, poison, POISON_OPEN, mode))
    return p


def test_poisoned_future_changes_nothing(con, bundle_2022):
    """Rewriting every row dated on or after test_as_of must leave the trained bundle's output unchanged."""
    poisoned = _poisoned(con, TEST_AS_OF)
    try:
        b = train_models(poisoned, TEST_AS_OF, cache=False)
    finally:
        poisoned.close()
    pool = _pool(con, positions=())
    pd.testing.assert_frame_equal(_score(b, con, pool), _score(bundle_2022, con, pool))
    assert b.coverage_80 == bundle_2022.coverage_80
    assert b.cohort_sizes == bundle_2022.cohort_sizes


def test_truncated_snapshot_changes_nothing(con, bundle_2022):
    """Deleting every row dated on or after test_as_of (not just rewriting it) leaves the bundle unchanged."""
    truncated = _poisoned(con, TEST_AS_OF, mode="delete")
    try:
        b = train_models(truncated, TEST_AS_OF, cache=False)
    finally:
        truncated.close()
    pool = _pool(con, positions=())
    pd.testing.assert_frame_equal(_score(b, con, pool), _score(bundle_2022, con, pool))
    assert b.coverage_80 == bundle_2022.coverage_80
    assert b.cohort_sizes == bundle_2022.cohort_sizes
    assert b.diagnostics["fit"] == bundle_2022.diagnostics["fit"]


COHORT_AS_OF = date(2018, 7, 1)


@pytest.fixture(scope="module")
def cohort_2018(con):
    return build_cohort(con, COHORT_AS_OF)


def test_cohort_rates_use_cohort_as_of(con, cohort_2018):
    """Every training mover's adaptation_rate is the table as of the cohort date, not a later one."""
    movers = cohort_2018[cohort_2018["moved"]]
    assert len(movers) > 100 and movers["adaptation_rate"].notna().all()
    tables = {lg: adaptation_table(con, lg, COHORT_AS_OF) for lg in movers["fit_target"].unique()}
    expected = [shrunk_lookup(*tables[t], s)[0] for t, s in zip(movers["fit_target"], movers["fit_source_league"])]
    assert np.allclose(movers["adaptation_rate"].to_numpy(), expected)


@pytest.mark.parametrize("mode", ["rewrite", "delete"])
def test_cohort_features_blind_to_own_future(con, cohort_2018, mode):
    """Poison a training cohort at its own as_of: features and movers' rates must not move.

    The test-date poison cannot see a leak between a cohort's as_of and the test date; this can.
    """
    poisoned = _poisoned(con, COHORT_AS_OF, mode=mode)
    try:
        p = build_cohort(poisoned, COHORT_AS_OF)
    finally:
        poisoned.close()
    feats = [c for c in CANDIDATE_COLUMNS if c not in ("adaptation_rate", "adaptation_n")]
    pd.testing.assert_frame_equal(p[feats], cohort_2018[feats])
    # who moved is an outcome and may differ; the rate of a move seen in both worlds may not
    key = ["player_id", "fit_target", "fit_source_league"]
    both = cohort_2018[cohort_2018["moved"]].merge(p[p["moved"]], on=key, suffixes=("", "_p"))
    if mode == "rewrite":
        assert len(both) > 20
    assert np.allclose(both["adaptation_rate"], both["adaptation_rate_p"])


def test_score_data_version_comes_from_the_pool(con, bundle_2022):
    pool = _pool(con)
    with pytest.raises(ValueError, match="data_version"):
        bundle_2022.score(pool, TEST_AS_OF)
    assert _score(bundle_2022, con, pool).attrs["data_version"] == data_version_of(con)
    newer = pool.copy()
    newer.attrs["data_version"] = "2026-09-01-newsnap"
    scored = bundle_2022.score(newer, TEST_AS_OF)
    assert scored.attrs["data_version"] == "2026-09-01-newsnap"
    assert scored.attrs["model_data_version"] == bundle_2022.data_version
    with pytest.raises(ValueError, match="conflicting"):
        bundle_2022.score(newer, TEST_AS_OF, con=con)


def test_beat_label_null_position_is_nan():
    df = pd.DataFrame(
        {
            "sub_position": ["Left-Back", "Left-Back", "Left-Back", None],
            "y_growth": [0.1, 0.2, 0.3, 0.5],
            "y_left": [False, False, False, False],
            "y_censored": [False, False, False, False],
        }
    )
    lab = beat_label(df)
    assert lab.tolist()[:3] == [0.0, 0.0, 1.0]
    assert np.isnan(lab.iloc[3])


def test_p_left_reported(bundle_2022):
    d = bundle_2022.diagnostics
    assert 0 < d["left"]["base_rate"] < 0.5
    for g in ("movers", "stayers", "all"):
        assert d["fit"][g]["n"] > 0 and 0 <= d["fit"][g]["ece"] <= 1


def _separable(n: int = 2000, seed: int = 0) -> tuple[pd.DataFrame, np.ndarray]:
    """A feature that separates the classes almost perfectly at both ends, so plain isotonic reaches 0 and 1."""
    rng = np.random.default_rng(seed)
    x = rng.uniform(-1, 1, n)
    y = (rng.uniform(0, 1, n) < np.clip(0.5 + x, 0, 1)).astype(float)
    return pd.DataFrame({"x": x}), y


def test_isotonic_output_bounded_by_end_decile_rates():
    from backend.models.fit import END_BINS, CalibratedHGB

    X, y = _separable()
    m = CalibratedHGB().fit(X, y)
    m.calibrate(X, y)
    assert m.iso.predict(m.raw(X)).max() == 1.0 and m.iso.predict(m.raw(X)).min() == 0.0  # the defect being bounded

    order = np.argsort(m.raw(X), kind="stable")
    k = len(y) // END_BINS
    bot, top = y[order[:k]], y[order[-k:]]
    lo, hi = (bot.sum() + 1) / (k + 2), (top.sum() + 1) / (k + 2)
    assert m.bounds == pytest.approx((lo, hi))

    p = m.predict_proba(X)
    assert p.min() == pytest.approx(lo) and p.max() == pytest.approx(hi)
    assert 0 < p.min() and p.max() < 1
    raw = m.raw(X)
    assert np.all(np.diff(p[np.argsort(raw, kind="stable")]) >= 0)  # still monotone in the raw score


def test_uncalibrated_classifier_is_unbounded():
    from backend.models.fit import CalibratedHGB

    X, y = _separable()
    m = CalibratedHGB().fit(X, y)
    assert m.bounds is None
    assert np.array_equal(m.predict_proba(X), np.clip(m.raw(X), 0, 1))


def test_calibrated_pickle_without_bounds_refuses():
    from backend.models.fit import CalibratedHGB

    X, y = _separable()
    m = CalibratedHGB().fit(X, y).calibrate(X, y)
    del m.__dict__["bounds"]
    with pytest.raises(RuntimeError, match="bounds"):
        m.predict_proba(X)


def test_calibrated_probabilities_never_certain(con, bundle_2022):
    """Radu Dragusin (centre-back, Serie A target pool, 1 July 2022) scored exactly 1.0 before the bound."""
    scored = _score(bundle_2022, con, _pool(con, positions=(), hint="IT1"))
    for col, model in (("p_beat_pool", bundle_2022.beat_model), ("p_left", bundle_2022.left_model)):
        lo, hi = model.bounds
        assert 0 < lo < hi < 1
        assert scored[col].gt(0).all() and scored[col].lt(1).all(), col
        assert scored[col].between(lo, hi).all(), col
    assert bundle_2022.fit_model.bounds is None  # p_fit stays raw
    drag = scored[scored["player_id"] == 568559]
    assert len(drag) == 1 and drag["p_beat_pool"].iloc[0] < 0.9


def test_fit_label_follows_the_club_he_played_for(con):
    """The fit label counts minutes for the club the move went to.

    Kovacic was on loan at Chelsea, back at Real Madrid on 1 July 2019 and bought by Chelsea that day. He
    is not a summer move (he already played there), but he is labelled at Chelsea, where he played, and
    carries the rate serving would give a LaLiga player asked about the Premier League. Tierney (Celtic to
    Arsenal, first league game on 27 October) is a transfer-row mover, labelled at Arsenal with a Scottish
    source league.
    """
    c = build_cohort(con, date(2019, 7, 1)).set_index("player_id")
    k = c.loc[51471]
    assert (k["club_id"], k["league_id"]) == (418, "ES1")
    assert (k["fit_club_id"], k["fit_target"], bool(k["moved"]), k["fit_source_league"]) == (631, "GB1", True, "ES1")
    table, p0 = adaptation_table(con, "GB1", date(2019, 7, 1))
    assert k["adaptation_rate"] == pytest.approx(shrunk_lookup(table, p0, "ES1")[0])
    assert k["y_fit"] == 1
    t = c.loc[300716]
    assert (t["fit_club_id"], t["fit_target"], t["fit_source_league"], bool(t["moved"])) == (11, "GB1", "SC1", True)
    assert t["y_fit"] == 1 and t["adaptation_rate"] > 0
    # every labelled row names the club whose minutes were counted
    assert (c["fit_club_id"].notna() | c["fit_target"].isna()).all()


def test_fit_label_is_unknown_when_a_stayers_club_leaves_the_league(con):
    """A stayer whose label club plays no target-league game in season Y has no fit label.

    Joe Allen played 36 Premier League games (3,142 minutes) for Stoke in 2017/18. Stoke were relegated
    in May 2018 and kept him, so on 1 July 2018 he is a stayer labelled at Stoke in GB1. Stoke play no
    GB1 game in 2018/19, so his zero minutes say nothing about whether he would play: y_fit is NaN, not 0.
    Stayers at clubs that stayed up keep a real label, 1 (Kane, Tottenham) or 0 (Alexis Sanchez,
    Manchester United, 877 minutes).
    """
    c = build_cohort(con, date(2018, 7, 1)).set_index("player_id")
    allen = c.loc[51452]
    assert (allen["fit_club_id"], allen["fit_target"], bool(allen["moved"])) == (512, "GB1", False)
    assert np.isnan(allen["y_fit"])
    assert bool(allen["fit_club_off_league"])
    kane, alexis = c.loc[132098], c.loc[40433]
    assert (kane["fit_club_id"], kane["fit_target"], bool(kane["moved"]), kane["y_fit"]) == (148, "GB1", False, 1.0)
    assert (alexis["fit_club_id"], alexis["fit_target"], bool(alexis["moved"]), alexis["y_fit"]) == (985, "GB1", False, 0.0)
    assert not c.loc[[132098, 40433], "fit_club_off_league"].any()
    # only stayers are flagged, and every flagged row is unlabelled, has 0 minutes and is not a fit row
    flagged = c["fit_club_off_league"]
    assert not (flagged & c["moved"]).any()
    assert c.loc[flagged, "y_fit"].isna().all()
    assert (c.loc[flagged, "fit_minutes"] == 0).all()
    assert not (fit_rows(c.reset_index()) & flagged.to_numpy()).any()
    # in the Premier League the flagged clubs are exactly the three relegated in May 2018: Stoke, West Brom, Swansea
    assert set(c.loc[flagged & (c["fit_target"] == "GB1"), "fit_club_id"].astype(int)) == {512, 984, 2288}


@pytest.mark.parametrize("mode", ["rewrite", "delete"])
def test_poisoned_cohort_pool_fits_its_own_fee_model(con, mode, monkeypatch):
    """Under the fee model, the cohort's pool (`build_cohort` prices through `candidate_pool`) on a
    poisoned connection runs its own fee model fit: its meta, and so its data_version, is the clean
    one, but it is not the snapshot's database file. The prices must not move."""
    from tests.data.test_fee_model import assert_fits_its_own

    poisoned = _poisoned(con, COHORT_AS_OF, mode=mode)
    try:
        assert data_version_of(poisoned) == data_version_of(con)
        clean, got = assert_fits_its_own(con, poisoned, COHORT_AS_OF,
                                         lambda c: candidate_pool(c, COHORT_AS_OF, ["Left-Back"], "ES1", 900), monkeypatch)
    finally:
        poisoned.close()
    pd.testing.assert_frame_equal(got, clean)
