"""Beat-probability floor (theta): the beat_floor row, W(p), and theta 0 as the solver without the floor.

Design and pre-registered test: docs/superpowers/specs/2026-11-26-beat-floor-design.md. The pool is the solver
fixture (fixtures/make_pool.py: real identities and prices, stand-in scores, p_left a documented stand-in).
"""

from __future__ import annotations

import itertools
import json
import math
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from backend.agent.spec import Constraints, PositionSlot, Spec, Weights
from backend.solver import curve, milp
from backend.solver.milp import BEAT_FLOOR, floor_picks, solve

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = date(2022, 7, 1)
THETAS = (0.5, 0.8, 0.9, 0.95, 1.0)


@pytest.fixture(scope="module")
def pool() -> pd.DataFrame:
    return pd.read_parquet(FIXTURES / "pool_2022_lb.parquet")


def spec(problem_type="sign_one", budget=3_000_000, slots=(("Left-Back", 1),), lam=0.5, kappa=0.0, theta=0.0, **kw) -> Spec:
    return Spec(
        problem_type=problem_type,
        as_of=AS_OF,
        constraints=Constraints(budget_eur=budget, slots=[PositionSlot(position=p, count=c) for p, c in slots],
                                target_league="ES1", **kw),
        weights=Weights(lam=lam, kappa=kappa, theta=theta),
    )  # fmt: skip


# ---------------------------------------------------------------- an independent brute force


def w_of(r) -> float:
    w = (1.0 - r.p_left) * r.p_beat_pool
    return 0.0 if math.isnan(w) else float(w)


def score(r, lam, kappa) -> float:
    return r.ev_eur - r.price_eur + lam * r.p_fit * r.price_eur - kappa * r.downside_eur


def passes(r, c: Constraints) -> bool:
    """The filters, written out again here (not the solver's code)."""
    if c.age_max is not None and not r.age <= c.age_max:
        return False
    if c.age_min is not None and not r.age >= c.age_min:
        return False
    if c.foot is not None and r.foot not in {"left": {"left", "both"}, "right": {"right", "both"}, "both": {"both"}}[c.foot]:
        return False
    if r.player_id in c.exclude_player_ids:
        return False
    if c.max_over_29 == 0 and r.age >= 30:
        return False
    if c.max_non_eu == 0 and r.is_eu is not True:
        return False
    return True


def brute(rows: pd.DataFrame, s: Spec):
    """(best objective, best ids by the solver's tie rule for one pick) over every selection, or (None, None)."""
    c, wt = s.constraints, s.weights
    need = {sl.position: sl.count for sl in c.slots}
    recs = [r for r in rows.itertuples() if r.sub_position in need]
    W = {p: max((w_of(r) for r in recs if r.sub_position == p and r.price_eur <= c.budget_eur and passes(r, c)), default=math.nan)
         for p in need}  # fmt: skip
    k = 1 if s.problem_type == "sign_one" else sum(need.values())
    best = None
    for combo in itertools.combinations(recs, k):
        if sum(r.price_eur for r in combo) > c.budget_eur or not all(passes(r, c) for r in combo):
            continue
        if s.problem_type == "squad_fill" and {p: sum(r.sub_position == p for r in combo) for p in need} != need:
            continue
        if c.max_over_29 is not None and sum(r.age >= 30 for r in combo) > c.max_over_29:
            continue
        if c.max_non_eu is not None and sum(r.is_eu is not True for r in combo) > c.max_non_eu:
            continue
        if wt.theta > 0 and sum(w_of(r) - wt.theta * W[r.sub_position] for r in combo) < -1e-9:
            continue
        val = sum(score(r, wt.lam, wt.kappa) for r in combo)
        key = (round(val, 6), [-r.player_id for r in combo])
        if best is None or key > best[0]:
            best = (key, val, sorted(r.player_id for r in combo))
    return (None, None) if best is None else (best[1], best[2])


CASES = [
    ("sign_one", 3_000_000, (("Left-Back", 1),), {}),
    ("sign_one", 12_000_000, (("Left-Back", 1),), {}),
    ("sign_one", 8_000_000, (("Centre-Forward", 1),), {"age_max": 27}),
    ("sign_one", 20_000_000, (("Left-Back", 1),), {"max_non_eu": 0}),
    ("sign_one", 5_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), {}),
    ("squad_fill", 10_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), {}),
    ("squad_fill", 25_000_000, (("Left-Back", 2),), {}),
    ("squad_fill", 30_000_000, (("Left-Back", 1), ("Centre-Forward", 2)), {"max_over_29": 1}),
]


@pytest.mark.parametrize("problem,budget,slots,kw", CASES)
@pytest.mark.parametrize("theta", THETAS)
def test_floor_equals_brute_force(pool, problem, budget, slots, kw, theta):
    s = spec(problem, budget, slots, theta=theta, **kw)
    val, ids = brute(pool, s)
    sol = solve(s, pool)
    if val is None:
        assert sol.status == "infeasible"
        return
    assert sol.status == "optimal"
    assert math.isclose(sol.objective_value, val, rel_tol=1e-9, abs_tol=1e-3)
    if problem == "sign_one":
        assert [p.player_id for p in sol.picks] == ids  # the same tie rule: lower player_id


def test_brute_force_cases_actually_bind(pool):
    """The floor changes the answer in some of the cases above, so the equality is not trivial."""
    moved = 0
    for problem, budget, slots, kw in CASES:
        base = brute(pool, spec(problem, budget, slots, **kw))[1]
        moved += sum(brute(pool, spec(problem, budget, slots, theta=t, **kw))[1] != base for t in THETAS)
    assert moved >= 10


# ---------------------------------------------------------------- theta 0 is the solver without the floor


def test_theta_zero_reproduces_the_solutions_from_before_the_floor(pool):
    """`solutions_before_make_room.json` was written by the solver long before the floor; at theta 0 every Spec
    serialises and solves exactly as it did (no beat_floor row, same picks, text and LP)."""
    golden = json.loads((FIXTURES / "solutions_before_make_room.json").read_text(encoding="utf-8"))
    assert golden
    for name, case in golden.items():
        s = Spec.model_validate_json(case["spec"])
        assert s.weights.theta == 0.0
        explicit = s.model_copy(update={"weights": Weights(lam=s.weights.lam, kappa=s.weights.kappa, theta=0.0)})
        assert explicit.model_dump_json() == case["spec"], name
        got = solve(explicit, pool)
        assert got.model_dump_json() == case["solution"], name
        assert BEAT_FLOOR not in got.lp_text


def test_theta_zero_is_left_out_of_a_dump():
    assert "theta" not in Weights().model_dump() and Weights(theta=0.9).model_dump()["theta"] == 0.9
    with pytest.raises(ValueError):
        Weights(theta=1.5)


def test_p_left_is_required(pool):
    with pytest.raises(ValueError, match="p_left"):
        solve(spec(), pool.drop(columns="p_left"))


# ---------------------------------------------------------------- theta 1 and the plateau


def plateau(pool: pd.DataFrame) -> pd.DataFrame:
    """Left-Backs under EUR 3M where four players share the top w exactly (the isotonic end-bin clip makes such
    plateaus in real bundles), and the best euro surplus overall sits below it."""
    df = pool[(pool.sub_position == "Left-Back") & (pool.price_eur <= 3_000_000)].copy().reset_index(drop=True)
    df["p_left"] = 0.10
    df["p_beat_pool"] = 0.50
    top = df.sort_values("player_id").player_id.tolist()[:4]
    df.loc[df.player_id.isin(top), "p_beat_pool"] = 0.82
    return df


def test_theta_one_takes_the_plateau_by_euro_surplus(pool):
    df = plateau(pool)
    on = df[df.p_beat_pool == 0.82]
    s0, s1 = spec(theta=0.0), spec(theta=1.0)
    best_overall = max(df.itertuples(), key=lambda r: (round(score(r, 0.5, 0.0), 6), -r.player_id)).player_id
    best_plateau = max(on.itertuples(), key=lambda r: (round(score(r, 0.5, 0.0), 6), -r.player_id)).player_id
    assert best_overall not in set(on.player_id)  # the floor has work to do
    assert solve(s0, df).picks[0].player_id == best_overall
    sol = solve(s1, df)
    assert sol.picks[0].player_id == best_plateau
    assert {a.player_id for a in sol.top_alternatives} <= set(on.player_id)  # alternatives obey the floor too
    assert BEAT_FLOOR in sol.binding_constraints
    assert "Beat floor (theta 1)" in sol.deciding_constraint


# ---------------------------------------------------------------- W is taken over selectable candidates only


@pytest.mark.parametrize("theta", (0.9, 1.0))
def test_a_candidate_the_budget_excludes_does_not_move_w(pool, theta):
    s = spec(theta=theta)
    base = milp._prepare(s, pool)
    star = pool[pool.sub_position == "Left-Back"].iloc[[0]].copy()
    star["player_id"], star["name"] = 999_001, "Over Budget"
    star["price_eur"] = 50_000_000.0
    star["p_beat_pool"], star["p_left"] = 0.99, 0.0
    more = pd.concat([pool, star], ignore_index=True)
    with_star = milp._prepare(s, more)
    assert with_star.best_w == base.best_w
    assert solve(s, more).picks[0].player_id == solve(s, pool).picks[0].player_id


def test_a_filtered_candidate_does_not_move_w(pool):
    s = spec(theta=1.0, age_max=27)
    young = milp._prepare(s, pool)
    old = pool[pool.sub_position == "Left-Back"].iloc[[0]].copy()
    old["player_id"], old["age"], old["price_eur"] = 999_002, 33, 100_000.0
    old["p_beat_pool"], old["p_left"] = 0.99, 0.0
    assert milp._prepare(s, pd.concat([pool, old], ignore_index=True)).best_w == young.best_w


def test_w_ignores_a_zero_cap_quota_member(pool):
    """A non-EU player under a cap of 0 cannot be signed, so he cannot set W (else theta 1 would be infeasible)."""
    s = spec(budget=30_000_000, theta=1.0, max_non_eu=0)
    lb = pool[pool.sub_position == "Left-Back"].copy()
    top = lb.iloc[[0]].copy()
    top["player_id"], top["is_eu"], top["price_eur"] = 999_003, False, 100_000.0
    top["p_beat_pool"], top["p_left"] = 0.99, 0.0
    sol = solve(s, pd.concat([pool, top], ignore_index=True))
    assert sol.status == "optimal" and sol.picks[0].player_id != 999_003


# ---------------------------------------------------------------- feasibility


@pytest.mark.parametrize("budget", (400_000, 1_000_000, 3_000_000, 9_000_000, 30_000_000))
@pytest.mark.parametrize("kw", ({}, {"age_max": 24}, {"age_min": 30}, {"max_non_eu": 0}, {"max_over_29": 0}, {"foot": "left"}))
def test_sign_one_floor_is_feasible_whenever_the_problem_is(pool, budget, kw):
    for slots in ((("Left-Back", 1),), (("Centre-Forward", 1),), (("Left-Back", 1), ("Centre-Forward", 1))):
        if solve(spec(budget=budget, slots=slots, **kw), pool).status != "optimal":
            continue
        for theta in THETAS:
            assert solve(spec(budget=budget, slots=slots, theta=theta, **kw), pool).status == "optimal", (budget, kw, slots, theta)


def test_squad_floor_can_bind_infeasible_and_says_how_to_relax(pool):
    """Two Left-Back places at theta 1 need two players at the top w; the fixture has one, so the floor alone makes
    the problem infeasible. The diagnosis names it and the highest theta any selection reaches."""
    s = spec("squad_fill", 25_000_000, (("Left-Back", 2),), theta=1.0)
    assert solve(spec("squad_fill", 25_000_000, (("Left-Back", 2),)), pool).status == "optimal"
    sol = solve(s, pool)
    assert sol.status == "infeasible"
    assert BEAT_FLOOR in sol.binding_constraints
    text = sol.deciding_constraint
    assert "beat_floor:" in text and "lower theta" in text and "\u2014" not in text
    reach = float(text.split("lower theta to ")[1].split(" ")[0])
    assert 0 < reach < 1
    assert solve(spec("squad_fill", 25_000_000, (("Left-Back", 2),), theta=reach), pool).status == "optimal"


# ---------------------------------------------------------------- helpers the backtest and the panel use


@pytest.mark.parametrize("budget", (1_000_000, 3_000_000, 12_000_000))
def test_floor_picks_equal_solve(pool, budget):
    got = floor_picks(spec(budget=budget), pool, (0.0, *THETAS))
    for theta, r in got.items():
        sol = solve(spec(budget=budget, theta=theta), pool)
        assert r["id"] == sol.picks[0].player_id, theta
    lb = pool[(pool.sub_position == "Left-Back") & (pool.price_eur <= budget)]
    assert got[0.0]["n_feasible"] == len(lb)
    assert math.isclose(got[1.0]["W"], max(w_of(r) for r in lb.itertuples()))
    assert all(got[a]["n_feasible"] >= got[b]["n_feasible"] for a, b in zip(THETAS, THETAS[1:]))


@pytest.mark.parametrize("problem,budget,slots", [("sign_one", 3_000_000, (("Left-Back", 1),)),
                                                 ("squad_fill", 10_000_000, (("Left-Back", 1), ("Centre-Forward", 1)))])
def test_budget_curve_with_the_floor_matches_unreduced_solves(pool, problem, budget, slots):
    s = spec(problem, budget, slots, theta=0.9)
    reduced = curve.budget_curve(s, pool)
    full = curve.budget_curve(s, pool, reduce=False)
    assert [p["objective_eur"] for p in reduced] == pytest.approx([p["objective_eur"] for p in full], abs=1e-3)
    for p in full:  # each point is the full solve at that budget, W recomputed at it
        at = solve(spec(problem, p["budget_eur"], slots, theta=0.9), pool)
        want = at.objective_value if at.status == "optimal" else None
        assert (p["objective_eur"] is None) == (want is None)
        if want is not None:
            assert math.isclose(p["objective_eur"], want, rel_tol=1e-9, abs_tol=1e-3)


# ---------------------------------------------------------------- diagnosis advice, followed


def follow(s: Spec, clause: str) -> Spec | None:
    """`s` with one relaxation clause of a diagnosis applied as a user would apply it; None for a clause that
    names no concrete change (pairs, style, a dropped age bound)."""
    c = s.constraints
    name, _, rest = clause.partition(": ")
    if name == "budget":
        n = int(rest.split("to at least EUR ")[1].replace(",", ""))
        return s.model_copy(update={"constraints": c.model_copy(update={"budget_eur": n})})
    if name == "age" and "restores feasibility" not in rest:
        up = {}
        for part in rest.split(" and "):
            words = part.split()
            up[words[1]] = int(words[-1])
        return s.model_copy(update={"constraints": c.model_copy(update=up)})
    if name in ("max_non_eu", "max_over_29"):
        k = int(rest.split("raise from ")[1].split(" to ")[1].split()[0])
        return s.model_copy(update={"constraints": c.model_copy(update={name: k})})
    if name == "foot":
        return s.model_copy(update={"constraints": c.model_copy(update={"foot": None})})
    if name == "exclusions":
        back = {int(x.split("(")[-1].rstrip(")")) for x in rest.removeprefix("re-admit ").split(", ")}
        return s.model_copy(update={"constraints": c.model_copy(update={"exclude_player_ids": [i for i in c.exclude_player_ids if i not in back]})})
    if name == BEAT_FLOOR:
        theta = float(rest.split("lower theta to ")[1].split()[0]) if "lower theta to " in rest else 0.0
        return s.model_copy(update={"weights": Weights(lam=s.weights.lam, kappa=s.weights.kappa, theta=theta)})
    if name.startswith("slot:"):
        pos = name.split(":", 1)[1]
        k = int(rest.split(" x")[1].split()[0])
        counts = [(sl.position, k if sl.position == pos else sl.count) for sl in c.slots]
        slots = [PositionSlot(position=p, count=n) for p, n in counts if n > 0]
        return s.model_copy(update={"constraints": c.model_copy(update={"slots": slots})}) if slots else None
    return None


CLAUSE = re.compile(r"; (?=(?:budget|age|foot|style|exclusions|max_non_eu|max_over_29|squad_places|beat_floor|slot:[^:;]+): )")


def clauses(text: str) -> list[str]:
    """A diagnosis split into its relaxation clauses (a clause may itself contain "; ")."""
    return CLAUSE.split(text)


FOLLOW_SLOTS = ((("Left-Back", 2),), (("Left-Back", 1), ("Centre-Forward", 2)))
FOLLOW_KW = ({}, {"age_min": 28}, {"age_min": 31}, {"age_max": 22}, {"max_non_eu": 0}, {"max_over_29": 0}, {"foot": "left"})


@pytest.mark.parametrize("theta", (0.0, 0.8, 0.9, 1.0))
def test_squad_relaxation_advice_works_when_followed(pool, theta):
    """Every concrete relaxation a squad_fill diagnosis suggests, applied as the user would apply it (with W then
    taken over the new budget or range), gives a feasible problem. Before W was recomputed under the relaxation,
    budget and age advice failed with the floor on (review I1: EUR 400,000, Left-Back x1 + Centre-Forward x2,
    theta 0.8 asked for EUR 990,000, which was still infeasible)."""
    # the cheapest players at the asked positions, excluded, so re-admitting them is advice too
    cheap = pool[pool.sub_position.isin(["Left-Back", "Centre-Forward"])].sort_values(["price_eur", "player_id"])
    kws = (*FOLLOW_KW, {"exclude_player_ids": [int(i) for i in cheap["player_id"].head(6)]})
    followed, failed = [], []
    for budget, slots, kw in itertools.product((400_000, 1_000_000, 2_500_000, 6_000_000), FOLLOW_SLOTS, kws):
        s = spec("squad_fill", budget, slots, theta=theta, **kw)
        sol = solve(s, pool)
        if sol.status != "infeasible" or sol.deciding_constraint.startswith("no single"):
            continue
        for clause in clauses(sol.deciding_constraint):
            t = follow(s, clause)
            if t is None:
                continue
            followed.append(clause.split(":", 1)[0])
            if solve(t, pool).status != "optimal":
                failed.append((budget, slots, kw, clause))
    # the two kinds the review reproduced (budget and age) are among the advice followed; at theta 1 the floor
    # itself is what the advice relaxes
    want = {"beat_floor"} if theta == 1.0 else {"budget", "age", "exclusions"}
    assert want <= set(followed), sorted(set(followed))
    assert not failed, failed[:5]


def test_budget_advice_is_the_smallest_budget_that_works(pool):
    """The review's case: the suggested budget is feasible and EUR 1 less is not (W taken at each budget)."""
    s = spec("squad_fill", 400_000, (("Left-Back", 1), ("Centre-Forward", 2)), theta=0.8)
    sol = solve(s, pool)
    assert sol.status == "infeasible"
    clause = next(c for c in clauses(sol.deciding_constraint) if c.startswith("budget:"))
    n = int(clause.split("to at least EUR ")[1].replace(",", ""))
    assert solve(follow(s, clause), pool).status == "optimal"
    under = s.model_copy(update={"constraints": s.constraints.model_copy(update={"budget_eur": n - 1})})
    assert solve(under, pool).status == "infeasible"
