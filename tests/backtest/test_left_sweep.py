"""The pre-registered price_left test (sweep part "left") and the backtest's price_left cell.

Design: docs/superpowers/specs/2026-11-26-left-and-calibration-design.md (Change 2). Every Step 0 and Step 1 test
here runs on synthetic frames dated 2018 and 2019 (`_left_frame`); no real outcome of the price_left cell is read
on any window. The real-window check of the stored cell is `tests/backtest/test_backtest.py`
(`test_backtest_stores_the_left_cell`), on decision-time columns and column names only.
"""

from __future__ import annotations

import json
import math
from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from backend.agent.spec import Weights
from backend.backtest import run as bt_run
from backend.backtest import sweep as sw
from backend.backtest.run import LEFT_KEY

K = LEFT_KEY


def _left_frame(year: int, n: int = 80, seed: int = 1, gain: float = 0.3) -> pd.DataFrame:
    """Synthetic solved questions in window `year`: about half the candidate's picks differ from the agent's, and a
    changed pick beats the median more often (by `gain`) and leaves less. Ex-ante and outcome columns, both arms."""
    rng = np.random.default_rng(seed)
    agent = rng.integers(1, 20, n).astype(float)
    cand = np.where(rng.random(n) < 0.5, agent, agent + 100.0)
    same = cand == agent
    a_left = (rng.random(n) < 0.2).astype(float)
    c_left = np.where(same, a_left, (rng.random(n) < 0.1).astype(float))
    a_beat = np.where(a_left == 1, np.nan, (rng.random(n) < 0.5).astype(float))
    c_beat = np.where(same, a_beat, np.where(c_left == 1, np.nan, (rng.random(n) < 0.5 + gain).astype(float)))
    a_min, c_min = rng.random(n), rng.random(n)
    a_vc, c_vc = rng.normal(0, 1e6, n), rng.normal(0, 1e6, n)
    a_pl, c_pl = rng.uniform(0.1, 0.3, n), rng.uniform(0.0, 0.1, n)
    df = pd.DataFrame({
        "as_of": f"{year}-07-01", "status": "optimal", "player_id": 1000 + np.arange(n), "budget_eur": 1e7,
        "agent_id": agent, "agent_age": rng.uniform(20, 30, n), "agent_price_eur": 5e6, "agent_p_left": a_pl,
        "agent_left": a_left, "agent_beat": a_beat, "agent_minutes_share": a_min, "agent_value_created": a_vc,
        f"{K}_id": cand, f"{K}_age": rng.uniform(20, 30, n), f"{K}_ask_eur": 4e6, f"{K}_p_left": np.where(same, a_pl, c_pl),
        f"{K}_left": c_left, f"{K}_beat": c_beat, f"{K}_minutes_share": np.where(same, a_min, c_min),
        f"{K}_value_created": np.where(same, a_vc, c_vc), f"{K}_price_eur": np.where(same, 5e6, 4e6),
    })  # fmt: skip
    df.loc[same, f"{K}_age"] = df.loc[same, "agent_age"]
    df.loc[same, f"{K}_ask_eur"] = df.loc[same, "agent_price_eur"]
    return df


def _windows(years=(2018, 2019), **kw):
    """Stand-ins for the default windows: as_of and cases (all optimal), no random draws."""
    return lambda con, ys, log=print: [SimpleNamespace(as_of=date(y, 7, 1), cases=_left_frame(y, seed=y, **kw), random={})
                                       for y in years]  # fmt: skip


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Every file the part writes goes under tmp_path; nothing touches reports/ or state/."""
    monkeypatch.setattr(sw, "sweep_dir", lambda con: tmp_path / "sweep")
    monkeypatch.setattr(sw, "left_step0_path", lambda: tmp_path / "reports" / "left_step0.json")
    monkeypatch.setattr(sw, "data_version", lambda con: "dv-test")
    return tmp_path


# ---------------------------------------------------------------- the rule's fixed parts


def test_left_comparator_is_pinned_to_the_default_weights(monkeypatch):
    assert sw.left_comparator_weights() == (0.5, 0.0, 0.0, False)

    def no_windows(*a, **k):
        raise AssertionError("the comparator check must come before any window is loaded")

    monkeypatch.setattr(sw, "default_windows", no_windows)
    for w in (Weights(lam=1.0), Weights(kappa=0.5), Weights(theta=0.9), Weights(price_left=True)):
        monkeypatch.setattr(sw, "Weights", lambda w=w: w)
        with pytest.raises(RuntimeError, match="comparator"):
            sw.left_comparator_weights()
        with pytest.raises(RuntimeError, match="comparator"):
            sw.left_part(None, log=lambda *_: None)


def test_left_cell_is_the_comparator_with_the_option_on():
    assert bt_run.LEFT_WEIGHTS == bt_run.FLOOR_WEIGHTS == (0.5, 0.0)
    assert K == "w0.5_0_pleft"
    assert K not in {f"{bt_run.cell_key(*c)}_left" for c in bt_run.WEIGHT_CELLS}  # no clash with a grid column
    assert sw.LEFT_YEARS == (2018, 2019) == tuple(sw.TUNE)


def test_left_runs_only_on_request():
    """A bare `tda sweep` runs PARTS; the left test is a one-off the parent runs by name."""
    assert "left" not in sw.PARTS and "left" in sw.ON_REQUEST
    with pytest.raises(ValueError, match="no --value"):
        sw.run_part("left", 1, con=SimpleNamespace(close=lambda: None))
    assert any(k.startswith("left") for k in sw.estimate_seconds())


# ---------------------------------------------------------------- Step 0


def test_left_step0_reads_only_ex_ante_columns():
    df = pd.concat([_left_frame(2018), _left_frame(2019, seed=2)], ignore_index=True)
    ex = sw.left_ex_ante_frame(df)
    assert set(ex.columns) == set(sw.LEFT_EX_ANTE) | {f"{K}_{x}" for x in sw.LEFT_EX_ANTE_CELL}
    outcome = {f"{p}_{x}" for p in ("agent", K) for x in ("beat", "left", "value_created", "minutes_share")}
    outcome |= {f"{K}_price_eur"}  # the cell's evaluated price; agent_price_eur is the decision-time price
    assert not outcome & set(ex.columns)
    noisy = df.copy()
    rng = np.random.default_rng(0)
    for c in [c for c in df.columns if c not in ex.columns]:
        noisy[c] = rng.permutation(noisy[c].to_numpy())
    assert sw.left_step0(sw.left_ex_ante_frame(noisy)) == sw.left_step0(ex)


def test_left_step0_figures_by_hand():
    df = _left_frame(2018)
    s0 = sw.left_step0(sw.left_ex_ante_frame(df))
    changed = df[f"{K}_id"] != df["agent_id"]
    assert s0["questions"] == len(df) and s0["changed"] == int(changed.sum())
    assert math.isclose(s0["changed_share"], changed.mean())
    assert math.isclose(s0["comparator"]["p_left_mean"], df["agent_p_left"].mean())
    assert math.isclose(s0["candidate"]["p_left_mean"], df[f"{K}_p_left"].mean())
    assert math.isclose(s0["candidate"]["price_budget_mean"], (df[f"{K}_ask_eur"] / df["budget_eur"]).mean())
    assert math.isclose(s0["comparator"]["age_mean_changed"], df.loc[changed, "agent_age"].mean())
    assert math.isclose(s0["candidate"]["age_mean_changed"], df.loc[changed, f"{K}_age"].mean())


# ---------------------------------------------------------------- Step 1


def test_left_compare_is_paired_and_matches_hand_figures():
    df = _left_frame(2018)
    out = sw.left_compare(df)
    m = out["metrics"]
    ll = lambda p: np.where(df[f"{p}_left"] == 1, 0.0, df[f"{p}_beat"])  # noqa: E731
    assert math.isclose(m["beat_ll"]["diff"], ll(K).mean() - ll("agent").mean())
    assert math.isclose(m["left_share"]["diff"], df[f"{K}_left"].mean() - df["agent_left"].mean())
    vc = lambda p: np.where(df[f"{p}_left"] == 1, -df[f"{p}_price_eur"], df[f"{p}_value_created"])  # noqa: E731
    assert math.isclose(m["value_per_budget"]["diff"], (vc(K).sum() - vc("agent").sum()) / df["budget_eur"].sum())
    assert m["beat_ll"]["lo"] <= m["beat_ll"]["diff"] <= m["beat_ll"]["hi"]
    assert sw.left_compare(df) == out  # seed 0: the same draws every time
    assert out == sw.paired_compare(df, K)


def test_floor_compare_unchanged_by_the_refactor():
    """floor_compare is paired_compare on the floor cell's prefix, with theta in front, as before."""
    df = _left_frame(2018).rename(columns=lambda c: c.replace(K, bt_run.floor_key(0.9)))
    out = sw.floor_compare(df, 0.9)
    assert list(out)[:2] == ["theta", "n"] and out["theta"] == 0.9
    assert {k: v for k, v in out.items() if k != "theta"} == sw.paired_compare(df, bt_run.floor_key(0.9))


def _beat(diff, lo, hi):
    return {"metrics": {"beat_ll": {"diff": diff, "lo": lo, "hi": hi}}}


OK = {"value_per_budget": True, "minutes_share": True}


def test_left_decision_rule():
    up, up_wide, down = _beat(0.05, 0.01, 0.09), _beat(0.03, -0.01, 0.07), _beat(-0.02, -0.06, 0.02)
    ok = {"2018": OK, "2019": OK}
    assert sw.left_decision({"2018": up, "2019": up}, ok) == "adopted"
    assert sw.left_decision({"2018": up, "2019": up_wide}, ok) == "option"
    assert sw.left_decision({"2018": up, "2019": down}, ok) == "not_adopted"
    assert sw.left_decision({"2018": up}, ok) == "not_adopted"  # a tune year with no comparison
    for y in ("2018", "2019"):
        for g in OK:
            bad = ok | {y: OK | {g: False}}
            assert sw.left_decision({"2018": up, "2019": up}, bad) == "not_adopted"
            assert sw.left_decision({"2018": up, "2019": up_wide}, bad) == "not_adopted"
    assert [k for k, v in sw.LEFT_DECISION_TEXT.items() if "user-set option" in v] == ["option"]


def test_left_guards_per_year_and_left_share_is_not_a_guard():
    def cmp(vpb_hi=0.1, min_hi=0.1, left_diff=0.5):
        return {"metrics": {"left_share": {"diff": left_diff, "lo": 0.4, "hi": 0.6},
                            "value_per_budget": {"diff": 0, "lo": -1, "hi": vpb_hi},
                            "minutes_share": {"diff": 0, "lo": -1, "hi": min_hi}}}  # fmt: skip

    assert sw.left_guards_year(cmp()) == OK  # a left share 50 points higher breaches nothing: reported only
    assert sw.left_guards_year(cmp(vpb_hi=-0.001))["value_per_budget"] is False
    assert sw.left_guards_year(cmp(min_hi=-0.001))["minutes_share"] is False
    assert sw.left_guards_year(cmp(vpb_hi=0.0)) == OK  # touching zero is not entirely below it
    assert sw.left_guards({"2018": cmp()}) == {"2018": OK, "2019": {"value_per_budget": False, "minutes_share": False}}


# ---------------------------------------------------------------- the part, end to end on synthetic windows


def test_left_part_writes_step0_before_any_outcome_is_read(isolated, monkeypatch):
    monkeypatch.setattr(sw, "default_windows", _windows())
    allowed = set(sw.LEFT_EX_ANTE) | {f"{K}_{x}" for x in sw.LEFT_EX_ANTE_CELL}
    seen = {"step0": [], "later": 0}
    real_step0, real_cmp = sw.left_step0_part, sw.left_compare

    def step0(ex):
        assert not sw.left_step0_path().exists()
        seen["step0"] += [set(f.columns) for f in ex.values()]
        return real_step0(ex)

    def later(*a, **k):
        assert sw.left_step0_path().exists()
        seen["later"] += 1
        return real_cmp(*a, **k)

    monkeypatch.setattr(sw, "left_step0_part", step0)
    monkeypatch.setattr(sw, "left_compare", later)
    out = sw.left_part(None, log=lambda *_: None)
    assert len(seen["step0"]) == 2 and all(cols <= allowed for cols in seen["step0"])
    assert seen["later"] == 3  # 2018, 2019, pooled
    on_disk = json.loads(sw.left_step0_path().read_text(encoding="utf-8"))
    assert on_disk["rule"] == sw.LEFT_RULE and on_disk["pooled"] == json.loads(json.dumps(out["step0"]["pooled"]))
    assert out["comparator"] == {"lam": 0.5, "kappa": 0.0, "theta": 0.0, "price_left": False}
    assert out["candidate"]["price_left"] is True
    assert set(out["by_year"]) == {"2018", "2019"} and out["decision"] in sw.LEFT_DECISION_TEXT
    assert out["guards"] == sw.left_guards(out["by_year"])
    assert out["decision"] == sw.left_decision(out["by_year"], out["guards"])


def test_left_part_adopts_a_clear_synthetic_gain_and_not_a_null(isolated, monkeypatch):
    monkeypatch.setattr(sw, "default_windows", _windows(gain=0.45))
    assert sw.left_part(None, log=lambda *_: None)["decision"] in ("adopted", "option")
    monkeypatch.setattr(sw, "default_windows", _windows(gain=-0.3))
    assert sw.left_part(None, log=lambda *_: None)["decision"] == "not_adopted"


@pytest.mark.parametrize("years", [(2018, 2020), (2019,), (2018, 2019, 2021)])
def test_left_part_refuses_other_windows(isolated, monkeypatch, years):
    monkeypatch.setattr(sw, "default_windows", _windows(years))
    with pytest.raises(RuntimeError, match="2018, 2019"):
        sw.left_part(None, log=lambda *_: None)
    assert not sw.left_step0_path().exists()


def test_left_part_refuses_a_window_holding_other_years_questions(isolated, monkeypatch):
    """A window labelled 2018 whose questions are dated 2021 (a relabelled holdout) is refused before Step 0."""
    def relabelled(con, ys, log=print):
        f = _left_frame(2021)
        return [SimpleNamespace(as_of=date(2018, 7, 1), cases=f, random={}),
                SimpleNamespace(as_of=date(2019, 7, 1), cases=_left_frame(2019), random={})]  # fmt: skip

    monkeypatch.setattr(sw, "default_windows", relabelled)
    with pytest.raises(RuntimeError, match="reads the"):
        sw.left_part(None, log=lambda *_: None)
    assert not sw.left_step0_path().exists()


def test_left_section_and_payload_appear_only_once_the_part_has_run(isolated, monkeypatch):
    from tests.backtest.test_sweep import _fake_parts

    parts = _fake_parts()
    p = sw.assemble_payload(parts, "dv")
    assert "price_left" not in p and "Pricing the chance of leaving" not in sw.render_markdown(p, parts)
    monkeypatch.setattr(sw, "default_windows", _windows())
    parts["left"] = json.loads(json.dumps(sw.left_part(None, log=lambda *_: None)))
    p = sw.assemble_payload(parts, "dv")
    assert set(p["price_left"]) >= {"rule", "step0", "by_year", "pooled", "guards", "decision"}
    json.dumps(p, allow_nan=False)
    text = sw.render_markdown(p, parts)
    assert "## Pricing the chance of leaving (price_left)" in text and chr(0x2014) not in text
    assert "left_step0.json" in text and LEFT_KEY not in text


# ---------------------------------------------------------------- comparators do not follow a flipped default


def _weights_calls(path) -> list:
    import ast

    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "Weights"]


def test_backtest_comparator_weights_pin_price_left():
    """Every Weights(...) the backtest builds with arguments names price_left, so adopting the option (flipping the
    default in spec.py) moves only the agent's own `Weights()`: the squad hindsight, the floor cells and the left
    cell keep the objective their test or definition fixed."""
    from pathlib import Path

    calls = _weights_calls(Path(bt_run.__file__))
    with_args = [c for c in calls if c.args or c.keywords]
    assert len(with_args) >= 3
    for c in with_args:
        kw = {k.arg: k.value for k in c.keywords}
        assert "price_left" in kw, f"run.py line {c.lineno}: Weights(...) without price_left follows the default"
    pinned = {c.lineno: getattr({k.arg: k.value for k in c.keywords}["price_left"], "value", None) for c in with_args}
    assert sorted(pinned.values(), key=str) == [False, False, True]  # hindsight, floor cells; the left cell
    assert len([c for c in calls if not (c.args or c.keywords)]) == 1  # the agent's `_spec`: follows the default


def test_floor_and_left_comparators_refuse_a_default_that_prices_leaving(monkeypatch):
    class Flipped(Weights):
        price_left: bool = True

    monkeypatch.setattr(sw, "Weights", Flipped)
    with pytest.raises(RuntimeError, match="comparator"):
        sw.floor_comparator_weights()
    with pytest.raises(RuntimeError, match="comparator"):
        sw.left_comparator_weights()


# ---------------------------------------------------------------- review minors: Step 0 file, missing p_left


def test_left_step0_counts_missing_p_left():
    df = _left_frame(2018)
    df.loc[df.index[:5], "agent_p_left"] = np.nan
    df.loc[df.index[:3], f"{K}_p_left"] = np.nan
    s0 = sw.left_step0(sw.left_ex_ante_frame(df))
    assert s0["comparator"]["p_left_missing"] == 5 and s0["candidate"]["p_left_missing"] == 3
    assert math.isclose(s0["comparator"]["p_left_mean"], df["agent_p_left"].mean())  # the mean skips them, as stated


def test_left_step0_from_other_code_is_kept_beside_the_new_one(isolated, monkeypatch):
    monkeypatch.setattr(sw, "default_windows", _windows())
    path = sw.left_step0_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"data_version": "dv-old", "source": "src-old", "pooled": {}}))
    sw.left_part(None, log=lambda *_: None)
    kept = path.parent / "left_step0-dv-old-src-old.json"
    assert json.loads(kept.read_text(encoding="utf-8"))["source"] == "src-old"
    assert json.loads(path.read_text(encoding="utf-8"))["data_version"] == "dv-test"
    # the same data and code: the file is rewritten in place (Step 0 is deterministic), nothing kept beside
    sw.left_part(None, log=lambda *_: None)
    assert sorted(p.name for p in path.parent.iterdir()) == ["left_step0-dv-old-src-old.json", "left_step0.json"]


def test_left_cell_is_decided_only_in_tune_windows():
    assert bt_run.LEFT_CELL_YEARS == (2018, 2019)
