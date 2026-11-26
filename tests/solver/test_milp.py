"""Solver tests on a small real slice (see fixtures/make_pool.py for what is real and what is a stand-in)."""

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
from backend.solver.milp import solve
from backend.solver.solution import Solution

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = date(2022, 7, 1)


@pytest.fixture(scope="module")
def pool() -> pd.DataFrame:
    return pd.read_parquet(FIXTURES / "pool_2022_lb.parquet")


def spec(problem_type="sign_one", budget=3_000_000, slots=(("Left-Back", 1),), lam=1.0, kappa=0.5, **kw) -> Spec:
    return Spec(
        problem_type=problem_type,
        as_of=AS_OF,
        constraints=Constraints(
            budget_eur=budget,
            slots=[PositionSlot(position=p, count=c) for p, c in slots],
            target_league="ES1",
            **kw,
        ),
        weights=Weights(lam=lam, kappa=kappa),
    )


def objective(row, lam=1.0, kappa=0.5) -> float:
    return row.ev_eur - row.price_eur + lam * row.p_fit * row.price_eur - kappa * row.downside_eur


def brute_force(rows: pd.DataFrame, s: Spec) -> float | None:
    """Enumerate every subset and apply the constraints independently of the solver code."""
    c, w = s.constraints, s.weights
    need = {sl.position: sl.count for sl in c.slots}
    best = None
    recs = list(rows.itertuples())
    for k in range(1, len(recs) + 1):
        for combo in itertools.combinations(recs, k):
            if sum(r.price_eur for r in combo) > c.budget_eur:
                continue
            counts = {p: sum(r.sub_position == p for r in combo) for p in need}
            if counts != need or any(r.sub_position not in need for r in combo):
                continue
            if c.age_max is not None and any(r.age > c.age_max for r in combo):
                continue
            if c.age_min is not None and any(r.age < c.age_min for r in combo):
                continue
            if c.max_over_29 is not None and sum(r.age >= 30 for r in combo) > c.max_over_29:
                continue
            if c.max_non_eu is not None and sum(r.is_eu is not True for r in combo) > c.max_non_eu:
                continue
            if any(r.player_id in c.exclude_player_ids for r in combo):
                continue
            val = sum(objective(r, w.lam, w.kappa) for r in combo)
            best = val if best is None else max(best, val)
    return best


def test_sign_one_respects_budget(pool):
    sol = solve(spec(), pool)
    assert sol.status == "optimal"
    assert len(sol.picks) == 1
    assert all(p.price_eur <= 3_000_000 for p in sol.picks)
    assert sol.picks[0].sub_position == "Left-Back"


def test_sign_one_pick_is_best_feasible_and_alternatives_follow(pool):
    sol = solve(spec(), pool)
    feas = pool[(pool.sub_position == "Left-Back") & (pool.price_eur <= 3_000_000)].copy()
    feas["obj"] = [objective(r) for r in feas.itertuples()]
    feas = feas.sort_values(["obj", "player_id"], ascending=[False, True])
    assert sol.picks[0].player_id == feas.iloc[0].player_id
    assert sol.objective_value == pytest.approx(feas.iloc[0].obj, rel=1e-9)
    assert [p.player_id for p in sol.top_alternatives] == list(feas.player_id.iloc[1:5])
    assert sol.runner_up is not None and sol.runner_up.player_id == feas.iloc[1].player_id
    assert sol.deciding_constraint


def test_squad_fill_counts(pool):
    sol = solve(spec("squad_fill", 8_000_000, (("Left-Back", 1), ("Centre-Forward", 1))), pool)
    assert sol.status == "optimal"
    assert sorted(p.sub_position for p in sol.picks) == ["Centre-Forward", "Left-Back"]
    assert sum(p.price_eur for p in sol.picks) <= 8_000_000
    assert sol.objective_value == pytest.approx(sum(p.objective_contrib for p in sol.picks), rel=1e-9)


def _bf_subset(pool):
    lb = pool[pool.sub_position == "Left-Back"].sort_values("price_eur").iloc[3:9]
    cf = pool[pool.sub_position == "Centre-Forward"].sort_values("price_eur").iloc[1:7]
    return pd.concat([lb, cf], ignore_index=True)


@pytest.mark.parametrize(
    "budget,slots,kw",
    [
        (2_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), {}),
        (5_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), {}),
        (4_000_000, (("Left-Back", 2),), {"max_over_29": 0}),
        (6_000_000, (("Left-Back", 2),), {"age_max": 25}),
        (8_000_000, (("Left-Back", 2), ("Centre-Forward", 1)), {"age_min": 25}),
        (8_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), {"age_max": 27, "exclude_player_ids": [478365]}),
        (5_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), {"max_non_eu": 0}),
        (8_000_000, (("Left-Back", 2), ("Centre-Forward", 1)), {"max_non_eu": 0, "max_over_29": 0}),
    ],
)
def test_matches_bruteforce(pool, budget, slots, kw):
    rows = _bf_subset(pool)
    assert len(rows) == 12
    s = spec("squad_fill", budget, slots, **kw)
    sol = solve(s, rows)
    expected = brute_force(rows, s)
    assert expected is not None
    # Every case must bind: the constrained optimum is strictly below the unconstrained one.
    assert expected < brute_force(rows, spec("squad_fill", 10**9, slots)) - 1
    assert sol.status == "optimal"
    assert sol.objective_value == pytest.approx(expected, rel=1e-9)


def test_bruteforce_non_eu_cap_actually_binds(pool):
    rows = _bf_subset(pool)
    slots = (("Left-Back", 1), ("Centre-Forward", 1))
    capped = brute_force(rows, spec("squad_fill", 5_000_000, slots, max_non_eu=0))
    assert capped < brute_force(rows, spec("squad_fill", 5_000_000, slots)) - 1


def test_bruteforce_budget_actually_binds(pool):
    rows = _bf_subset(pool)
    loose = brute_force(rows, spec("squad_fill", 10**9, (("Left-Back", 1), ("Centre-Forward", 1))))
    tight = brute_force(rows, spec("squad_fill", 5_000_000, (("Left-Back", 1), ("Centre-Forward", 1))))
    assert tight < loose


def test_infeasible_named(pool):
    sol = solve(spec(budget=1), pool)
    assert sol.status == "infeasible"
    assert "budget" in sol.binding_constraints
    assert sol.picks == []
    assert sol.deciding_constraint and "budget" in sol.deciding_constraint
    assert math.isfinite(sol.objective_value)
    Solution.model_validate_json(sol.model_dump_json())


def test_infeasible_names_age(pool):
    sol = solve(spec(budget=3_000_000, age_max=18), pool)
    assert sol.status == "infeasible"
    assert "age" in sol.binding_constraints
    assert "budget" not in sol.binding_constraints


def test_infeasible_names_foot_and_slot(pool):
    s = spec("squad_fill", 3_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), foot="left")
    sol = solve(s, pool)
    assert sol.status == "infeasible"
    assert "foot" in sol.binding_constraints
    assert "slot:Centre-Forward" in sol.binding_constraints


def feasible_bf(rows: pd.DataFrame, s: Spec) -> bool:
    """Is any selection of exactly the slot counts feasible? Enumerates only selections of that size."""
    c = s.constraints
    need = {sl.position: sl.count for sl in c.slots}
    cand = [r for r in rows.itertuples() if r.sub_position in need]
    for combo in itertools.combinations(cand, sum(need.values())):
        if sum(r.price_eur for r in combo) > c.budget_eur:
            continue
        if {p: sum(r.sub_position == p for r in combo) for p in need} != need:
            continue
        if c.age_max is not None and any(r.age > c.age_max for r in combo):
            continue
        if c.age_min is not None and any(r.age < c.age_min for r in combo):
            continue
        if c.max_over_29 is not None and sum(r.age >= 30 for r in combo) > c.max_over_29:
            continue
        if c.max_non_eu is not None and sum(r.is_eu is not True for r in combo) > c.max_non_eu:
            continue
        return True
    return False


def test_max_over_29_suggests_smallest_feasible_cap(pool):
    # One Left-Back under 30 (Pedro Amador, 23) and four veterans. The best unrestricted pair is
    # two veterans (Berchiche and Escudero), but one over-29 player is enough to fill the slots.
    ids = [564544, 44699, 85258, 93935, 61812]
    rows = pool[pool.player_id.isin(ids)].reset_index(drop=True)
    s = spec("squad_fill", 10_000_000, (("Left-Back", 2),), max_over_29=0)
    sol = solve(s, rows)
    assert sol.status == "infeasible" and "max_over_29" in sol.binding_constraints
    unrestricted = brute_force(rows, spec("squad_fill", 10_000_000, (("Left-Back", 2),)))
    best_pair_old = sum(r.age >= 30 for r in rows.itertuples() if r.player_id in (61812, 93935))
    assert unrestricted is not None and best_pair_old == 2
    k = int(re.search(r"max_over_29: raise from 0 to (\d+)", sol.deciding_constraint).group(1))
    smallest = min(m for m in range(0, 3) if feasible_bf(rows, s.model_copy(update={"constraints": s.constraints.model_copy(update={"max_over_29": m})})))
    assert k == smallest == 1


@pytest.mark.parametrize(
    "problem_type,budget,slots,bounds,bound_name,verb",
    [
        ("sign_one", 3_000_000, (("Left-Back", 1),), {"age_max": 18}, "age_max", "raise"),
        ("squad_fill", 8_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), {"age_min": 36}, "age_min", "lower"),
    ],
)
def test_age_suggests_nearest_feasible_bound(pool, problem_type, budget, slots, bounds, bound_name, verb):
    s = spec(problem_type, budget, slots, **bounds)
    sol = solve(s, pool)
    assert sol.status == "infeasible" and "age" in sol.binding_constraints
    old = bounds[bound_name]
    got = int(re.search(rf"{verb} {bound_name} from {old} to (\d+)", sol.deciding_constraint).group(1))

    def ok(v: int) -> bool:
        return feasible_bf(pool, spec(problem_type, budget, slots, **{bound_name: v}))

    if bound_name == "age_max":
        nearest = min(v for v in range(old + 1, 50) if ok(v))
    else:
        nearest = max(v for v in range(15, old) if ok(v))
    assert got == nearest


def test_exclusion_and_age_filters_respected(pool):
    first = solve(spec(), pool).picks[0].player_id
    sol = solve(spec(exclude_player_ids=[first], age_max=30, max_over_29=0), pool)
    assert sol.status == "optimal"
    assert sol.picks[0].player_id != first
    row = pool.set_index("player_id").loc[sol.picks[0].player_id]
    assert row.age <= 29


def test_lp_text_has_objective(pool):
    sol = solve(spec(), pool)
    assert "Maximize" in sol.lp_text or "MAXIMIZE" in sol.lp_text
    assert "budget" in sol.lp_text


def test_sensitivity_grid(pool):
    sol = solve(spec(), pool)
    grid = {(d["lam"], d["kappa"]) for d in sol.sensitivity}
    assert grid == {(lam, k) for lam in (0, 0.5, 1, 2) for k in (0, 0.5, 1)}
    base = next(d for d in sol.sensitivity if d["lam"] == 1.0 and d["kappa"] == 0.5)
    assert base["changed"] is False and base["top_pick_id"] == sol.picks[0].player_id
    json.dumps(sol.sensitivity)


def test_sensitivity_squad_changed_tracks_the_set(pool):
    sol = solve(spec("squad_fill", 8_000_000, (("Left-Back", 1), ("Centre-Forward", 1))), pool)
    base = sorted(p.player_id for p in sol.picks)
    assert len(sol.sensitivity) == 12
    for cell in sol.sensitivity:
        assert cell["changed"] == (cell["pick_ids"] != base)
        assert cell["top_pick_id"] in cell["pick_ids"]


def test_citations(pool):
    pick = solve(spec(), pool).picks[0]
    tables = {c.table for c in pick.citations}
    assert "player_valuations" in tables
    val = next(c for c in pick.citations if c.table == "player_valuations")
    assert str(pick.player_id) in val.key and ("2022" in val.key or "2021" in val.key)
    assert val.data_version == "fixture-raw-2022-07-01"
    assert val.as_of == AS_OF


def test_exported_solution_roundtrips():
    raw = (FIXTURES / "solution_2022_lb.json").read_text(encoding="utf-8")
    sol = Solution.model_validate_json(raw)
    assert sol.status == "optimal" and len(sol.picks) == 1


# ---------------------------------------------------------------- deciding-constraint sentence (review A-I2)


def _frame(pool: pd.DataFrame, rows: list[tuple]) -> pd.DataFrame:
    """Tiny pools built on one real row: (player_id, name, age, price, ev). p_fit and downside are 0, so score = ev - price."""
    base = pool.iloc[0]
    out = []
    for pid, name, age, price, ev in rows:
        r = base.copy()
        r["player_id"], r["name"], r["age"], r["price_eur"], r["ev_eur"] = pid, name, age, float(price), float(ev)
        r["sub_position"], r["foot"], r["p_fit"], r["downside_eur"] = "Left-Back", "left", 0.0, 0.0
        out.append(r)
    return pd.DataFrame(out).reset_index(drop=True)


def test_deciding_names_a_candidate_kept_out_by_two_constraints(pool):
    """Star scores far above the pick but fails budget and age; the sentence must not say nothing excludes him."""
    rows = _frame(pool, [(1, "A", 24, 1_000_000, 2_000_000), (2, "B", 23, 1_000_000, 1_500_000), (3, "Star", 31, 5_000_000, 20_000_000)])
    sol = solve(spec(budget=3_000_000, age_max=28), rows)
    assert sol.status == "optimal" and [p.name for p in sol.picks] == ["A"]
    assert sol.binding_constraints == []  # neither relaxation alone admits Star
    text = sol.deciding_constraint
    assert "No constraint excludes" not in text
    assert text.startswith("budget and age")
    assert "Star" in text and "EUR 2,000,000 over the EUR 3,000,000 available" in text and "age" in text


def test_deciding_names_a_used_max_over_29_quota(pool):
    """The parked Task 6 case: the quota is used by OldBest, so OldSecond is kept out by max_over_29."""
    rows = _frame(pool, [(1, "OldBest", 32, 1_000_000, 9_000_000), (2, "OldSecond", 31, 1_000_000, 8_000_000),
                         (3, "Young1", 22, 1_000_000, 3_000_000), (4, "Young2", 21, 1_000_000, 2_000_000)])  # fmt: skip
    sol = solve(spec("squad_fill", 10_000_000, (("Left-Back", 2),), max_over_29=1), rows)
    assert sol.status == "optimal" and sorted(p.name for p in sol.picks) == ["OldBest", "Young1"]
    assert sol.binding_constraints == ["max_over_29"]
    text = sol.deciding_constraint
    assert text.startswith("max_over_29: OldSecond")
    assert "No constraint excludes" not in text
    assert "max_over_29 1" in text  # one distinct candidate kept out


def test_old_for_old_swap_is_not_blocked_by_the_quota(pool):
    """Replacing an over-29 pick with another over-29 player keeps the count; the quota does not block that swap."""
    rows = _frame(pool, [(1, "Old1", 32, 1_000_000, 9_000_000), (2, "Old2", 31, 3_000_000, 12_000_000),
                         (3, "Young1", 22, 1_000_000, 3_000_000), (4, "Young2", 21, 1_000_000, 2_000_000)])  # fmt: skip
    sol = solve(spec("squad_fill", 2_000_000, (("Left-Back", 2),), max_over_29=1), rows)
    assert sorted(p.name for p in sol.picks) == ["Old1", "Young1"]
    assert sol.deciding_constraint.startswith("budget: Old2")  # budget alone, not budget and max_over_29


def test_joint_block_names_binding_when_a_reshuffle_needs_one_relaxation(pool):
    """OldB fails budget and the quota as a swap for YoungB, but relaxing budget alone admits him by also
    swapping OldA for YoungA. The sentence must not say one relaxation does not admit him."""
    rows = _frame(pool, [(1, "OldA", 32, 1_000_000, 11_000_000), (2, "YoungA", 22, 1_000_000, 10_000_000),
                         (3, "YoungB", 22, 1_000_000, 3_000_000), (4, "OldB", 31, 2_000_000, 10_000_000)])  # fmt: skip
    rows.loc[2:3, "sub_position"] = "Centre-Forward"
    sol = solve(spec("squad_fill", 2_000_000, (("Left-Back", 1), ("Centre-Forward", 1)), max_over_29=1), rows)
    assert sorted(p.name for p in sol.picks) == ["OldA", "YoungB"]
    assert sol.binding_constraints == ["budget"]
    text = sol.deciding_constraint
    assert text.startswith("budget and max_over_29 together: OldB")
    assert "does not admit" not in text and "No constraint excludes" not in text
    assert "Relaxing budget alone would raise the objective" in text


def test_distinct_candidates_are_counted_once(pool):
    """A candidate who outscores two picks at his position counts once (review A Minor 10)."""
    rows = _frame(pool, [(1, "Dear", 24, 5_000_000, 30_000_000), (2, "P1", 24, 1_000_000, 4_000_000),
                         (3, "P2", 24, 1_000_000, 3_500_000), (4, "P3", 24, 1_000_000, 1_100_000)])  # fmt: skip
    sol = solve(spec("squad_fill", 2_000_000, (("Left-Back", 2),)), rows)
    assert sorted(p.name for p in sol.picks) == ["P1", "P2"]
    assert sol.deciding_constraint.endswith("kept out by one constraint: budget 1.")


@pytest.mark.parametrize(
    "budget,slots,kw",
    [
        (3_000_000, (("Left-Back", 1),), {}),
        (3_000_000, (("Left-Back", 1),), {"age_max": 25}),
        (6_000_000, (("Left-Back", 2),), {"max_over_29": 1}),
        (3_000_000, (("Left-Back", 1),), {"foot": "right"}),
        (10**9, (("Left-Back", 1), ("Centre-Forward", 1)), {}),
    ],
)
def test_no_constraint_excludes_only_when_none_binds(pool, budget, slots, kw):
    s = spec("sign_one" if sum(n for _, n in slots) == 1 else "squad_fill", budget, slots, **kw)
    sol = solve(s, pool)
    assert sol.status == "optimal"
    if "No constraint excludes" in sol.deciding_constraint or "does not admit" in sol.deciding_constraint:
        assert sol.binding_constraints == []
    if sol.binding_constraints:
        assert any(b in sol.deciding_constraint for b in sol.binding_constraints)


# ---------------------------------------------------------------- non-EU registration cap (max_non_eu)


def _frame_eu(pool: pd.DataFrame, rows: list[tuple]) -> pd.DataFrame:
    """(player_id, name, citizenship, is_eu, price, ev), all Left-Backs aged 24; score = ev - price."""
    out = _frame(pool, [(pid, name, 24, price, ev) for pid, name, _, _, price, ev in rows])
    out["citizenship"] = pd.Series([r[2] for r in rows], dtype=object)
    out["is_eu"] = pd.Series([r[3] for r in rows], dtype=object)
    return out


def test_non_eu_cap_binds_and_switches_the_pick(pool):
    rows = _frame_eu(pool, [(1, "Kouassi", "Cote d'Ivoire", False, 1_000_000, 9_000_000),
                            (2, "Garcia", "Spain", True, 1_000_000, 5_000_000)])  # fmt: skip
    free = solve(spec(budget=3_000_000), rows)
    assert [p.name for p in free.picks] == ["Kouassi"]
    capped = solve(spec(budget=3_000_000, max_non_eu=0), rows)
    assert capped.status == "optimal" and [p.name for p in capped.picks] == ["Garcia"]
    assert capped.binding_constraints == ["max_non_eu"]
    text = capped.deciding_constraint
    assert text.startswith("max_non_eu: Kouassi")
    assert "needs a non-EU place (Cote d'Ivoire) and the non-EU cap is 0" in text
    assert "max_non_eu" in capped.lp_text
    assert [p.name for p in capped.top_alternatives] == []  # Kouassi is not a feasible alternative
    assert len(capped.sensitivity) == 12 and all(c["pick_ids"] == [2] for c in capped.sensitivity)


def test_unknown_citizenship_counts_as_non_eu(pool):
    rows = _frame_eu(pool, [(1, "Nobody", None, None, 1_000_000, 9_000_000),
                            (2, "Garcia", "Spain", True, 1_000_000, 5_000_000)])  # fmt: skip
    sol = solve(spec(budget=3_000_000, max_non_eu=0), rows)
    assert [p.name for p in sol.picks] == ["Garcia"]
    assert "citizenship unknown, counted as non-EU" in sol.deciding_constraint


def test_none_cap_is_a_no_op(pool):
    rows = _frame_eu(pool, [(1, "Kouassi", "Cote d'Ivoire", False, 1_000_000, 9_000_000),
                            (2, "Garcia", "Spain", True, 1_000_000, 5_000_000)])  # fmt: skip
    a = solve(spec(budget=3_000_000), rows)
    b = solve(spec(budget=3_000_000), rows.drop(columns=["citizenship", "is_eu"]))  # old frames still solve
    assert [p.name for p in a.picks] == [p.name for p in b.picks] == ["Kouassi"]
    assert "max_non_eu" not in a.lp_text and a.binding_constraints == []


def test_cap_needs_the_is_eu_column(pool):
    rows = _frame(pool, [(1, "A", 24, 1_000_000, 2_000_000)]).drop(columns=["is_eu"])
    with pytest.raises(ValueError, match="is_eu"):
        solve(spec(max_non_eu=1), rows)


def test_squad_quota_room_counts_the_other_picks(pool):
    """One non-EU place, used by BestNonEU: the second non-EU player is kept out by the cap, room 0 of 1."""
    rows = _frame_eu(pool, [(1, "BestNonEU", "Brazil", False, 1_000_000, 9_000_000),
                            (2, "NextNonEU", "Brazil", False, 1_000_000, 8_000_000),
                            (3, "Eu1", "France", True, 1_000_000, 3_000_000),
                            (4, "Eu2", "Italy", True, 1_000_000, 2_000_000)])  # fmt: skip
    sol = solve(spec("squad_fill", 10_000_000, (("Left-Back", 2),), max_non_eu=1), rows)
    assert sorted(p.name for p in sol.picks) == ["BestNonEU", "Eu1"]
    assert sol.binding_constraints == ["max_non_eu"]
    assert sol.deciding_constraint.startswith("max_non_eu: NextNonEU")
    assert "0 of the 1 are free" in sol.deciding_constraint


def test_infeasible_non_eu_cap_suggests_the_smallest_cap(pool):
    rows = _frame_eu(pool, [(1, "B1", "Brazil", False, 1_000_000, 9_000_000),
                            (2, "B2", "Brazil", False, 1_000_000, 8_000_000),
                            (3, "Eu1", "France", True, 1_000_000, 3_000_000)])  # fmt: skip
    sol = solve(spec("squad_fill", 10_000_000, (("Left-Back", 2),), max_non_eu=0), rows)
    assert sol.status == "infeasible" and "max_non_eu" in sol.binding_constraints
    assert "max_non_eu: raise from 0 to 1" in sol.deciding_constraint


def test_uk_player_flips_at_the_end_of_the_brexit_transition(pool):
    """is_eu comes from the pool at its own date; the solver only reads the column."""
    from backend.data.eu import is_eu

    for d, ok in ((date(2020, 12, 31), True), (date(2021, 1, 1), False)):
        rows = _frame_eu(pool, [(1, "Kane", "England", is_eu("England", d), 1_000_000, 9_000_000),
                                (2, "Garcia", "Spain", True, 1_000_000, 5_000_000)])  # fmt: skip
        sol = solve(spec(budget=3_000_000, max_non_eu=0), rows)
        assert (sol.picks[0].name == "Kane") is ok
