"""Value, fit and beat-pool models: leakage, output contract, calibration and persistence.

All tests run on the pinned snapshot. The 2022 bundle is trained once per session.
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import numpy as np
import pandas as pd
import pytest

from backend.data.asof import candidate_pool
from backend.data.duck import TABLES, data_version_of, snapshot_db_path
from backend.data.schema import SCORED_COLUMNS
from backend.models.cohorts import GROWTH_HORIZON_DAYS, GROWTH_WINDOW_DAYS, build_cohort
from backend.models.score import ModelBundle, training_cohorts, train_models

from tests.models.conftest import TEST_AS_OF


def _pool(con, as_of=TEST_AS_OF, positions=("Left-Back",), hint="ES1"):
    return candidate_pool(con, as_of, list(positions), hint, 900)


def test_train_window_no_leak(con):
    train, cal = training_cohorts(con, TEST_AS_OF)
    assert len(train) > 10_000 and len(cal) > 2_000
    assert pd.to_datetime(train["as_of"]).max() <= pd.Timestamp(date(2019, 7, 1))
    assert set(pd.to_datetime(cal["as_of"]).dt.date) == {date(2020, 7, 1)}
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
    scored = bundle_2022.score(pool, TEST_AS_OF)
    assert list(scored.columns) == SCORED_COLUMNS
    assert len(scored) == len(pool)
    assert scored[["growth_q10", "growth_q50", "growth_q90"]].notna().all().all()
    assert (scored["growth_q10"] <= scored["growth_q50"]).all()
    assert (scored["growth_q50"] <= scored["growth_q90"]).all()
    assert np.allclose(scored["ev_eur"], scored["mv_eur"] * np.exp(scored["growth_q50"]))
    assert (scored["downside_eur"] >= 0).all()
    assert scored.attrs["data_version"] == data_version_of(con)


def test_coverage_reasonable(bundle_2022):
    assert 0.70 <= bundle_2022.coverage_80 <= 0.90


def test_probabilities_bounded(con, bundle_2022):
    scored = bundle_2022.score(_pool(con, positions=()), TEST_AS_OF)
    for col in ("p_fit", "p_beat_pool"):
        assert scored[col].notna().all()
        assert scored[col].between(0, 1).all()


def test_cohort_sizes(bundle_2022):
    sizes = bundle_2022.cohort_sizes
    assert sizes["train_rows"] > 10_000
    assert sizes["calibration_rows"] > 2_000
    assert sizes["calibration_growth_rows"] > 2_000
    assert set(sizes["per_cohort"]) >= {"2013-07-01", "2019-07-01", "2020-07-01"}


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
    assert c.loc[has, "y_beat"].notna().all()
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
        bundle_2022.score(pool, date(2021, 7, 1))


def test_p_fit_uses_target_league(con, bundle_2022):
    with_hint = bundle_2022.score(_pool(con, hint="ES1"), TEST_AS_OF).set_index("player_id")
    no_hint = bundle_2022.score(_pool(con, hint=None), TEST_AS_OF).set_index("player_id")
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
    pd.testing.assert_frame_equal(loaded.score(pool, TEST_AS_OF), bundle_2022.score(pool, TEST_AS_OF))
    assert loaded.coverage_80 == bundle_2022.coverage_80
    assert loaded.cohort_sizes == bundle_2022.cohort_sizes


def _poisoned(con, cutoff: date) -> duckdb.DuckDBPyConnection:
    """Same snapshot, but every row dated on or after `cutoff` in the dated football tables is rewritten."""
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
    }
    for t in TABLES + ["meta"]:
        if t in poison:
            col, repl = poison[t]
            p.execute(
                f"""
                create view {t} as
                select * from snap.{t} where {col} < date '{d}'
                union all
                select * replace ({repl}) from snap.{t} where {col} >= date '{d}'
                """
            )
        else:
            p.execute(f"create view {t} as select * from snap.{t}")
    return p


def test_poisoned_future_changes_nothing(con, bundle_2022):
    """Rewriting every row dated on or after test_as_of must leave the trained bundle's output unchanged."""
    poisoned = _poisoned(con, TEST_AS_OF)
    try:
        b = train_models(poisoned, TEST_AS_OF, cache=False)
    finally:
        poisoned.close()
    pool = _pool(con, positions=())
    pd.testing.assert_frame_equal(b.score(pool, TEST_AS_OF), bundle_2022.score(pool, TEST_AS_OF))
    assert b.coverage_80 == bundle_2022.coverage_80
    assert b.cohort_sizes == bundle_2022.cohort_sizes
