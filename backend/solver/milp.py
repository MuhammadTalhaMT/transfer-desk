"""MILP for sign_one and squad_fill, solved with PuLP and HiGHS.

Formulation (x_i binary, one per candidate whose sub_position is in a requested slot):

    maximise   sum_i c_i x_i,   c_i = ev_i - price_i + lam * p_fit_i * price_i - kappa * downside_i
                                 (price_left: c_i = (1 - p_left_i) * ev_i - price_i + lam * p_fit_i * price_i - kappa * downside_i)
    subject to budget:        sum_i price_i x_i <= B
               slot:<p>:      sum_{i in p} x_i = n_p          (sign_one: sum_i x_i = 1)
               age:           sum_{i outside [age_min, age_max]} x_i = 0
               foot:          sum_{i with the wrong foot} x_i = 0
               style:         sum_{i with style_similarity < t or unknown} x_i = 0   (only with similar_to)
               exclusions:    sum_{i excluded} x_i = 0
               max_over_29:   sum_{i aged 30+} x_i <= m
               max_non_eu:    sum_{i not counted as EU at as_of, or unknown} x_i <= k
               beat_floor:    sum_i (w_i - theta * W(pos_i)) x_i >= 0       (only when theta > 0)

The fit term is scaled to EUR by price, so lam = 1 values a certain fit at the fee paid.

Pricing the chance of leaving (`Weights.price_left`, design: docs/superpowers/specs/2026-11-26-left-and-calibration-
design.md, Change 2): ev_i is the median value forecast for a player still valued in a covered league at the horizon;
with price_left on, it counts only for the models' chance that he is (1 - p_left_i), so a leaver is worth 0, as the
headline scores him. A missing p_left counts as 0 (the term as without the option). Every use of c_i reads it through
`_coef` (the MILP, the alternatives, the deciding sentence, the sensitivity grid, `floor_picks` and
backend/solver/curve.py). Departures, slots, the budget, the beat floor and every other row are unchanged. Off (the
default), `_coef` evaluates exactly the expression it did before the option existed.

Beat floor (theta = `Weights.theta`, design: docs/superpowers/specs/2026-11-26-beat-floor-design.md):
w_i = (1 - p_left_i) * p_beat_pool_i, the models' chance that he is still valued in a covered league at the
horizon and above his position's median (p_beat_pool is conditional on still being valued). A missing w counts
as 0. W(p) is the highest w among the candidates at position p who could be signed on their own: inside the
budget, passing every filter, not counted by a quota whose cap is 0, and (squad rule on) with a registration
place that can be freed. A candidate the budget or a filter excludes never moves W. The floor is relative because
the classifier's top value moves from bundle to bundle; with W taken over selectable candidates, a sign_one
floor is always feasible when the problem without it is (the W-setter qualifies). Squad_fill: the slot counts
are fixed, so the row says the signings' w add up to at least theta times the sum of their positions' W, on
average across signings; it can be infeasible when the top-w players do not fit the shared budget together, and
then it is diagnosed and relaxed like a filter. Diagnosis takes W in the relaxed problem, the one the user
gets by following the advice: a dropped filter or quota no longer limits W, a suggested budget or age range
recomputes W at that budget or range (the smallest budget that works is a fixed point, see `_budget_needed`),
since a wider set can raise W and make the floor harder. theta = 0 adds no row, so the model is exactly the one without
the floor. Departures are untouched. Coefficients within TOL of zero are set to zero, so a candidate exactly at
the floor is never kept out by the solver's feasibility tolerance.

Squad rule ("make room"), only when `squad_places_free` (F) is set AND a squad frame is passed to `solve`;
otherwise none of this is in the model. For each of the K own players j who hold a registration place
(`backend/data/squad.py`), binaries sell_j and loan_j; P = sum_{i holds a place} x_i (signings that need a
place) and D = sum_j (sell_j + loan_j) (departures):

    maximise   ... + sum_j (s_j sell_j + l_j loan_j)
               s_j = price_j - ev_j - lam * share_j * price_j + kappa * downside_j   (a signing in reverse)
               l_j = - lam * share_j * price_j        (the asset stays; the season's playing contribution goes)
    subject to one_move_<j>:       sell_j + loan_j <= 1
               squad_places:       P - D <= F                       (D >= P - F)
               departures_cap:     D <= P                            when F = 0
               departures_switch:  D <= K z                          when F > 0, z binary
               departures_cap:     D <= P - F + (K + F) (1 - z)      when F > 0

Together these force D = max(0, P - F): players leave only to make room, never for a profitable sale alone
(a Premier League under-21 signing holds no place, so he licenses no departure). z = 1 when P > F. The big-M
K + F (not K) keeps z = 0 feasible when F > P + K: then the row reads D <= P + K, which always holds.

share_j is his share of the club's league minutes in the 365 days before as_of. Sale proceeds are not added to
the budget (conservative); the fee that would come in is reported with the departure. A candidate already in the
squad frame is dropped from the signing pool. "squad_places" is relaxable like the filters: relaxing it removes
the departure variables too, since nobody needs to leave. Given the signings, departures separate, so they are
fixed after each solve by a deterministic rule that reaches the same objective: the D = max(0, P - F) players
with the highest contribution (best of sell and loan, loan on a tie), ties by lower player_id. The MILP's own
objective is checked against the signings' scores plus this plan after every value solve. At lam = 0 a loan
costs nothing (no playing contribution is valued), so every player whose sale is worth no more than 0 ties at 0
as a loan, and the tie goes to the lower player_id.

Semantics and assumptions:
- Age is compared in completed years (floor of the `age` column). "Over 29" means 30 or older.
  A missing age fails any age bound and counts as over 29 when max_over_29 is set.
- max_non_eu is a league's non-EU registration cap (LaLiga: three per squad), here the number of
  non-EU places the club has left for these signings. A player counts as EU when the `is_eu` column
  (`eu.cap_status` in the pool: any recorded citizenship EU/EEA/Swiss on the decision date, or a
  Cotonou (ACP) one for a LaLiga target) is True; False and unknown (None or NaN, a player with no
  recorded citizenship) count against the cap, since the solver cannot show he is EU. The solver
  only reads the column; a second passport neither data source records stays invisible. The column is required only
  when the cap is set.
- max_over_29 and max_non_eu are quotas (`_Pool.quotas`): a "<=" row, not a filter. A swap that
  keeps a quota's count (one non-EU player for another) is not blocked by it.
- foot="left" admits left- and two-footed players; "right" likewise; "both" admits only
  two-footed players. A missing foot fails a foot requirement.
- style (only when the Spec has `similar_to`): a candidate passes when his `style_similarity` column (cosine
  of EA FC profiles to the reference, `backend/models/style.py`, filled by `registry.with_style`) is at least
  `STYLE_THRESHOLD`. NaN (no EA row) fails. The column is required only when similar_to is set. It is a
  filter, like foot: the user asked for the profile, so it is never traded against value.
- `target_league` is the buying club's league (it drives the fit model upstream) and
  `min_prev_minutes` defines the candidate pool, so the data layer applies both. The solver
  does not filter on either.
- Each filter is a single aggregate equality, so it shows up by name in the LP text and can
  be dropped as a unit when diagnosing infeasibility.
- Ties in the objective break by lower player_id.

Solver: in-process `pulp.HiGHS` (highspy) with a zero relative MIP gap; `pulp.HiGHS_CMD` if
highspy is missing; `pulp.COIN_CMD` (a cbc binary on PATH) only if neither HiGHS is available.
PuLP 4.3 bundles no CBC binary.

data_version for citations comes from a `data_version` column, else `scored.attrs["data_version"]`,
else "unknown". The valuation date comes from a `valuation_date` column, else
`as_of - days_since_valuation`.
"""

from __future__ import annotations

import itertools
import math
import tempfile
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pulp

from backend.agent.spec import Spec
from backend.data.citation import Citation
from backend.data.squad import places
from backend.models.style import STYLE_THRESHOLD
from backend.solver.solution import Departure, Pick, Solution

LAM_GRID = (0.0, 0.5, 1.0, 2.0)
KAPPA_GRID = (0.0, 0.5, 1.0)
QUOTAS = ("max_over_29", "max_non_eu")
FILTERS = ("age", "foot", "style", "exclusions", *QUOTAS)
REQUIRED = [
    "player_id", "name", "sub_position", "foot", "age", "price_eur", "ev_eur", "downside_eur",
    "p_fit", "p_beat_pool", "p_left", "growth_q10", "growth_q50", "growth_q90",
]  # fmt: skip
BEAT_FLOOR = "beat_floor"
SQUAD_REQUIRED = ["player_id", "name", "sub_position", "age", "price_eur", "ev_eur", "downside_eur", "minutes_share"]
SQUAD_PLACES = "squad_places"
TOL = 1e-6

_SOLVER_NAME: str | None = None


def _solver() -> pulp.LpSolver:
    global _SOLVER_NAME
    if pulp.HiGHS().available():
        _SOLVER_NAME = "pulp.HiGHS"
        return pulp.HiGHS(msg=False, gapRel=0, output_flag=False)
    if pulp.HiGHS_CMD().available():
        _SOLVER_NAME = "pulp.HiGHS_CMD"
        return pulp.HiGHS_CMD(msg=False, gapRel=0)
    if pulp.COIN_CMD().available():
        _SOLVER_NAME = "pulp.COIN_CMD"
        return pulp.COIN_CMD(msg=False, gapRel=0)
    raise RuntimeError("no MILP solver available: install highspy, the highs binary or cbc")


# ---------------------------------------------------------------- problem data


@dataclass
class _Pool:
    df: pd.DataFrame  # candidates in requested positions, sorted by player_id
    spec: Spec
    slots: dict[str, int]  # position -> count (sign_one: the single pick counts against all)
    masks: dict[str, pd.Series] = field(default_factory=dict)  # filter -> rows that violate it
    quotas: dict[str, tuple[pd.Series, int]] = field(default_factory=dict)  # quota -> (rows it counts, cap)
    # Squad rule (None when off): own players who hold a place (sorted by player_id), which candidates hold one,
    # the free places and the total number of signings.
    squad: pd.DataFrame | None = None
    cand_place: pd.Series | None = None
    free: int | None = None
    n_sign: int = 0
    # Beat floor: w per candidate row and W per requested position (NaN where no candidate there is selectable)
    w: pd.Series | None = None
    best_w: dict[str, float] = field(default_factory=dict)

    @property
    def squad_on(self) -> bool:
        return self.squad is not None and self.free is not None


def _age_years(df: pd.DataFrame) -> pd.Series:
    return pd.to_numeric(df["age"], errors="coerce").apply(lambda a: math.floor(a) if pd.notna(a) else math.nan)


def _prepare(spec: Spec, scored: pd.DataFrame, squad: pd.DataFrame | None = None) -> _Pool:
    missing = [c for c in REQUIRED if c not in scored.columns]
    if missing:
        raise ValueError(f"scored frame is missing columns: {missing}")
    if scored["player_id"].duplicated().any():
        raise ValueError("scored frame has duplicate player_id rows")
    c = spec.constraints
    slots: dict[str, int] = {}
    for s in c.slots:
        slots[s.position] = slots.get(s.position, 0) + s.count
    rule_on = c.squad_places_free is not None and squad is not None
    if rule_on:
        miss = [k for k in SQUAD_REQUIRED if k not in squad.columns]
        if miss:
            raise ValueError(f"squad frame is missing columns: {miss}")
        if squad["player_id"].duplicated().any():
            raise ValueError("squad frame has duplicate player_id rows")
        scored = scored[~scored["player_id"].isin(squad["player_id"])]  # a club cannot sign its own player
    df = scored[scored["sub_position"].isin(slots)].sort_values("player_id").reset_index(drop=True)
    pool = _Pool(df=df, spec=spec, slots=slots)
    if rule_on:
        league = c.target_league
        own = squad.sort_values("player_id").reset_index(drop=True).copy()
        own["minutes_share"] = pd.to_numeric(own["minutes_share"], errors="coerce").fillna(0.0).clip(0.0, 1.0)
        pool.squad = own[places(own, league, spec.as_of, own=True)].reset_index(drop=True)
        pool.cand_place = places(df, league, spec.as_of, own=False)
        pool.free = int(c.squad_places_free)
        pool.n_sign = 1 if spec.problem_type == "sign_one" else sum(slots.values())

    age = _age_years(df)
    if c.age_min is not None or c.age_max is not None:
        lo = c.age_min if c.age_min is not None else -math.inf
        hi = c.age_max if c.age_max is not None else math.inf
        pool.masks["age"] = ~((age >= lo) & (age <= hi))  # NaN fails both comparisons
    if c.foot is not None:
        ok = {"left": {"left", "both"}, "right": {"right", "both"}, "both": {"both"}}[c.foot]
        pool.masks["foot"] = ~df["foot"].isin(ok)
    if c.similar_to is not None:
        if "style_similarity" not in df.columns:
            raise ValueError("similar_to is set but the scored frame has no style_similarity column")
        sim = pd.to_numeric(df["style_similarity"], errors="coerce")
        pool.masks["style"] = ~(sim >= STYLE_THRESHOLD - TOL)  # NaN fails
    if c.exclude_player_ids:
        pool.masks["exclusions"] = df["player_id"].isin(c.exclude_player_ids)
    if c.max_over_29 is not None:
        pool.quotas["max_over_29"] = (~(age < 30), c.max_over_29)
    if c.max_non_eu is not None:
        if "is_eu" not in df.columns:
            raise ValueError("max_non_eu is set but the scored frame has no is_eu column")
        non_eu = pd.Series([not (pd.notna(v) and bool(v)) for v in df["is_eu"]], index=df.index, dtype=bool)
        pool.quotas["max_non_eu"] = (non_eu, c.max_non_eu)
    pool.w = beat_w(df)
    pool.best_w = _best_w(pool, float(c.budget_eur))
    return pool


def beat_w(df: pd.DataFrame) -> pd.Series:
    """w_i = (1 - p_left_i) * p_beat_pool_i; a missing value counts as 0 (nothing shows he beats the median)."""
    w = (1.0 - pd.to_numeric(df["p_left"], errors="coerce")) * pd.to_numeric(df["p_beat_pool"], errors="coerce")
    return w.fillna(0.0).astype(float)


def _selectable(pool: _Pool, budget: float) -> pd.Series:
    """Rows that could be signed on their own at `budget`: price inside it, no filter against them, not counted
    by a quota whose cap is below 1, and (squad rule on) a place that can be freed. The same tests as
    `_violations` for a single pick, vectorised."""
    df = pool.df
    ok = df["price_eur"].astype(float) <= budget + TOL
    for mask in pool.masks.values():
        ok &= ~mask.astype(bool)
    for members, cap in pool.quotas.values():
        if cap < 1:
            ok &= ~members.astype(bool)
    if pool.squad_on and _plan(pool, 0.0, 0.0, 1) is None:
        ok &= ~pool.cand_place.astype(bool)
    return ok


def _best_w(pool: _Pool, budget: float) -> dict[str, float]:
    """W(p): the highest w among the rows at position p that `_selectable` admits at `budget`, per requested
    position; NaN when none is selectable there. A candidate the budget or a filter excludes never moves it."""
    ok = _selectable(pool, budget)
    out = {}
    for p in pool.slots:
        at = ok & (pool.df["sub_position"] == p)
        out[p] = float(pool.w[at].max()) if at.any() else math.nan
    return out


def _w_at(pool: _Pool, budget: float, drop: frozenset[str] = frozenset()) -> _Pool:
    """`pool` with W recomputed at `budget` over the candidates that would be selectable once the constraints in
    `drop` are gone (a filter's mask, a quota, the squad rule). The constraints themselves are unchanged: the
    solve still applies or relaxes them. A no-op without the floor, so theta 0 diagnoses exactly as before."""
    if _theta(pool) <= 0:
        return pool
    probe = replace(pool, masks={k: v for k, v in pool.masks.items() if k not in drop},
                    quotas={k: v for k, v in pool.quotas.items() if k not in drop},
                    squad=None if SQUAD_PLACES in drop else pool.squad)  # fmt: skip
    return replace(pool, best_w=_best_w(probe, budget))


def _relaxed(pool: _Pool, relax: frozenset[str]) -> _Pool:
    """The pool to solve with `relax` dropped, W taken over the relaxed problem (no budget: every price)."""
    budget = math.inf if "budget" in relax else float(pool.spec.constraints.budget_eur)
    return _w_at(pool, budget, relax)


def _floor_coefs(pool: _Pool, theta: float) -> pd.Series:
    """w_i - theta * W(pos_i) per row, snapped to 0 within TOL. A row at a position with no selectable
    candidate gets W = 0 (no such row can be in a feasible selection anyway)."""
    ref = pool.df["sub_position"].map(lambda p: pool.best_w.get(p, math.nan)).astype(float).fillna(0.0)
    c = pool.w - float(theta) * ref
    return c.where(c.abs() > TOL, 0.0)


def _present(pool: _Pool) -> list[str]:
    """Filters and quotas this Spec sets, in FILTERS order, then squad_places when the squad rule is on, then
    beat_floor when theta > 0."""
    out = [f for f in FILTERS if f in pool.masks or f in pool.quotas]
    if pool.squad_on:
        out.append(SQUAD_PLACES)
    if _theta(pool) > 0:
        out.append(BEAT_FLOOR)
    return out


def _theta(pool: _Pool, theta: float | None = None) -> float:
    return float(pool.spec.weights.theta if theta is None else theta)


def _coef(df: pd.DataFrame, lam: float, kappa: float, price_left: bool = False) -> pd.Series:
    """c_i per row (module docstring). `price_left` weights ev by 1 - p_left (a missing p_left counts as 0);
    off, the expression is exactly the one from before the option."""
    if not price_left:
        return df["ev_eur"] - df["price_eur"] + lam * df["p_fit"] * df["price_eur"] - kappa * df["downside_eur"]
    return _stay(df) * df["ev_eur"] - df["price_eur"] + lam * df["p_fit"] * df["price_eur"] - kappa * df["downside_eur"]


def _stay(df: pd.DataFrame) -> pd.Series:
    """1 - p_left per row, a missing p_left counted as 0 (so 1)."""
    return 1.0 - pd.to_numeric(df["p_left"], errors="coerce").fillna(0.0).astype(float)


def _price_left(pool: _Pool) -> bool:
    return bool(pool.spec.weights.price_left)


def _pool_coef(pool: _Pool, lam: float, kappa: float, df: pd.DataFrame | None = None) -> pd.Series:
    """c_i over `df` (default the pool's rows) with the Spec's price_left."""
    return _coef(pool.df if df is None else df, lam, kappa, _price_left(pool))


def _dep_coefs(pool: _Pool, lam: float, kappa: float) -> tuple[dict[int, float], dict[int, float]]:
    """Objective terms of selling and of loaning each own player who holds a place."""
    sq = pool.squad
    ids = sq["player_id"].astype(int).tolist()
    price, ev = sq["price_eur"].astype(float), sq["ev_eur"].astype(float)
    share, down = sq["minutes_share"].astype(float), sq["downside_eur"].astype(float)
    sell = price - ev - lam * share * price + kappa * down
    loan = -lam * share * price
    return dict(zip(ids, sell.astype(float))), dict(zip(ids, loan.astype(float)))


@dataclass
class _Plan:
    moves: list[tuple[int, str, float]]  # (player_id, "sell" | "loan", contribution), in choice order
    value: float


def _plan(pool: _Pool, lam: float, kappa: float, n_place: int) -> _Plan | None:
    """Who leaves when `n_place` signings need a place; None when not enough own players hold one.

    Exactly the max(0, n_place - F) needed departures leave: the players with the highest contribution (best of
    sell and loan, loan on a tie), ties by lower player_id. Given the signings this is the MILP's optimum over
    departures."""
    need = max(0, n_place - int(pool.free))
    if need > len(pool.squad):
        return None
    sell, loan = _dep_coefs(pool, lam, kappa)
    best = {j: (("sell", sell[j]) if sell[j] > loan[j] + TOL else ("loan", loan[j])) for j in sell}
    order = sorted(best, key=lambda j: (-round(best[j][1], 6), j))
    moves = [(j, *best[j]) for j in order[:need]]
    return _Plan(moves=moves, value=float(sum(m[2] for m in moves)))


def _dep_terms(moves: dict, sell_c: dict[int, float], loan_c: dict[int, float]) -> list:
    """The departures' objective terms, sum_j (s_j sell_j + l_j loan_j)."""
    return [float(sell_c[j]) * s + float(loan_c[j]) * lo for j, (s, lo) in moves.items()]


def _n_place(pool: _Pool, ids: list[int]) -> int:
    held = dict(zip(pool.df["player_id"].astype(int), pool.cand_place))
    return int(sum(bool(held[i]) for i in ids))


# ---------------------------------------------------------------- one solve


@dataclass
class _Run:
    feasible: bool
    ids: list[int] = field(default_factory=list)
    objective: float = 0.0
    lp_text: str = ""
    departures: list[tuple[int, str, float]] = field(default_factory=list)  # squad rule: (player_id, mode, contrib)


def _solve_once(
    pool: _Pool,
    lam: float,
    kappa: float,
    *,
    relax: frozenset[str] = frozenset(),
    slots: dict[str, int] | None = None,
    cuts: list[list[int]] = (),
    minimise: dict[int, float] | None = None,
    want_lp: bool = False,
    theta: float | None = None,
) -> _Run:
    """Build a fresh problem and solve it.

    `relax` names constraints to drop. `minimise`, if given, replaces the value objective with
    "minimise sum_i w_i x_i" (used by diagnosis: cheapest selection, fewest players over 29).
    `theta` overrides the Spec's beat floor (None: the Spec's own).
    """
    spec, df = pool.spec, pool.df
    slots = dict(pool.slots if slots is None else slots)
    sign_one = spec.problem_type == "sign_one"
    if (sign_one and len(df) == 0) or (not sign_one and any((df.sub_position == p).sum() < n for p, n in slots.items())):
        return _Run(feasible=False)
    if sum(slots.values()) == 0:
        return _Run(feasible=True)

    coef = _pool_coef(pool, lam, kappa)
    prob = pulp.LpProblem(
        "diagnosis" if minimise is not None else "transfer_decision",
        pulp.LpMinimize if minimise is not None else pulp.LpMaximize,
    )
    x = {int(pid): prob.add_variable(f"x_{int(pid)}", cat="Binary") for pid in df["player_id"]}
    ids = [int(p) for p in df["player_id"]]
    price = dict(zip(ids, df["price_eur"].astype(float)))
    squad = pool.squad_on and SQUAD_PLACES not in relax
    moves: dict[int, tuple[pulp.LpVariable, pulp.LpVariable]] = {}
    dep_terms = []
    if squad:
        sell_c, loan_c = _dep_coefs(pool, lam, kappa)
        for j in sell_c:
            moves[j] = (prob.add_variable(f"sell_{j}", cat="Binary"), prob.add_variable(f"loan_{j}", cat="Binary"))
        dep_terms = _dep_terms(moves, sell_c, loan_c)
    if minimise is not None:
        prob += pulp.lpSum(float(minimise.get(i, 0.0)) * x[i] for i in ids), "diagnostic"
    elif squad:
        prob += pulp.lpSum([*(float(c) * x[i] for i, c in zip(ids, coef)), *dep_terms]), "value_created"
    else:
        prob += pulp.lpSum(float(c) * x[i] for i, c in zip(ids, coef)), "value_created"

    if "budget" not in relax:
        prob += pulp.lpSum(price[i] * x[i] for i in ids) <= float(spec.constraints.budget_eur), "budget"
    if sign_one:
        prob += pulp.lpSum(x.values()) == 1, "slot_" + "_".join(_lp_name(p) for p in slots)
    else:
        for p, n in slots.items():
            members = [i for i, sp in zip(ids, df["sub_position"]) if sp == p]
            prob += pulp.lpSum(x[i] for i in members) == n, f"slot_{_lp_name(p)}"
    for name, mask in pool.masks.items():
        bad = [i for i, m in zip(ids, mask) if m]
        if name not in relax and bad:
            prob += pulp.lpSum(x[i] for i in bad) == 0, name
    for name, (members, cap) in pool.quotas.items():
        counted = [i for i, m in zip(ids, members) if m]
        if name not in relax and counted:
            prob += pulp.lpSum(x[i] for i in counted) <= cap, name
    th = _theta(pool, theta)
    if th > 0 and BEAT_FLOOR not in relax:
        fc = _floor_coefs(pool, th)
        prob += pulp.lpSum(float(f) * x[i] for i, f in zip(ids, fc)) >= 0, BEAT_FLOOR
    for k, cut in enumerate(cuts):
        prob += pulp.lpSum(x[i] for i in cut) <= len(cut) - 1, f"exclude_solution_{k + 1}"
    if squad:
        for j, (s, lo) in moves.items():
            prob += s + lo <= 1, f"one_move_{j}"
        holders = [i for i, h in zip(ids, pool.cand_place) if h]
        gone = [v for pair in moves.values() for v in pair]
        n_held, n_gone = pulp.lpSum(x[i] for i in holders), pulp.lpSum(gone)
        if holders:
            prob += n_held - n_gone <= float(pool.free), SQUAD_PLACES
        if moves:  # D = max(0, P - F) exactly (module docstring)
            k, big_m = float(len(moves)), float(len(moves) + pool.free)
            if pool.free == 0:
                prob += n_gone - n_held <= 0, "departures_cap"
            else:
                z = prob.add_variable("make_room", cat="Binary")
                prob += n_gone - k * z <= 0, "departures_switch"
                prob += n_gone - n_held + big_m * z <= big_m - float(pool.free), "departures_cap"

    lp_text = _lp_text(prob) if want_lp else ""
    stats = prob.solve(_solver())
    if stats.status == pulp.LpSolveStatus.Infeasible:
        return _Run(feasible=False, lp_text=lp_text)
    if stats.status != pulp.LpSolveStatus.Optimal or not stats.has_solution:
        raise RuntimeError(f"solver stopped with status {stats.status}")
    chosen = [i for i in ids if (x[i].value() or 0) > 0.5]
    coef_by_id = dict(zip(ids, coef))
    obj = float(sum(coef_by_id[i] for i in chosen))
    if not squad:
        return _Run(feasible=True, ids=chosen, objective=obj, lp_text=lp_text)
    plan = _plan(pool, lam, kappa, _n_place(pool, chosen))
    if plan is None:  # cannot happen for a feasible solve; keep the solver's own departures
        sell_c, loan_c = _dep_coefs(pool, lam, kappa)
        got = [(j, "sell", sell_c[j]) if (s.value() or 0) > 0.5 else (j, "loan", loan_c[j])
               for j, (s, lo) in moves.items() if (s.value() or 0) > 0.5 or (lo.value() or 0) > 0.5]  # fmt: skip
        plan = _Plan(moves=got, value=float(sum(m[2] for m in got)))
    if minimise is None:
        milp_obj = float(pulp.value(prob.objective) or 0.0)
        if abs(milp_obj - (obj + plan.value)) > TOL * max(1.0, abs(milp_obj)):
            raise RuntimeError(
                f"squad rule: the MILP objective {milp_obj:,.2f} differs from the signings plus the departure plan "
                f"{obj + plan.value:,.2f}"
            )
    return _Run(feasible=True, ids=chosen, objective=obj + plan.value, lp_text=lp_text, departures=plan.moves)


def _lp_name(position: str) -> str:
    return position.replace("-", "_").replace(" ", "_")


def _lp_text(prob: pulp.LpProblem) -> str:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "problem.lp"
        prob.writeLP(str(path))
        return path.read_text()


# ---------------------------------------------------------------- picks and citations


def _data_version(scored: pd.DataFrame) -> str:
    if "data_version" in scored.columns and len(scored):
        return str(scored["data_version"].iloc[0])
    return str(scored.attrs.get("data_version", "unknown"))


def _valuation_date(row: pd.Series, as_of: date) -> date | None:
    v = row.get("valuation_date")
    if v is not None and not (isinstance(v, float) and math.isnan(v)):
        return pd.Timestamp(v).date()
    d = row.get("days_since_valuation")
    if d is not None and pd.notna(d):
        return as_of - timedelta(days=int(d))
    return None


def _pick(row: pd.Series, contrib: float, as_of: date, data_version: str) -> Pick:
    pid = int(row["player_id"])
    cites = [Citation(table="players", key=f"player_id={pid}", as_of=as_of, data_version=data_version)]
    vd = _valuation_date(row, as_of)
    if vd is not None:
        cites.append(
            Citation(table="player_valuations", key=f"player_id={pid},date={vd.isoformat()}", as_of=as_of, data_version=data_version)
        )
    return Pick(
        player_id=pid,
        name=str(row["name"]),
        sub_position=str(row["sub_position"]),
        price_eur=float(row["price_eur"]),
        ev_eur=float(row["ev_eur"]),
        growth_q10=float(row["growth_q10"]),
        growth_q50=float(row["growth_q50"]),
        growth_q90=float(row["growth_q90"]),
        p_fit=float(row["p_fit"]),
        p_beat_pool=float(row["p_beat_pool"]),
        objective_contrib=float(contrib),
        citations=cites,
    )


def _departure(pool: _Pool, move: tuple[int, str, float], as_of: date, data_version: str) -> Departure:
    pid, mode, contrib = move
    row = pool.squad.set_index("player_id").loc[pid]
    cites = [Citation(table="players", key=f"player_id={pid}", as_of=as_of, data_version=data_version)]
    vd = _valuation_date(row, as_of)
    if vd is not None:
        cites.append(
            Citation(table="player_valuations", key=f"player_id={pid},date={vd.isoformat()}", as_of=as_of, data_version=data_version)
        )
    d = as_of.isoformat()
    cites.append(Citation(table="appearances", key=f"player_id={pid}; domestic league, date in [{d} - 365 days, {d}) "
                                                  "(minutes_share)", as_of=as_of, data_version=data_version))  # fmt: skip
    age = row.get("age")
    return Departure(
        player_id=int(pid),
        name=str(row["name"]),
        sub_position=str(row["sub_position"]),
        age=None if age is None or pd.isna(age) else float(age),
        mode=mode,
        price_eur=float(row["price_eur"]),
        ev_eur=float(row["ev_eur"]),
        minutes_share=float(row["minutes_share"]),
        objective_contrib=float(contrib),
        citations=cites,
    )


# ---------------------------------------------------------------- explanation helpers


def _eur(v: float) -> str:
    return f"EUR {v:,.0f}"


def _violations(pool: _Pool, i: int, headroom: float, room: dict[str, int] | None = None, places_used: int = 0,
                floor_room: float = 0.0) -> list[str]:
    """Constraints that keep candidate row i out, given the budget left for its slot.

    `room[q]` is how many players quota q may still take for this slot (the cap less the other picks it
    counts); it defaults to the whole cap, as for a single pick. With the squad rule on, `places_used` is how
    many other picks hold a registration place; squad_places keeps him out when he needs one and not enough
    own players can leave to free it. With theta > 0, `floor_room` is the other picks' sum of
    (w - theta * W) (0 for a single pick); beat_floor keeps him out when his own term takes the sum below 0.
    """
    out = []
    row = pool.df.iloc[i]
    if row["price_eur"] > headroom + TOL:
        out.append("budget")
    for name, mask in pool.masks.items():
        if bool(mask.iloc[i]):
            out.append(name)
    for name, (members, cap) in pool.quotas.items():
        r = cap if room is None else room[name]
        if r < 1 and bool(members.iloc[i]):
            out.append(name)
    if pool.squad_on and bool(pool.cand_place.iloc[i]) and _plan(pool, 0.0, 0.0, places_used + 1) is None:
        out.append(SQUAD_PLACES)
    th = _theta(pool)
    if th > 0 and floor_room + _floor_coef_row(pool, i, th) < -TOL:
        out.append(BEAT_FLOOR)
    return out


def _floor_coef_row(pool: _Pool, i: int, theta: float) -> float:
    """Row i's term of the beat_floor row, as `_floor_coefs` computes it."""
    ref = pool.best_w.get(str(pool.df["sub_position"].iloc[i]), math.nan)
    c = float(pool.w.iloc[i]) - float(theta) * (0.0 if math.isnan(ref) else ref)
    return c if abs(c) > TOL else 0.0


def _fails(pool: _Pool, name: str, row: pd.Series, room: dict[str, int] | None) -> str:
    """How a candidate fails a filter or quota, as a clause after "but"."""
    if name == SQUAD_PLACES:
        n = len(pool.squad)
        who = "no squad player who holds one can leave" if n == 0 else f"only {n} squad player{'s' if n != 1 else ''} who hold one can leave"
        return f"needs a registration place: {pool.free} free and {who}"
    if name == "max_non_eu":
        cap = pool.quotas[name][1]
        free = max(0, cap if room is None else room[name])
        cit = row.get("citizenship")
        who = str(cit) if isinstance(cit, str) and cit.strip() else "citizenship unknown, counted as non-EU"
        if cap == 0:
            return f"needs a non-EU place ({who}) and the non-EU cap is 0"
        return f"needs a non-EU place ({who}) and {free} of the {cap} are free"
    if name == "style":
        return _style_clause(pool, row)
    if name == BEAT_FLOOR:
        return _floor_clause(pool, row)
    return f"fails the {name} constraint"


def _floor_clause(pool: _Pool, row: pd.Series) -> str:
    """How a candidate falls short of the beat floor, in plain words, as a clause after "but"."""
    th = _theta(pool)
    w = float(beat_w(row.to_frame().T).iloc[0])
    ref = pool.best_w.get(str(row["sub_position"]), math.nan)
    if pool.spec.problem_type == "sign_one":
        return (f"his chance of staying in a covered league and beating his position's median is {w:.2f}, below the "
                f"floor of {th * ref:.2f} ({th:.0%} of the best on offer at {row['sub_position']}, {ref:.2f})")
    return (f"his chance of staying in a covered league and beating his position's median is {w:.2f}, and with him "
            f"the signings' chances fall below {th:.0%} of the best on offer at their positions on average")


def _ref_name(pool: _Pool) -> str:
    c = pool.spec.constraints
    return c.similar_to_name or f"player {c.similar_to}"


def _style_clause(pool: _Pool, row: pd.Series) -> str:
    sim = pd.to_numeric(pd.Series([row.get("style_similarity")]), errors="coerce").iloc[0]
    if pd.isna(sim):
        return f"has no EA FC profile to compare with {_ref_name(pool)}"
    return f"his style similarity to {_ref_name(pool)} is {sim:.2f}, below {STYLE_THRESHOLD}"


def _deciding(pool: _Pool, picks: list[Pick], runner_up: Pick | None, lam: float, kappa: float, binding: list[str]) -> str:
    """Name what separates the answer from the next-best option.

    Each higher-scoring candidate at a picked position is tested as a swap for that pick: the budget
    left for the slot, the filters, and the over-29 quota left once the other picks are counted.
    The over-29 and non-EU quotas each count the other picks the same way.
    1. If some are kept out by exactly one constraint, that constraint decides. Among those, prefer the
       one closest to admissible: the smallest overspend for budget, else the lowest score above the pick.
    2. Else, if some are kept out by several constraints at once, name the closest of them (fewest
       constraints, then smallest overspend, then lowest score) and every constraint he fails. Say a
       single relaxation does not admit him only when `binding` is empty; otherwise name `binding`.
    3. Otherwise the pick is the best its position offers, and the objective term with the
       largest share of the gap to the runner-up decides (value, fit via lam, risk via kappa, and with
       the squad rule on, the change in who must leave). The gap is the same quantity the alternatives
       are ranked by. The sentence says no constraint excludes a better candidate only when `binding`
       is empty.
    """
    df = pool.df
    coef = _pool_coef(pool, lam, kappa)
    total = sum(p.price_eur for p in picks)
    picked = {q.player_id for q in picks}
    counted = {q: {int(pid) for pid, m in zip(df["player_id"], members) if m} for q, (members, _) in pool.quotas.items()}
    used = {q: sum(p.player_id in ids for p in picks) for q, ids in counted.items()}
    place = dict(zip(df["player_id"].astype(int), pool.cand_place)) if pool.squad_on else {}
    n_place = sum(bool(place.get(q.player_id)) for q in picks)
    th = _theta(pool)
    fc = dict(zip(df["player_id"].astype(int), _floor_coefs(pool, th))) if th > 0 else {}
    fc_total = sum(fc.get(q.player_id, 0.0) for q in picks)
    blocked, joint = [], []
    for p in picks:
        headroom = pool.spec.constraints.budget_eur - (total - p.price_eur)
        room = {q: cap - (used[q] - (p.player_id in counted[q])) for q, (_, cap) in pool.quotas.items()}
        others = n_place - bool(place.get(p.player_id))
        floor_room = fc_total - fc.get(p.player_id, 0.0)
        for i in range(len(df)):
            row = df.iloc[i]
            if row["sub_position"] != p.sub_position or int(row["player_id"]) in picked:
                continue
            score = coef.iloc[i]
            if pool.squad_on:  # a swap can change how many players must leave (Premier League under-21s)
                now = _plan(pool, lam, kappa, others + bool(place.get(p.player_id)))
                then = _plan(pool, lam, kappa, others + bool(pool.cand_place.iloc[i]))
                if now is not None and then is not None:
                    score = score + then.value - now.value
            if score <= p.objective_contrib + TOL:
                continue
            v = _violations(pool, i, headroom, room, others, floor_room)
            over = row["price_eur"] - headroom if "budget" in v else 0.0
            if len(v) == 1:
                blocked.append((v[0], over, score, i, p, headroom, room))
            elif len(v) > 1:
                joint.append((v, over, score, i, p, headroom, room))
    if blocked:
        n_by: dict[str, set[int]] = {}
        for b in blocked:
            n_by.setdefault(b[0], set()).add(int(df.iloc[b[3]]["player_id"]))
        name, over, score, i, p, headroom, room = min(blocked, key=lambda b: (b[1], b[2], int(df.iloc[b[3]]["player_id"])))
        row = df.iloc[i]
        counts = ", ".join(f"{k} {len(v)}" for k, v in sorted(n_by.items()))
        head = f"{name}: {row['name']} scores {_eur(score)} against {_eur(p.objective_contrib)} for {p.name}"
        if name == "budget":
            head += f" but costs {_eur(row['price_eur'])}, {_eur(over)} over the {_eur(headroom)} available"
        else:
            head += f" but {_fails(pool, name, row, room)}"
        return f"{head}. Higher-scoring candidates kept out by one constraint: {counts}."
    if joint:
        v, over, score, i, p, headroom, room = min(joint, key=lambda b: (len(b[0]), b[1], b[2], int(df.iloc[b[3]]["player_id"])))
        row = df.iloc[i]
        names = " and ".join(v) if len(v) == 2 else ", ".join(v[:-1]) + f" and {v[-1]}"
        fails = [f"costs {_eur(row['price_eur'])}, {_eur(over)} over the {_eur(headroom)} available"] if "budget" in v else []
        fails += [_fails(pool, n, row, room) for n in v if n != "budget"]
        n_joint = len({int(df.iloc[b[3]]["player_id"]) for b in joint})
        # A one-for-one swap needs every constraint relaxed; a wider reshuffle may need only one (`binding`).
        alone = (
            f", so relaxing one constraint alone does not admit {row['name']}."
            if not binding
            else f". Relaxing {' or '.join(binding)} alone would raise the objective by changing more than one pick."
        )
        return (
            f"{names} together: {row['name']} scores {_eur(score)} against {_eur(p.objective_contrib)} for {p.name} "
            f"but {' and '.join(fails)}{alone} Higher-scoring candidates kept out by more than one constraint: {n_joint}."
        )
    if runner_up is None:
        return "no alternative: only one selection satisfies the constraints"
    p = next((q for q in picks if q.sub_position == runner_up.sub_position), picks[0])
    a, b = df.set_index("player_id").loc[p.player_id], df.set_index("player_id").loc[runner_up.player_id]
    terms = {
        "value (ev_eur - price_eur)": (a.ev_eur - a.price_eur) - (b.ev_eur - b.price_eur),
        f"fit (lam={lam:g} x p_fit x price)": lam * (a.p_fit * a.price_eur - b.p_fit * b.price_eur),
        f"risk (kappa={kappa:g} x downside)": -kappa * (a.downside_eur - b.downside_eur),
    }
    if _price_left(pool):  # the share of ev lost to the chance of leaving, so the terms still add up to the gap
        ab = pd.DataFrame([a, b])
        lost = (1.0 - _stay(ab)) * ab["ev_eur"].astype(float)
        terms["chance of leaving (p_left x ev_eur)"] = -(float(lost.iloc[0]) - float(lost.iloc[1]))
    if pool.squad_on:  # the swap's change in who must leave, the same quantity the alternatives are ranked by
        others = n_place - bool(place.get(p.player_id))
        now = _plan(pool, lam, kappa, others + bool(place.get(p.player_id)))
        then = _plan(pool, lam, kappa, others + bool(place.get(runner_up.player_id)))
        if now is not None and then is not None:
            terms["departures (squad places)"] = now.value - then.value
    key = max(terms, key=lambda k: terms[k])
    gap = p.objective_contrib - runner_up.objective_contrib + terms.get("departures (squad places)", 0.0)
    tail = (
        "No constraint excludes a better candidate."
        if not binding
        else f"Relaxing {' or '.join(binding)} alone would raise the objective."
    )
    return (
        f"weights: {p.name} leads {runner_up.name} by {_eur(gap)}; the term that favours {p.name} most is "
        f"{key}, by {_eur(terms[key])}. {tail}"
    )


def _floor_sentence(pool: _Pool, unfloored: _Run, objective: float) -> str:
    """One sentence for a binding beat floor: the bar at each position and what the answer gives up for it."""
    th = _theta(pool)
    bars = "; ".join(f"{p} best {pool.best_w[p]:.2f}, floor {th * pool.best_w[p]:.2f}"
                     for p in pool.slots if not math.isnan(pool.best_w.get(p, math.nan)))  # fmt: skip
    names = ", ".join(pool.df.set_index("player_id").loc[unfloored.ids, "name"])
    avg = " on average" if pool.spec.problem_type == "squad_fill" else ""
    return (f"Beat floor (theta {th:g}): a signing's chance of staying in a covered league and beating his position's "
            f"median must reach {th:.0%} of the best on offer at his position{avg} ({bars}). Without the floor the "
            f"solver would take {names}, {_eur(unfloored.objective - objective)} more on the objective.")


def floor_picks(spec: Spec, scored: pd.DataFrame, thetas) -> dict[float, dict]:
    """Sign_one pick at each beat floor in `thetas`, at the Spec's lam and kappa, without the rest of `solve`
    (no diagnosis, alternatives or sensitivity grid). The pick is the one `solve` returns for the same Spec with
    that theta: the MILP's optimum, ties broken by the lower player_id. Per theta: {"id": player_id or None when
    infeasible, "n_feasible": candidates who could be the pick (selectable and on or above the floor), "W": the
    best w at the pick's position (the first requested position when there is no pick)}. The objective is the
    Spec's, price_left included, so at theta 0 this is the pick `solve` returns for that Spec. The backtest stores
    these per question (backend/backtest/run.py). Squad rule not supported (the backtest never sets it)."""
    if spec.problem_type != "sign_one":
        raise ValueError("floor_picks answers sign_one questions only")
    pool = _prepare(spec, scored)
    lam, kappa = spec.weights.lam, spec.weights.kappa
    df = pool.df
    coef = _pool_coef(pool, lam, kappa)
    ok = _selectable(pool, float(spec.constraints.budget_eur))
    pos_of = dict(zip(df["player_id"].astype(int), df["sub_position"].astype(str)))
    first = next(iter(pool.slots), None)
    out = {}
    for th in thetas:
        th = float(th)
        feas = ok & (_floor_coefs(pool, th) >= 0) if th > 0 else ok
        run = _solve_once(pool, lam, kappa, theta=th)
        pick = None
        if run.feasible and run.ids:
            pick = int(run.ids[0])
            ranked = sorted(zip(df.loc[feas, "player_id"].astype(int), coef[feas]), key=lambda t: (-round(t[1], 6), t[0]))
            if ranked and abs(ranked[0][1] - run.objective) <= TOL * max(1.0, abs(run.objective)):
                pick = ranked[0][0]
        pos = pos_of.get(pick, first) if pick is not None else first
        out[th] = {"id": pick, "n_feasible": int(feas.sum()), "W": float(pool.best_w.get(pos, math.nan))}
    return out


def _squad_sentence(pool: _Pool, outgoing: list[Departure]) -> str:
    """One sentence naming the departures the squad rule forces."""
    how = {"sell": "sold", "loan": "loaned out"}
    who = " and ".join(f"{d.name} is {how[d.mode]}" for d in outgoing)
    if pool.free == 0:
        room = "no free place"
    else:
        room = f"{pool.free} free place{'s' if pool.free != 1 else ''} for more signings that need one"
    return f"squad_places: {room}, so {who} to make room."


def _relaxation_text(pool: _Pool, name: str, run: _Run, slots: dict[str, int] | None = None) -> str:
    c = pool.spec.constraints
    rows = pool.df.set_index("player_id").loc[run.ids] if run.ids else pool.df.iloc[0:0]
    if name == "budget":
        cost = _budget_needed(pool)
        return f"budget: the cheapest selection meeting the other constraints costs {_eur(cost)}; raise budget_eur from {_eur(c.budget_eur)} to at least {_eur(cost)}"
    if name == "age":
        return _age_relaxation(pool)
    if name == "foot":
        feet = sorted(set(rows["foot"].astype(str)))
        return f"foot: no {c.foot}-footed selection fits; the best selection without the foot requirement is {', '.join(rows['name'])} ({', '.join(feet)})"
    if name == "style":
        sims = pd.to_numeric(rows["style_similarity"], errors="coerce") if len(rows) else pd.Series(dtype=float)
        shown = ", ".join(f"{n} ({v:.2f})" if pd.notna(v) else f"{n} (no EA profile)" for n, v in zip(rows["name"], sims))
        return (f"style: no selection with similarity {STYLE_THRESHOLD} or more to {_ref_name(pool)} fits; the best "
                f"selection without the style filter is {shown}")  # fmt: skip
    if name == "exclusions":
        back = [f"{n} ({i})" for i, n in zip(rows.index, rows["name"]) if i in c.exclude_player_ids]
        return f"exclusions: re-admit {', '.join(back)}"
    if name in pool.quotas:
        members, cap = pool.quotas[name]
        w = dict(zip(pool.df["player_id"].astype(int), members.astype(float)))
        fewest = _solve_once(_relaxed(pool, frozenset({name})), 0.0, 0.0, relax=frozenset({name}), minimise=w)
        k = int(sum(w[i] for i in fewest.ids))
        note = " (players with unknown citizenship count as non-EU)" if name == "max_non_eu" else ""
        return f"{name}: raise from {cap} to {k}{note}"
    if name == SQUAD_PLACES:
        return _squad_relaxation(pool)
    if name == BEAT_FLOOR:
        return _floor_relaxation(pool, run)
    if name.startswith("slot:"):
        p = name.split(":", 1)[1]
        return f"{name}: fill {p} x{slots[p]} instead of x{pool.slots[p]}"
    return name


def _floor_relaxation(pool: _Pool, run: _Run) -> str:
    """The highest theta any selection meeting the other constraints reaches, in plain words.

    Squad_fill fixes the slot counts, so sum_i theta * W(pos_i) x_i is theta times the constant sum_p n_p W(p);
    the selection with the largest sum of w gives the highest theta that is feasible. (Sign_one is always feasible
    under the floor, see the module docstring.)"""
    th = _theta(pool)
    w = {int(i): -float(v) for i, v in zip(pool.df["player_id"], pool.w)}
    best = _solve_once(pool, 0.0, 0.0, relax=frozenset({BEAT_FLOOR}), minimise=w)
    den = sum(n * pool.best_w.get(p, math.nan) for p, n in pool.slots.items())
    got = sum(-w[i] for i in best.ids)
    reach = (got / den) if best.feasible and den and not math.isnan(den) else math.nan
    names = ", ".join(pool.df.set_index("player_id").loc[run.ids, "name"]) if run.ids else "none"
    if math.isnan(reach):
        return (f"beat_floor: drop the floor (theta {th:g}); without it the best selection is {names}")
    cap = math.floor(reach * 100) / 100
    return (f"beat_floor: the signings must average at least {th:.0%} of the best chance on offer at their positions "
            f"of staying in a covered league and beating their position's median (theta {th:g}); the most any "
            f"selection meeting the other constraints reaches is {cap:.2f} of it, so lower theta to {cap:.2f} or less. "
            f"Without the floor the best selection is {names}")


def _squad_relaxation(pool: _Pool) -> str:
    """How many more registration places (or departures) the cheapest-in-places selection needs."""
    w = {int(i): float(h) for i, h in zip(pool.df["player_id"], pool.cand_place)}
    fewest = _solve_once(_relaxed(pool, frozenset({SQUAD_PLACES})), 0.0, 0.0, relax=frozenset({SQUAD_PLACES}), minimise=w)
    need = int(sum(w[i] for i in fewest.ids))
    k = len(pool.squad)
    n = max(1, need - pool.free - k)
    s = "s" if n != 1 else ""
    if k == 0:
        tail = "no squad player holds a place that a departure would free, so no selection fits"
    else:
        tail = f"no selection fits even if every one of the {k} squad player{'s' if k != 1 else ''} who hold a place leaves"
    return (f"squad_places: free {n} more place{s} (or allow {n} more departure{s}); the signings need {need} "
            f"registration place{'s' if need != 1 else ''}, {pool.free} {'is' if pool.free == 1 else 'are'} free, and "
            f"{tail}")  # fmt: skip


def _with_age_bounds(pool: _Pool, lo: float, hi: float) -> _Pool:
    """The pool with the age range [lo, hi], W recomputed over it (the problem the user gets with those bounds)."""
    age = _age_years(pool.df)
    out = replace(pool, masks={**pool.masks, "age": ~((age >= lo) & (age <= hi))})
    return _w_at(out, float(pool.spec.constraints.budget_eur))


def _budget_needed(pool: _Pool) -> float | None:
    """The smallest budget at which every other constraint and the floor can be met, W taken at that budget;
    None when no budget does.

    Without the floor this is the cost of the cheapest selection with the budget row dropped. With it, W(b) rises
    with b, so the cheapest cost c(b) under W(b) does too. Iterating b <- c(b) from the Spec's budget never passes
    the smallest feasible budget b* (if b <= b*, c(b) <= c(b*) <= b*) and stops at the first b with c(b) <= b,
    which is therefore b*. W changes only where b crosses a candidate's price, so this ends within len(pool) + 2
    steps. When the selection under W(b) does not exist, no larger budget helps (W only rises)."""
    price = dict(zip(pool.df["player_id"].astype(int), pool.df["price_eur"].astype(float)))
    b = float(pool.spec.constraints.budget_eur)
    for _ in range(len(pool.df) + 2):
        cheapest = _solve_once(_w_at(pool, b), 0.0, 0.0, relax=frozenset({"budget"}), minimise=price)
        if not cheapest.feasible:
            return None
        cost = sum(price[i] for i in cheapest.ids)
        if _theta(pool) <= 0:
            return cost
        if cost <= b + TOL:
            return b
        b = cost
    return None


def _age_bounds(pool: _Pool) -> tuple[float, float] | None:
    """Nearest age bounds that restore feasibility, all other constraints held (None when none does).

    Candidate bounds are the distinct ages in the pool. Pairs (new age_min, new age_max) are
    tried in order of total widening in years, so a one-sided move is found before a two-sided
    one of the same size. Players with unknown age never pass a bound. Each pair is solved with W over
    that age range, so the bounds found are the ones that work when the user sets them.
    """
    c = pool.spec.constraints
    lo0 = c.age_min if c.age_min is not None else -math.inf
    hi0 = c.age_max if c.age_max is not None else math.inf
    ages = sorted({int(a) for a in _age_years(pool.df).dropna()})
    los = [lo0] + ([a for a in ages if a < lo0] if c.age_min is not None else [])
    his = [hi0] + ([a for a in ages if a > hi0] if c.age_max is not None else [])
    trials = sorted(
        ((lo, hi) for lo in los for hi in his if (lo, hi) != (lo0, hi0)),
        key=lambda b: (
            ((lo0 - b[0]) if b[0] != lo0 else 0) + ((b[1] - hi0) if b[1] != hi0 else 0),
            (b[0] != lo0) + (b[1] != hi0),
            b,
        ),
    )
    for lo, hi in trials:
        if _solve_once(_with_age_bounds(pool, lo, hi), 0.0, 0.0).feasible:
            return lo, hi
    return None


def _age_relaxation(pool: _Pool) -> str:
    """The nearest age bounds that restore feasibility (`_age_bounds`), in words."""
    c = pool.spec.constraints
    lo0 = c.age_min if c.age_min is not None else -math.inf
    hi0 = c.age_max if c.age_max is not None else math.inf
    found = _age_bounds(pool)
    if found is not None:
        lo, hi = found
        moves = []
        if lo != lo0:
            moves.append(f"lower age_min from {c.age_min} to {int(lo)}")
        if hi != hi0:
            moves.append(f"raise age_max from {c.age_max} to {int(hi)}")
        return "age: " + " and ".join(moves)
    return "age: no age bound within the pool's ages restores feasibility; drop the age bound (only players of unknown age fit)"


def _diagnose(pool: _Pool, lam: float, kappa: float) -> tuple[list[str], str]:
    """Which single relaxation restores feasibility; falls back to pairs."""
    spec = pool.spec
    if spec.problem_type == "sign_one" and len(pool.df) == 0:
        return [f"slot:{p}" for p in pool.slots], f"slot: the candidate pool has no {', '.join(pool.slots)}"
    present = ["budget", *_present(pool)]
    found: list[tuple[str, _Run, dict | None]] = []
    floor = _theta(pool) > 0
    for name in present:
        if floor and name == "budget":  # W moves with the budget: feasible iff some budget works
            b = _budget_needed(pool)
            run = _solve_once(_w_at(pool, b), lam, kappa, relax=frozenset({name})) if b is not None else _Run(feasible=False)
        elif floor and name == "age":  # a wider range can raise W: feasible iff some range works
            ab = _age_bounds(pool)
            run = _solve_once(_with_age_bounds(pool, *ab), lam, kappa) if ab is not None else _Run(feasible=False)
        else:
            run = _solve_once(_relaxed(pool, frozenset({name})), lam, kappa, relax=frozenset({name}))
        if run.feasible:
            found.append((name, run, None))
    if spec.problem_type == "squad_fill":
        for p, n in pool.slots.items():
            for k in range(n - 1, -1, -1):
                trial = {**pool.slots, p: k}
                if sum(trial.values()) == 0:
                    break
                run = _solve_once(pool, lam, kappa, slots=trial)
                if run.feasible:
                    found.append((f"slot:{p}", run, trial))
                    break
    if found:
        return [f[0] for f in found], "; ".join(_relaxation_text(pool, n, r, s) for n, r, s in found)
    for a, b in itertools.combinations(present, 2):
        if _solve_once(_relaxed(pool, frozenset({a, b})), lam, kappa, relax=frozenset({a, b})).feasible:
            found.append((f"{a}+{b}", _Run(True), None))
    if found:
        names = [f[0] for f in found]
        return names, "no single relaxation restores feasibility; relax one of these pairs: " + ", ".join(names)
    return [], "no single or paired relaxation of budget and filters restores feasibility; check the slot counts against the pool"


# ---------------------------------------------------------------- public entry point


def solve(spec: Spec, scored: pd.DataFrame, squad: pd.DataFrame | None = None) -> Solution:
    """Solve the Spec's sign_one or squad_fill problem over a frame with SCORED_COLUMNS (p_left included).

    `squad` is the buying club's scored squad (`SQUAD_REQUIRED` columns, `backend/data/squad.py`); the squad
    rule applies only when it is given and `spec.constraints.squad_places_free` is set."""
    pool = _prepare(spec, scored, squad)
    lam, kappa = spec.weights.lam, spec.weights.kappa
    base = _solve_once(pool, lam, kappa, want_lp=True)
    if not base.feasible:
        binding, text = _diagnose(pool, lam, kappa)
        return Solution(status="infeasible", binding_constraints=binding, deciding_constraint=text, lp_text=base.lp_text, solver=_SOLVER_NAME or "")

    df = pool.df
    coef = _pool_coef(pool, lam, kappa)
    by_id = df.set_index("player_id")
    coef_by_id = dict(zip(df["player_id"].astype(int), coef))
    dv = _data_version(scored)

    row_of = {int(pid): i for i, pid in enumerate(df["player_id"])}

    def make(pid: int) -> Pick:
        return _pick(df.iloc[row_of[pid]], coef_by_id[pid], spec.as_of, dv)

    picks = sorted((make(i) for i in base.ids), key=lambda p: (-p.objective_contrib, p.player_id))

    if spec.problem_type == "sign_one" and pool.squad_on:
        # Same as below, ranked by the signing's score plus the cost of the departures he needs.
        feasible = [i for i in row_of if not _violations(pool, row_of[i], spec.constraints.budget_eur)]
        eff = {i: coef_by_id[i] + _plan(pool, lam, kappa, int(bool(pool.cand_place.iloc[row_of[i]]))).value for i in feasible}
        ranked = sorted(feasible, key=lambda i: (-round(eff[i], 6), i))
        if ranked and abs(eff[ranked[0]] - base.objective) <= TOL * max(1.0, abs(base.objective)):
            picks = [make(ranked[0])]
        alternatives = [make(i) for i in ranked if i != picks[0].player_id][:4]
    elif spec.problem_type == "sign_one":
        # Ties at the top break by lower player_id; alternatives are the rest of the feasible set by score.
        feasible = [i for i in row_of if not _violations(pool, row_of[i], spec.constraints.budget_eur)]
        ranked = sorted(feasible, key=lambda i: (-round(coef_by_id[i], 6), i))
        if ranked and abs(coef_by_id[ranked[0]] - picks[0].objective_contrib) <= TOL * max(1.0, abs(picks[0].objective_contrib)):
            picks = [make(ranked[0])]
        alternatives = [make(i) for i in ranked if i != picks[0].player_id][:4]
    else:
        alternatives, cuts, seen = [], [list(base.ids)], set(base.ids)
        while len(alternatives) < 4 and len(cuts) <= 8:
            nxt = _solve_once(pool, lam, kappa, cuts=cuts)
            if not nxt.feasible:
                break
            for i in sorted(set(nxt.ids) - seen, key=lambda i: (-coef_by_id[i], i)):
                alternatives.append(make(i))
                seen.add(i)
            cuts.append(list(nxt.ids))
        alternatives = alternatives[:4]
    runner_up = alternatives[0] if alternatives else None
    objective = float(sum(p.objective_contrib for p in picks))
    outgoing: list[Departure] = []
    if pool.squad_on:
        plan = _plan(pool, lam, kappa, _n_place(pool, [p.player_id for p in picks]))
        outgoing = [_departure(pool, m, spec.as_of, dv) for m in plan.moves]
        objective += plan.value

    binding, unfloored = [], None
    for name in ["budget", *_present(pool)]:
        # W over the relaxed problem, as `_diagnose` takes it: dropping the budget or a filter can raise W.
        # Limit (floor on only, theta > 0): the budget is relaxed to infinity, so W becomes the best w at any price
        # and "budget" can be left out of the list where a finite larger budget would still raise the objective.
        run = _solve_once(_relaxed(pool, frozenset({name})), lam, kappa, relax=frozenset({name}))
        if run.feasible and run.objective > objective + TOL * max(1.0, abs(objective)):
            binding.append(name)
            if name == BEAT_FLOOR:
                unfloored = run
    deciding = _deciding(pool, picks, runner_up, lam, kappa, binding)
    if unfloored is not None:  # the floor changed the answer: say what it cost
        deciding = f"{deciding} {_floor_sentence(pool, unfloored, objective)}"
    if outgoing:  # the squad rule shaped the answer even when the departure itself adds value
        deciding = f"{deciding} {_squad_sentence(pool, outgoing)}"
        if SQUAD_PLACES not in binding:
            binding.append(SQUAD_PLACES)

    base_ids = sorted(p.player_id for p in picks)
    base_out = sorted((d.player_id, d.mode) for d in outgoing)
    sensitivity = []
    for lam_s, kap_s in itertools.product(LAM_GRID, KAPPA_GRID):
        if (lam_s, kap_s) == (lam, kappa):
            ids = [p.player_id for p in picks]
            gone = base_out
        else:
            run = _solve_once(pool, lam_s, kap_s)
            ids = run.ids
            gone = sorted((m[0], m[1]) for m in run.departures)
        c_s = dict(zip(df["player_id"].astype(int), _pool_coef(pool, lam_s, kap_s)))
        top = min(ids, key=lambda i: (-c_s[i], i))
        cell = {
            "lam": float(lam_s),
            "kappa": float(kap_s),
            "top_pick_id": int(top),
            "top_pick_name": str(by_id.loc[top, "name"]),
            "changed": sorted(int(i) for i in ids) != base_ids,
            "pick_ids": sorted(int(i) for i in ids),
        }
        if pool.squad_on:
            cell["departure_ids"] = [int(j) for j, _ in gone]
            cell["departures_changed"] = gone != base_out  # who leaves, or how (a sell/loan switch counts)
        sensitivity.append(cell)

    return Solution(
        status="optimal",
        picks=picks,
        top_alternatives=alternatives,
        runner_up=runner_up,
        deciding_constraint=deciding,
        binding_constraints=binding,
        objective_value=objective,
        lp_text=base.lp_text,
        sensitivity=sensitivity,
        solver=_SOLVER_NAME or "",
        outgoing=outgoing,
    )
