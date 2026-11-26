"""Sweep of the fixed numbers: the weight grid, the pool-threshold and horizon variants, sweep.json.

The window tests reuse the 2021 bundle the backtest tests train (first `LIMIT` sign_one questions,
no squad_fill), so they add a few seconds once it is cached.
"""

from __future__ import annotations

import json
import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from backend.agent.spec import Weights

from backend.backtest import run as bt_run
from backend.backtest import sweep as sw
from backend.backtest.run import WEIGHT_CELLS, cell_key, run_window, strategy_metrics, weight_grid_rates
from backend.config import settings
from backend.data.duck import open_duck
from backend.models.cohorts import (
    GROWTH_HORIZON_DAYS,
    _growth,
    build_cohort,
    cohort_cache_path,
    growth_window,
    horizon_days_of,
)
from backend.models.score import calibration_offset_years, cohort_dates

AS_OF = date(2021, 7, 1)
LIMIT = 8


@pytest.fixture(scope="module")
def con():
    c = open_duck()
    yield c
    c.close()


@pytest.fixture(scope="module")
def window(con):
    return run_window(con, AS_OF, limit=LIMIT, squad_limit=0)


@pytest.fixture(scope="module")
def window_450(con):
    return run_window(con, AS_OF, limit=LIMIT, squad_limit=0, agent_min_minutes=450)


def _same(a, b) -> bool:
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return a.shape == b.shape and bool(np.all((a == b) | (np.isnan(a) & np.isnan(b))))


# ---------------------------------------------------------------- weight grid


def test_grid_has_the_default_cell():
    assert (1.0, 0.5) in WEIGHT_CELLS and len(WEIGHT_CELLS) == 12
    assert cell_key(1.0, 0.5) == "w1_0.5" and cell_key(0, 0) == "w0_0"


def test_default_cell_is_the_agent(window):
    c = window.cases
    ok = c["status"] == "optimal"
    assert ok.any()
    d = cell_key(*sw.ADOPTED_WEIGHTS)  # the agent runs at the Weights() default
    assert (c.loc[ok, f"{d}_id"].astype(int) == c.loc[ok, "agent_id"].astype(int)).all()
    assert _same(c.loc[ok, f"{d}_beat"], c.loc[ok, "agent_beat"])
    row = next(r for r in window.weight_grid if (r["lam"], r["kappa"]) == sw.ADOPTED_WEIGHTS)
    m = strategy_metrics(c[ok], "agent")
    assert row["n"] == sw.beat_counts([window])["n"] == int(c.loc[ok, "agent_beat"].notna().sum())
    if row["n"]:
        assert math.isclose(row["beats"] / row["n"], m["beat_rate"], rel_tol=0, abs_tol=1e-12)
    pooled = weight_grid_rates([window, window])
    pd_row = next(r for r in pooled if (r["lam"], r["kappa"]) == sw.ADOPTED_WEIGHTS)
    assert pd_row["n"] == 2 * row["n"] and pd_row["beats"] == 2 * row["beats"]


def test_every_cell_scored_with_the_agent_rules(window):
    c = window.cases
    ok = c["status"] == "optimal"
    for lam, kappa in WEIGHT_CELLS:
        k = cell_key(lam, kappa)
        ids = c.loc[ok, f"{k}_id"].astype(int)
        # each pick's beat is the outcome table's label for that player, the rule the agent's pick gets
        for pid, b, aid, ab in zip(ids, c.loc[ok, f"{k}_beat"], c.loc[ok, "agent_id"], c.loc[ok, "agent_beat"]):
            if int(pid) == int(aid):
                assert _same([b], [ab])


def test_report_json_carries_the_weight_grid(window):
    from backend.backtest.report import weight_grid_block

    rep = bt_run.BacktestReport(windows=[window], data_version=window.data_version, seconds=0.0)
    block = weight_grid_block(rep)
    assert block["holdout_years"] == [2021] and block["tune_years"] == []
    assert len(block["holdout"]) == 12 and all(r["n"] == 0 for r in block["tune"])


# ---------------------------------------------------------------- min minutes


def test_min_minutes_variant_keeps_questions_and_benchmark(window, window_450):
    a, b = window.cases, window_450.cases
    for col in ["player_id", "budget_eur", "n_affordable", "status"]:
        assert list(a[col]) == list(b[col]), col
    # the benchmark is the 900-minute pool in both runs: the real signings score the same
    assert _same(a["actual_signing_beat"], b["actual_signing_beat"])
    assert window_450.season_median_log_growth == window.season_median_log_growth
    assert window_450.counts["pool_size"] == window.counts["pool_size"]
    assert window_450.counts["agent_pool_size"] > window.counts["agent_pool_size"] == window.counts["pool_size"]
    assert window_450.counts["agent_min_minutes"] == 450


def test_min_minutes_picks_outside_the_pool_are_valued(con, window_450):
    c = window_450.cases
    ok = c["status"] == "optimal"
    # every optimal pick has an outcome: valued (growth) or left, never missing from the outcome table
    assert c.loc[ok, "agent_left"].notna().all()
    from backend.data.asof import candidate_pool

    p900 = set(candidate_pool(con, AS_OF, [], None, 900)["player_id"].astype(int))
    p450 = candidate_pool(con, AS_OF, [], None, 450)
    for pid, club in zip(c.loc[ok, "agent_id"].astype(int), c.loc[ok, "to_club_id"].astype(int)):
        # never the buying club's own player, even one only the 450-minute pool holds
        assert pid not in set(p450.loc[p450["club_id"] == club, "player_id"].astype(int))
    outside = [pid for pid in c.loc[ok, "agent_id"].astype(int) if pid not in p900]
    if outside:
        assert c.loc[c["agent_id"].isin(outside), "agent_left"].notna().all()


# ---------------------------------------------------------------- horizon


def test_default_horizon_unchanged():
    as_of = date(2018, 7, 1)
    assert GROWTH_HORIZON_DAYS == 730 and horizon_days_of(24) == 730
    assert horizon_days_of(12) == 365 and horizon_days_of(36) == 1095
    lo, hi, clipped = growth_window(as_of, None)
    assert (lo, hi, clipped) == (as_of + timedelta(days=640), as_of + timedelta(days=821), False)
    assert growth_window(as_of, None, 365)[:2] == (as_of + timedelta(days=275), as_of + timedelta(days=456))
    # calibration offset: 2 years at 24 months and below, 3 at 36
    assert cohort_dates(date(2021, 7, 1)) == cohort_dates(date(2021, 7, 1), 730)
    assert cohort_dates(date(2021, 7, 1))[1] == date(2019, 7, 1)
    assert calibration_offset_years(365) == 2 and calibration_offset_years(1095) == 3
    train, cal = cohort_dates(date(2018, 7, 1), 1095)
    assert cal == date(2015, 7, 1) and train == [date(2013, 7, 1), date(2014, 7, 1)]


def test_growth_labels_identical_at_default(con):
    ids = con.execute(
        "select distinct player_id from player_valuations where date between '2018-01-01' and '2018-06-30' order by player_id limit 300"
    ).df()
    for as_of, before in [(date(2018, 7, 1), None), (date(2016, 7, 1), date(2018, 7, 1))]:
        a = _growth(con, ids, as_of, before)
        b = _growth(con, ids, as_of, before, 730)
        pd.testing.assert_frame_equal(a, b)
        d = pd.to_datetime(a["mv_24m_date"]).dropna()
        assert (d >= pd.Timestamp(as_of + timedelta(days=640))).all()
        assert (d < pd.Timestamp(before or as_of + timedelta(days=821))).all()
    g12 = _growth(con, ids, date(2018, 7, 1), None, 365)
    d12 = pd.to_datetime(g12["mv_24m_date"]).dropna()
    assert len(d12) and (d12 >= pd.Timestamp(date(2019, 4, 1))).all() and (d12 < pd.Timestamp(date(2019, 10, 1))).all()


def test_horizon_cohort_never_reads_past_the_test_date(con):
    # the 36-month calibration cohort of the 2018 window: outcomes strictly before 1 July 2018
    c = build_cohort(con, date(2015, 7, 1), outcome_before=date(2018, 7, 1), horizon_days=1095)
    d = pd.to_datetime(c["mv_24m_date"]).dropna()
    assert len(d) and d.max() < pd.Timestamp(date(2018, 7, 1))
    assert d.min() >= pd.Timestamp(date(2015, 7, 1) + timedelta(days=1005))


# ---------------------------------------------------------------- cache keys


def test_cache_keys_differ_by_parameter(con):
    d = date(2018, 7, 1)
    assert bt_run.bundle_path(con, d).name == "2018-07-01.joblib"
    assert bt_run.bundle_path(con, d, 730) == bt_run.bundle_path(con, d)
    assert len({bt_run.bundle_path(con, d, h) for h in (365, 730, 1095)}) == 3
    assert cohort_cache_path(con, d, None).name == "2018-07-01__open.parquet"
    assert len({cohort_cache_path(con, d, date(2020, 7, 1), h) for h in (365, 730, 1095)}) == 3
    paths = {sw.variant_checkpoint_path(con, d, min_minutes=m, horizon_months=h) for m in sw.MINUTES_GRID for h in sw.HORIZON_GRID}
    assert len(paths) == len(sw.MINUTES_GRID) * len(sw.HORIZON_GRID)
    default = bt_run.checkpoint_path(con, d)
    assert all(settings.state_dir / "backtest" not in p.parents for p in paths)
    assert sw.sweep_dir(con) not in default.parents
    # window checkpoints do not depend on sweep.py (a wording edit there must not orphan them)
    assert all(sw.sweep_dir(con) not in p.parents for p in paths)
    assert len({sw.part_path(con, "minutes", v) for v in sw.MINUTES_GRID}) == 4
    with pytest.raises(ValueError):
        sw.variant_window(con, 2018)  # the default comes from the backtest's checkpoints


# ---------------------------------------------------------------- sweep.json


def _fake_parts(w_best=(1.0, 0.5), m_best=900) -> dict:
    """The prior (1.0, 0.5) and the adopted cell both beat 0.80, so the rule keeps the prior (ties go to it)
    and the adopted cell agrees with the minutes and horizon default rows."""
    rows = []
    for lam, kappa in WEIGHT_CELLS:
        b = 0.80 if (lam, kappa) in {(1.0, 0.5), sw.ADOPTED_WEIGHTS} else 0.75
        if (lam, kappa) == w_best and w_best != (1.0, 0.5):
            b = 0.82
        rows.append({"lam": lam, "kappa": kappa, "tune_beat": b, "tune_n": 1400, "holdout_beat": 0.8, "holdout_n": 3018,
                     "tune_left": 100, "tune_picks": 1500, "holdout_left": 300, "holdout_picks": 3318})
    minutes = {}
    for v in sw.MINUTES_GRID:
        b = 0.80 if v == 900 else (0.81 if v == m_best else 0.7)
        minutes[v] = {"rows": [{"value": v, "tune_beat": b, "tune_n": 1400, "pool_size_mean": 4000.0, "answered": 1500, "questions": 1528}]}
    horizon = {v: {"rows": [{"value": v, "agent_beat": 0.80 if v == 24 else 0.7, "actual_beat": 0.7, "n": 1400}]} for v in sw.HORIZON_GRID}
    return {"weights": {"rows": rows}, "minutes": minutes, "horizon": horizon}


def test_sweep_json_schema():
    p = sw.assemble_payload(_fake_parts(), "2026-06-12-c629edba", generated="2026-11-25T00:00:00+00:00")
    assert list(p) == ["generated", "data_version", "tune_years", "holdout_years", "weights", "min_minutes", "horizon_months"]
    assert p["tune_years"] == [2018, 2019] and p["holdout_years"] == [2020, 2021, 2022, 2023]
    assert set(p["weights"]) == {"default", "chosen", "adopted", "rule", "grid"}
    assert p["weights"]["default"] == {"lam": 1.0, "kappa": 0.5} == p["weights"]["chosen"]
    assert p["weights"]["adopted"] == {"lam": Weights().lam, "kappa": Weights().kappa}
    assert len(p["weights"]["grid"]) == 12
    assert all(
        list(r) == ["lam", "kappa", "tune_beat", "tune_n", "holdout_beat", "holdout_n", "tune_left", "holdout_left"] for r in p["weights"]["grid"]
    )
    assert p["weights"]["rule"] == (
        "Among cells whose tune left share is no higher than the default's tune left share plus 2 percentage points, "
        "pick the highest pooled tune beat. Ties, and the case where no cell qualifies, go to the default; other ties go to grid order."
    )
    assert set(p["min_minutes"]) == {"default", "chosen", "rule", "grid"} and p["min_minutes"]["chosen"] == 900
    assert all(list(r) == ["value", "tune_beat", "tune_n", "pool_size_mean"] for r in p["min_minutes"]["grid"])
    assert set(p["horizon_months"]) == {"default", "role", "grid"} and p["horizon_months"]["default"] == 24
    assert all(list(r) == ["value", "agent_beat", "actual_beat", "n"] for r in p["horizon_months"]["grid"])
    assert [r["value"] for r in p["horizon_months"]["grid"]] == [12, 24, 36]
    json.dumps(p, allow_nan=False)
    text = sw.render_markdown(p, _fake_parts())
    assert "\u2014" not in text and "Leakage" in text


def test_rule_picks_the_best_and_ties_go_to_default():
    p = sw.assemble_payload(_fake_parts(w_best=(2.0, 0.0), m_best=1350), "dv")
    assert p["weights"]["chosen"] == {"lam": 2.0, "kappa": 0.0}
    assert p["min_minutes"]["chosen"] == 1350
    rows = [{"value": v, "tune_beat": 0.8} for v in (450, 900, 1350)]
    assert sw.choose(rows, "value", 900, "tune_beat") == 900
    assert sw.choose([{"value": 450, "tune_beat": 0.8}, {"value": 900, "tune_beat": float("nan")}], "value", 900, "tune_beat") == 450


def test_defaults_must_agree():
    parts = _fake_parts()
    parts["minutes"][900]["rows"][0]["tune_n"] = 1399
    with pytest.raises(ValueError, match="disagree"):
        sw.assemble_payload(parts, "dv")


def test_assemble_reports_missing_parts(con, tmp_path, monkeypatch):
    monkeypatch.setattr(sw, "sweep_dir", lambda con: tmp_path / "sweep")
    with pytest.raises(FileNotFoundError, match="--part weights"):
        sw.assemble(con, out_dir=tmp_path)
    parts = _fake_parts()
    sw._write_json(sw.part_path(con, "weights"), parts["weights"])
    for part in ("minutes", "horizon"):
        for v, body in parts[part].items():
            sw._write_json(sw.part_path(con, part, v), body)
    js, md = sw.assemble(con, out_dir=tmp_path)
    got = json.loads(js.read_text())
    assert got["weights"]["chosen"] == {"lam": 1.0, "kappa": 0.5} and md.exists()


def test_estimate_lists_every_part():
    est = sw.estimate_seconds()
    assert "weights" in est and all(f"minutes {v}" in est for v in sw.MINUTES_GRID) and all(f"horizon {v}" in est for v in sw.HORIZON_GRID)


def test_parts_to_assemble_on_real_windows(con, window, window_450, tmp_path, monkeypatch):
    """Every part runs on real (small) window results and assembles: the default rows of the three parts,
    computed by different paths (cell sums, agent_beat), agree."""
    import dataclasses

    def dated(w, y):
        return dataclasses.replace(w, as_of=date(y, 7, 1))

    monkeypatch.setattr(sw, "sweep_dir", lambda con: tmp_path / "sweep")
    monkeypatch.setattr(sw, "default_windows", lambda con, years, log=print: [dated(window, y) for y in years])
    monkeypatch.setattr(
        sw, "variant_window", lambda con, y, min_minutes=900, horizon_months=24, log=print, resume=True: dated(window_450 if min_minutes != 900 else window, y)
    )
    for part in sw.PARTS:
        sw.run_part(part, con=con, log=lambda *_: None)
    js, md = sw.assemble(con, out_dir=tmp_path, log=lambda *_: None)
    got = json.loads(js.read_text())
    d = next(r for r in got["weights"]["grid"] if (r["lam"], r["kappa"]) == sw.ADOPTED_WEIGHTS)
    m = next(r for r in got["min_minutes"]["grid"] if r["value"] == 900)
    h = next(r for r in got["horizon_months"]["grid"] if r["value"] == 24)
    assert d["tune_n"] == m["tune_n"] == h["n"] > 0
    assert d["tune_beat"] == m["tune_beat"] == h["agent_beat"]
    assert d["holdout_n"] == 2 * d["tune_n"]  # four holdout copies of the same window against two tune copies
    m450 = next(r for r in got["min_minutes"]["grid"] if r["value"] == 450)
    assert m450["pool_size_mean"] == window_450.counts["agent_pool_size"]
    text = md.read_text()
    assert "picks that left" in text and "\u2014" not in text


def _cells(**over) -> list[dict]:
    """Weight rows: every cell 0.75 beat, 100 of 1500 tune picks left; `over` maps (lam, kappa) to field overrides."""
    rows = []
    for lam, kappa in WEIGHT_CELLS:
        r = {"lam": lam, "kappa": kappa, "tune_beat": 0.80 if (lam, kappa) == (1.0, 0.5) else 0.75, "tune_left": 100, "tune_picks": 1500}
        rows.append(r | over.get(f"{lam:g}_{kappa:g}", {}))
    return rows


def test_weights_rule_caps_the_left_share():
    # default left share 100/1500 = 6.7%; the cap is 8.7%
    # a cell that wins on survivors only: higher beat but 40% of its picks left -> not chosen
    assert sw.choose_weights(_cells(**{"0_1": {"tune_beat": 0.95, "tune_left": 600}})) == (1.0, 0.5)
    # a better cell inside the cap (8.0% left) is chosen
    assert sw.choose_weights(_cells(**{"0.5_1": {"tune_beat": 0.86, "tune_left": 120}})) == (0.5, 1.0)
    # both: the survivor-only cell is skipped, the honest one wins
    rows = _cells(**{"0_1": {"tune_beat": 0.95, "tune_left": 600}, "0.5_1": {"tune_beat": 0.86, "tune_left": 120}})
    assert sw.choose_weights(rows) == (0.5, 1.0)
    # just over the cap (130/1500 = 8.67% is inside, 131/1500 = 8.73% is over)
    assert sw.choose_weights(_cells(**{"2_0": {"tune_beat": 0.9, "tune_left": 130}})) == (2.0, 0.0)
    assert sw.choose_weights(_cells(**{"2_0": {"tune_beat": 0.9, "tune_left": 131}})) == (1.0, 0.5)
    # a tie with the default goes to the default; a tie between two others goes to grid order
    assert sw.choose_weights(_cells(**{"2_0": {"tune_beat": 0.80}})) == (1.0, 0.5)
    assert sw.choose_weights(_cells(**{"2_1": {"tune_beat": 0.9}, "0.5_0": {"tune_beat": 0.9}})) == (0.5, 0.0)
    # no qualifying cell (the default has no picks) goes to the default
    assert sw.choose_weights(_cells(**{"1_0.5": {"tune_picks": 0, "tune_left": 0}, "2_0": {"tune_beat": 0.99}})) == (1.0, 0.5)
    # through assemble: the survivor-only winner is not chosen and the md names it as capped
    parts = _fake_parts()
    for r in parts["weights"]["rows"]:
        if (r["lam"], r["kappa"]) == (0.0, 1.0):
            r |= {"tune_beat": 0.95, "tune_left": 600}
    p = sw.assemble_payload(parts, "dv")
    assert p["weights"]["chosen"] == {"lam": 1.0, "kappa": 0.5}
    assert "Excluded by the left-share cap" in sw.render_markdown(p, parts)


def test_none_values_do_not_crash():
    parts = _fake_parts()
    for r in parts["weights"]["rows"]:
        if (r["lam"], r["kappa"]) == (2.0, 1.0):
            r |= {"tune_beat": None, "holdout_beat": None, "tune_n": 0}
    parts["minutes"][1800]["rows"][0] |= {"tune_beat": None, "pool_size_mean": None}
    parts["horizon"][36]["rows"][0] |= {"agent_beat": None, "actual_beat": None}
    p = sw.assemble_payload(parts, "dv")
    text = sw.render_markdown(p, parts)
    assert "n/a" in text and p["weights"]["chosen"] == {"lam": 1.0, "kappa": 0.5}
    # a default row with no labelled picks is a clear error, not a traceback
    for r in parts["weights"]["rows"]:
        if (r["lam"], r["kappa"]) == sw.ADOPTED_WEIGHTS:
            r["tune_beat"] = None
    with pytest.raises(ValueError, match="no labelled picks"):
        sw.assemble_payload(parts, "dv")


def test_adopted_weights_are_the_spec_default_and_the_md_says_so():
    """The backtest runs at Weights(); the sweep records the prior it was tuned from and whether the choice was adopted."""
    assert sw.ADOPTED_WEIGHTS == (Weights().lam, Weights().kappa) == (0.5, 0.5)
    assert sw.PRIOR_WEIGHTS == (1.0, 0.5)
    # the rule picks the adopted cell: the md says it is adopted and names the out-of-time caveat
    parts = _fake_parts(w_best=sw.ADOPTED_WEIGHTS)
    for r in parts["weights"]["rows"]:
        if (r["lam"], r["kappa"]) == sw.ADOPTED_WEIGHTS:
            r["tune_beat"] = 0.82
    for v in sw.MINUTES_GRID:
        if v == 900:
            parts["minutes"][v]["rows"][0]["tune_beat"] = 0.82
    parts["horizon"][24]["rows"][0]["agent_beat"] = 0.82
    p = sw.assemble_payload(parts, "dv")
    assert p["weights"]["chosen"] == p["weights"]["adopted"] == {"lam": 0.5, "kappa": 0.5}
    text = sw.render_markdown(p, parts)
    assert "Adopted: lam 0.5, kappa 0.5" in text and "2020 and 2021 are not" in text and "(prior)" in text
    # the rule keeps the prior: the md says the Spec default differs
    p = sw.assemble_payload(_fake_parts(), "dv")
    assert "Not adopted" in sw.render_markdown(p, _fake_parts())


@pytest.mark.parametrize("model", ["flat", "fee_model"])
def test_sweep_report_names_the_price_model(model, monkeypatch):
    from backend.backtest.report import price_definition
    from backend.data import price

    parts = _fake_parts()
    p = sw.assemble_payload(parts, "test-version", generated="2026-11-26")
    line = f'Price (`PRICE_MODEL = "{model}"`): {price_definition(model)}.'
    assert line in sw.render_markdown(p, parts, model)
    monkeypatch.setattr(price, "PRICE_MODEL", model)
    assert line in sw.render_markdown(p, parts)  # the default is the switch the parts were loaded under
