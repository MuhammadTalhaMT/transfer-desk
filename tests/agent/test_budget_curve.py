"""The budget curve: re-solves of one Spec at other budgets over the same scored pool. Data, models and solver are
real (2022-07-01 snapshot, the cached model bundle); nothing calls a model API."""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.solver import curve
from backend.solver.milp import solve
from backend.tools import registry

AS_OF = date(2022, 7, 1)


def lb_spec(budget: int = 3_000_000, **kw) -> Spec:
    c = {"budget_eur": budget, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1"} | kw
    return Spec(problem_type="sign_one", as_of=AS_OF, constraints=Constraints(**c), source_text="left back under 3M")


@pytest.fixture(scope="module")
def scored():
    spec = lb_spec()
    cur = registry.duck()
    pool = registry.query_players(spec, con=cur).data
    return registry.estimate_value(pool["player_id"].tolist(), AS_OF, target_league="ES1", pool=pool, con=cur).data


def test_grid_spans_a_third_to_double_and_keeps_the_asked_budget():
    grid = curve.budget_grid(3_000_000)
    assert grid == sorted(set(grid)) and all(isinstance(b, int) for b in grid)
    assert 3_000_000 in grid
    assert grid[0] == 1_000_000 and grid[-1] == 6_000_000
    assert 9 <= len(grid) <= 12


def test_curve_points_match_the_main_solve_and_the_solver(scored):
    spec = lb_spec()
    sol = solve(spec, scored)
    points = curve.budget_curve(spec, scored, solution=sol)
    asked = [p for p in points if p["asked"]]
    assert len(asked) == 1 and asked[0]["budget_eur"] == 3_000_000
    assert asked[0]["objective_eur"] == pytest.approx(sol.objective_value)
    assert [p["player_id"] for p in asked[0]["picks"]] == [p.player_id for p in sol.picks]
    assert spec.constraints.budget_eur == 3_000_000  # the main Spec is untouched
    price = dict(zip(scored["player_id"].astype(int), scored["price_eur"].astype(float)))
    feasible = [p for p in points if p["objective_eur"] is not None]
    for p in feasible:
        assert sum(price[q["player_id"]] for q in p["picks"]) <= p["budget_eur"] + 1e-6
        assert set(p["picks"][0]) == {"player_id", "name", "sub_position"}
    objs = [p["objective_eur"] for p in feasible]
    assert objs == sorted(objs)  # more money never lowers the best objective
    top = points[-1]  # the same pool and scores, only the budget changes: a full solve agrees
    full = solve(lb_spec(top["budget_eur"]), scored)
    assert top["objective_eur"] == pytest.approx(full.objective_value)


def test_curve_has_a_point_where_the_budget_stops_keeping_the_next_player_out(scored):
    """The deciding sentence names the cheapest higher scorer above the budget; the curve must step at his price,
    not jump past him to a later grid point (the chart would then show someone else as the next buy)."""
    spec = lb_spec()
    sol = solve(spec, scored)
    pool = curve.milp._prepare(spec, scored, None)
    coef = curve.milp._pool_coef(pool, spec.weights.lam, spec.weights.kappa)
    nxt = curve.next_step_budget(pool, coef, 3_000_000, sol)
    df = pool.df.assign(c=coef.to_numpy())
    above = df[(df["price_eur"] > 3_000_000) & (df["c"] > sol.picks[0].objective_contrib)]
    assert nxt is not None and not above.empty
    cheapest = above.loc[above["price_eur"].idxmin()]
    assert cheapest["price_eur"] <= nxt < cheapest["price_eur"] + 1000
    points = curve.budget_curve(spec, scored, solution=sol)
    assert nxt in [p["budget_eur"] for p in points]
    at = next(p for p in points if p["budget_eur"] == nxt)
    assert at["objective_eur"] > sol.objective_value  # more money there buys a better answer
    # an explicit budget list is left as given; a squad question gets no extra point
    assert nxt not in [p["budget_eur"] for p in curve.budget_curve(spec, scored, solution=sol, budgets=[1_000_000, 6_000_000])]


def test_an_unaffordable_budget_is_an_empty_point(scored):
    spec = lb_spec(30_000)  # below every left-back's price proxy
    sol = solve(spec, scored)
    points = curve.budget_curve(spec, scored, solution=sol)
    low = points[0]
    assert low["objective_eur"] is None and low["picks"] == []


def test_registry_tool_returns_the_points(scored):
    spec = lb_spec()
    sol = solve(spec, scored)
    res = registry.budget_curve(spec, scored=scored, solution=sol)
    assert res.row_count == len(res.data) and res.data[0]["budget_eur"] == 1_000_000


def _same_values(spec, scored, squad=None):
    sol = solve(spec, scored, squad) if squad is not None else solve(spec, scored)
    fast = curve.budget_curve(spec, scored, squad, solution=sol)
    full = curve.budget_curve(spec, scored, squad, solution=sol, reduce=False)
    assert [p["budget_eur"] for p in fast] == [p["budget_eur"] for p in full]
    for a, b in zip(fast, full):
        assert (a["objective_eur"] is None) == (b["objective_eur"] is None), a["budget_eur"]
        if a["objective_eur"] is not None:
            assert a["objective_eur"] == pytest.approx(b["objective_eur"], rel=1e-9, abs=1e-3), a["budget_eur"]
    return fast


def test_pruning_keeps_every_objective_squad_fill():
    spec = Spec(problem_type="squad_fill", as_of=AS_OF, source_text="two centre backs and a left back, 20M",
                constraints=Constraints(budget_eur=20_000_000, target_league="ES1", max_over_29=1,
                                        slots=[PositionSlot(position="Centre-Back", count=2),
                                               PositionSlot(position="Left-Back")]))  # fmt: skip
    cur = registry.duck()
    pool = registry.query_players(spec, con=cur).data
    scored = registry.estimate_value(pool["player_id"].tolist(), AS_OF, target_league="ES1", pool=pool, con=cur).data
    _same_values(spec, scored)


def test_pruning_keeps_every_objective_with_the_squad_rule(scored):
    spec = lb_spec(15_000_000, age_max=23, squad_places_free=0, club_id=150)
    squad = registry.squad_as_of(150, AS_OF, target_league="ES1").data
    points = _same_values(spec, scored[~scored["player_id"].isin(squad["player_id"])], squad)
    assert all(p["objective_eur"] is not None for p in points)
