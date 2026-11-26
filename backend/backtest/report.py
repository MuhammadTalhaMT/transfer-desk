"""Write the backtest report: reports/backtest.md for readers, reports/backtest.json for the panel.

backtest.json holds, in order: "data_version", "headline" (pooled headline metrics, sign_one also by
position), and:
- "panel": the Backtest page context, {available, windows, calibration, coverage_80, headline_years,
  caveat} (fixed keys), plus "comparison" (the headline comparison with 95% intervals; see
  panel_comparison). windows: [{as_of, agent_growth, agent_beat_rate, baselines: {name:
  {growth, beat_rate}}}], growth fractional (deflated by the season median), beat rates fractional.
  calibration: the reliability rows of the agent's distinct sign_one picks, all windows.
  coverage_80: share of the agent's valued sign_one picks (every question) whose 24-month log growth
  fell inside [growth_q10, growth_q90], all windows. The whole-pool coverage is in "report".
- "report": every figure in backtest.md, by window and pooled. Intervals (backend/backtest/stats.py) sit
  under "headline"."intervals" (sign_one views valued / leavers_lost / distinct, like_for_like,
  squad_fill, concentration), "report"."all_windows"."intervals" and each window's "intervals"; every
  entry is {value, lo, hi} and every agent-minus-baseline difference adds a verdict (ahead / tie / behind).
  Each window has "positions"."sign_one": per sub_position, the question count and per strategy the
  beat_n / beats / valued / left counts and median growth.
  "headline"."fair" and "report"."all_windows"."fair" (`fair_metrics`) hold value_per_budget and
  above_age_curve, each {n, clusters_club, groups, strategies, diff, club} with main intervals on the report's
  linked-pick groups and "club" on (window, buying club) clusters (above_age_curve's actual-signing diff is
  paired and adds paired_n and share), plus pick_reuse {windows, overall} and distinct_picks {strategy:
  {questions, distinct, distinct_players}}.
  "report"."fee_paid": the fee-paid sign_one table (`fee_paid_block`): per-window counts, and for the
  headline years the same fields as the headline sign_one block plus its valued / leavers_lost intervals.
Per-question rows (every sign_one question and squad_fill club-window, every strategy's pick and outcome)
are in reports/backtest_cases.parquet, not in the JSON.
Strategy keys everywhere in the file: agent, actual, max_mv, youngest, age_curve, most_minutes, random (the
real signing is `actual_signing` inside backend/backtest and `actual` in the file; columns likewise). The
panel block keeps its fixed baseline keys and carries no age_curve.
Missing values are null; the file is written with allow_nan=False.
"""

from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from backend.agent.spec import Weights
from backend.backtest import baselines as bl
from backend.backtest import stats as st
from backend.backtest.run import (
    BacktestReport,
    WindowResult,
    ece,
    pooled,
    pooled_calibration,
    pooled_coverage,
    pooled_squads,
    strategy_metrics,
    weight_grid_rates,
)
from backend.backtest.windows import TUNE_YEARS
from backend.data import price as price_model
from backend.data.citation import DATASET_URL

LABELS = {
    "agent": "Agent",
    "actual_signing": "Actual signing",
    "max_mv": "Highest MV",
    "youngest": "Youngest",
    "age_curve": "Age curve",
    "most_minutes": "Most minutes",
    "random": "Random (1,000 draws)",
}
EARLY, LATE = (2018, 2020), (2021, 2023)
# the panel's fixed per-window baseline keys (frontend/templates/backtest.html has a fixed row list); age_curve
# is reported in backtest.md and under "report" in backtest.json, not on the panel
PANEL_BASELINES = ["actual_signing", "max_mv", "youngest", "most_minutes", "random"]
QUESTION_TEXT = {
    "movers": (
        "questions are real summer moves into clubs in the covered leagues at as_of (`summer_movers`: appearance-detected moves plus "
        "`transfers` rows dated 1 June to 30 September, appearances to 15 October; free transfers, loans and moves without a fee included), "
        "plus loans made permanent into those clubs (see backend/backtest/windows.py); squad_fill questions are the fee-paid signings "
        "dated 1 July to 31 August throughout"
    ),
    "fee_paid": "questions are real fee-paid signings dated 1 July to 31 August",
}
WINDOWS_NOTE = {
    "movers": "Signings: summer movers and loans made permanent into a club in the covered leagues at as_of, with a known sub_position (fee-paid, free, loan, undisclosed or no transfers row).",
    "fee_paid": "Signings: fee-paid, 1 July to 31 August, with a known sub_position.",
}


def question_source(ws: list[WindowResult]) -> str:
    """"movers" when the windows' questions came from the movers set, else "fee_paid" (also for checkpoints from before the tag)."""
    return "movers" if any("question_source" in w.cases and (w.cases["question_source"] == "movers").any() for w in ws) else "fee_paid"


# ---------------------------------------------------------------- formatting


_W = Weights()
WEIGHTS_TUNED_NOTE = (
    f"The objective weights (lam {_W.lam:g}, kappa {_W.kappa:g}) were tuned on the 2018 and 2019 windows (reports/sweep.md). "
    "Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not. "
    "They were tuned on the same question set as this report (2,716 tune questions), with fee-model prices, and are kept fixed here."
)

def _nan(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def pct(v, digits: int = 1) -> str:
    return "n/a" if _nan(v) else f"{v * 100:.{digits}f}%"


def spct(v, digits: int = 1) -> str:
    return "n/a" if _nan(v) else f"{v * 100:+.{digits}f}%"


def mult(v, digits: int = 2) -> str:
    return "n/a" if _nan(v) else f"{v:.{digits}f}x"


def num(v, digits: int = 3) -> str:
    return "n/a" if _nan(v) else f"{v:.{digits}f}"


def _key(k) -> str:
    """Public key names: the real signing's strategy is `actual` (internally `actual_signing`)."""
    k = str(k)
    if k == "actual_signing":
        return "actual"
    return "actual_" + k[len("actual_signing_"):] if k.startswith("actual_signing_") else k


def _clean(o):
    """JSON-safe: NaN to None, numpy scalars to Python, dates to ISO strings, public key names."""
    if isinstance(o, dict):
        return {_key(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else o
    if hasattr(o, "isoformat"):
        return o.isoformat()
    return o


def _table(header: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" if i == 0 else "---:" for i in range(len(header))) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def _years(ws: list[WindowResult]) -> str:
    ys = sorted(w.as_of.year for w in ws)
    if not ys:
        return "none"
    return f"{ys[0]} to {ys[-1]}" if ys[-1] != ys[0] else str(ys[0])


def _in(ws: list[WindowResult], span: tuple[int, int]) -> list[WindowResult]:
    return [w for w in ws if span[0] <= w.as_of.year <= span[1]]


# ---------------------------------------------------------------- panel


def caveat_text(report: BacktestReport, an: dict | None = None) -> str:
    parts = []
    h = (an or {}).get("headline", {}).get("sign_one", {})
    if h.get("valued", {}).get("diff", {}).get("youngest"):
        dy, dyl = h["valued"]["diff"]["youngest"], h["leavers_lost"]["diff"]["youngest"]
        da = h["valued"]["diff"]["actual_signing"]["growth"]
        parts.append(
            f"Agent minus actual signing, median growth: {diff_text(da, 'growth')} ({da['verdict']}). "
            f"Agent minus youngest affordable player: growth {diff_text(dy['growth'], 'growth')} ({dy['growth']['verdict']}), "
            f"beat rate {diff_text(dy['beat_rate'], 'beat_rate')} ({dy['beat_rate']['verdict']}); 95% bootstrap intervals that resample a reused player as one block, for both sides. "
            f"Source: transfermarkt-datasets snapshot {report.data_version}, windows as of 1 July {report.headline_years[0]} to {report.headline_years[1]}, outcomes at +24 months."
        )
        sl = h["leavers_lost"]["strategies"]
        parts.append(
            f"Growth and beat rates here count only picks still valued; with leavers counted as losses the agent's median growth is "
            f"{spct(sl['agent']['growth']['value'])} and Youngest's {spct(sl['youngest']['growth']['value'])} (difference {dyl['growth']['verdict']})."
        )
    thin = [w for w in report.windows if w.as_of.year in (2018, 2019)]
    if thin:
        sizes = ", ".join(f"{w.as_of.year}: {w.bundle_info['calibration_growth_rows']:,} calibration rows" for w in thin)
        parts.append(f"2018 and 2019 train on 3 and 4 cohorts and are reported outside the headline ({sizes}).")
    parts.append(
        "Two model choices (p_beat_pool conditional on still being valued; p_fit uncalibrated) were picked on "
        "2021 to 2023 test-year calibration, which overlaps the headline years."
    )
    parts.append("Growth is Transfermarkt value change, a crowd estimate.")
    return " ".join(parts)


def _pair(view: dict, baseline: str, metric: str) -> dict:
    """{agent, baseline, difference, lo, hi, verdict} for one headline comparison."""
    d = view["diff"][baseline][metric]
    hit_vs_half = metric == "hit_rate" and baseline == "actual_signing"
    base = 0.5 if hit_vs_half else view["strategies"][baseline][metric]["value"]
    return {"agent": view["strategies"]["agent"][metric]["value"], "baseline": base, "difference": d["value"],
            "lo": d["lo"], "hi": d["hi"], "verdict": d["verdict"]}


def panel_comparison(report: BacktestReport, an: dict) -> dict:
    """The headline comparison with 95% intervals (added after the ruled panel keys; existing keys unchanged).

    Fractions throughout. `difference` is agent minus baseline; for hit_rate against the actual signing the
    baseline is 0.5 (a coin flip). verdict: ahead or behind only when [lo, hi] excludes zero, else tie.
    """
    h = an.get("headline", {}).get("sign_one", {})
    if not h.get("valued", {}).get("strategies"):
        return {"available": False}
    a, b = report.headline_years
    v, ll, dis = h["valued"], h["leavers_lost"], h["distinct"]
    return {
        "available": True,
        "headline_years": f"{a} to {b}",
        "questions": v["n"],
        "clusters": v["clusters"],
        "method": f"95% bootstrap over groups of questions linked by a shared (window, player): the agent's pick, the baseline's pick and the real signing; {st.RESAMPLES} resamples, seed {st.SEED}",
        "clusters_by_pair": {_key(b_): n_ for b_, n_ in v["units"].get("pairs", {}).items()},
        "source": f"transfermarkt-datasets snapshot {report.data_version}, windows as of 1 July {a} to {b}, outcomes at +24 months",
        "agent_vs_actual": {
            "growth": _pair(v, "actual_signing", "growth"),
            "growth_leavers_lost": _pair(ll, "actual_signing", "growth"),
            "beat_rate": _pair(v, "actual_signing", "beat_rate"),
            "hit_rate": _pair(v, "actual_signing", "hit_rate"),
            "hit_rate_leavers_lost": _pair(ll, "actual_signing", "hit_rate"),
            "left_share": _pair(v, "actual_signing", "left_share"),
        },
        "agent_vs_youngest": {
            "growth": _pair(v, "youngest", "growth"),
            "growth_leavers_lost": _pair(ll, "youngest", "growth"),
            "growth_distinct": _pair(dis, "youngest", "growth"),
            "beat_rate": _pair(v, "youngest", "beat_rate"),
            "beat_rate_leavers_lost": _pair(ll, "youngest", "beat_rate"),
            "hit_rate": _pair(v, "youngest", "hit_rate"),
            "left_share": _pair(v, "youngest", "left_share"),
            "minutes_share": _pair(v, "youngest", "minutes_share"),
            "regret": _pair(v, "youngest", "regret"),
        },
        "leavers_lost": {s_: {"growth": x["growth"]["value"], "beat_rate": x["beat_rate"]["value"], "left_share": x["left_share"]["value"]}
                         for s_, x in ll["strategies"].items()},
    }


def panel_context(report: BacktestReport, an: dict | None = None) -> dict:
    an = an if an is not None else st.analyse(report)
    windows = []
    for w in report.windows:
        m = w.metrics
        windows.append(
            {
                "as_of": w.as_of.isoformat(),
                "agent_growth": m["agent"]["growth"],
                "agent_beat_rate": m["agent"]["beat_rate"],
                "baselines": {b: {"growth": m[b]["growth"], "beat_rate": m[b]["beat_rate"]} for b in PANEL_BASELINES},
            }
        )
    a, b = report.headline_years
    ctx = {
        "available": bool(report.windows),
        "windows": windows,
        "calibration": pooled_calibration(report.windows, "picks_distinct"),
        "coverage_80": pooled_coverage(report.windows, "picks"),
        "headline_years": f"{a} to {b}",
        "caveat": caveat_text(report, an),
        "comparison": panel_comparison(report, an),
    }
    return _clean(ctx)


# ---------------------------------------------------------------- fairer metrics


def value_created_ll(df: pd.DataFrame, s: str) -> np.ndarray:
    """Per question, strategy `s`'s value created with a leaver worth 0 at 24 months: 24-month value minus the
    proxied price, minus the price when the pick left, 0 when the strategy made no pick (no money spent)."""
    vc = st._f(df[f"{s}_value_created"])
    price = st._f(df[f"{s}_price_eur"])
    left = st._left(df[f"{s}_left"]) == 1
    out = np.where(left, -price, vc)
    ids = st._f(df[st.ID_COLS[s]]) if st.ID_COLS.get(s) in df else np.full(len(df), np.nan)
    out = np.where(np.isnan(ids), 0.0, out)
    return np.asarray(out, dtype=float)


def club_clusters(df: pd.DataFrame) -> np.ndarray:
    """Cluster label per question: its (window, buying club)."""
    return pd.factorize(pd.Series(list(zip(df["as_of"].astype(str), df["to_club_id"].astype("int64")))))[0]


def _fair_strategies(df: pd.DataFrame, cols: list[str]) -> list[str]:
    return [s for s in st.STRATEGIES if all(f"{s}_{c}" in df for c in cols)]


def _ci(point: float, boot: np.ndarray) -> dict:
    lo, hi = st._interval(boot)
    return {"value": float(point), "lo": lo, "hi": hi}


def _diff(point: float, boot: np.ndarray) -> dict:
    d = _ci(point, boot)
    return d | {"verdict": st.verdict(d["lo"], d["hi"], True)}


def _boot_ratio(num: np.ndarray, den: np.ndarray, M: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return (M @ num) / (M @ den)


def _boot_mean(x: np.ndarray, M: np.ndarray) -> np.ndarray:
    return st._stat(x, np.ones(len(x)), M, median=False)[1]


def _fair_figure(df: pd.DataFrame, values: dict[str, np.ndarray], boot, point, resamples: int, seed: int,
                 paired: frozenset[str] = frozenset()) -> dict:
    """Point estimates and 95% intervals for one fairer metric, under both clusterings.

    Main ("strategies", "diff"): the report's linked-pick groups (stats.ClusterResampler; a strategy's own
    interval on its pick and the real signing, agent minus a baseline on the agent's pick, the baseline's pick
    and the real signing), the clustering every other interval in the report uses. Beside it ("club"):
    (window, buying club) clusters, which ignore one player answering several clubs' questions and so run
    narrower. Agent minus a baseline is recomputed on the same draw on both sides.

    A baseline in `paired` is compared on the questions where both it and the agent have a value (NaN marks a
    missing one): the point and every draw use those questions only, and the diff adds `paired_n` and `share`
    (paired_n over all questions). Other baselines are compared on each side's own values.
    """
    labels = club_clusters(df)
    Mc = st._multiplicities(labels, resamples, seed)
    rs = st.ClusterResampler(df, resamples, seed)
    out = {"n": int(len(df)), "clusters_club": int(labels.max() + 1), "groups": {}, "strategies": {}, "diff": {},
           "club": {"strategies": {}, "diff": {}}}
    for s, x in values.items():
        out["strategies"][s] = _ci(point(x), boot(x, rs.M(s)))
        out["groups"][s] = rs.units(s)
        out["club"]["strategies"][s] = _ci(point(x), boot(x, Mc))
    if "agent" in values:
        for b in values:
            if b == "agent":
                continue
            M = rs.M(("pair", b))
            xa, xb, extra = values["agent"], values[b], {}
            if b in paired:
                both = ~np.isnan(xa) & ~np.isnan(xb)
                xa, xb = np.where(both, xa, np.nan), np.where(both, xb, np.nan)
                extra = {"paired_n": int(both.sum()), "share": float(both.mean()) if len(both) else np.nan}
            d_point = point(xa) - point(xb)
            out["diff"][b] = _diff(d_point, boot(xa, M) - boot(xb, M)) | {"groups": rs.units(("pair", b))} | extra
            out["club"]["diff"][b] = _diff(d_point, boot(xa, Mc) - boot(xb, Mc)) | extra
    return out


def value_per_budget(df: pd.DataFrame, resamples: int = st.RESAMPLES, seed: int = st.SEED) -> dict:
    """Value created per budget euro (research definition): sum over questions of `value_created_ll` / sum of budgets.

    Intervals: `_fair_figure` (linked-pick groups as the main interval, (window, buying club) clusters beside it),
    `resamples` draws from numpy seed `seed`. Strategies whose columns are missing are skipped.
    """
    strategies = _fair_strategies(df, ["value_created", "price_eur", "left"])
    if df.empty or not strategies:
        return {"n": int(len(df)), "clusters_club": 0, "groups": {}, "strategies": {}, "diff": {}, "club": {"strategies": {}, "diff": {}}}
    budget = st._f(df["budget_eur"])
    vc = {s: value_created_ll(df, s) for s in strategies}
    return _fair_figure(df, vc, lambda x, M: _boot_ratio(x, budget, M), lambda x: float(x.sum() / budget.sum()), resamples, seed)


def growth_above_age_curve(df: pd.DataFrame, resamples: int = st.RESAMPLES, seed: int = st.SEED) -> dict:
    """Mean over valued picks of (realised 24-month log growth - the pick's age curve value), per strategy.

    The age curve value is `{s}_age_curve` (baselines.age_curve_table: median log growth of the same position group
    and integer age, outcomes dated before as_of). Picks that left, and picks with no curve value, are left out.
    Intervals as in `value_per_budget`; each strategy also carries `n`, its picks with a value.
    The real signing has a value only when it was in the 900-minute pool, so agent minus actual signing is paired:
    computed on the questions where both have a value, with `paired_n` and `share` (see `_fair_figure`).
    """
    strategies = _fair_strategies(df, ["log_growth", "age_curve"])
    if df.empty or not strategies:
        return {"n": int(len(df)), "clusters_club": 0, "groups": {}, "strategies": {}, "diff": {}, "club": {"strategies": {}, "diff": {}}}
    x = {s: st._f(df[f"{s}_log_growth"]) - st._f(df[f"{s}_age_curve"]) for s in strategies}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        out = _fair_figure(df, x, _boot_mean, lambda v: float(np.nanmean(v)) if (~np.isnan(v)).any() else np.nan, resamples, seed,
                           paired=frozenset({"actual_signing"}))
    for s in strategies:
        out["strategies"][s]["n"] = int((~np.isnan(x[s])).sum())
    return out


def pick_reuse(df: pd.DataFrame) -> dict:
    """The agent's pick reuse over solved questions: per window, questions, distinct picks and the most questions
    one player answers; overall, distinct (window, player) picks, distinct players, the most questions one
    (window, player) answers and the most one player answers across windows."""
    out = {"windows": [], "overall": {"questions": 0, "distinct": 0, "distinct_players": 0, "max_reuse": 0, "max_reuse_player": 0}}
    if df.empty or "agent_id" not in df:
        return out
    d = df[["as_of", "agent_id"]].dropna(subset=["agent_id"]).assign(as_of=lambda x: x["as_of"].astype(str), pid=lambda x: x["agent_id"].astype("int64"))
    for a, g in d.groupby("as_of", sort=True):
        c = g["pid"].value_counts()
        out["windows"].append({"as_of": a, "questions": int(len(g)), "distinct": int(len(c)), "max_reuse": int(c.max())})
    wp = d.groupby(["as_of", "pid"]).size()
    pl = d["pid"].value_counts()
    out["overall"] = {"questions": int(len(d)), "distinct": int(len(wp)), "distinct_players": int(len(pl)),
                      "max_reuse": int(wp.max()) if len(wp) else 0, "max_reuse_player": int(pl.max()) if len(pl) else 0}
    return out


def distinct_picks(df: pd.DataFrame) -> dict:
    """Per strategy with a pick column (agent and the deterministic baselines): questions it answered, distinct
    (window, player) picks and distinct players."""
    out = {}
    for s in ["agent", *bl.DETERMINISTIC]:
        col = st.ID_COLS[s]
        if col not in df:
            continue
        d = df[["as_of", col]].dropna(subset=[col])
        pid = d[col].astype("int64")
        out[s] = {"questions": int(len(d)), "distinct": int(len(set(zip(d["as_of"].astype(str), pid)))), "distinct_players": int(pid.nunique())}
    return out


def fair_metrics(windows: list[WindowResult], resamples: int = st.RESAMPLES, seed: int = st.SEED) -> dict:
    """Value per budget euro, growth above the age curve and pick reuse over the solved sign_one questions of `windows`.

    Reads only each window's cases, so it runs on any checkpoint; growth above the age curve needs the
    `{s}_age_curve` case columns (absent in checkpoints written before the age_curve baseline: then empty).
    """
    df, _ = st.sign_one_frame(windows)
    return {
        "value_per_budget": value_per_budget(df, resamples, seed),
        "above_age_curve": growth_above_age_curve(df, resamples, seed),
        "pick_reuse": pick_reuse(df),
        "distinct_picks": distinct_picks(df),
    }


def _fair(report: BacktestReport, an: dict) -> dict:
    """fair_metrics for the headline and for all windows, computed once per `an` and kept in it."""
    if "fair" not in an:
        an["fair"] = {"headline": fair_metrics(report.headline()), "all_windows": fair_metrics(report.windows)}
    return an["fair"]


def fair_lines(report: BacktestReport, an: dict) -> list[str]:
    """The 'Value per budget euro, growth above the age curve, pick reuse' section of backtest.md."""
    a, b = report.headline_years
    f = _fair(report, an)
    h, aw = f["headline"], f["all_windows"]
    src = f"pinned snapshot `{report.data_version}` of transfermarkt-datasets ({DATASET_URL})"
    L = [f"## Value per budget euro, growth above the age curve, pick reuse ({a} to {b})", ""]
    vpb = h["value_per_budget"]
    L.append(
        f"sign_one, {vpb['n']:,} solved questions, windows as of 1 July {_years(report.headline())}, outcomes 24 months later. Source: {src}. "
        f"95% intervals: bootstrap, {st.RESAMPLES:,} resamples, numpy seed {st.SEED}, agent minus a baseline recomputed on the same draw. "
        "Method: the main interval resamples the same linked-pick groups as every other sign_one interval in this report; "
        f"the (window, buying club) interval ({vpb['clusters_club']:,} clusters) is shown beside it for reference and is narrower because it ignores one player answering several clubs' questions. "
        "Definitions are at the end."
    )
    L.append("")

    def block(fig: dict, fmt, extra=None) -> list[list[str]]:
        rows = []
        for s_, x in fig["strategies"].items():
            xc, d, dc = fig["club"]["strategies"].get(s_, {}), fig["diff"].get(s_), fig["club"]["diff"].get(s_)
            row = [LABELS[s_], f"{fmt(x['value'])} ({fmt(x['lo'])} to {fmt(x['hi'])})", f"{fmt(xc.get('lo'))} to {fmt(xc.get('hi'))}"]
            row += [extra(x)] if extra else []
            paired = f", paired on {d['paired_n']:,} questions ({pct(d['share'])} of {fig['n']:,}; groups counted over all questions)" if d and "paired_n" in d else ""
            row += [f"{_gap(d, _signed)}, {d['groups']:,} groups{paired}" if d else "", (_gap(dc, _signed) + paired) if dc else ""]
            rows.append(row)
        return rows

    L.append("Value created per budget euro (a pick that left is worth 0 at 24 months):")
    L.append("")
    L.append(_table(["Strategy", "Value per budget EUR (linked-pick interval)", "(window, club) interval", "Agent minus this strategy, linked-pick groups",
                     "Agent minus this strategy, (window, club) clusters"], block(vpb, num)))
    L.append("")
    ga = h["above_age_curve"]
    if ga["strategies"]:
        L.append("Growth above the age curve (mean log growth over valued picks with a curve value; the real signing only when it was in the 900-minute pool, "
                 "so agent minus actual signing is computed on the questions where both have a value, and its row gives how many):")
        L.append("")
        L.append(_table(["Strategy", "Mean log growth above the age curve (linked-pick interval)", "(window, club) interval", "Picks",
                         "Agent minus this strategy, linked-pick groups", "Agent minus this strategy, (window, club) clusters"],
                        block(ga, _signed, lambda x: f"{x['n']:,}")))
    else:
        L.append("Growth above the age curve: not available (these window results carry no age curve values).")
    L.append("")
    frows = []
    for w in report.windows:
        c = w.counts.get("age_curve_basis")
        if c:
            tot = sum(c.values())
            frows.append([w.as_of.isoformat(), f"{tot:,}", pct(c.get("age", 0) / tot if tot else np.nan), pct(c.get("none", 0) / tot if tot else np.nan)])
    if frows:
        L.append(f"Age curve cells: share of each window's pool on the age-only fallback (its position group and age have fewer than {bl.AGE_CURVE_MIN_N} growth rows), "
                 "and with no curve value at all (the age is thin at every position, or no birth date):")
        L.append("")
        L.append(_table(["As of", "Pool", "Age-only fallback", "No curve value"], frows))
        L.append("")
    L.extend(age_curve_lines(report, src) if ga["strategies"] else [])
    L.append(f"Agent pick reuse by window, all windows ({_years(report.windows)}):")
    L.append("")
    rows = [[r["as_of"], f"{r['questions']:,}", f"{r['distinct']:,}", str(r["max_reuse"])] for r in aw["pick_reuse"]["windows"]]
    for label, o in ((f"Headline {a} to {b}", h["pick_reuse"]["overall"]), ("All windows", aw["pick_reuse"]["overall"])):
        rows.append([label, f"{o['questions']:,}", f"{o['distinct']:,} ({o['distinct_players']:,} players)",
                     f"{o['max_reuse']} ({o['max_reuse_player']} for one player across windows)"])
    L.append(_table(["As of", "Questions", "Distinct picks", "Most questions for one pick"], rows))
    L.append("")
    dp = h.get("distinct_picks") or {}
    if dp:
        L.append(f"Distinct picks by strategy, headline {a} to {b} (the same solved questions; fewer distinct picks means one player answers more questions):")
        L.append("")
        L.append(_table(["Strategy", "Questions with a pick", "Distinct (window, player) picks", "Distinct players"],
                        [[LABELS[k], f"{v['questions']:,}", f"{v['distinct']:,}", f"{v['distinct_players']:,}"] for k, v in dp.items()]))
        L.append("")
    return L


def _range(lo, hi, fmt) -> str:
    return "n/a" if lo is None else fmt(lo) if lo == hi else f"{fmt(lo)} to {fmt(hi)}"


def age_curve_lines(report: BacktestReport, src: str) -> list[str]:
    """Per window, what stands behind the age curve at ages 18 and 19 and how far it missed the window's pool there.
    Empty when no window carries those counts (window results written before they existed)."""
    ages = [str(a) for a in bl.YOUNG_AGES]
    ws = [w for w in report.windows if "age_curve" in w.counts and "age_curve_pool_residual" in w.counts]
    if not ws:
        return []
    rows, neg = [], {a: 0 for a in ages}
    for w in ws:
        c, r = w.counts["age_curve"], w.counts["age_curve_pool_residual"]
        row = [w.as_of.isoformat(), c.get("outcome_max_date") or "n/a", f"{c.get('rows', 0):,}"]
        for a in ages:
            x = c["ages"].get(a, {})
            if x.get("groups"):
                row.append(f"{_range(x['value_min'], x['value_max'], _signed)} ({_range(x['rows_min'], x['rows_max'], lambda v: f'{v:,}')} rows; "
                           f"own cell {x['own_cells']} of {x['groups']} groups)")
            else:
                row.append("n/a")
        for a in ages:
            x = r.get(a, {})
            m = x.get("mean_residual")
            row.append(f"{_signed(m)} ({x.get('n', 0):,})")
            neg[a] += int(m is not None and not _nan(m) and m < 0)
        rows.append(row)
    a18, a19 = ages
    min_n = ws[0].counts["age_curve"].get("min_n", bl.AGE_CURVE_MIN_N)
    L = [
        "The age curve value is a median (of ln growth per position group and age over the training cohorts), not a mean, so one breakout player does not move it. "
        f"Per window, the table gives the training rows behind the age-{a18} and age-{a19} values "
        f"(a position group's own cell when it has {min_n} growth rows, else every position at that age) and the mean residual, "
        "realised 24-month log growth minus the curve value, of that window's valued pool players at those ages; negative means the curve over-predicted them. "
        f"The mean residual is negative at {a18} in {neg[a18]} of {len(ws)} windows and at {a19} in {neg[a19]} of {len(ws)}. "
        f"Source: {src}; windows as of 1 July {_years(ws)}, pool outcomes 24 months later; each curve reads only outcomes dated before its window's as_of "
        "(the latest is in the second column).",
        "",
        _table(["As of", "Curve outcomes up to", "Curve growth rows", f"Age {a18} value (training rows)", f"Age {a19} value (training rows)",
                f"Pool mean residual at {a18} (players)", f"Pool mean residual at {a19} (players)"], rows),
        "",
    ]
    return L


ABLATION_HEADER = [
    "Rung", "Questions", "Agent median growth", "Agent minus Youngest, growth", "Beats position median", "Left",
    "Value per budget EUR, agent", "Value per budget EUR, Youngest", "Agent minus Youngest, value per budget EUR",
    "Growth above age curve, agent", "Agent minus Age curve, growth above age curve", "Distinct picks", "Most questions for one pick",
]


def _get(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _signed(v, digits: int = 3) -> str:
    return "n/a" if _nan(v) else f"{v:+.{digits}f}"


def _gap(d, fmt, unit: str = "") -> str:
    """'ahead, +0.391 (+0.171 to +0.621)': verdict, agent minus baseline, 95% interval; n/a without a value."""
    if not isinstance(d, dict) or _nan(d.get("value")):
        return "n/a"
    rng = "" if _nan(d.get("lo")) or _nan(d.get("hi")) else f" ({fmt(d['lo'])} to {fmt(d['hi'])})"
    return f"{d.get('verdict') or 'n/a'}, {fmt(d['value'])}{unit}{rng}"


def pp(x) -> str:
    return f"{x * 100:+.1f}"


def _int(v) -> str:
    return "n/a" if _nan(v) else f"{int(v):,}"


def ablation_table(entries: list[tuple[str, dict]], source: str | None = None) -> str:
    """Markdown ablation table, one row per rung. Each entry is (rung name, headline dict), the headline dict being
    the `headline` block of that rung's reports/backtest.json (or `report_json(...)["headline"]`). Keys a rung's
    JSON lacks (an earlier rung run before a metric existed) print as n/a.

    `source`, when given, is printed under the table. Every report figure names its source and as-of date, and the
    headline dicts carry neither, so the caller supplies that line (snapshot per rung, headline windows)."""
    rows = []
    for name, h in entries:
        v = _get(h, "intervals", "sign_one", "valued") or {}
        f = _get(h, "fair") or {}
        rows.append([
            name,
            _int(v.get("n")),
            spct(_get(v, "strategies", "agent", "growth", "value")),
            _gap(_get(v, "diff", "youngest", "growth"), pp, " pp"),
            pct(_get(v, "strategies", "agent", "beat_rate", "value")),
            pct(_get(v, "strategies", "agent", "left_share", "value")),
            num(_get(f, "value_per_budget", "strategies", "agent", "value")),
            num(_get(f, "value_per_budget", "strategies", "youngest", "value")),
            _gap(_get(f, "value_per_budget", "diff", "youngest"), _signed),
            _signed(_get(f, "above_age_curve", "strategies", "agent", "value")),
            _gap(_get(f, "above_age_curve", "diff", "age_curve"), _signed),
            _int(_get(f, "pick_reuse", "overall", "distinct")),
            _int(_get(f, "pick_reuse", "overall", "max_reuse")),
        ])
    table = _table(ABLATION_HEADER, rows)
    return f"{table}\n\n{source}" if source else table


# ---------------------------------------------------------------- markdown


def _metric_rows(m: dict, strategies=tuple(LABELS)) -> list[list[str]]:
    rows = []
    for s in strategies:
        if s not in m:
            continue
        x = m[s]
        growth = spct(x["growth"])
        if s == "random" and not _nan(x.get("growth_p05")):
            growth += f" ({spct(x['growth_p05'])} to {spct(x['growth_p95'])})"
        rows.append(
            [
                LABELS[s],
                growth,
                pct(x["beat_rate"]),
                pct(x["hit_rate"]),
                pct(x["left_share"]),
                pct(x["minutes_share"]),
                mult(x["regret"]),
                str(int(round(x.get("valued", 0)))),
            ]
        )
    return rows


METRIC_HEADER = ["Strategy", "Median growth vs season", "Beats position median", "Beats actual signing", "Left covered leagues", "Minutes share", "Median regret (x budget)", "Valued picks"]


def _squad_rows(m: dict) -> list[list[str]]:
    rows = []
    for s in LABELS:
        if s not in m:
            continue
        x = m[s]
        rows.append([LABELS[s], spct(x["growth"]), pct(x["beat_rate"]), pct(x["hit_rate"]), pct(x["left_share"]), pct(x["minutes_share"]), mult(x["regret"]), str(x["n"])])
    return rows


def _reliability_table(rows: list[dict]) -> str:
    if not rows:
        return "No labelled rows."
    return _table(
        ["Bin", "Mean predicted", "Observed", "n"],
        [[f"{r['bin_mid'] - 0.1:.1f} to {r['bin_mid'] + 0.1:.1f}", pct(r["predicted"]), pct(r["observed"]), str(r["n"])] for r in rows],
    )


METRIC_NAMES = {
    "growth": "median growth",
    "beat_rate": "share beating the position median",
    "hit_rate": "share beating the actual signing",
    "left_share": "share leaving the covered leagues",
    "minutes_share": "minutes share",
    "regret": "median regret",
}
CI_HEADER = ["Strategy", "Median growth vs season", "Beats position median", "Beats actual signing", "Left covered leagues", "Minutes share", "Median regret (x budget)"]


def _bare(v, kind: str) -> str:
    if _nan(v):
        return "n/a"
    if kind == "growth":
        return f"{v * 100:+.1f}"
    if kind == "regret":
        return f"{v:.2f}"
    return f"{v * 100:.1f}"


def ci_cell(d: dict, metric: str) -> str:
    """'+110.5% (+90.5 to +140.0)': point estimate and 95% interval."""
    v = d.get("value")
    main = spct(v) if metric == "growth" else (mult(v) if metric == "regret" else pct(v))
    if _nan(d.get("lo")) or _nan(d.get("hi")):
        return main
    return f"{main} ({_bare(d['lo'], metric)} to {_bare(d['hi'], metric)})"


def diff_text(d: dict, metric: str) -> str:
    """'+10.5 pp, 95% interval -12.3 to +40.0' (regret in multiples of the budget)."""
    if _nan(d.get("value")):
        return "n/a"
    if metric == "regret":
        unit, f = "x", (lambda x: f"{x:+.2f}")
    else:
        unit, f = " pp", (lambda x: f"{x * 100:+.1f}")
    if _nan(d.get("lo")) or _nan(d.get("hi")):
        return f"{f(d['value'])}{unit}"
    return f"{f(d['value'])}{unit}, 95% interval {f(d['lo'])} to {f(d['hi'])}"


def diff_cell(d: dict, metric: str) -> str:
    return "n/a" if _nan(d.get("value")) else f"{d['verdict']}, {diff_text(d, metric)}"


def ahead_line(diffs: dict, metric: str) -> str:
    """'ahead of X (...); tie with Y (...); behind Z (...)' for one metric.

    A baseline is listed as ahead or behind only when the 95% interval of the difference excludes zero;
    an interval that crosses zero is a tie.
    """
    groups: dict[str, list[str]] = {"ahead": [], "tie": [], "behind": []}
    for b, d in diffs.items():
        m = d.get(metric)
        if not m or m["verdict"] not in groups:
            continue
        label = LABELS.get(b, b)
        if metric == "hit_rate" and b == "actual_signing":
            label = "a coin flip (50%)"
        groups[m["verdict"]].append(f"{label} ({diff_text(m, metric)})")
    parts = []
    if groups["ahead"]:
        parts.append("ahead of " + "; ".join(groups["ahead"]))
    if groups["tie"]:
        parts.append("tie with " + "; ".join(groups["tie"]))
    if groups["behind"]:
        parts.append("behind " + "; ".join(groups["behind"]))
    return ", ".join(parts) if parts else "n/a"


def _ci_rows(view: dict) -> list[list[str]]:
    rows = []
    for s in LABELS:
        x = view.get("strategies", {}).get(s)
        if x is None:
            continue
        rows.append([LABELS[s]] + [ci_cell(x[m], m) if not (m == "hit_rate" and s == "actual_signing") else "n/a" for m in st.METRICS])
    return rows


def _diff_rows(view: dict) -> list[list[str]]:
    rows = []
    for b in LABELS:
        d = view.get("diff", {}).get(b)
        if d is None:
            continue
        label = LABELS[b] + (" (beats actual: agent minus 50%)" if b == "actual_signing" else "")
        rows.append([label] + [diff_cell(d[m], m) for m in st.METRICS])
    return rows


def _verdicts(view: dict, b: str, metrics) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"ahead": [], "tie": [], "behind": []}
    for m in metrics:
        d = view.get("diff", {}).get(b, {}).get(m)
        if d and d["verdict"] in out:
            out[d["verdict"]].append(f"{METRIC_NAMES[m]} ({diff_text(d, m)})")
    return out


def _join(items: list[str]) -> str:
    return "; ".join(items) if items else "none"


def left_share_clause(view: dict, b: str, who: str, more: str, fewer: str, same: str) -> str:
    """The agent's left share against baseline `b`, worded from that comparison's verdict.

    Lower is better for the left share, so 'behind' means the agent loses more and 'ahead' fewer; a tie says so.
    'more often than the real signings (9.8% against 3.1%; +6.7 pp, 95% interval +3.7 to +10.0)'.
    """
    s = view.get("strategies", {})
    a, o = pct(s.get("agent", {}).get("left_share", {}).get("value")), pct(s.get(b, {}).get("left_share", {}).get("value"))
    d = view.get("diff", {}).get(b, {}).get("left_share", {})
    head = {"behind": f"{more} {who}", "ahead": f"{fewer} {who}", "tie": f"{same} {who}, a tie"}.get(d.get("verdict"), f"with no verdict against {who}")
    return f"{head} ({a} against {o}; {diff_text(d, 'left_share')})"


def reuse_clause(conc: dict) -> str:
    """'Youngest reuses more than the agent (12.6 questions per pick against 3.9)', from the concentration figures; '' if missing."""
    a, y = conc.get("agent", {}).get("questions_per_pick"), conc.get("youngest", {}).get("questions_per_pick")
    if _nan(a) or _nan(y):
        return ""
    ra, ry = round(a, 1), round(y, 1)
    word = "more than" if ry > ra else "less than" if ry < ra else "as much as"
    return f"Youngest reuses {word} the agent ({ry:.1f} questions per pick against {ra:.1f})"


def summary_lines(an: dict) -> list[str]:
    """The plain 'what the agent is and is not better at' bullets, built from the headline intervals."""
    h = an.get("headline", {}).get("sign_one", {})
    val, ll, dis = h.get("valued", {}), h.get("leavers_lost", {}), h.get("distinct", {})
    if not val.get("strategies"):
        return ["No headline window in this run."]
    sv, sl = val["strategies"], ll["strategies"]
    L = []
    # 1. real signings
    dg, dgl = val["diff"]["actual_signing"]["growth"], ll["diff"]["actual_signing"]["growth"]
    word = {"ahead": "leads", "tie": "is tied with", "behind": "trails"}
    L.append(
        f"- Against the clubs' real signings the agent {word.get(dg['verdict'], 'compares with')} them on median growth: "
        f"{spct(sv['agent']['growth']['value'])} against {spct(sv['actual_signing']['growth']['value'])} ({diff_text(dg, 'growth')}). "
        f"Counting picks that left as losses it {word.get(dgl['verdict'], 'compares with')} them: {spct(sl['agent']['growth']['value'])} against "
        f"{spct(sl['actual_signing']['growth']['value'])} ({diff_text(dgl, 'growth')})."
    )
    hv, hl = val["diff"]["actual_signing"]["hit_rate"], ll["diff"]["actual_signing"]["hit_rate"]
    hit_word = {"ahead": "more often than not", "tie": "no more often than a coin flip", "behind": "less often than not"}
    L.append(
        f"- Question by question the margin is thin. The agent's pick grew more than the real signing in {ci_cell(sv['agent']['hit_rate'], 'hit_rate')} "
        f"of questions where both were still valued ({hit_word.get(hv['verdict'], 'n/a')}), and in {ci_cell(sl['agent']['hit_rate'], 'hit_rate')} "
        f"when a pick that left counts as a loss ({hit_word.get(hl['verdict'], 'n/a')}). Its picks leave the covered leagues "
        f"{left_share_clause(val, 'actual_signing', 'the real signings', 'more often than', 'less often than', 'about as often as')}."
    )
    # 2. youngest
    core = ["growth", "beat_rate", "hit_rate"]
    yv, yl = _verdicts(val, "youngest", core), _verdicts(ll, "youngest", core)
    n_core = 2 * len(core)
    counts = {k: len(yv[k]) + len(yl[k]) for k in ("ahead", "tie", "behind")}
    if counts["tie"] == n_core:
        lead = "is statistically tied on growth, beat rate and hit rate, with leavers excluded and with leavers as losses"
    elif counts["ahead"] == n_core:
        lead = "is ahead on growth, beat rate and hit rate in both views"
    elif counts["behind"] == n_core:
        lead = "is behind on growth, beat rate and hit rate in both views"
    else:
        lead = "has mixed results"
    L.append(
        f"- Against the one-line rule \"sign the youngest affordable player\" the agent {lead}. "
        f"Leavers excluded: tie on {_join(yv['tie'])}; ahead on {_join(yv['ahead'])}; behind on {_join(yv['behind'])}. "
        f"Leavers as losses: tie on {_join(yl['tie'])}; ahead on {_join(yl['ahead'])}; behind on {_join(yl['behind'])}."
    )
    if dis.get("strategies"):
        dd = dis["diff"]["youngest"]["growth"]
        L.append(
            f"- Counted once per distinct pick, Youngest's median growth is {spct(dis['strategies']['youngest']['growth']['value'])} against the agent's "
            f"{spct(dis['strategies']['agent']['growth']['value'])} (agent minus Youngest {diff_text(dd, 'growth')}, {dd['verdict']})."
        )
    # 3. edges
    edge = ["left_share", "minutes_share", "regret"]
    ev = _verdicts(val, "youngest", edge)
    rl = ll["diff"]["youngest"]["regret"]
    line = (
        f"- Where the intervals support a real edge over Youngest: {_join(ev['ahead'])}. "
        f"Ties: {_join(ev['tie'])}. Behind: {_join(ev['behind'])}. "
        f"Regret with leavers as losses: {rl['verdict']} ({diff_text(rl, 'regret')})."
    )
    if dis.get("strategies"):
        dv = _verdicts(dis, "youngest", edge)
        line += f" Weighted once per distinct pick: ahead on {_join(dv['ahead'])}; tie on {_join(dv['tie'])}; behind on {_join(dv['behind'])}."
    L.append(line)
    # 4. weak baselines
    rest = []
    for b in ("age_curve", "max_mv", "most_minutes", "random"):
        if b not in val["diff"]:
            continue
        not_ahead = [METRIC_NAMES[m] for m in core if val["diff"][b][m]["verdict"] != "ahead" or ll["diff"].get(b, {}).get(m, {}).get("verdict") != "ahead"]
        rest.append(f"{LABELS[b]}: {'ahead on growth, beat rate and hit rate in both views' if not not_ahead else 'not clearly ahead on ' + ', '.join(not_ahead)}")
    if rest:
        L.append("- Against the other baselines: " + "; ".join(rest) + ".")
    sq = an.get("headline", {}).get("squad_fill", {})
    if sq.get("valued", {}).get("diff", {}).get("youngest"):
        gl = sq["leavers_lost"]["diff"]
        rel = {"ahead": "ahead of", "tie": "tied with", "behind": "behind", "n/a": "not comparable with"}
        L.append(
            f"- squad_fill ({sq['valued']['n']:,} club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: "
            f"the agent is {rel.get(gl['actual_signing']['growth']['verdict'], 'compared with')} the clubs' actual squads ({diff_text(gl['actual_signing']['growth'], 'growth')}) "
            f"and {rel.get(gl['youngest']['growth']['verdict'], 'compared with')} Youngest ({diff_text(gl['youngest']['growth'], 'growth')}). Agent squads lose "
            + " and ".join(left_share_clause(sq["valued"], b, who, "a larger share of members than", "a smaller share of members than", "about the same share of members as")
                           for b, who in (("actual_signing", "the actual squads"), ("youngest", "Youngest")))
            + "."
        )
        bw = an.get("headline", {}).get("squad_by_window", [])
        ok = [r for r in bw if r.get("agent") is not None and r.get("youngest") is not None]
        if ok:
            gv = sq["valued"]["diff"]["youngest"]["growth"]
            L.append(
                f"- squad_fill against Youngest, valued members: {diff_text(gv, 'growth')} ({gv['verdict']}). The interval resamples players shared across "
                f"club-windows (one agent pick sits in up to {an['headline'].get('squad_concentration', {}).get('agent', {}).get('max_reuse', 'n/a')} portfolios). "
                f"By window, the agent's median squad growth is above Youngest's in {sum(r['agent'] > r['youngest'] for r in ok)} of {len(ok)} headline windows"
                + ("; too few windows to test, so this is not evidence of a lead." if gv["verdict"] == "tie" else ".")
            )
    c = an.get("headline", {}).get("concentration", {}).get("agent")
    if c:
        L.append(
            f"- The agent reuses players: {c['questions']:,} questions are answered by {c['distinct']:,} distinct (window, player) picks; "
            f"the top 10% of picks ({c['top10_picks']}) answer {pct(c['top10_share'])} of questions, one player up to {c['max_reuse']}. "
            + (f"{reuse}. " if (reuse := reuse_clause(an["headline"]["concentration"])) else "")
            + "Every interval resamples a reused player as one block, on both sides of a comparison, so this reuse widens the intervals "
            "instead of counting as independent evidence."
        )
    return L


def _window_table(an: dict, ws: list[WindowResult], metric: str) -> str:
    rows = []
    for w in ws:
        v = an["windows"].get(w.as_of.isoformat(), {}).get("sign_one", {}).get("valued", {})
        rows.append([w.as_of.isoformat()] + [diff_cell(v.get("diff", {}).get(b, {}).get(metric, {}), metric) for b in LABELS if b != "agent"])
    return _table(["As of"] + [LABELS[b] for b in LABELS if b != "agent"], rows)


def _concentration_rows(c: dict) -> list[list[str]]:
    return [[LABELS[s], f"{x['questions']:,}", f"{x['distinct']:,}", f"{x['questions_per_pick']:.1f}", pct(x["top10_share"]), str(x["max_reuse"])]
            for s, x in c.items()]


def _subset_points(df: pd.DataFrame, rnd: dict) -> dict:
    """Point estimates, valued basis, for every strategy on a subset of questions."""
    if df.empty:
        return {}
    out = {}
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for s_, mets in st.sign_one_arrays(df, "valued").items():
            out[s_] = {m: float(np.expm1(np.nanmedian(x))) if m == "growth" else float(np.nanmedian(x)) if m == "regret" else float(np.nanmean(x))
                       for m, x in mets.items()}
        if rnd:
            out["random"] = st._random_point(st.sign_one_random(df, rnd, "valued"))
    return out


def question_subsets(sel: pd.DataFrame) -> list[tuple[str, np.ndarray]]:
    """Subsets by how the question was found and whether a fee was paid (movers questions only; empty otherwise)."""
    if "detected_by" not in sel or not sel["question_source"].isin(["movers", "loan_made_permanent"]).any():
        return []
    det = sel["detected_by"].astype(object)
    fee = sel["fee_check"].astype(float)
    dated = pd.to_datetime(sel["transfer_date"]) < pd.to_datetime(sel["as_of"])
    out = [
        ("Detected by appearance only", (det == "appearance").to_numpy()),
        ("Detected by appearance and transfers row", (det == "both").to_numpy()),
        ("Detected by transfers row only", (det == "transfer_row").to_numpy()),
        ("Loan made permanent", (sel["question_source"] == "loan_made_permanent").to_numpy()),
        ("Fee paid (fee above 0)", (fee > 0).to_numpy()),
        ("No fee (free, loan, undisclosed or no transfers row)", ~(fee > 0).to_numpy()),
        ("Move dated in June, before as_of", dated.to_numpy()),
    ]
    if "actual_is_buyers_own" in sel:
        out.append(("Real signing already at the buyer at as_of", sel["actual_is_buyers_own"].astype(bool).to_numpy()))
    return out


def fee_recorded_lines(an: dict) -> list[str]:
    """The headline's rows restricted to the questions whose real signing has a recorded fee above 0, beside the
    headline table (same windows, questions, picks, bootstrap and seed; `stats.analyse` "fee_recorded")."""
    fr = an.get("headline", {}).get("fee_recorded") or {}
    if not fr.get("valued", {}).get("n"):
        return []
    n_all = an["headline"]["sign_one"]["valued"].get("n", 0)
    L = [
        f"### Headline questions whose real signing paid a fee ({fr['valued']['n']:,} of {n_all:,})",
        "",
        "The same questions, picks and bootstrap as the two tables above, restricted to those whose real signing has a fee above 0 in "
        "its `transfers` row (`fee_check`); free moves, loans, undisclosed fees and moves with no `transfers` row are left out. Not the "
        "\"Fee-paid questions only\" section below, which is a separate question set (fee-paid signings by any buyer, 1 July to 31 August).",
        "",
    ]
    for key, title in [("valued", "Valued picks"), ("leavers_lost", "Leavers counted as losses")]:
        L += [f"{title}:", "", _table(CI_HEADER, _ci_rows(fr[key])), "", _table(["Agent minus"] + CI_HEADER[1:], _diff_rows(fr[key])), ""]
    return L


def fee_paid_block(report: BacktestReport) -> dict:
    """The secondary table as data: the same windows on the old fee-paid question set, sign_one only.

    Keys: available, headline_years, windows (per window: as_of, questions, priced, solved,
    buyer_in_covered_league, also_movers_question, seconds), and for the headline years "sign_one"
    (pooled metrics and by_position, the fields of the headline sign_one block) and "intervals"
    (sign_one views valued and leavers_lost). Empty windows and no "sign_one" when not run.
    """
    a, b = report.headline_years
    fp = report.fee_paid
    out: dict = {"available": bool(fp), "headline_years": [a, b], "windows": []}
    movers = {w.as_of: w for w in report.windows}
    for w in fp:
        mw = movers.get(w.as_of)
        keys = set(zip(mw.cases["player_id"], mw.cases["to_club_id"])) if mw is not None and len(mw.cases) else set()
        both = sum((p_, c) in keys for p_, c in zip(w.cases["player_id"], w.cases["to_club_id"])) if len(w.cases) else 0
        out["windows"].append({"as_of": w.as_of.isoformat(), "questions": w.counts["questions"], "priced": w.counts["priced"],
                               "solved": w.counts["optimal"], "buyer_in_covered_league": w.counts["buyer_in_covered_league"],
                               "also_movers_question": both if mw is not None else None, "seconds": w.seconds})
    head = _in(fp, (a, b))
    df, rnd = st.sign_one_frame(head)
    if len(df):
        out["sign_one"] = pooled(head) | {"by_position": by_position(head)}
        out["intervals"] = st.sign_one_views(df, rnd, views=("valued", "leavers_lost"))
        out["n"] = int(len(df))
    return out


def fee_paid_section(report: BacktestReport, src: str, block: dict) -> list[str]:
    """The secondary table: the same windows on the old fee-paid question set (any buyer, 1 July to 31 August)."""
    a, b = report.headline_years
    L = ["## Fee-paid questions only", ""]
    if not block["available"]:
        L += ["Not run in this report (`uv run tda backtest` runs it unless given --skip-fee-paid).", ""]
        return L
    L.append(
        "The old sign_one question set, run as its own backtest on the same windows, models and pools: real fee-paid signings dated 1 July to 31 August, "
        "any buyer (clubs outside the covered leagues included), one question per signing. Same pricing, solver and baselines as the headline. "
        "This table covers sign_one only: squad_fill is posed by the fee-paid signings in both runs, so the Squad fill section is already on this set. "
        f"Source: {src}."
    )
    L.append("")
    rows = [[w["as_of"], f"{w['questions']:,}", f"{w['priced']:,}", f"{w['solved']:,}",
             pct(w["buyer_in_covered_league"] / w["priced"]) if w["priced"] else "n/a",
             f"{w['also_movers_question']:,}" if w["also_movers_question"] is not None else "n/a", f"{w['seconds']:.0f}s"]
            for w in block["windows"]]
    L.append(_table(["As of", "Signings", "Priced", "Solved", "Buyer in covered league", "Also a movers question", "Runtime"], rows))
    L.append("")
    L.append("Also a movers question: evaluated fee-paid questions whose (player, buying club) is an evaluated sign_one question of the headline set in the same window.")
    L.append("")
    if "intervals" not in block:
        return L
    for key, title in [("valued", "valued picks"), ("leavers_lost", "leavers counted as losses")]:
        L.append(f"### Fee-paid questions only, {a} to {b}, {title} ({block['n']:,} questions)")
        L.append("")
        L.append(_table(CI_HEADER, _ci_rows(block["intervals"][key])))
        L.append("")
        L.append(_table(["Agent minus"] + CI_HEADER[1:], _diff_rows(block["intervals"][key])))
        L.append("")
    return L


FEE_MODEL_METHOD = f"as-of market value x fee model prediction at as_of for the question's buying club: {price_model.FEE_MODEL_BASIS}"


def report_price_model(report: BacktestReport) -> str:
    """The price model every window was computed with (`WindowResult.price_model`), the fee-paid run's
    windows included. Windows saved before the field existed were flat. Raises if the windows disagree."""
    models = {getattr(w, "price_model", "flat") for w in [*report.windows, *report.fee_paid]}
    if len(models) > 1:
        raise ValueError(f"windows were priced by different models: {sorted(models)}; rerun them under one PRICE_MODEL")
    return models.pop() if models else price_model.PRICE_MODEL


def price_method(model: str) -> str:
    """The price basis in the Method paragraph, for price model `model`."""
    if model == "fee_model":
        return FEE_MODEL_METHOD
    return "as-of market value x fee/value ratio fitted on fees before as_of"


def price_definition(model: str) -> str:
    """The price basis in the Definitions list, for price model `model`."""
    if model == "fee_model":
        return f"{FEE_MODEL_METHOD} (`backend/data/fee_model.py`)"
    return "as-of market value x median fee/value ratio over fee-paid transfers before as_of (`backend/data/price.py`)"


def render_markdown(report: BacktestReport, an: dict | None = None) -> str:
    ws = report.windows
    model = report_price_model(report)
    an = an if an is not None else st.analyse(report)
    dv = report.data_version
    a, b = report.headline_years
    head = report.headline()
    src = f"pinned snapshot `{dv}` of transfermarkt-datasets ({DATASET_URL})"
    qs = question_source(ws)
    L: list[str] = []
    L.append("# Walk-forward backtest")
    L.append("")
    L.append(
        f"Source: {src}. Windows as of 1 July {_years(ws)}; {QUESTION_TEXT[qs]}; "
        f"outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). "
        f"Generated {report.generated} by `uv run tda backtest`; window compute time {sum(w.seconds for w in ws) / 60:.1f} minutes in total."
    )
    L.append("")
    L.append(
        "Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) "
        f"at the signing's sub_position, with budget = the signing's own proxied price ({price_method(model)}). Baselines choose from the same affordable pool. Models are retrained per window on "
        "outcomes dated before its as_of. squad_fill is posed by the fee-paid signings (1 July to 31 August) whatever the sign_one question set. "
        "Definitions are at the end."
    )
    L.append("")
    if qs == "movers":
        L.append(
            "Selection on the outcome: an \"appearance\" or \"appearance and transfers row\" question exists only because the real signing "
            "played a league game for the buyer by 15 October, and a player bought and moved on in the same summer is dropped. Agent and "
            "baseline picks carry no such condition. This favours the Actual signing on minutes share and left share, and through them on "
            "agent minus actual and hit rate. The \"Detected by\" rows of the subsets table show the size of the gap; the fee-paid table "
            "has no such condition."
        )
        L.append("")

    # What the agent is and is not better at
    L.append(f"## What the agent is and is not better at ({a} to {b})")
    L.append("")
    L.append(
        f"Read from the 95% intervals below (bootstrap that resamples a reused player as one block on both sides of each comparison, {st.RESAMPLES:,} resamples, seed {st.SEED}). "
        "A difference counts as a lead only when its interval excludes zero; otherwise it is a tie. "
        f"Source: {src}; windows as of 1 July {_years(head)}; outcomes 24 months later."
    )
    L.append("")
    L.extend(summary_lines(an))
    L.append("")

    # Headline
    L.append(f"## Headline ({a} to {b})")
    L.append("")
    L.append(WEIGHTS_TUNED_NOTE)
    L.append("")
    if head:
        h = an["headline"]["sign_one"]
        pm = pooled(head)
        L.append(
            f"sign_one, {sum(w.counts['optimal'] for w in head):,} questions pooled over the windows as of 1 July {_years(head)}, "
            f"{h['valued']['clusters']:,} resampled groups for the agent (questions linked by a shared agent pick or real signing); agent minus "
            + ", ".join(f"{LABELS[b_]} {n_:,}" for b_, n_ in h['valued']['units'].get('pairs', {}).items()) + f" groups. Source: {src}. "
            "Each cell: point estimate, then its 95% interval in brackets (percent, or multiples of the budget for regret)."
        )
        L.append("")
        L.append("### Valued picks (picks that left are excluded and counted in the left share)")
        L.append("")
        L.append(_table(CI_HEADER, _ci_rows(h["valued"])))
        L.append("")
        L.append(
            "Valued picks per strategy: " + ", ".join(f"{LABELS[s]} {int(round(pm[s].get('valued', 0))):,}" for s in LABELS if s in pm)
            + f" of {sum(w.counts['optimal'] for w in head):,}. Random: the bracket on its point estimate is the bootstrap interval, not the spread across draws "
            f"(that spread, 5th to 95th percentile of the per-draw median growth, is {spct(pm['random'].get('growth_p05'))} to {spct(pm['random'].get('growth_p95'))})."
        )
        L.append("")
        L.append("### Leavers counted as losses")
        L.append("")
        L.append(
            "A pick that left the covered leagues counts as growth -100%, never beats the position median, loses to a still-valued real signing, "
            "and creates minus its price in value (regret on that basis). Questions where both players left are dropped from the hit rate."
        )
        L.append("")
        L.append(_table(CI_HEADER, _ci_rows(h["leavers_lost"])))
        L.append("")
        L.extend(fee_recorded_lines(an))
        L.append("### Once per distinct pick")
        L.append("")
        L.append(
            "Valued basis; each question weighted 1 / (questions the same strategy answered with the same player in the same window), "
            "so every distinct pick counts once. Random has no fixed picks and is left out."
        )
        L.append("")
        L.append(_table(CI_HEADER, _ci_rows(h["distinct"])))
        L.append("")
        for key, title in [("valued", "valued picks"), ("leavers_lost", "leavers counted as losses"), ("distinct", "once per distinct pick")]:
            L.append(f"### Agent minus each baseline, {title}")
            L.append("")
            L.append(
                "Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. "
                "Growth and rates in percentage points; regret in multiples of the budget."
            )
            L.append("")
            L.append(_table(["Baseline"] + CI_HEADER[1:], _diff_rows(h[key])))
            L.append("")
        L.append("### Agent against each baseline, pooled and by window")
        L.append("")
        for metric in ["growth", "beat_rate", "hit_rate"]:
            L.append(f"- Pooled {a} to {b}, {METRIC_NAMES[metric]}, valued picks: {ahead_line(h['valued']['diff'], metric)}.")
            L.append(f"- Pooled {a} to {b}, {METRIC_NAMES[metric]}, leavers as losses: {ahead_line(h['leavers_lost']['diff'], metric)}.")
        L.append("")
        for metric in ["growth", "beat_rate", "hit_rate"]:
            note = " (the Actual signing column is the agent's hit rate minus 50%)" if metric == "hit_rate" else ""
            L.append(f"Agent minus baseline by window, {METRIC_NAMES[metric]}, valued picks{note}:")
            L.append("")
            L.append(_window_table(an, head, metric))
            L.append("")
        L.append("### Pick concentration")
        L.append("")
        L.append(
            "Distinct picks are (window, player) pairs. Top 10% share: the share of questions answered by the most reused tenth of a strategy's distinct picks. "
            f"Pooled {a} to {b}. Source: {src}."
        )
        L.append("")
        conc_header = ["Strategy", "Questions", "Distinct picks", "Questions per pick", "Top 10% share", "Most questions for one pick"]
        L.append(_table(conc_header, _concentration_rows(an["headline"]["concentration"])))
        L.append("")
        crow = []
        for w in ws:
            c = an["windows"].get(w.as_of.isoformat(), {}).get("concentration", {}).get("agent")
            if c:
                crow.append([w.as_of.isoformat(), f"{c['questions']:,}", f"{c['distinct']:,}", f"{c['questions_per_pick']:.1f}", pct(c["top10_share"]), str(c["max_reuse"])])
        L.append("Agent picks by window:")
        L.append("")
        L.append(_table(["As of", "Questions", "Distinct picks", "Questions per pick", "Top 10% share", "Most questions for one pick"], crow))
        L.append("")
        sc = an["headline"].get("squad_concentration", {})
        if sc:
            L.append(f"squad_fill, pooled {a} to {b}: slots filled per strategy, distinct (window, player) picks, and the most club-windows one player sits in. "
                     "Shared players tie portfolios together, which is why the squad_fill intervals resample players as well as club-windows.")
            L.append("")
            L.append(_table(["Strategy", "Slots", "Distinct picks", "Slots per pick", "Top 10% share of slots", "Most club-windows for one pick"],
                            [[LABELS[s_], f"{x['slots']:,}", f"{x['distinct']:,}", f"{x['slots_per_pick']:.1f}", pct(x["top10_share"]), str(x["max_reuse"])] for s_, x in sc.items()]))
            L.append("")
        L.append("### Coverage")
        L.append("")
        L.append(f"80% interval coverage, whole pool, pooled: {pct(pooled_coverage(head, 'pool'))} (target 80%); on the agent's picks: {pct(pooled_coverage(head, 'picks'))}.")
        L.append("")
    else:
        L.append("No headline window in this run.")
        L.append("")
    if qs == "movers":
        an.setdefault("fee_paid", fee_paid_block(report))
        L.extend(fee_paid_section(report, src, an["fee_paid"]))

    if head:
        L.extend(fair_lines(report, an))

    # Per window counts
    L.append("## Windows")
    L.append("")
    L.append(f"Source: {src}; training sizes from the window's model bundle (`train_models(con, as_of)`).")
    L.append("")
    rows = []
    for w in ws:
        c, bi = w.counts, w.bundle_info
        rows.append(
            [
                w.as_of.isoformat(),
                f"{c['questions']:,}",
                f"{c['priced']:,}",
                f"{c['optimal']:,}",
                str(c["empty_pool"]),
                f"{c['distinct_agent_picks']:,}",
                pct(c["buyer_in_covered_league"] / c["priced"]) if c["priced"] else "n/a",
                pct(c["actual_in_pool"] / c["priced"]) if c["priced"] else "n/a",
                f"{c['pool_size']:,}",
                pct(c["pool_left"] / c["pool_size"]) if c["pool_size"] else "n/a",
                pct((w.cases["actual_valuation_age_days"] > 365).mean()) if "actual_valuation_age_days" in w.cases and len(w.cases) else "n/a",
                f"{bi['train_growth_rows']:,}",
                f"{bi['calibration_growth_rows']:,}",
                f"{w.seconds:.0f}s",
            ]
        )
    L.append(
        _table(
            ["As of", "Signings", "Priced", "Solved", "Empty pool", "Distinct agent picks", "Buyer in covered league", "Signing in 900-min pool",
             "Pool", "Pool left", "Signing valued over 365 days before", "Train rows", "Calibration rows", "Runtime"],
            rows,
        )
    )
    L.append("")
    L.append(
        WINDOWS_NOTE[qs] + " Priced: the player has a valuation before as_of. "
        "Empty pool: no candidate at that position within budget. Pool left: pool players with no valuation 24 months on. "
        "Signing valued over 365 days before: the real signing's latest valuation is older than the pool's recency limit; it is still priced from it."
    )
    L.append("")

    # Baselines
    L.append("## Baselines")
    L.append("")
    L.append(f"Agent against {len(bl.BASELINES)} baselines, sign_one, per window. Each figure: questions solved in that window, outcomes 24 months after its as_of. " f"Source: {src}.")
    L.append("")
    for w in ws:
        L.append(f"### As of {w.as_of.isoformat()}")
        L.append("")
        L.append(_table(METRIC_HEADER, _metric_rows(w.metrics)))
        L.append("")
    L.append(f"### Pooled, all windows ({_years(ws)})")
    L.append("")
    L.append(_table(METRIC_HEADER, _metric_rows(pooled(ws))))
    L.append("")
    # subsets
    L.append(f"### Subsets ({a} to {b})")
    L.append("")
    if head:
        sel, rnd = st.sign_one_frame(head)
        subsets = [
            ("All questions", np.ones(len(sel), dtype=bool)),
            ("Buyer in a covered league", sel["buyer_league"].notna().to_numpy()),
            ("Buyer outside the covered leagues", sel["buyer_league"].isna().to_numpy()),
            ("Actual signing in the 900-minute pool", sel["actual_in_pool"].astype(bool).to_numpy()),
            ("Actual signing outside the pool", ~sel["actual_in_pool"].astype(bool).to_numpy()),
        ] + question_subsets(sel)
        if "actual_is_buyers_own" in sel:
            own = sel["actual_is_buyers_own"].astype(bool).to_numpy()
            subsets.insert(4, ("Actual signing in the pool and not already at the buyer", sel["actual_in_pool"].astype(bool).to_numpy() & ~own))
        subsets = [x for x in subsets if x[1].any()]
        pts = [(name, int(m.sum()), _subset_points(sel[m].reset_index(drop=True), {k: v[m] for k, v in rnd.items()})) for name, m in subsets]
        for metric in ["growth", "beat_rate", "hit_rate", "left_share", "minutes_share"]:
            basis = "every pick" if metric == "left_share" else "valued picks"
            L.append(f"{METRIC_NAMES[metric].capitalize()}, {basis}, every strategy:")
            L.append("")
            rows = []
            for name, n, p in pts:
                fmt = spct if metric == "growth" else pct
                rows.append([name, f"{n:,}"] + [fmt(p.get(st_, {}).get(metric)) if not (metric == "hit_rate" and st_ == "actual_signing") else "n/a" for st_ in LABELS])
            L.append(_table(["Subset", "Questions"] + [LABELS[x] for x in LABELS], rows))
            L.append("")
        L.append(
            "The agent chooses only from the 900-minute pool; most real signings come from outside it. "
            + ("The row \"Actual signing in the pool and not already at the buyer\" compares like with like: every strategy could pick the same players."
               if qs == "movers" else
               "The row \"Actual signing in the 900-minute pool\" compares like with like: every strategy chose from the same players.")
        )
        L.append("")
        if qs == "movers":
            L.append(
                "Movers questions only have buyers in the covered leagues, so there is no \"outside\" row. Detected by: the first league appearance "
                "for a new club (appearance), the same plus a `transfers` row into that club (appearance and transfers row), or a `transfers` row "
                "alone. Fee: the `transfers` row's fee; free, loan, undisclosed and no-row moves have none. A move dated in June sits before as_of, so the "
                "player is usually already at the buyer in the as-of data: when he is in the 900-minute pool he counts as the buyer's own player "
                "and is excluded from every strategy's pool for that question (row \"Real signing already at the buyer at as_of\"). "
                "So \"Actual signing in the 900-minute pool\" does not mean every strategy could have picked him; the row \"Actual signing in the pool "
                "and not already at the buyer\" does. A loan made permanent (his latest summer row goes to a club he played for in the 12 months "
                "before 1 July) counts as transfers row only."
            )
            L.append("")
        for lkey, what in [("like_for_like", "whose real signing was in the pool"),
                           ("like_for_like_pickable", "whose real signing was in the pool and not already the buyer's own player, so every strategy could pick him")]:
            lfl = an["headline"].get(lkey, {})
            if not lfl.get("valued", {}).get("n"):
                continue
            L.append(f"#### Like for like with intervals ({lfl['valued']['n']:,} questions {what})")
            L.append("")
            for key, title in [("valued", "Valued picks"), ("leavers_lost", "Leavers counted as losses")]:
                L.append(f"{title}:")
                L.append("")
                L.append(_table(CI_HEADER, _ci_rows(lfl[key])))
                L.append("")
                L.append(_table(["Agent minus"] + CI_HEADER[1:], _diff_rows(lfl[key])))
                L.append("")

    # Squad fill
    L.append("## Squad fill")
    L.append("")
    L.append(
        "One question per club with 2 or more priced fee-paid signings dated 1 July to 31 August (the same set whatever the sign_one questions): "
        "slots are their positions, the budget their total proxied price. "
        "Every strategy works to that one shared budget: the agent solves the MILP; each baseline fills the slots in signing order, taking its rule's "
        "best candidate (Random: a uniform draw) among those whose price still leaves enough budget to fill the remaining slots with the cheapest "
        "players at their positions; no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. "
        f"Intervals: club-windows share players (see Pick concentration), so the bootstrap resamples club-windows and (window, player) picks together, "
        f"{st.RESAMPLES:,} resamples, seed {st.SEED}; see Definitions. Source: {src}."
    )
    L.append("")
    sq = an["headline"].get("squad_fill", {})
    if head and sq.get("valued", {}).get("n"):
        L.append(f"### Pooled ({a} to {b}), {sq['valued']['n']:,} club-windows")
        L.append("")
        for key, title in [("valued", "Valued members only (members that left are dropped from growth and beat rate; regret only where no member left)"),
                           ("leavers_lost", "Leavers counted as losses (a member that left is worth 0 at 24 months, never beats, creates minus its price)")]:
            L.append(f"{title}:")
            L.append("")
            L.append(_table(["Strategy", "Median growth vs season", "Beats position median", "Beats actual portfolio", "Left", "Minutes share", "Median regret (x budget)"],
                            _ci_rows(sq[key])))
            L.append("")
            L.append(_table(["Agent minus"] + ["Median growth vs season", "Beats position median", "Beats actual portfolio", "Left", "Minutes share", "Median regret (x budget)"],
                            _diff_rows(sq[key])))
            L.append("")
        sdf, _ = st.squad_frame(head)
        unfilled = [f"{LABELS[s_]} {int((sdf[f'{s_}_filled'] < sdf['n_slots']).sum())}" for s_ in ["agent", *bl.DETERMINISTIC] if f"{s_}_filled" in sdf]
        if unfilled:
            L.append(f"Club-windows where a strategy left a slot empty (no feasible candidate under the shared budget): {', '.join(unfilled)}.")
            L.append("")
    srows = []
    for w in ws:
        sm = w.squad_metrics
        if not sm or "agent" not in sm:
            continue
        ok = w.squads[w.squads["status"] == "optimal"]
        srows.append([w.as_of.isoformat(), str(sm["agent"]["n"]), spct(sm["agent"]["growth"]), spct(sm["actual_signing"]["growth"]),
                      spct(sm.get("youngest", {}).get("growth")), spct(sm.get("random", {}).get("growth")), pct(sm["agent"]["hit_rate"]), mult(sm["agent"]["regret"]),
                      str(int(ok["agent_regret"].notna().sum())), mult(sm["actual_signing"]["regret"]), str(int(ok["actual_signing_regret"].notna().sum()))])
    L.append("By window, valued members only (point estimates):")
    L.append("")
    L.append(_table(["As of", "Club-windows", "Agent growth", "Actual growth", "Youngest growth", "Random growth", "Agent beats actual", "Agent regret", "n", "Actual regret", "n"], srows))
    L.append("")
    L.append("Valued-members regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it); the leavers-as-losses table above has no such gap.")
    L.append("")

    # Calibration
    L.append("## Calibration")
    L.append("")
    L.append(
        "p_beat_pool is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months). "
        "Players who left the covered leagues have no label; their share is reported beside each table. "
        f"Source: {src}, outcomes 24 months after each window's as_of."
    )
    L.append("")
    L.append(f"### Agent picks, all windows ({_years(ws)}), one row per window and player")
    L.append("")
    L.append(_reliability_table(pooled_calibration(ws, "picks_distinct")))
    L.append("")
    sel_all = pd.concat([w.cases[w.cases["status"] == "optimal"] for w in ws], ignore_index=True) if ws else pd.DataFrame()
    if len(sel_all):
        L.append(f"Left share of agent picks (no label, excluded above): {pct(sel_all['agent_left'].astype(float).mean())} of {len(sel_all):,} picks (every question).")
        if "agent_p_left" in sel_all:
            L.append(f"Mean predicted p_left of those picks: {pct(sel_all['agent_p_left'].astype(float).mean())}.")
        L.append("")
    L.append("### Agent picks, every question (a player picked for several questions counts each time)")
    L.append("")
    L.append(_reliability_table(pooled_calibration(ws, "picks")))
    L.append("")
    L.append("### Whole pool, all windows")
    L.append("")
    L.append(_reliability_table(pooled_calibration(ws, "pool")))
    L.append("")
    L.append("### ECE by year group")
    L.append("")
    L.append(
        "ECE over 5 quantile bins of the prediction (count-weighted |mean predicted - observed|, `backend/models/fit.py` `reliability`). "
        "2018 to 2020 are outside the years used to choose the beat label and to leave p_fit uncalibrated; 2021 to 2023 are inside them."
    )
    L.append("")
    names = [("beat_pool", "p_beat_pool, whole pool"), ("beat_picks", "p_beat_pool, agent picks"), ("fit_pool", "p_fit, whole cohort")]
    if any("left_pool" in w.ece_data for w in ws):
        names.append(("left_pool", "p_left, whole pool"))
    erows = []
    for key, label in names:
        cells = [label]
        for span in (EARLY, LATE):
            e = ece([w.ece_data.get(key) for w in _in(ws, span)])
            cells += [num(e["ece"]), f"{e['n']:,}"]
        erows.append(cells)
    L.append(_table(["Prediction", "ECE 2018 to 2020", "n", "ECE 2021 to 2023", "n"], erows))
    L.append("")
    if _in(ws, EARLY) and _in(ws, LATE):
        worse, better = [], []
        for key, lab in names:
            e_early = ece([w.ece_data.get(key) for w in _in(ws, EARLY)])["ece"]
            e_late = ece([w.ece_data.get(key) for w in _in(ws, LATE)])["ece"]
            if _nan(e_early) or _nan(e_late):
                continue
            (worse if e_early > e_late else better).append(lab)
        L.append(
            f"Higher ECE in 2018 to 2020 than in 2021 to 2023 for: {'; '.join(worse) if worse else 'none'}. "
            f"Lower in 2018 to 2020 for: {'; '.join(better) if better else 'none'}. "
            "The early bundles also train on fewer cohorts (3 to 5 against 6 to 8), so for the predictions that calibrate worse early, "
            "this split cannot tell a choice tuned to the later years from thinner training."
        )
        L.append("")
    prow = []
    for w in ws:
        prow.append([w.as_of.isoformat()] + [num(ece([w.ece_data.get(k)])["ece"]) for k, _ in names])
    L.append(_table(["As of"] + [lab for _, lab in names], prow))
    L.append("")
    L.append("### 80% interval coverage")
    L.append("")
    crow = [[w.as_of.isoformat(), pct(w.coverage["pool"]), f"{w.coverage['pool_n']:,}", pct(w.coverage["picks"]), f"{w.coverage['picks_n']:,}",
             pct(w.bundle_info["coverage_80_calibration"])] for w in ws]
    crow.append(["Pooled", pct(pooled_coverage(ws, "pool")), f"{sum(w.coverage['pool_n'] for w in ws):,}", pct(pooled_coverage(ws, "picks")),
                 f"{sum(w.coverage['picks_n'] for w in ws):,}", ""])
    L.append(_table(["As of", "Whole pool", "n", "Agent picks", "n", "Calibration cohort (out of fold)"], crow))
    L.append("")
    L.append(
        "The agent's picks are a selected subset (the solver favours high forecasts), so their coverage can differ from the pool's. "
        "The panel's coverage figure is the agent-picks one, every question counted, all windows; the whole-pool figure measures the intervals themselves."
    )
    L.append("")

    # Definitions
    L.append("## Definitions")
    L.append("")
    L.extend(
        [
            "- Growth: ln(value 24 months on / as-of value), less the median of the same quantity over every valued player in that window's pool; the median over picks is converted to a fraction, exp(x) - 1. Picks that left are excluded and counted in the left share.",
            "- Beats position median: `beat_label`, growth above the median of the same sub_position in the window's pool (valued players). Real signings outside the pool are compared with the same median.",
            "- Beats actual signing: share of questions, both players still valued, where the pick's growth is higher.",
            "- Left covered leagues: no valuation in the 24-month window (as_of + 640 to 820 days).",
            "- Minutes share: domestic league minutes in the season after as_of over 90 x league games of the club the player played most league minutes for; 0 if no covered league minutes. Agent picks did not move, so this is their minutes at their real club.",
            "- Regret: (best value created in the valued affordable pool - the pick's value created) / budget, value created = 24-month value - proxied price; median over questions with a valued pick. Negative for an actual signing from outside the pool that beat everything in it.",
            f"- Random: 1,000 uniform draws per question from the affordable pool, seed 7. In the per-window and all-window Baselines tables each metric is computed per draw and averaged over all 1,000 draws, and the bracket after its growth is the 5th to 95th percentile across draws, not a confidence interval. In the Headline, subset and fee-paid tables the point and its bootstrap interval come from the same draws and the same statistic: rates pooled over all 1,000 draws, medians (growth, regret) the per-draw median averaged over the first {st.RANDOM_BOOT_DRAWS} draws (all 1,000 would add about a minute per median figure), so the interval is the bootstrap of that same point.",
            f"- 95% intervals: cluster bootstrap, {st.RESAMPLES:,} resamples, numpy seed {st.SEED}. Rows are not independent (one player answers many questions and sits in many portfolios, for the agent and for the baselines), and intervals that treat them as independent are too narrow, which manufactures ahead and behind verdicts. sign_one resamples connected groups of questions: questions are linked when they read the same (window, player) outcome, counting the agent's pick, the baseline's pick and the real signing for agent minus a baseline (a strategy's own interval: its pick and the real signing). squad_fill resamples club-windows (multiplicity c) and (window, player) picks (multiplicity m, shared by every strategy that picked the player) together: a club-window's weight is c times, for the agent's portfolio and the baseline's, max(0, 1 + the sum of (m - 1) over its members). A seeded null test in tests/backtest (portfolios sharing players at about the headline's reuse, no true difference) shows club-window clusters alone excluding zero in more than 30% of runs and this resample in at most 5%; it errs wide, so a squad_fill tie can hide a small real gap. Random has no fixed pick and uses the agent's resample; its medians, point and interval alike, use its first {st.RANDOM_BOOT_DRAWS} draws.",
            "- Ahead, behind, tie: ahead or behind only when the 95% interval of agent minus baseline excludes zero, else tie. For beats actual signing the agent is compared with 50%.",
            "- Leavers counted as losses: growth -100% (ln value ratio minus infinity), never beats the position median, loses to a still-valued real signing, value created = minus the proxied price. Questions where both players left are dropped from the hit rate.",
            "- Once per distinct pick: each question weighted 1 / (questions answered by the same strategy with the same player in the same window); valued basis.",
            "- Age curve (baseline): from the affordable pool, the player with the highest age curve value, ties to the lower proxied price, then the lower player_id. "
            "The age curve value is the median realised 24-month log growth, ln(24-month value / as-of value), of players in the same position group (Goalkeeper, Defender, Midfield or Attack, Transfermarkt's grouping of sub_positions) and the same age in whole years at their cohort's as_of, "
            "over the window's training cohorts (`training_cohorts(con, as_of)`: cohorts dated 1 July two or more years earlier, with every 24-month value dated before the window's as_of). "
            f"A cell needs {bl.AGE_CURVE_MIN_N} growth rows; a thinner cell takes the median over every position at that age, and a player with neither has no value and is skipped. "
            "Nothing from the evaluation window itself is read. "
            "Within a sign_one question every candidate shares the signing's position group, so the curve value depends on age alone and the pick is the cheapest player at the best-predicted age; "
            "the price tie-break keeps its spend, and so its value per budget euro, low by construction.",
            "- Value created per budget euro: over solved questions, the sum of (24-month value - proxied price) over the sum of budgets. A pick that left is worth 0 at 24 months (value created = minus its price); "
            "no pick creates 0 and its budget still counts. "
            "Interval: the same linked-pick groups as every other sign_one interval here (one clustering across the report); a (window, buying club) cluster bootstrap is shown beside it for reference. "
            "It does not tie together questions from different clubs that share a pick, so it is narrower.",
            "- Growth above the age curve: realised 24-month log growth of a valued pick minus its age curve value (as defined for the Age curve baseline, as of the window's as_of), "
            "averaged over valued picks with a curve value; picks that left are excluded. The real signing counts only when it was in the 900-minute pool (no age is recorded for the others), "
            "so agent minus actual signing is computed on the questions where both have a value (the table gives how many); agent minus a baseline uses each side's own valued picks. "
            "Same two intervals as value per budget euro.",
            "- Pick reuse: per window, the agent's distinct picks and the most questions one player answers; overall, distinct (window, player) picks, distinct players, "
            "the most questions one (window, player) answers and the most one player answers across windows. "
            "Distinct picks by strategy: the same counts for the agent and each deterministic baseline over the headline's solved questions.",
            f"- Price: {price_definition(model)}, for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.",
        ]
    )
    L.append("")

    # Caveats
    L.append("## Caveats")
    L.append("")
    cav = []
    thin = [w for w in ws if w.as_of.year in (2018, 2019)]
    if thin:
        cav.append(
            "- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on "
            + ", ".join(f"{w.bundle_info['calibration_growth_rows']:,} rows ({w.as_of.year})" for w in thin)
            + " (bundle cohort sizes)."
        )
    cav.append(
        "- Two model choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being "
        "valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so "
        "the reader can see whether those choices hold outside the years used to make them."
    )
    cav.append("- " + WEIGHTS_TUNED_NOTE)
    cav.append("- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.")
    cav.append(
        "- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it "
        "(see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like."
    )
    reuse = reuse_clause(an.get("headline", {}).get("concentration", {}))
    cav.append(
        "- The agent repeats players: one strong, cheap player can be the pick for many questions at his position (see Pick concentration)"
        + (f"; {reuse}" if reuse else "")
        + ". The effective sample is the number of distinct picks, not the number of questions; the intervals resample a reused player as one block, for both sides of each comparison, and the "
        "\"once per distinct pick\" table reweights them. Reliability tables show distinct picks."
    )
    shares = [(w.as_of.year, w.counts["pool_left"] / w.counts["pool_size"]) for w in ws if w.counts.get("pool_size")]
    lefts = ", ".join(f"{y} {pct(x)}" for y, x in shares)
    xs = [x for _, x in shares]
    if len(xs) > 1 and all(b > a for a, b in zip(xs, xs[1:])):
        trend = "rises in every window"
    elif len(xs) > 1 and all(b < a for a, b in zip(xs, xs[1:])):
        trend = "falls in every window"
    elif len(xs) > 1:
        trend = f"is not steady across windows and ends {'higher' if xs[-1] > xs[0] else 'lower' if xs[-1] < xs[0] else 'where it starts'}"
        trend += "" if xs[-1] == xs[0] else " than it starts"
    else:
        trend = "by window"
    cav.append(
        f"- Left share of the pool {trend} ({lefts}; pool players with no valuation in as_of + 640 to 820 days). Part of the change may be the "
        "snapshot updating values less often in recent years rather than players leaving the covered leagues; the cause is not verified. "
        "The leavers-as-losses tables show how much the headline depends on it."
    )
    cav.append(
        "- squad_fill baselines fill slots greedily in signing order under the shared budget; the agent optimises all slots jointly. "
        "Both face the same total budget, so the comparison is fair on money, but a jointly optimised baseline could do better than its greedy fill."
    )
    cav.append("- Value is Transfermarkt's crowd estimate, so the target is partly circular; minutes share and paid fees are the outside checks.")
    cav.append("- The price proxy breaks for release clauses, contracts near expiry and loan fees (a fee-paid loan counts as a signing).")
    cav.append("- Agent picks are counterfactual: their minutes and value are at the club they really played for, not at the buying club.")
    if qs == "movers":
        cav.append(
            "- Movers questions add back loans made permanent, but still drop a player bought and moved on in the same summer and buyers with no "
            "league games in the new season by 15 October. They also drop buyers outside the covered leagues at as_of, which includes newly "
            "promoted clubs. The fee-paid table above keeps the old set."
        )
        cav.append(
            "- The movers question set is selected partly on the real signing's own outcome: appearance-detected questions exist only because "
            "he played a league game for the buyer by 15 October. That favours the Actual signing on minutes share and left share (and so on "
            "agent minus actual and hit rate); agent and baseline picks carry no such condition. Compare the \"Detected by\" subset rows."
        )
    else:
        cav.append("- Clubs outside the covered leagues buy too; their questions have no target league, so p_fit uses the candidate's own league.")
    L.extend(cav)
    L.append("")

    L.append("## Sources")
    L.append("")
    L.append(
        f"- Data: {src}. Tables read: transfers (questions, fee sample), player_valuations (as-of value, 24-month value), appearances and games "
        "(pool features, as-of club and league, next-season minutes), players (position, age, foot)."
    )
    L.append("- Models: `backend/models/score.py` `train_models(con, as_of)` per window, cached in state/models/bundles/.")
    L.append("- Solver: `backend/solver/milp.py` `solve`, PuLP with HiGHS.")
    L.append("- Full figures per question and club-window: reports/backtest.json.")
    L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------- json


def by_position(ws: list[WindowResult]) -> dict:
    """Agent and actual-signing sign_one metrics per sub_position, pooled over `ws`. Keys are snake_case positions."""
    sel = pd.concat([w.cases[w.cases["status"] == "optimal"] for w in ws], ignore_index=True) if ws else pd.DataFrame()
    out = {}
    if sel.empty:
        return out
    for pos, sub in sel.groupby("sub_position", sort=True):
        key = str(pos).strip().lower().replace("-", "_").replace(" ", "_")
        out[key] = {"questions": int(len(sub)), "agent": strategy_metrics(sub, "agent"), "actual_signing": strategy_metrics(sub, "actual_signing")}
    return out


def _case_columns() -> list[str]:
    cols = [
        "as_of", "player_id", "name", "sub_position", "transfer_date", "to_club_id", "to_club_name", "buyer_league", "actual_in_pool",
        "actual_price_eur", "budget_eur", "fee_check", "status", "n_affordable", "agent_id", "agent_name", "agent_price_eur", "agent_p_beat",
        "agent_p_left", "agent_q10", "agent_q50", "agent_q90", "hindsight_value", "data_version",
        "question_source", "detected_by", "has_transfer_row", "move_date_source", "actual_is_buyers_own",
    ]
    for s_ in st.STRATEGIES:
        if s_ not in ("agent", "actual_signing"):
            cols.append(f"{s_}_id")
        cols += [f"{s_}_log_growth", f"{s_}_dlog", f"{s_}_left", f"{s_}_beat", f"{s_}_minutes_share", f"{s_}_price_eur", f"{s_}_value_created",
                 f"{s_}_age_curve", f"{s_}_regret", f"{s_}_regret_ll"]
    return list(dict.fromkeys(cols))


def _squad_columns() -> list[str]:
    cols = ["as_of", "to_club_id", "to_club_name", "buyer_league", "slots", "n_slots", "budget_eur", "fee_check", "status", "actual_ids", "agent_ids",
            *[f"{r}_ids" for r in bl.DETERMINISTIC], "hindsight_value", "data_version"]
    for s_ in st.STRATEGIES:
        cols += [f"{s_}_dlog", f"{s_}_dlog_ll", f"{s_}_beat", f"{s_}_beat_ll", f"{s_}_left", f"{s_}_minutes_share", f"{s_}_regret", f"{s_}_regret_ll", f"{s_}_filled"]
    return cols


def flag_columns(columns) -> list[str]:
    """Case columns stored as 0/1 flags: each strategy's `{s}_left` and `actual_in_pool`. `agent_p_left` also ends in
    `_left` but is a predicted probability, so it is kept as it is."""
    return [x for x in columns if (x.endswith("_left") and not x.endswith("_p_left")) or x == "actual_in_pool"]


def detail_frame(report: BacktestReport) -> pd.DataFrame:
    """Every sign_one question and squad_fill club-window, one row each, for reports/backtest_cases.parquet.

    `problem_type` tells the rows apart. sign_one `{s}_left` is 1.0 / 0.0 (the pick left or not);
    squad_fill `{s}_left` is the share of the portfolio's members that left. Column names use the public
    strategy keys (`actual`, not `actual_signing`).
    """
    frames = []
    for w in report.windows:
        c = w.cases[[x for x in _case_columns() if x in w.cases]].copy()
        for col in flag_columns(c.columns):
            c[col] = st._left(c[col])
        frames.append(c.assign(problem_type="sign_one"))
        if len(w.squads):
            frames.append(w.squads[[x for x in _squad_columns() if x in w.squads]].assign(problem_type="squad_fill"))
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    for col in [x for x in df.columns if x.endswith("_ids")]:
        df[col] = df[col].map(lambda v: [None if i is None or (isinstance(i, float) and math.isnan(i)) else int(i) for i in v] if isinstance(v, list) else None)
    df = df.rename(columns={c: _key(c) for c in df.columns})
    # actual_signing_price_eur is the same series as actual_price_eur (run.py sets it from it): keep one
    df = df.loc[:, ~df.columns.duplicated()]
    return df[["problem_type"] + [c for c in df.columns if c != "problem_type"]]


def position_aggregates(cases: pd.DataFrame) -> dict:
    """sign_one per sub_position over every question (any solver status): the question count, and per strategy
    beat_n (labelled beats), beats, valued (picks with a 24-month value), left and median growth."""
    out = {}
    for pos, sub in cases.groupby("sub_position", sort=True):
        row = {"questions": int(len(sub))}
        for s_ in st.STRATEGIES:
            if f"{s_}_beat" not in sub:
                continue
            beat = st._f(sub[f"{s_}_beat"])
            dlog = st._f(sub[f"{s_}_dlog"])
            left = st._left(sub[f"{s_}_left"])
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                growth = float(np.expm1(np.nanmedian(dlog))) if (~np.isnan(dlog)).any() else np.nan
            row[s_] = {"beat_n": int((~np.isnan(beat)).sum()), "beats": int((beat == 1).sum()), "valued": int((~np.isnan(dlog)).sum()),
                       "left": int((left == 1).sum()), "growth": growth}
        out[str(pos)] = row
    return out


def report_json(report: BacktestReport, an: dict | None = None) -> dict:
    a, b = report.headline_years
    head = report.headline()
    an = an if an is not None else st.analyse(report)
    windows = []
    for w in report.windows:
        windows.append(
            {
                "as_of": w.as_of.isoformat(),
                "source": f"transfermarkt-datasets snapshot {w.data_version}, as of {w.as_of.isoformat()}, outcomes at +24 months",
                "counts": w.counts,
                "bundle": w.bundle_info,
                "season_median_log_growth": w.season_median_log_growth,
                "metrics": w.metrics,
                "squad_metrics": w.squad_metrics,
                "calibration": w.calibration,
                "coverage": w.coverage,
                "ece": {k: ece([v]) for k, v in w.ece_data.items()},
                "seconds": w.seconds,
                "intervals": an["windows"].get(w.as_of.isoformat(), {}),
                "positions": {"sign_one": position_aggregates(w.cases)},
                "weight_grid": getattr(w, "weight_grid", []),
            }
        )
    return {
        "data_version": report.data_version,
        "generated": report.generated,
        "seconds": report.seconds,
        "headline_years": [a, b],
        "headline": {"sign_one": pooled(head) | {"by_position": by_position(head)}, "squad_fill": pooled_squads(head),
                     "coverage_pool": pooled_coverage(head, "pool"), "coverage_picks": pooled_coverage(head, "picks"),
                     "intervals": an["headline"], "summary": summary_lines(an), "fair": _fair(report, an)["headline"]} if head else {},
        "intervals_method": an["method"],
        "all_windows": {"sign_one": pooled(report.windows), "squad_fill": pooled_squads(report.windows), "intervals": an["all_windows"],
                        "fair": _fair(report, an)["all_windows"]},
        "ece": {
            f"{s[0]}_{s[1]}": {k: ece([w.ece_data.get(k) for w in _in(report.windows, s)]) for k in ["beat_pool", "beat_picks", "fit_pool", "left_pool"]}
            for s in (EARLY, LATE)
        },
        "windows": windows,
        "weight_grid": weight_grid_block(report),
        "fee_paid": an["fee_paid"] if "fee_paid" in an else fee_paid_block(report),
    }


def weight_grid_block(report: BacktestReport) -> dict:
    """sign_one beat rate of every (lam, kappa) cell of the solver grid, pooled on the tune years and on the
    headline (holdout) years. Each cell's pick is scored with the agent's rules; the default cell is the agent."""
    a, b = report.headline_years
    tune = [w for w in report.windows if TUNE_YEARS[0] <= w.as_of.year <= TUNE_YEARS[1]]
    return {
        "tune_years": [y for y in report.window_years() if TUNE_YEARS[0] <= y <= TUNE_YEARS[1]],
        "holdout_years": [y for y in report.window_years() if a <= y <= b],
        "tune": weight_grid_rates(tune),
        "holdout": weight_grid_rates(report.headline()),
    }


def write_report(report: BacktestReport, path: str | Path = "reports/backtest.md") -> tuple[Path, Path, Path]:
    """Write backtest.md at `path`, the summary backtest.json beside it, and the per-question backtest_cases.parquet."""
    from backend.config import settings

    md = Path(path)
    if not md.is_absolute():
        md = settings.root / md
    md.parent.mkdir(parents=True, exist_ok=True)
    an = st.analyse(report)
    text = render_markdown(report, an)
    if "\u2014" in text:
        raise ValueError("report text contains an em dash")
    md.write_text(text)
    js = md.with_suffix(".json")
    rj = _clean(report_json(report, an))
    # Top level: data_version and the headline block first (tools look them up by key), then the panel's
    # Backtest page context exactly as the template takes it, then every figure in the report.
    payload = {"data_version": report.data_version, "headline": rj.pop("headline"), "panel": panel_context(report, an), "report": rj}
    js.write_text(json.dumps(payload, allow_nan=False, separators=(",", ":")))
    pq = md.with_name(f"{md.stem}_cases.parquet")
    tmp = pq.with_name(f"{pq.name}.tmp")
    detail_frame(report).to_parquet(tmp, index=False, compression="zstd")
    tmp.replace(pq)
    return md, js, pq
