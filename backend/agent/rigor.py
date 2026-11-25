"""The rigor block attached to every answer, built from run state only (no LLM).

Keys:
- formulation: the problem as solved (objective, constraints with their values, variables, weights,
  solver, status, LP text).
- sources: `Citation`s behind every figure: pick and runner-up rows, plus the tool-level citations
  (pool tables, model bundle, backtest report) the orchestrator passes in. De-duplicated, in order.
- disagreements: where two sources give different numbers for the same thing. For each pick and the
  runner-up with a fee-paid transfer before as_of: the fee paid against the market value at that
  transfer, and that ratio against the pool's fitted fee/value ratio used as the price proxy. Also
  where the beat-pool classifier prefers the runner-up to the optimiser's pick.
- assumptions: parse assumptions from the Spec, then the system's own, each with what breaks it.
- open_questions: what a human should decide or check before acting.
- runner_up: the runner-up pick, the deciding constraint and the binding constraints.

Every key is present for every run status; a run that never reached the solver gets empty lists
and `formulation["status"]` naming the Spec status.
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from backend.agent.spec import Spec
from backend.data.citation import Citation
from backend.solver.solution import Pick, Solution

KEYS = ("formulation", "sources", "disagreements", "assumptions", "open_questions", "runner_up")

GROWTH_HORIZON_MONTHS = 24
INTERVAL_LEVEL = 0.8
SMALL_ADAPTATION_N = 30
STALE_VALUATION_DAYS = 180

OBJECTIVE = (
    "maximise sum_i x_i * (ev_eur_i - price_eur_i + lam * p_fit_i * price_eur_i - kappa * downside_eur_i), "
    "x_i binary"
)

NON_EU_ASSUMPTION = {
    "text": "Non-EU status is the player's Transfermarkt citizenship checked against EU, EEA and Swiss membership on "
            "the decision date (UK nations count as EU before 2021-01-01); one citizenship per player, and a player "
            "with none recorded counts as non-EU.",
    "breaks_if": "the player holds a second, EU passport, or the league exempts him (LaLiga's Cotonou-agreement "
                 "nationals, homegrown rules).",
}  # fmt: skip

SYSTEM_ASSUMPTIONS = [
    {
        "text": "Price is the as-of market value times the median fee/value ratio of fee-paid transfers before as_of.",
        "breaks_if": "the selling club prices above market (release clauses, contract length, bidding wars).",
    },
    {
        "text": f"Value created is the median forecast of market value {GROWTH_HORIZON_MONTHS} months ahead minus price.",
        "breaks_if": "the club values sporting output over resale value, or holds the player for a different horizon.",
    },
    {
        "text": "Fit is P(900+ league minutes next season), learned from past movers and stayers.",
        "breaks_if": "the club's own depth chart differs from a typical club in that league; p_fit is not "
                     "recalibrated (isotonic made out-of-time calibration worse).",
    },
    {
        "text": "Growth intervals and p_beat_pool are conditional on the player still being valued in 24 months.",
        "breaks_if": "the player leaves the covered leagues, which the backtest counts as its own outcome.",
    },
    {
        "text": "Weights lam and kappa are tuned on the 2018 and 2019 backtest windows (reports/sweep.md), not set for this club; the sensitivity sweep shows whether the pick survives other values.",
        "breaks_if": "the club's risk appetite sits outside the swept grid (lam 0 to 2, kappa 0 to 1).",
    },
    {
        "text": "Sub-position and foot are the player's recorded ones, assumed stable over his career.",
        "breaks_if": "the player has been retrained to a new position since.",
    },
    {
        "text": "Models are trained once per month, on outcomes dated before the first of the decision month.",
        "breaks_if": "the market moved sharply between the first of the month and the decision date (features "
                     "still see those rows; only the training outcomes stop at the first).",
    },
    {
        "text": "Wages, agent fees, contract length and injuries are not modelled.",
        "breaks_if": "any of them is decisive for this signing; check them by hand.",
    },
]


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else x


def _formulation(spec: Spec, solution: Solution | None, pool: pd.DataFrame | None) -> dict:
    c = spec.constraints
    cons = [f"budget: sum_i price_eur_i * x_i <= {c.budget_eur}"]
    if spec.problem_type == "sign_one":
        cons.append(f"slot: sum_i x_i = 1 over {', '.join(s.position for s in c.slots)}")
    else:
        cons += [f"slot:{s.position}: sum_(i in {s.position}) x_i = {s.count}" for s in c.slots]
    if c.age_min is not None or c.age_max is not None:
        cons.append(f"age: completed years in [{c.age_min if c.age_min is not None else '-'}, "
                    f"{c.age_max if c.age_max is not None else '-'}]")  # fmt: skip
    if c.foot:
        cons.append(f"foot: {c.foot}")
    if c.max_over_29 is not None:
        cons.append(f"max_over_29: at most {c.max_over_29} players aged 30 or more")
    if c.max_non_eu is not None:
        cons.append(f"max_non_eu: at most {c.max_non_eu} players without an EU/EEA/Swiss citizenship on "
                    f"{spec.as_of.isoformat()} (unknown citizenship counts as non-EU)")  # fmt: skip
    if c.exclude_player_ids:
        cons.append(f"exclusions: {len(c.exclude_player_ids)} player(s) excluded")
    pool_def = [f"min_prev_minutes: {c.min_prev_minutes} minutes in the 365 days before {spec.as_of.isoformat()}"]
    if c.source_leagues:
        pool_def.append(f"source_leagues: currently playing in {', '.join(c.source_leagues)}")
    if c.target_league:
        pool_def.append(f"target_league: {c.target_league} (fit and adaptation are estimated into it)")
    return {
        "problem_type": spec.problem_type,
        "as_of": spec.as_of.isoformat(),
        "objective": OBJECTIVE,
        "constraints": cons,
        "pool_definition": pool_def,
        "variables": f"x_i binary for each of {len(pool) if pool is not None else 0} candidates in the requested positions",
        "weights": {"lam": spec.weights.lam, "kappa": spec.weights.kappa},
        "status": solution.status if solution is not None else spec.status,
        "solver": solution.solver if solution is not None else None,
        "lp_text": solution.lp_text if solution is not None else "",
    }


def _sources(solution: Solution | None, extra: list[Citation]) -> list[Citation]:
    out: list[Citation] = []
    picks = [*solution.picks, *([solution.runner_up] if solution and solution.runner_up else [])] if solution else []
    for c in [*extra, *(c for p in picks for c in p.citations)]:
        if c not in out:
            out.append(c)
    return out


def _fee_disagreements(p: Pick, role: str, history: dict | None, pool: pd.DataFrame | None) -> list[dict]:
    if not history:
        return []
    paid = [t for t in history.get("transfers", []) if (_num(t.get("fee_eur")) or 0) > 0 and (_num(t.get("mv_at_transfer_eur")) or 0) > 0]
    if not paid:
        return []
    t = paid[-1]
    fee, mv = float(t["fee_eur"]), float(t["mv_at_transfer_eur"])
    ratio = fee / mv
    out = {
        "kind": "fee_vs_market_value",
        "player_id": p.player_id,
        "player": p.name,
        "role": role,
        "transfer_date": str(t["date"]),
        "fee_eur": fee,
        "market_value_eur": mv,
        "fee_to_value_ratio": round(ratio, 3),
        "text": f"{p.name} ({role}) last moved for a fee of EUR {fee:,.0f} against a market value of EUR {mv:,.0f} "
                f"(ratio {ratio:.2f}).",
        "citations": [Citation(table="transfers", key=f"player_id={p.player_id};transfer_date={t['date']}",
                               as_of=history["as_of"], data_version=history["data_version"])],
    }  # fmt: skip
    if pool is not None and len(pool):
        row = pool[pool["player_id"] == p.player_id]
        if len(row) and (_num(row["mv_eur"].iloc[0]) or 0) > 0:
            proxy = float(row["price_eur"].iloc[0]) / float(row["mv_eur"].iloc[0])
            out["proxy_ratio"] = round(proxy, 3)
            out["text"] += f" The price proxy assumes {proxy:.2f}."
    return [out]


def _beat_disagreement(solution: Solution) -> list[dict]:
    ru = solution.runner_up
    if ru is None or not solution.picks:
        return []
    pick = next((q for q in solution.picks if q.sub_position == ru.sub_position), solution.picks[0])
    if ru.p_beat_pool <= pick.p_beat_pool:
        return []
    return [{
        "kind": "objective_vs_beat_pool",
        "player_id": pick.player_id,
        "player": pick.name,
        "role": "pick",
        "text": f"The optimiser prefers {pick.name} (objective EUR {pick.objective_contrib:,.0f}, p_beat_pool "
                f"{pick.p_beat_pool:.2f}) but the beat-pool classifier rates {ru.name} higher (p_beat_pool "
                f"{ru.p_beat_pool:.2f}, objective EUR {ru.objective_contrib:,.0f}).",
        "citations": list(pick.citations) + [c for c in ru.citations if c not in pick.citations],
    }]  # fmt: skip


def _unknown(v: object) -> bool:
    return v is None or (not isinstance(v, bool) and pd.isna(v))


def _open_questions(spec: Spec, solution: Solution | None, pool: pd.DataFrame | None) -> list[str]:
    q: list[str] = []
    if spec.status == "needs_clarification" and spec.clarification_question:
        q.append(spec.clarification_question)
    if spec.status == "unsupported" and spec.unsupported_reason:
        q.append(f"Out of scope: {spec.unsupported_reason}")
    for line in spec.applied_from_memory:
        q.append(f"Applied from memory: \"{line}\". Is it still true for this request?")
    if solution is None:
        return q
    if solution.status == "infeasible":
        q.append(f"No selection meets every constraint. Which relaxation is acceptable? {solution.deciding_constraint}")
        return q
    changed = [s for s in solution.sensitivity if s.get("changed")]
    if changed:
        cells = ", ".join(f"lam={s['lam']:g}, kappa={s['kappa']:g} -> {s['top_pick_name']}" for s in changed[:4])
        q.append(f"The pick changes in {len(changed)} of {len(solution.sensitivity)} weight settings ({cells}). "
                 "Which weighting of fit and downside reflects the club?")  # fmt: skip
    if pool is not None and len(pool):
        by_id = pool.set_index("player_id")
        for p in solution.picks:
            if p.player_id not in by_id.index:
                continue
            r = by_id.loc[p.player_id]
            n = _num(r.get("adaptation_n"))
            if spec.constraints.target_league and _num(r.get("adaptation_rate")) is not None and n is not None and n < SMALL_ADAPTATION_N:
                q.append(f"{p.name}'s adaptation rate into {spec.constraints.target_league} rests on {int(n)} past movers "
                         "from his league. Is there scouting evidence on how he would adapt?")  # fmt: skip
            d = _num(r.get("days_since_valuation"))
            if d is not None and d > STALE_VALUATION_DAYS:
                q.append(f"{p.name}'s latest market value is {int(d)} days old at as_of. Has his value moved since?")
            if pd.isna(r.get("foot")) and spec.constraints.foot:
                q.append(f"{p.name}'s preferred foot is not recorded. Confirm it.")
        cap = spec.constraints.max_non_eu
        if cap is not None:  # blank citizenship gives is_eu None (backend.data.eu); the MILP counts it as non-EU
            for p in [*solution.picks, *([solution.runner_up] if solution.runner_up else [])]:
                if p.player_id in by_id.index and _unknown(by_id.loc[p.player_id].get("is_eu")):
                    q.append(f"{p.name}'s citizenship is not recorded, so he was counted as non-EU against the cap of "
                             f"{cap}. Confirm his passports: an EU one frees a non-EU place.")  # fmt: skip
    q.append("Wages, contract length and medical history are outside the data. Are they acceptable for the pick?")
    return q


def build(
    spec: Spec,
    solution: Solution | None,
    pool: pd.DataFrame | None,
    *,
    histories: dict[int, dict] | None = None,
    extra_sources: list[Citation] | None = None,
) -> dict:
    """Rigor block for one run. `pool` is the scored frame the solver saw; `histories` maps player_id to
    `player_history` output for the picks and runner-up (fee disagreements need their transfers)."""
    histories = histories or {}
    disagreements: list[dict] = []
    if solution is not None and solution.status == "optimal":
        for p in solution.picks:
            disagreements += _fee_disagreements(p, "pick", histories.get(p.player_id), pool)
        if solution.runner_up is not None:
            ru = solution.runner_up
            disagreements += _fee_disagreements(ru, "runner-up", histories.get(ru.player_id), pool)
        disagreements += _beat_disagreement(solution)
    assumptions = [{"text": a, "breaks_if": "the request meant something else; correct the Spec and re-run.",
                    "source": "parse"} for a in spec.assumptions]  # fmt: skip
    assumptions += [{**a, "source": "system"} for a in SYSTEM_ASSUMPTIONS]
    if spec.constraints.max_non_eu is not None:
        assumptions.append({**NON_EU_ASSUMPTION, "source": "system"})
    return {
        "formulation": _formulation(spec, solution, pool),
        "sources": _sources(solution, [*(extra_sources or []), *(c for d in disagreements for c in d["citations"])]),
        "disagreements": disagreements,
        "assumptions": assumptions,
        "open_questions": _open_questions(spec, solution, pool),
        "runner_up": {
            "pick": solution.runner_up if solution is not None else None,
            "deciding_constraint": solution.deciding_constraint if solution is not None else None,
            "binding_constraints": list(solution.binding_constraints) if solution is not None else [],
        },
    }


def to_json(obj: Any) -> Any:
    """JSON-safe copy of a rigor block (Citations and Picks dumped, NaN to None)."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {str(k): to_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json(v) for v in obj]
    if isinstance(obj, float) and math.isnan(obj):
        return None
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if hasattr(obj, "item"):
        return obj.item()
    return obj
