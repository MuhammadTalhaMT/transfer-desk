"""Write the backtest report: reports/backtest.md for readers, reports/backtest.json for the panel.

backtest.json holds, in order: "data_version", "headline" (pooled headline metrics, sign_one also by
position), and:
- "panel": the Backtest page context, exactly {available, windows, calibration, coverage_80,
  headline_years, caveat}. windows: [{as_of, agent_growth, agent_beat_rate, baselines: {name:
  {growth, beat_rate}}}], growth fractional (deflated by the season median), beat rates fractional.
  calibration: the reliability rows of the agent's distinct sign_one picks, all windows.
  coverage_80: share of the agent's valued sign_one picks (every question) whose 24-month log growth
  fell inside [growth_q10, growth_q90], all windows. The whole-pool coverage is in "report".
- "report": every figure in backtest.md, by window and pooled.
Strategy keys everywhere in the file: agent, actual, max_mv, youngest, most_minutes, random (the real
signing is `actual_signing` inside backend/backtest and `actual` in the file; columns likewise).
Missing values are null; the file is written with allow_nan=False.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import baselines as bl
from backend.backtest.run import (
    BacktestReport,
    WindowResult,
    ece,
    pooled,
    pooled_calibration,
    pooled_coverage,
    pooled_squads,
    strategy_metrics,
)
from backend.data.citation import DATASET_URL

LABELS = {
    "agent": "Agent",
    "actual_signing": "Actual signing",
    "max_mv": "Highest MV",
    "youngest": "Youngest",
    "most_minutes": "Most minutes",
    "random": "Random (1,000 draws)",
}
EARLY, LATE = (2018, 2020), (2021, 2023)


# ---------------------------------------------------------------- formatting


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


def caveat_text(report: BacktestReport) -> str:
    parts = []
    thin = [w for w in report.windows if w.as_of.year in (2018, 2019)]
    if thin:
        sizes = ", ".join(f"{w.as_of.year}: {w.bundle_info['calibration_growth_rows']:,} calibration rows" for w in thin)
        parts.append(f"2018 and 2019 train on 3 and 4 cohorts and are reported outside the headline ({sizes}).")
    parts.append(
        "Two model choices (p_beat_pool conditional on still being valued; p_fit uncalibrated) were picked on "
        "2021 to 2023 test-year calibration, which overlaps the headline years."
    )
    parts.append("Growth is Transfermarkt value change, a crowd estimate; picks that left the covered leagues are counted apart, not as zero.")
    return " ".join(parts)


def panel_context(report: BacktestReport) -> dict:
    windows = []
    for w in report.windows:
        m = w.metrics
        windows.append(
            {
                "as_of": w.as_of.isoformat(),
                "agent_growth": m["agent"]["growth"],
                "agent_beat_rate": m["agent"]["beat_rate"],
                "baselines": {b: {"growth": m[b]["growth"], "beat_rate": m[b]["beat_rate"]} for b in bl.BASELINES},
            }
        )
    a, b = report.headline_years
    ctx = {
        "available": bool(report.windows),
        "windows": windows,
        "calibration": pooled_calibration(report.windows, "picks_distinct"),
        "coverage_80": pooled_coverage(report.windows, "picks"),
        "headline_years": f"{a} to {b}",
        "caveat": caveat_text(report),
    }
    return _clean(ctx)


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


def _behind(m: dict, metric: str) -> list[str]:
    ag = m["agent"][metric]
    return [LABELS[b] for b in bl.BASELINES if b in m and not _nan(m[b][metric]) and not _nan(ag) and m[b][metric] > ag]


def _losses(ws: list[WindowResult], metric: str) -> list[str]:
    out = []
    for w in ws:
        lost = _behind(w.metrics, metric)
        if lost:
            out.append(f"{w.as_of.year} (behind {', '.join(lost)})")
    return out


def render_markdown(report: BacktestReport) -> str:
    ws = report.windows
    dv = report.data_version
    a, b = report.headline_years
    head = report.headline()
    src = f"pinned snapshot `{dv}` of transfermarkt-datasets ({DATASET_URL})"
    L: list[str] = []
    L.append("# Walk-forward backtest")
    L.append("")
    L.append(
        f"Source: {src}. Windows as of 1 July {_years(ws)}; questions are real fee-paid signings dated 1 July to 31 August; "
        f"outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). "
        f"Generated {report.generated} by `uv run tda backtest`; window compute time {sum(w.seconds for w in ws) / 60:.1f} minutes in total."
    )
    L.append("")
    L.append(
        "Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) "
        "at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee/value ratio "
        "fitted on fees before as_of). Baselines choose from the same affordable pool. Models are retrained per window on "
        "outcomes dated before its as_of. Definitions are at the end."
    )
    L.append("")

    # Headline
    L.append(f"## Headline ({a} to {b})")
    L.append("")
    if head:
        pm = pooled(head)
        L.append(f"sign_one, {sum(w.counts['optimal'] for w in head):,} questions pooled over the windows as of 1 July {_years(head)}. Source: {src}.")
        L.append("")
        L.append(_table(METRIC_HEADER, _metric_rows(pm)))
        L.append("")
        ag, ac = pm["agent"], pm["actual_signing"]
        L.append(
            f"- Agent median growth against the season median: {spct(ag['growth'])}; actual signings: {spct(ac['growth'])}. "
            f"The agent's pick grew more than the actual signing in {pct(ag['hit_rate'])} of questions where both were still valued."
        )
        L.append(
            f"- Agent picks beat their position median in {pct(ag['beat_rate'])} of valued cases; {pct(ag['left_share'])} of picks left the covered leagues "
            f"(actual signings: {pct(ac['left_share'])})."
        )
        if not _nan(ag["hit_rate"]) and ag["hit_rate"] < 0.5:
            L.append(
                f"- Question by question the agent loses more often than it wins against the real signing: its pick grew more in only "
                f"{pct(ag['hit_rate'])} of questions. The higher median comes from the size of its wins, not their number."
            )
        for metric, name in [("growth", "median growth"), ("beat_rate", "share beating the position median"), ("hit_rate", "share beating the actual signing")]:
            behind = _behind(pm, metric)
            L.append(f"- Pooled, baselines ahead of the agent on {name}: {', '.join(behind) if behind else 'none'}.")
            lost = _losses(head, metric)
            L.append(f"- Windows where at least one baseline is ahead of the agent on {name}: {', '.join(lost) if lost else 'none'}.")
        sel = pd.concat([w.cases[w.cases["status"] == "optimal"] for w in head], ignore_index=True)
        inp = sel[sel["actual_in_pool"].astype(bool)]
        if len(inp):
            ai, ci = strategy_metrics(inp, "agent"), strategy_metrics(inp, "actual_signing")
            L.append(
                f"- Like for like ({len(inp):,} questions whose real signing was in the agent's 900-minute pool): agent {spct(ai['growth'])}, "
                f"actual signing {spct(ci['growth'])}; agent ahead in {pct(ai['hit_rate'])}; beats position median {pct(ai['beat_rate'])} against {pct(ci['beat_rate'])}."
            )
        L.append(f"- 80% interval coverage, whole pool, pooled: {pct(pooled_coverage(head, 'pool'))} (target 80%); on the agent's picks: {pct(pooled_coverage(head, 'picks'))}.")
        ps = pooled_squads(head)
        if ps:
            L.append(
                f"- squad_fill, {ps['agent']['n']:,} club-windows (regret only where no portfolio member left): agent portfolio growth {spct(ps['agent']['growth'])} against the clubs' actual "
                f"portfolios {spct(ps['actual_signing']['growth'])}; agent ahead in {pct(ps['agent']['hit_rate'])} of club-windows."
            )
    else:
        L.append("No headline window in this run.")
    L.append("")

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
        "Signings: fee-paid, 1 July to 31 August, with a known sub_position. Priced: the player has a valuation before as_of. "
        "Empty pool: no candidate at that position within budget. Pool left: pool players with no valuation 24 months on. "
        "Signing valued over 365 days before: the real signing's latest valuation is older than the pool's recency limit; it is still priced from it."
    )
    L.append("")

    # Baselines
    L.append("## Baselines")
    L.append("")
    L.append("Agent against five baselines, sign_one, per window. Each figure: questions solved in that window, outcomes 24 months after its as_of. " f"Source: {src}.")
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
        sel = pd.concat([w.cases[w.cases["status"] == "optimal"] for w in head], ignore_index=True)
        srows = []
        for name, mask in [
            ("All questions", pd.Series(True, index=sel.index)),
            ("Buyer in a covered league", sel["buyer_league"].notna()),
            ("Buyer outside the covered leagues", sel["buyer_league"].isna()),
            ("Actual signing in the 900-minute pool", sel["actual_in_pool"].astype(bool)),
            ("Actual signing outside the pool", ~sel["actual_in_pool"].astype(bool)),
        ]:
            sub = sel[mask]
            ag, ac = strategy_metrics(sub, "agent"), strategy_metrics(sub, "actual_signing")
            srows.append([name, f"{len(sub):,}", spct(ag["growth"]), spct(ac["growth"]), pct(ag["hit_rate"]), pct(ag["beat_rate"]), pct(ac["beat_rate"])])
        L.append(_table(["Subset", "Questions", "Agent growth", "Actual growth", "Agent beats actual", "Agent beats median", "Actual beats median"], srows))
        L.append("")
        L.append("The agent chooses only from the 900-minute pool; most real signings come from outside it. The row \"Actual signing in the 900-minute pool\" compares like with like.")
        L.append("")

    # Squad fill
    L.append("## Squad fill")
    L.append("")
    L.append(
        "One question per club with 2 or more priced signings in the window: slots are their positions, the budget their total proxied price. "
        "Baselines fill each slot at that signing's own price, no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) "
        f"less the season median. Source: {src}."
    )
    L.append("")
    if head and pooled_squads(head):
        L.append(f"### Pooled ({a} to {b})")
        L.append("")
        L.append(_table(["Strategy", "Median growth vs season", "Beats position median", "Beats actual portfolio", "Left", "Minutes share", "Median regret (x budget)", "Club-windows"], _squad_rows(pooled_squads(head))))
        L.append("")
    srows = []
    for w in ws:
        sm = w.squad_metrics
        if not sm or "agent" not in sm:
            continue
        ok = w.squads[w.squads["status"] == "optimal"]
        srows.append([w.as_of.isoformat(), str(sm["agent"]["n"]), spct(sm["agent"]["growth"]), spct(sm["actual_signing"]["growth"]),
                      spct(sm.get("random", {}).get("growth")), pct(sm["agent"]["hit_rate"]), mult(sm["agent"]["regret"]),
                      str(int(ok["agent_regret"].notna().sum())), mult(sm["actual_signing"]["regret"]), str(int(ok["actual_signing_regret"].notna().sum()))])
    L.append(_table(["As of", "Club-windows", "Agent growth", "Actual growth", "Random growth", "Agent beats actual", "Agent regret", "n", "Actual regret", "n"], srows))
    L.append("")
    L.append("Regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it).")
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
        "ECE over 5 quantile bins of the prediction (count-weighted |mean predicted - observed|), Task 5's definition. "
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
            "- Random: 1,000 uniform draws per question from the affordable pool, seed 7; each metric is computed per draw and averaged over draws (5th to 95th percentile of the growth in brackets).",
            "- Price: as-of market value x median fee/value ratio over fee-paid transfers before as_of (`backend/data/price.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.",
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
        "- Two Task 5 choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being "
        "valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so "
        "the reader can see whether those choices hold outside the years used to make them."
    )
    cav.append("- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.")
    cav.append(
        "- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it "
        "(see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like."
    )
    cav.append("- The agent repeats players: one strong, cheap player can be the pick for many questions at his position. Reliability tables show distinct picks.")
    cav.append("- Value is Transfermarkt's crowd estimate, so the target is partly circular; minutes share and paid fees are the outside checks.")
    cav.append("- The price proxy breaks for release clauses, contracts near expiry and loan fees (a fee-paid loan counts as a signing).")
    cav.append("- Agent picks are counterfactual: their minutes and value are at the club they really played for, not at the buying club.")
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


def report_json(report: BacktestReport) -> dict:
    a, b = report.headline_years
    head = report.headline()
    case_cols = [
        "as_of", "player_id", "name", "sub_position", "transfer_date", "to_club_id", "to_club_name", "buyer_league", "actual_in_pool",
        "actual_price_eur", "budget_eur", "fee_check", "status", "n_affordable", "agent_id", "agent_name", "agent_price_eur", "agent_p_beat",
        "agent_q10", "agent_q50", "agent_q90", "agent_log_growth", "agent_left", "agent_beat", "actual_signing_log_growth",
        "actual_signing_left", "actual_signing_beat", "hindsight_value", "data_version",
    ]
    squad_cols = ["as_of", "to_club_id", "to_club_name", "buyer_league", "slots", "budget_eur", "fee_check", "status", "actual_ids", "agent_ids",
                  "agent_dlog", "actual_signing_dlog", "agent_regret", "actual_signing_regret", "data_version"]
    windows = []
    for w in report.windows:
        cases = w.cases[[c for c in case_cols if c in w.cases]].astype(object).where(w.cases[[c for c in case_cols if c in w.cases]].notna(), None)
        sq = w.squads[[c for c in squad_cols if c in w.squads]] if len(w.squads) else pd.DataFrame()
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
                "cases": cases.to_dict("records"),
                "squads": sq.to_dict("records"),
            }
        )
    return {
        "data_version": report.data_version,
        "generated": report.generated,
        "seconds": report.seconds,
        "headline_years": [a, b],
        "headline": {"sign_one": pooled(head) | {"by_position": by_position(head)}, "squad_fill": pooled_squads(head),
                     "coverage_pool": pooled_coverage(head, "pool"), "coverage_picks": pooled_coverage(head, "picks")} if head else {},
        "all_windows": {"sign_one": pooled(report.windows), "squad_fill": pooled_squads(report.windows)},
        "ece": {
            f"{s[0]}_{s[1]}": {k: ece([w.ece_data.get(k) for w in _in(report.windows, s)]) for k in ["beat_pool", "beat_picks", "fit_pool", "left_pool"]}
            for s in (EARLY, LATE)
        },
        "windows": windows,
    }


def write_report(report: BacktestReport, path: str | Path = "reports/backtest.md") -> tuple[Path, Path]:
    """Write backtest.md at `path` and backtest.json beside it."""
    from backend.config import settings

    md = Path(path)
    if not md.is_absolute():
        md = settings.root / md
    md.parent.mkdir(parents=True, exist_ok=True)
    text = render_markdown(report)
    if "\u2014" in text:
        raise ValueError("report text contains an em dash")
    md.write_text(text)
    js = md.with_suffix(".json")
    rj = _clean(report_json(report))
    # Top level: data_version and the headline block first (tools look them up by key), then the panel's
    # Backtest page context exactly as the template takes it, then every figure in the report.
    payload = {"data_version": report.data_version, "headline": rj.pop("headline"), "panel": panel_context(report), "report": rj}
    js.write_text(json.dumps(payload, indent=1, allow_nan=False))
    return md, js
