"""Track record page (/backtest, frontend/templates/backtest.html): backtest_context plus the figures it lacks.

`track_record(path, current_dv, sweep_path=None)` returns `context.backtest_context(...)` with these keys added
(frontend/CONTEXT.md, Track record). Every figure is read from reports/backtest.json except the head-to-head split
outside the pool, which is recomputed from reports/backtest_cases.parquet (the same run's per-question rows):

- value_per_budget: {agent, actual, youngest: {value, lo, hi}, vs_actual, vs_youngest (verdict words), source}
  from headline.fair.value_per_budget, or None for a report without that block.
- goals: one entry per club goal, [{key, label, measure, unit, leader, leader_label, leader_value, agent_value,
  runner_up, runner_label, runner_value, verdict, diff, vs_youngest, youngest_diff, youngest_value, source}]. The leader is the strategy with
  the highest point value on that measure; `verdict` is the report's word for the agent against the leader (or,
  when the agent leads, against the runner-up). A goal whose block is missing is left out.
- growth: {agent, actual: {value, lo, hi}, vs_actual, diff, source}, the median 2-year growth tile
  (headline.intervals.sign_one.valued), or None.
- bar_extra: strategies the beat bars should add beyond context.backtest_context's six ([{key, label, value}]).
- weak_spot: the position with the lowest agent minus real-signing beat rate among positions with at least
  WEAK_SPOT_MIN questions (headline.sign_one.by_position): {position, label, agent, actual, agent_valued,
  actual_valued, questions, behind, min_questions}, or None.
- head_to_head: {all, verdict, in_pool, in_pool_n, outside, source}. `all` and `in_pool` are {value, lo, hi}
  (headline.intervals.sign_one / like_for_like, valued); `outside` is {value, n, pairs, all_check, source} or None
  when the cases file is missing or does not reproduce the report's all-questions figure.
- report_date: report.generated as "2026-11-26" (the page prints it beside every source), report_label "26 Nov 2026".

Never raises: each addition falls back to None (or []) on its own, so an older report keeps every other part.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

from backend.api import context as cx

log = logging.getLogger(__name__)

# Positions with fewer questions than this are left out of the weak spot: at 32 or 40 questions (left midfield,
# second striker) one or two signings move the beat rate by several points.
WEAK_SPOT_MIN = 100
CASES_NAME = "backtest_cases.parquet"

LABELS = {
    "agent": "The agent", "youngest": "Youngest you can afford", "actual": "Clubs' real signings",
    "random": "Random pick", "most_minutes": "Played the most", "max_mv": "Most valuable",
    "age_curve": "Best age for growth",
}  # fmt: skip

GOALS = [
    ("growth", "Biggest % rise", "Median value growth in 2 years", "pct_signed"),
    ("value_per_budget", "Most value per euro", "Value created per €1 of budget", "eur"),
    ("minutes_share", "Plays now", "Share of the season's minutes played", "pct"),
]

_POS_PLURAL = {
    "goalkeeper": "goalkeepers", "centre_back": "centre-backs", "left_back": "left-backs", "right_back": "right-backs",
    "defensive_midfield": "defensive midfielders", "central_midfield": "central midfielders",
    "attacking_midfield": "attacking midfielders", "left_midfield": "left midfielders", "right_midfield": "right midfielders",
    "left_winger": "left wingers", "right_winger": "right wingers", "centre_forward": "centre-forwards",
    "second_striker": "second strikers",
}  # fmt: skip

_num, _get = cx._num, cx._get


def _band(d: Any) -> dict | None:
    v = _num(_get(d, "value"))
    if v is None:
        return None
    return {"value": v, "lo": _num(_get(d, "lo")), "hi": _num(_get(d, "hi"))}


def _verdict(d: Any) -> str | None:
    v = _get(d, "verdict")
    return v if v in ("ahead", "behind", "tie") else None


def _value_per_budget(raw: dict) -> dict | None:
    f = _get(raw, "headline", "fair", "value_per_budget")
    st = _get(f, "strategies")
    if not isinstance(st, dict) or _band(st.get("agent")) is None:
        return None
    return {
        "agent": _band(st.get("agent")), "actual": _band(st.get("actual")), "youngest": _band(st.get("youngest")),
        "vs_actual": _verdict(_get(f, "diff", "actual")), "vs_youngest": _verdict(_get(f, "diff", "youngest")),
        "source": "headline.fair.value_per_budget",
    }  # fmt: skip


def _goal(key: str, label: str, measure: str, unit: str, strategies: Any, diff: Any, metric: str | None, source: str) -> dict | None:
    if not isinstance(strategies, dict):
        return None
    vals = {}
    for s, m in strategies.items():
        v = _num(_get(m, metric, "value") if metric else _get(m, "value"))
        if v is not None and s in LABELS:
            vals[s] = v
    if "agent" not in vals or len(vals) < 2:
        return None
    order = sorted(vals, key=lambda s: -vals[s])
    leader = order[0]
    runner = order[1] if leader == "agent" else None
    other = runner or leader

    def cell(base):
        return _get(diff, base, metric) if metric else _get(diff, base)

    yo = cell("youngest")
    return {
        "key": key, "label": label, "measure": measure, "unit": unit,
        "leader": leader, "leader_label": LABELS[leader], "leader_value": vals[leader], "agent_value": vals["agent"],
        "runner_up": runner, "runner_label": LABELS[runner] if runner else None, "runner_value": vals[runner] if runner else None,
        "verdict": _verdict(cell(other)), "diff": _band(cell(other)), "vs_youngest": _verdict(yo),
        "youngest_diff": _band(yo), "youngest_value": vals.get("youngest"), "source": source,
    }  # fmt: skip


def _goals(raw: dict) -> list[dict]:
    so = _get(raw, "headline", "intervals", "sign_one", "valued")
    fair = _get(raw, "headline", "fair", "value_per_budget")
    out = []
    for key, label, measure, unit in GOALS:
        if key == "value_per_budget":
            g = _goal(key, label, measure, unit, _get(fair, "strategies"), _get(fair, "diff"), None, "headline.fair.value_per_budget")
        else:
            g = _goal(key, label, measure, unit, _get(so, "strategies"), _get(so, "diff"), key, f"headline.intervals.sign_one.valued, {key}")
        if g:
            out.append(g)
    return out


def _growth(raw: dict) -> dict | None:
    so = _get(raw, "headline", "intervals", "sign_one", "valued")
    agent = _band(_get(so, "strategies", "agent", "growth"))
    if agent is None:
        return None
    return {"agent": agent, "actual": _band(_get(so, "strategies", "actual", "growth")),
            "vs_actual": _verdict(_get(so, "diff", "actual", "growth")), "diff": _band(_get(so, "diff", "actual", "growth")),
            "source": "headline.intervals.sign_one.valued, growth"}  # fmt: skip


def _bar_extra(raw: dict) -> list[dict]:
    so = _get(raw, "headline", "sign_one")
    v = _num(_get(so, "age_curve", "beat_rate"))
    return [{"key": "age_curve", "label": LABELS["age_curve"], "value": v}] if v is not None else []


def _weak_spot(raw: dict) -> dict | None:
    bp = _get(raw, "headline", "sign_one", "by_position")
    if not isinstance(bp, dict):
        return None
    best = None
    for pos, v in bp.items():
        q = _num(_get(v, "questions"))
        a, c = _num(_get(v, "agent", "beat_rate")), _num(_get(v, "actual", "beat_rate"))
        if q is None or q < WEAK_SPOT_MIN or a is None or c is None:
            continue
        if best is None or a - c < best[1]:
            best = (pos, a - c, v, a, c, q)
    if best is None:
        return None
    pos, gap, v, a, c, q = best
    return {
        "position": pos, "label": _POS_PLURAL.get(pos, str(pos).replace("_", " ") + "s"),
        "agent": a, "actual": c, "questions": int(q), "behind": gap < 0,
        "agent_valued": _num(_get(v, "agent", "valued")), "actual_valued": _num(_get(v, "actual", "valued")),
        "min_questions": WEAK_SPOT_MIN, "n_positions": len(bp), "source": f"headline.sign_one.by_position.{pos}",
    }  # fmt: skip


_OUTSIDE_CACHE: dict[tuple, dict | None] = {}


def _outside_pool(cases: Path, years: Any) -> dict | None:
    """The agent's hit rate against the real signing on questions whose real signing was outside the 900-minute
    pool, recomputed from the cases file exactly as backend/backtest/stats.py does for the report (valued view).
    Also returns the all-questions figure (`all_check`) so the caller can confirm the file is the report's run."""
    try:
        key = (str(cases), cases.stat().st_mtime_ns, tuple(years or ()))
    except OSError:
        return None
    if key in _OUTSIDE_CACHE:
        return _OUTSIDE_CACHE[key]
    out = None
    try:
        import numpy as np
        import pandas as pd

        from backend.backtest import stats

        cols = ["problem_type", "status", "as_of", "actual_in_pool"]
        cols += [f"{s}_{m}" for s in ("agent", "actual") for m in ("dlog", "left", "beat", "minutes_share", "regret")]
        df = pd.read_parquet(cases, columns=cols)
        df = df[(df["problem_type"] == "sign_one") & (df["status"] == "optimal")]
        yrs = pd.to_datetime(df["as_of"]).dt.year
        if years and len(years) == 2:
            df = df[(yrs >= int(years[0])) & (yrs <= int(years[1]))]
        df = df.rename(columns={c: "actual_signing_" + c[len("actual_"):] for c in df.columns
                                if c.startswith("actual_") and c != "actual_in_pool"})  # fmt: skip

        def hit(frame):
            h = stats.sign_one_arrays(frame, "valued")["agent"]["hit_rate"]
            return float(np.nanmean(h)) if np.isfinite(h).any() else None, int(np.isfinite(h).sum())

        outside = df[~df["actual_in_pool"].astype(bool)].reset_index(drop=True)
        all_v, _ = hit(df.reset_index(drop=True))
        v, pairs = hit(outside)
        if v is not None and all_v is not None:
            out = {"value": v, "n": len(outside), "pairs": pairs, "all_check": all_v,
                   "source": f"reports/{CASES_NAME}, sign_one, actual_in_pool false, agent hit rate (valued)"}  # fmt: skip
    except Exception:  # a display extra: any failure drops the split, never the page
        log.warning("track record: cannot read %s", cases, exc_info=True)
        out = None
    _OUTSIDE_CACHE[key] = out
    return out


def _head_to_head(raw: dict, cases: Path) -> dict | None:
    iv = _get(raw, "headline", "intervals")
    allv = _band(_get(iv, "sign_one", "valued", "strategies", "agent", "hit_rate"))
    if allv is None:
        return None
    lfl = _get(iv, "like_for_like", "valued")
    out = _outside_pool(cases, _get(raw, "report", "headline_years"))
    if out is not None and not math.isclose(out["all_check"], allv["value"], abs_tol=1e-9):
        log.warning("track record: %s does not reproduce the report's head-to-head figure; split dropped", cases)
        out = None
    return {
        "all": allv, "verdict": _verdict(_get(iv, "sign_one", "valued", "diff", "actual", "hit_rate")),
        "in_pool": _band(_get(lfl, "strategies", "agent", "hit_rate")), "in_pool_n": _num(_get(lfl, "n")),
        "outside": out, "source": "headline.intervals.sign_one.valued.strategies.agent.hit_rate",
        "in_pool_source": "headline.intervals.like_for_like.valued.strategies.agent.hit_rate",
    }  # fmt: skip


EXTRA_KEYS = ("value_per_budget", "growth", "goals", "bar_extra", "weak_spot", "head_to_head", "report_date", "report_label")


def empty(**kw) -> dict:
    """backtest_empty plus this module's keys at their empty values (the route's last resort)."""
    return cx.backtest_empty(**kw) | {"value_per_budget": None, "growth": None, "goals": [], "bar_extra": [],
                                      "weak_spot": None, "head_to_head": None, "report_date": None, "report_label": None}  # fmt: skip


def track_record(path: Path, current_dv: str | None, sweep_path: Path | None = None) -> dict:
    ctx = cx.backtest_context(path, current_dv, sweep_path)
    extra = {"value_per_budget": None, "growth": None, "goals": [], "bar_extra": [], "weak_spot": None, "head_to_head": None,
             "report_date": None, "report_label": None}  # fmt: skip
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return ctx | extra
    if not isinstance(raw, dict):
        return ctx | extra
    steps = {
        "value_per_budget": lambda: _value_per_budget(raw),
        "growth": lambda: _growth(raw),
        "goals": lambda: _goals(raw),
        "bar_extra": lambda: _bar_extra(raw),
        "weak_spot": lambda: _weak_spot(raw),
        "head_to_head": lambda: _head_to_head(raw, Path(path).parent / CASES_NAME),
    }
    for k, fn in steps.items():
        try:
            extra[k] = fn()
        except Exception:  # one odd block drops its own part only
            log.warning("track record: %s unreadable", k, exc_info=True)
    gen = _get(raw, "report", "generated")
    if isinstance(gen, str) and cx.day_label(gen):
        extra["report_date"], extra["report_label"] = gen[:10], cx.day_label(gen)
    if extra["goals"] is None:
        extra["goals"] = []
    if extra["bar_extra"] is None:
        extra["bar_extra"] = []
    return ctx | extra
