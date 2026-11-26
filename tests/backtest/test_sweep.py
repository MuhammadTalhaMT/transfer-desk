"""Sweep of the fixed numbers: the weight grid, the pool-threshold and horizon variants, sweep.json.

The window tests reuse the 2021 bundle the backtest tests train (first `LIMIT` sign_one questions,
no squad_fill), so they add a few seconds once it is cached.
"""

from __future__ import annotations

import dataclasses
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
    # calibration offset: whole years that put the calibration cohort's growth window
    # (ends at as_of + horizon + 91 days) before the test date; 2 at 12 months, 3 at 24, 4 at 36
    assert cohort_dates(date(2021, 7, 1)) == cohort_dates(date(2021, 7, 1), 730)
    assert cohort_dates(date(2021, 7, 1))[1] == date(2018, 7, 1)
    assert calibration_offset_years(365) == 2 and calibration_offset_years(730) == 3
    assert calibration_offset_years(1095) == 4
    train, cal = cohort_dates(date(2018, 7, 1))
    assert cal == date(2015, 7, 1) and train == [date(2013, 7, 1), date(2014, 7, 1)]
    for test in (date(2018, 7, 1), date(2021, 7, 1)):  # the window is complete before the test date
        _, cal = cohort_dates(test)
        assert growth_window(cal, None)[1] <= test
    with pytest.raises(ValueError):  # one training cohort only
        cohort_dates(date(2018, 7, 1), 1095)
    train, cal = cohort_dates(date(2019, 7, 1), 1095)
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
    got = json.loads(js.read_text(encoding="utf-8"))
    assert got["weights"]["chosen"] == {"lam": 1.0, "kappa": 0.5} and md.exists()


def test_estimate_lists_every_part():
    est = sw.estimate_seconds()
    assert "floor" in est
    assert "weights" in est and all(f"minutes {v}" in est for v in sw.MINUTES_GRID) and all(f"horizon {v}" in est for v in sw.HORIZON_GRID)


def synthetic_floor_outcomes(w, seed: int):
    """`w` with every outcome the floor part reads replaced by seeded draws, and every other floor or ratio outcome
    column dropped (so a read of one fails loudly). The decision-time columns stay real. The floor tests never run
    Step 0b or Step 1 on real outcomes: the 2021 window is a holdout year."""
    c = w.cases.copy()
    rng = np.random.default_rng(seed)
    n = len(c)
    prefixes = ["ratio", *(bt_run.floor_key(t) for t in bt_run.FLOOR_THETAS)]
    keep = {f"{p}_{x}" for p in prefixes for x in (*sw.FLOOR_EX_ANTE_CELL, "price_eur")}
    c = c.drop(columns=[col for col in c.columns if col.startswith(tuple(f"{p}_" for p in prefixes)) and col not in keep])
    for p in ["agent", *prefixes]:
        left = (rng.random(n) < 0.15).astype(float)
        c[f"{p}_left"] = left
        c[f"{p}_beat"] = np.where(left == 1, np.nan, (rng.random(n) < 0.6).astype(float))
        c[f"{p}_minutes_share"] = rng.random(n)
        c[f"{p}_value_created"] = rng.normal(0.0, 1e6, n)
    return dataclasses.replace(w, cases=c)


def _dated(w, y):
    return dataclasses.replace(w, as_of=date(y, 7, 1))


def _synthetic_tune_windows(window):
    return lambda con, years, log=print: [_dated(synthetic_floor_outcomes(window, seed=y), y) for y in years]


def test_parts_to_assemble_on_real_windows(con, window, window_450, tmp_path, monkeypatch):
    """Every part runs on real (small) window results and assembles: the default rows of the three parts,
    computed by different paths (cell sums, agent_beat), agree. The floor part runs on the same window's
    decision-time columns with synthetic outcomes (`synthetic_floor_outcomes`), never on 2021 outcomes."""

    def dated(w, y):
        return dataclasses.replace(w, as_of=date(y, 7, 1))

    monkeypatch.setattr(sw, "sweep_dir", lambda con: tmp_path / "sweep")
    monkeypatch.setattr(sw, "default_windows", lambda con, years, log=print: [dated(window, y) for y in years])
    monkeypatch.setattr(
        sw, "variant_window", lambda con, y, min_minutes=900, horizon_months=24, log=print, resume=True: dated(window_450 if min_minutes != 900 else window, y)
    )
    for part in sw.PARTS:
        if part != "floor":
            sw.run_part(part, con=con, log=lambda *_: None)
    monkeypatch.setattr(sw, "default_windows", _synthetic_tune_windows(window))
    sw.run_part("floor", con=con, log=lambda *_: None)
    assert sw.floor_step0_path(con).exists()
    js, md = sw.assemble(con, out_dir=tmp_path, log=lambda *_: None)
    got = json.loads(js.read_text(encoding="utf-8"))
    d = next(r for r in got["weights"]["grid"] if (r["lam"], r["kappa"]) == sw.ADOPTED_WEIGHTS)
    m = next(r for r in got["min_minutes"]["grid"] if r["value"] == 900)
    h = next(r for r in got["horizon_months"]["grid"] if r["value"] == 24)
    assert d["tune_n"] == m["tune_n"] == h["n"] > 0
    assert d["tune_beat"] == m["tune_beat"] == h["agent_beat"]
    assert d["holdout_n"] == 2 * d["tune_n"]  # four holdout copies of the same window against two tune copies
    m450 = next(r for r in got["min_minutes"]["grid"] if r["value"] == 450)
    assert m450["pool_size_mean"] == window_450.counts["agent_pool_size"]
    text = md.read_text(encoding="utf-8")
    assert "picks that left" in text and "\u2014" not in text
    # the floor part ran on the same windows: Step 0 fixed a primary theta, Step 1 tested it per tune year
    f = got["beat_floor"]
    assert f["primary_theta"] in (sw.FLOOR_PRIMARY, sw.FLOOR_FALLBACK)
    assert f["decision"] in sw.FLOOR_DECISION_TEXT and set(f["tests"]) == {f"{t:g}" for t in bt_run.FLOOR_THETAS}
    assert set(f["tests"][f"{f['primary_theta']:g}"]["by_year"]) == {"2018", "2019"}
    assert set(f["tests"][f"{f['primary_theta']:g}"]["guards"]) == {"2018", "2019"}
    assert "Guards, per tune year" in text and "pooled tune years" not in text
    assert "before any run" not in text and "dccde4f" in text
    assert "Beat-probability floor theta" in text and "Not run yet" not in text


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
    assert sw.ADOPTED_WEIGHTS == (Weights().lam, Weights().kappa) == (0.5, 0.0)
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
    assert p["weights"]["chosen"] == p["weights"]["adopted"] == {"lam": 0.5, "kappa": 0.0}
    text = sw.render_markdown(p, parts)
    assert "Adopted: lam 0.5, kappa 0" in text and "2020 and 2021 are not" in text and "(prior)" in text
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


# ---------------------------------------------------------------- beat floor (pre-registered test)

_OUTCOME_TOKENS = ("beat", "left", "value_created", "minutes_share", "growth", "regret", "player_id", "mv_24", "hit")


def test_floor_step0_reads_only_ex_ante_columns(window):
    df, _ = sw.st.sign_one_frame([window])
    ex = sw.floor_ex_ante_frame(df)
    cells = {f"{bt_run.floor_key(t)}_{x}" for t in bt_run.FLOOR_THETAS for x in sw.FLOOR_EX_ANTE_CELL}
    assert set(ex.columns) <= set(sw.FLOOR_EX_ANTE) | cells
    assert cells <= set(ex.columns)  # the backtest stored every theta's pick
    assert not [c for c in ex.columns if any(t in c for t in _OUTCOME_TOKENS)]
    # scrambling every outcome column changes nothing
    assert "agent_feasible" in ex.columns  # the comparator's feasible set, floor_picks at theta 0
    # scrambling every other column, numeric or not (object columns such as *_left included), changes nothing
    noisy = df.copy()
    rng = np.random.default_rng(0)
    scrambled = [c for c in noisy.columns if c not in ex.columns]
    for c in scrambled:
        vals = noisy[c].to_numpy(copy=True)
        noisy[c] = rng.permutation(vals) if len(set(map(repr, vals))) > 1 else np.full(len(vals), "scrambled", dtype=object)
    assert any(df[c].dtype == object for c in scrambled)
    assert sw.floor_step0(sw.floor_ex_ante_frame(noisy)) == sw.floor_step0(ex)
    s0 = sw.floor_step0(ex)
    assert [r["theta"] for r in s0["rows"]] == list(bt_run.FLOOR_THETAS)
    assert all(0 <= r["changed"] <= r["questions"] for r in s0["rows"])


def test_floor_primary_theta_rule():
    def s0(share):
        return {"rows": [{"theta": 0.8, "changed_share": 0.9}, {"theta": 0.9, "changed_share": share}]}

    assert sw.choose_primary_theta(s0(0.30)) == 0.90
    assert sw.choose_primary_theta(s0(0.45)) == 0.90
    assert sw.choose_primary_theta(s0(0.2999)) == 0.95
    assert sw.choose_primary_theta(s0(0.0)) == 0.95
    with pytest.raises(ValueError):
        sw.choose_primary_theta({"rows": [{"theta": 0.8, "changed_share": 0.5}]})


def _beat(diff, lo, hi):
    return {"metrics": {"beat_ll": {"diff": diff, "lo": lo, "hi": hi}}}


GUARDS_OK = {"left": True, "value_per_budget": True, "minutes_share": True}


def _per_year(**over) -> dict:
    """Guards per tune year, all holding unless `over` names a year's breach, e.g. y2019={"left": False}."""
    return {str(y): GUARDS_OK | over.get(f"y{y}", {}) for y in sw.TUNE}


def test_floor_decision_rule():
    up, up_wide, down = _beat(0.05, 0.01, 0.09), _beat(0.03, -0.01, 0.07), _beat(-0.02, -0.06, 0.02)
    ok = _per_year()
    assert sw.floor_decision({"2018": up, "2019": up}, ok) == "adopted"
    assert sw.floor_decision({"2018": up, "2019": up_wide}, ok) == "option"  # both points positive, one interval spans zero
    assert sw.floor_decision({"2018": up, "2019": down}, ok) == "not_adopted"
    assert sw.floor_decision({"2018": up, "2019": {"metrics": {}}}, ok) == "not_adopted"
    assert sw.floor_decision({"2018": up}, ok) == "not_adopted"  # a tune year with no comparison
    # review M7: only the option outcome talks of an option; not adopted says the floor stays off
    assert [k for k, v in sw.FLOOR_DECISION_TEXT.items() if "option" in v] == ["option"]
    assert "theta 0" in sw.FLOOR_DECISION_TEXT["not_adopted"]


@pytest.mark.parametrize("guard", sorted(GUARDS_OK))
@pytest.mark.parametrize("year", sw.TUNE)
def test_a_guard_breached_in_one_tune_year_only_blocks_adoption_and_the_option(guard, year):
    """Spec Addendum: every guard is read per tune year, and a breach in either year blocks adoption."""
    up, up_wide = _beat(0.05, 0.01, 0.09), _beat(0.03, -0.01, 0.07)
    g = _per_year(**{f"y{year}": {guard: False}})
    assert not sw.floor_guards_hold(g)
    assert sw.floor_decision({"2018": up, "2019": up}, g) == "not_adopted"
    assert sw.floor_decision({"2018": up, "2019": up_wide}, g) == "not_adopted"
    other = str(sw.TUNE[1] if year == sw.TUNE[0] else sw.TUNE[0])
    assert sw.floor_guards_hold({other: GUARDS_OK}) is False  # a missing year fails too


def _cmp(left_diff=0.0, vpb_hi=0.1, min_hi=0.1) -> dict:
    return {"metrics": {"left_share": {"diff": left_diff, "lo": -1, "hi": 1}, "value_per_budget": {"diff": 0, "lo": -1, "hi": vpb_hi},
                        "minutes_share": {"diff": 0, "lo": -1, "hi": min_hi}}}  # fmt: skip


def test_floor_guards_per_year():
    assert all(sw.floor_guards_year(_cmp(0.02)).values())  # exactly 2 points is inside
    assert sw.floor_guards_year(_cmp(0.0201))["left"] is False
    assert sw.floor_guards_year(_cmp(vpb_hi=-0.001))["value_per_budget"] is False  # interval entirely below zero
    assert sw.floor_guards_year(_cmp(min_hi=-0.001))["minutes_share"] is False
    assert sw.floor_guards_year(_cmp(min_hi=0.0))["minutes_share"] is True  # touching zero is not entirely below it
    assert not any(sw.floor_guards_year({"metrics": {}}).values())
    # the review's case: 2018 n 300 at +1.5 points, 2019 n 100 at +3.5 points pools to +2.0 points, inside the margin;
    # read per year, 2019 breaches it, so neither the default nor the option can follow
    g = sw.floor_guards({"2018": _cmp(0.015), "2019": _cmp(0.035)})
    assert math.isclose((300 * 0.015 + 100 * 0.035) / 400, 0.02)
    assert g["2018"]["left"] and not g["2019"]["left"] and not sw.floor_guards_hold(g)
    up = _beat(0.05, 0.01, 0.09)
    for name, bad in (("value_per_budget", _cmp(vpb_hi=-0.01)), ("minutes_share", _cmp(min_hi=-0.01))):
        for y, other in (("2018", "2019"), ("2019", "2018")):
            g = sw.floor_guards({"2018": _cmp(), "2019": _cmp()} | {y: bad})
            assert g[y][name] is False and all(g[other].values())
            assert sw.floor_decision({"2018": up, "2019": up}, g) == "not_adopted"
    assert not sw.floor_guards_hold(sw.floor_guards({"2018": _cmp()}))  # 2019 missing: its guards fail


def test_floor_comparator_is_pinned_to_the_default_weights(monkeypatch, con):
    """Step 1 compares with the agent's stored pick, made at Weights(); the rule names lam 0.5, kappa 0, theta 0."""
    assert sw.floor_comparator_weights() == (0.5, 0.0, 0.0)

    def no_windows(*a, **k):
        raise AssertionError("the comparator check must come before any window is loaded")

    monkeypatch.setattr(sw, "default_windows", no_windows)
    for w in (Weights(lam=1.0, kappa=0.0), Weights(lam=0.5, kappa=0.5), Weights(lam=0.5, kappa=0.0, theta=0.9)):
        monkeypatch.setattr(sw, "Weights", lambda w=w: w)
        with pytest.raises(RuntimeError, match="comparator"):
            sw.floor_comparator_weights()
        with pytest.raises(RuntimeError, match="comparator"):
            sw.floor_part(con, log=lambda *_: None)


def test_floor_part_writes_step0_before_any_outcome_is_read(con, window, tmp_path, monkeypatch):
    """Step 0 sees only whitelisted columns and is on disk before Step 0b or Step 1 runs; Step 1 takes the primary
    theta from that file. Outcomes are synthetic (the window is 2021, a holdout year)."""
    monkeypatch.setattr(sw, "sweep_dir", lambda con: tmp_path / "sweep")
    monkeypatch.setattr(sw, "default_windows", _synthetic_tune_windows(window))
    allowed = set(sw.FLOOR_EX_ANTE) | {f"{bt_run.floor_key(t)}_{x}" for t in bt_run.FLOOR_THETAS for x in sw.FLOOR_EX_ANTE_CELL}
    seen = {"step0": [], "later": []}
    real = {n: getattr(sw, n) for n in ("floor_step0_part", "floor_step0b", "floor_compare")}

    def step0(ex):
        assert not sw.floor_step0_path(con).exists()
        seen["step0"] += [set(f.columns) for f in ex.values()]
        return real["floor_step0_part"](ex)

    def later(name):
        def f(*a, **k):
            assert sw.floor_step0_path(con).exists(), name
            seen["later"].append(name)
            return real[name](*a, **k)

        return f

    monkeypatch.setattr(sw, "floor_step0_part", step0)
    monkeypatch.setattr(sw, "floor_step0b", later("floor_step0b"))
    monkeypatch.setattr(sw, "floor_compare", later("floor_compare"))
    out = sw.floor_part(con, log=lambda *_: None)
    assert len(seen["step0"]) == 2 and all(cols <= allowed for cols in seen["step0"])
    assert {"floor_step0b", "floor_compare"} <= set(seen["later"])
    on_disk = json.loads(sw.floor_step0_path(con).read_text(encoding="utf-8"))
    assert on_disk["primary_theta"] == out["primary_theta"] and on_disk["rule"] == sw.FLOOR_RULE
    assert on_disk["pooled"] == json.loads(json.dumps(out["step0"]["pooled"]))
    assert out["weights"] == {"lam": 0.5, "kappa": 0.0, "theta": 0.0}


def _floor_frame(n=60, seed=1):
    """Synthetic paired questions: the candidate at theta 0.9 beats more often and never leaves more."""
    rng = np.random.default_rng(seed)
    k = bt_run.floor_key(0.9)
    agent = rng.integers(1, 15, n).astype(float)
    cand = agent + 100.0 * rng.integers(0, 2, n)  # about half the picks change
    a_left = (rng.random(n) < 0.2).astype(float)
    c_left = np.where(cand == agent, a_left, (rng.random(n) < 0.1).astype(float))
    a_beat = np.where(a_left == 1, np.nan, (rng.random(n) < 0.5).astype(float))
    c_beat = np.where(cand == agent, a_beat, np.where(c_left == 1, np.nan, (rng.random(n) < 0.9).astype(float)))
    df = pd.DataFrame({
        "as_of": [date(2018, 7, 1)] * n, "player_id": 1000 + np.arange(n), "budget_eur": 1e7,
        "agent_id": agent, "agent_left": a_left, "agent_beat": a_beat, "agent_minutes_share": rng.random(n),
        "agent_value_created": rng.normal(0, 1e6, n), "agent_price_eur": 5e6,
        f"{k}_id": cand, f"{k}_left": c_left, f"{k}_beat": c_beat, f"{k}_minutes_share": rng.random(n),
        f"{k}_value_created": rng.normal(0, 1e6, n), f"{k}_price_eur": 5e6,
    })  # fmt: skip
    df.loc[cand == agent, [f"{k}_minutes_share", f"{k}_value_created"]] = df.loc[cand == agent, ["agent_minutes_share", "agent_value_created"]].to_numpy()
    return df, k


def test_floor_compare_is_paired_and_matches_hand_figures():
    df, k = _floor_frame()
    out = sw.floor_compare(df, 0.9)
    m = out["metrics"]
    a_ll = np.where(df["agent_left"] == 1, 0.0, df["agent_beat"])
    c_ll = np.where(df[f"{k}_left"] == 1, 0.0, df[f"{k}_beat"])
    assert math.isclose(m["beat_ll"]["diff"], c_ll.mean() - a_ll.mean())
    assert math.isclose(m["left_share"]["diff"], df[f"{k}_left"].mean() - df["agent_left"].mean())
    vc = lambda p: np.where(df[f"{p}_left"] == 1, -df[f"{p}_price_eur"], df[f"{p}_value_created"])  # noqa: E731
    assert math.isclose(m["value_per_budget"]["diff"], (vc(k).sum() - vc("agent").sum()) / df["budget_eur"].sum())
    assert m["beat_ll"]["lo"] <= m["beat_ll"]["diff"] <= m["beat_ll"]["hi"]
    assert out["n"] == len(df) and 0 < out["groups"] <= len(df)
    # same seed, same draws
    assert sw.floor_compare(df, 0.9) == out
    # a question with no candidate pick drops out of the pair
    df2 = df.copy()
    df2.loc[0, f"{k}_id"] = np.nan
    assert sw.floor_compare(df2, 0.9)["n"] == len(df) - 1


def test_floor_section_says_how_to_run_when_missing():
    text = "\n".join(sw.render_floor(None))
    assert "uv run tda sweep --part floor" in text
    p = sw.assemble_payload(_fake_parts(), "dv")
    assert "beat_floor" not in p
    assert "Not run yet" in sw.render_markdown(p, _fake_parts())


def test_earliest_model_date_matches_the_cohorts():
    from backend.mcp_server.server import MIN_MODEL_DATE

    cohort_dates(MIN_MODEL_DATE)  # two training cohorts
    with pytest.raises(ValueError):
        cohort_dates(date(MIN_MODEL_DATE.year, MIN_MODEL_DATE.month - 1, 1))
