"""The budget curve: the same Spec re-solved at other budgets, over the same pool and the same scores.

Only `constraints.budget_eur` changes between points. Each point is one value solve (`milp._solve_once`) on a
copy of the pool prepared once by `milp._prepare`, so the filters, quotas, squad rule and coefficients c_i are
exactly the main solve's (price_left included, through `milp._pool_coef`). No diagnosis, alternatives or
sensitivity grid runs here. The asked budget is not re-solved: its point is the main Solution (picks and
objective), so it always agrees with the pick card even where `milp.solve` breaks a tie by player_id.

This file is outside the backtest checkpoint hash (`backend/backtest/run.py`, `checkpoint_source`), and it
changes nothing in `milp.py`.

Beat floor (theta > 0): W(p) depends on the budget (the best w among candidates selectable at it), so each
point's W is recomputed on the full prepared pool at that point's budget (`milp._best_w`), and `_reduce` also
requires a dominator at the same position with w no lower, so a dropped candidate never carries the floor or sets W.

Speed: before the loop the pool is cut to the candidates that can be in an optimum at some grid budget
(`_reduce`), which keeps every point's objective exactly the full solve's (tested against unreduced solves).
Measured on 2022-07-01 for a squad_fill of two centre-backs and a left-back: 11 unreduced solves took 1.7 s.

A point is {"budget_eur": int, "objective_eur": float | None, "picks": [{"player_id", "name", "sub_position"}],
"asked": bool}. A budget with no feasible selection has objective_eur None and no picks. With the squad rule
on, objective_eur includes the departures' terms, as the main objective does.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from backend.agent.spec import Spec
from backend.solver import milp
from backend.solver.solution import Solution

STEPS = 10
LOW, HIGH = 1 / 3, 2.0


def budget_grid(budget: int, steps: int = STEPS) -> list[int]:
    """`steps` evenly spaced budgets from a third of the asked budget to double it, plus the asked one, rounded
    to EUR 10,000 (EUR 1,000 under EUR 300,000), deduplicated and ascending."""
    b = int(budget)
    if b <= 0:
        return [b]
    unit = 10_000 if b >= 300_000 else 1_000
    lo, hi = b * LOW, b * HIGH
    raw = [lo + (hi - lo) * k / (steps - 1) for k in range(steps)]
    out = {int(round(x / unit) * unit) for x in raw if x > 0}
    out.add(b)
    return sorted(v for v in out if v > 0)


def _reduce(pool: milp._Pool, coef: pd.Series, max_budget: float) -> milp._Pool:
    """The pool without candidates that no grid budget can need. Dropped: rows a filter forbids (forced to 0),
    rows priced above the largest budget, and rows dominated by at least n others, where n is the number of
    players his position takes (sign_one: 1, over every requested position). j dominates i when j is at the same
    position (sign_one: any), costs no more, scores no less, counts in no quota i does not, needs a registration
    place exactly when i does (a place can license a profitable departure, so neither direction is safe), and is
    strictly better on price or score or has the lower player_id, and (beat floor on) is at the same position with w no lower. Swapping a dominated pick for an unpicked
    dominator keeps every constraint and never lowers the objective, so the optimum value is unchanged."""
    df = pool.df
    n = len(df)
    keep = np.ones(n, dtype=bool)
    for m in pool.masks.values():
        keep &= ~m.to_numpy(dtype=bool)
    price = df["price_eur"].to_numpy(dtype=float)
    keep &= price <= max_budget + milp.TOL
    score = coef.to_numpy(dtype=float)
    pid = df["player_id"].to_numpy(dtype=np.int64)
    sign_one = pool.spec.problem_type == "sign_one"
    pos = df["sub_position"].astype(str).to_numpy()
    need = np.ones(n, dtype=int) if sign_one else np.array([pool.slots.get(p, 0) for p in pos])
    dom = (price[None, :] <= price[:, None]) & (score[None, :] >= score[:, None])  # dom[i, j]: j beats i
    dom &= (price[None, :] < price[:, None]) | (score[None, :] > score[:, None]) | (pid[None, :] < pid[:, None])
    if not sign_one:
        dom &= pos[None, :] == pos[:, None]
    for members, _cap in pool.quotas.values():
        q = members.to_numpy(dtype=bool)
        dom &= ~q[None, :] | q[:, None]
    if pool.squad_on:
        pl = pool.cand_place.to_numpy(dtype=bool)
        dom &= pl[None, :] == pl[:, None]
    if float(pool.spec.weights.theta) > 0:  # the swap must not lower the beat_floor row's left-hand side
        w = pool.w.to_numpy(dtype=float)
        dom &= (w[None, :] >= w[:, None]) & (pos[None, :] == pos[:, None])  # same position, so the same W
    dom &= keep[None, :]  # only a candidate that stays can stand in
    np.fill_diagonal(dom, False)
    keep &= dom.sum(axis=1) < need
    idx = np.flatnonzero(keep)

    def cut(sr: pd.Series) -> pd.Series:
        return sr.iloc[idx].reset_index(drop=True)

    return replace(
        pool,
        df=df.iloc[idx].reset_index(drop=True),
        masks={k: cut(m) for k, m in pool.masks.items()},
        quotas={k: (cut(m), cap) for k, (m, cap) in pool.quotas.items()},
        cand_place=cut(pool.cand_place) if pool.cand_place is not None else None,
        w=cut(pool.w) if pool.w is not None else None,
    )


def _picks(df: pd.DataFrame, ids: list[int]) -> list[dict]:
    rows = df.set_index("player_id")
    return [{"player_id": int(i), "name": str(rows.loc[i, "name"]), "sub_position": str(rows.loc[i, "sub_position"])}
            for i in ids]  # fmt: skip


def next_step_budget(pool: milp._Pool, coef: pd.Series, asked: int, solution: Solution | None = None) -> int | None:
    """Sign_one: the price, rounded up to EUR 1,000, of the cheapest candidate above the asked budget who scores
    more than the asked pick, so the curve has a point exactly where the budget stops keeping him out. The
    deciding sentence names this player ("X scores more but costs Y"); without the point the grid could step
    past him (a 3.78M point, then 4.33M) and the chart would contradict the sentence. The re-solve at that
    budget decides what the point shows (another rule can still keep him out). None for squad_fill (one
    player's price is not where a squad's answer steps), or when nobody qualifies."""
    if pool.spec.problem_type != "sign_one":
        return None
    df = pool.df
    allowed = np.ones(len(df), dtype=bool)
    for m in pool.masks.values():
        allowed &= ~m.to_numpy(dtype=bool)
    price = df["price_eur"].to_numpy(dtype=float)
    score = coef.to_numpy(dtype=float)
    picks = solution.picks if solution is not None and solution.status == "optimal" else []
    if picks:
        floor = float(picks[0].objective_contrib)
    else:
        affordable = allowed & (price <= asked + milp.TOL)
        if not affordable.any():
            return None
        floor = float(score[affordable].max())
    above = allowed & (price > asked + milp.TOL) & (score > floor + milp.TOL)
    if not above.any():
        return None
    return int(np.ceil(price[above].min() / 1000.0) * 1000)


def budget_curve(spec: Spec, scored: pd.DataFrame, squad: pd.DataFrame | None = None, *,
                 solution: Solution | None = None, budgets: list[int] | None = None,
                 reduce: bool = True) -> list[dict]:  # fmt: skip
    """One point per budget in `budgets` (default `budget_grid` of the asked budget plus `next_step_budget`). `solution` is the main
    solve's answer; when given, the asked budget's point is taken from it instead of a re-solve. `reduce=False`
    solves over the whole prepared pool (tests compare the two)."""
    asked = int(spec.constraints.budget_eur)
    grid = sorted(set(budgets)) if budgets is not None else budget_grid(asked)
    pool = full = milp._prepare(spec, scored, squad)
    lam, kappa = spec.weights.lam, spec.weights.kappa
    full_coef = milp._pool_coef(pool, lam, kappa)  # the Spec's price_left included, as the main solve
    coef = dict(zip(pool.df["player_id"].astype(int), full_coef))
    if budgets is None and grid:
        nxt = next_step_budget(pool, full_coef, asked, solution)
        if nxt is not None and nxt <= max(grid):
            grid = sorted(set(grid) | {nxt})
    if reduce and grid:
        pool = _reduce(pool, full_coef, float(max(grid)))
    out = []
    for b in grid:
        if b == asked and solution is not None:
            ok = solution.status == "optimal"
            out.append({
                "budget_eur": b,
                "objective_eur": float(solution.objective_value) if ok else None,
                "picks": [{"player_id": p.player_id, "name": p.name, "sub_position": p.sub_position}
                          for p in solution.picks] if ok else [],
                "asked": True,
            })  # fmt: skip
            continue
        at_b = spec.model_copy(deep=True, update={"constraints": spec.constraints.model_copy(update={"budget_eur": int(b)})})
        run = milp._solve_once(replace(pool, spec=at_b, best_w=milp._best_w(full, float(b))), lam, kappa)
        out.append({
            "budget_eur": int(b),
            "objective_eur": float(run.objective) if run.feasible else None,
            "picks": _picks(pool.df, sorted(run.ids, key=lambda i: (-coef[i], i))) if run.feasible else [],
            "asked": b == asked,
        })  # fmt: skip
    return out
