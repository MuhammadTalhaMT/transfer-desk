"""Pricing the chance of leaving (`Weights.price_left`), and where the solver takes W (binding list, floor_picks).

Design and pre-registered test: docs/superpowers/specs/2026-11-26-left-and-calibration-design.md (Change 2). The pool
is the solver fixture (fixtures/make_pool.py: real identities and prices, stand-in scores, p_left a documented
stand-in); the small frames below are hand-built so the answer is known in advance.
"""

from __future__ import annotations

import itertools
import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.agent.spec import Constraints, PositionSlot, Spec, Weights
from backend.solver import curve, milp
from backend.solver.milp import floor_picks, solve

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = date(2022, 7, 1)


@pytest.fixture(scope="module")
def pool() -> pd.DataFrame:
    return pd.read_parquet(FIXTURES / "pool_2022_lb.parquet")


def spec(problem_type="sign_one", budget=3_000_000, slots=(("Left-Back", 1),), lam=0.5, kappa=0.0, theta=0.0,
         price_left=False, **kw) -> Spec:  # fmt: skip
    return Spec(
        problem_type=problem_type,
        as_of=AS_OF,
        constraints=Constraints(budget_eur=budget, slots=[PositionSlot(position=p, count=c) for p, c in slots],
                                target_league="ES1", **kw),
        weights=Weights(lam=lam, kappa=kappa, theta=theta, price_left=price_left),
    )  # fmt: skip


def score(r, lam, kappa, price_left) -> float:
    """c_i written out again here (not the solver's code)."""
    pl = 0.0 if r.p_left is None or (isinstance(r.p_left, float) and math.isnan(r.p_left)) else float(r.p_left)
    ev = (1.0 - pl) * r.ev_eur if price_left else r.ev_eur
    return ev - r.price_eur + lam * r.p_fit * r.price_eur - kappa * r.downside_eur


def brute(rows: pd.DataFrame, s: Spec):
    """(best objective, sorted ids) over every selection that fits the slots and budget; ties by lower ids."""
    c, w = s.constraints, s.weights
    need = {sl.position: sl.count for sl in c.slots}
    recs = [r for r in rows.itertuples() if r.sub_position in need]
    k = 1 if s.problem_type == "sign_one" else sum(need.values())
    best = None
    for combo in itertools.combinations(recs, k):
        if s.problem_type == "squad_fill" and any(sum(r.sub_position == p for r in combo) != n for p, n in need.items()):
            continue
        if sum(r.price_eur for r in combo) > c.budget_eur:
            continue
        val = sum(score(r, w.lam, w.kappa, w.price_left) for r in combo)
        ids = sorted(int(r.player_id) for r in combo)
        if best is None or val > best[0] + 1e-6 or (abs(val - best[0]) <= 1e-6 and ids < best[1]):
            best = (val, ids)
    return best


# ---------------------------------------------------------------- the option off is the solver as it was


def test_weights_dump_leaves_price_left_out_while_off():
    """A Spec without the option serialises exactly as before the field existed (stored Specs, hashes, backtest)."""
    assert "price_left" not in Weights().model_dump()
    assert "price_left" not in Weights().model_dump_json()
    assert Weights(price_left=True).model_dump()["price_left"] is True
    assert Weights.model_validate(Weights(price_left=True).model_dump()).price_left is True
    assert Weights().price_left is False


class _Flipped(Weights):
    """Weights as they would be once the option is adopted: price_left defaults to True, theta to 0.9."""

    price_left: bool = True
    theta: float = 0.9


class _FlippedSpec(Spec):
    weights: _Flipped = _Flipped()


def test_dump_drops_a_weight_only_at_its_default():
    """After a flip of the default, an explicit False (or theta 0) must survive a save and reload."""
    assert "price_left" not in _Flipped().model_dump() and "theta" not in _Flipped().model_dump()
    off = _Flipped(price_left=False, theta=0.0)
    d = off.model_dump()
    assert d["price_left"] is False and d["theta"] == 0.0
    back = _Flipped.model_validate_json(off.model_dump_json())
    assert back.price_left is False and back.theta == 0.0
    # a Spec saved with False today reloads as False under the flipped default
    saved = Spec(problem_type="sign_one", as_of=AS_OF,
                 constraints=Constraints(budget_eur=10_000_000, slots=[PositionSlot(position="Left-Back")]),
                 weights=Weights(price_left=False)).model_dump_json()  # fmt: skip
    assert '"price_left"' not in saved  # unchanged dump today
    stored = _FlippedSpec.model_validate_json(saved.replace('"lam"', '"price_left":false,"lam"', 1))
    assert stored.weights.price_left is False
    assert _FlippedSpec.model_validate_json(stored.model_dump_json()).weights.price_left is False


def test_coef_off_is_the_old_expression_exactly(pool):
    old = pool["ev_eur"] - pool["price_eur"] + 0.5 * pool["p_fit"] * pool["price_eur"] - 0.5 * pool["downside_eur"]
    assert milp._coef(pool, 0.5, 0.5).equals(old)
    assert milp._coef(pool, 0.5, 0.5, price_left=False).equals(old)


def test_missing_p_left_counts_as_zero(pool):
    df = pool.copy()
    df.loc[df.index[:3], "p_left"] = np.nan
    on, off = milp._coef(df, 0.5, 0.0, price_left=True), milp._coef(df, 0.5, 0.0)
    assert on.iloc[:3].tolist() == off.iloc[:3].tolist()
    assert (on.iloc[3:] < off.iloc[3:]).all()  # every fixture row has p_left > 0 and ev > 0


# ---------------------------------------------------------------- the option on


@pytest.mark.parametrize("budget", [1_000_000, 3_000_000, 8_000_000])
@pytest.mark.parametrize("lam,kappa", [(0.5, 0.0), (1.0, 0.5), (0.0, 1.0)])
def test_sign_one_equals_brute_force(pool, budget, lam, kappa):
    s = spec(budget=budget, lam=lam, kappa=kappa, price_left=True)
    best = brute(pool, s)
    sol = solve(s, pool)
    assert sol.status == "optimal"
    assert [p.player_id for p in sol.picks] == best[1]
    assert math.isclose(sol.objective_value, best[0], rel_tol=1e-9, abs_tol=1e-3)
    row = next(pool[pool.player_id == best[1][0]].itertuples())
    assert math.isclose(sol.picks[0].objective_contrib, score(row, lam, kappa, True), rel_tol=1e-12)
    # alternatives are ranked by the same objective
    contribs = [p.objective_contrib for p in sol.top_alternatives]
    assert contribs == sorted(contribs, reverse=True)


def test_squad_fill_equals_brute_force(pool):
    s = spec("squad_fill", budget=6_000_000, slots=(("Left-Back", 1), ("Centre-Forward", 1)), price_left=True)
    best = brute(pool, s)
    sol = solve(s, pool)
    assert sorted(p.player_id for p in sol.picks) == best[1]
    assert math.isclose(sol.objective_value, best[0], rel_tol=1e-9, abs_tol=1e-3)


def test_sensitivity_cells_keep_the_option(pool):
    s = spec(budget=3_000_000, price_left=True)
    sol = solve(s, pool)
    for cell in sol.sensitivity:
        cs = spec(budget=3_000_000, lam=cell["lam"], kappa=cell["kappa"], price_left=True)
        assert cell["pick_ids"] == brute(pool, cs)[1], (cell["lam"], cell["kappa"])


def test_floor_picks_at_theta_zero_is_the_solve_pick(pool):
    for budget in (1_000_000, 3_000_000, 8_000_000):
        s = spec(budget=budget, price_left=True)
        assert floor_picks(s, pool, (0.0,))[0.0]["id"] == solve(s, pool).picks[0].player_id


def test_budget_curve_reduced_equals_full_with_the_option(pool):
    s = spec("squad_fill", budget=6_000_000, slots=(("Left-Back", 1), ("Centre-Forward", 1)), price_left=True)
    a = curve.budget_curve(s, pool)
    b = curve.budget_curve(s, pool, reduce=False)
    assert [p["objective_eur"] for p in a] == pytest.approx([p["objective_eur"] for p in b], rel=1e-9)
    for p in a:
        if p["objective_eur"] is None:
            continue
        at = spec("squad_fill", budget=p["budget_eur"], slots=(("Left-Back", 1), ("Centre-Forward", 1)), price_left=True)
        assert math.isclose(p["objective_eur"], brute(pool, at)[0], rel_tol=1e-9, abs_tol=1e-3)


def frame(rows: list[dict]) -> pd.DataFrame:
    """A scored frame of hand-built candidates (every REQUIRED column)."""
    base = {"name": "", "sub_position": "Left-Back", "foot": "left", "age": 24.0, "p_fit": 0.0, "downside_eur": 0.0,
            "p_beat_pool": 0.5, "p_left": 0.0, "growth_q10": -0.2, "growth_q50": 0.0, "growth_q90": 0.2}  # fmt: skip
    out = pd.DataFrame([base | {"name": f"Player {r['player_id']}"} | r for r in rows])
    out.attrs["data_version"] = "test"
    return out


def test_the_option_changes_the_pick_and_the_sentence_names_leaving():
    """B has the higher ev but a coin-flip chance of leaving: off, B; on, A, and leaving is the term that decides."""
    df = frame([
        {"player_id": 1, "price_eur": 5e6, "ev_eur": 10e6, "p_left": 0.0},
        {"player_id": 2, "price_eur": 5e6, "ev_eur": 12e6, "p_left": 0.5},
    ])  # fmt: skip
    off = solve(spec(budget=6_000_000), df)
    on = solve(spec(budget=6_000_000, price_left=True), df)
    assert off.picks[0].player_id == 2 and on.picks[0].player_id == 1
    assert on.picks[0].objective_contrib == pytest.approx(5e6) and on.runner_up.objective_contrib == pytest.approx(1e6)
    assert "chance of leaving (p_left x ev_eur), by EUR 6,000,000" in on.deciding_constraint
    assert "leads Player 2 by EUR 4,000,000" in on.deciding_constraint
    assert "chance of leaving" not in off.deciding_constraint


def test_deciding_terms_add_up_to_the_gap_with_the_option():
    """value + fit + risk + leaving = the gap between pick and runner-up."""
    df = frame([
        {"player_id": 1, "price_eur": 4e6, "ev_eur": 9e6, "p_left": 0.1, "p_fit": 0.6, "downside_eur": 1e6},
        {"player_id": 2, "price_eur": 5e6, "ev_eur": 11e6, "p_left": 0.4, "p_fit": 0.3, "downside_eur": 2e6},
    ])  # fmt: skip
    s = spec(budget=6_000_000, lam=1.0, kappa=0.5, price_left=True)
    sol = solve(s, df)
    pool_ = milp._prepare(s, df)
    a, b = df.set_index("player_id").loc[1], df.set_index("player_id").loc[2]
    terms = {
        "value": (a.ev_eur - a.price_eur) - (b.ev_eur - b.price_eur),
        "fit": 1.0 * (a.p_fit * a.price_eur - b.p_fit * b.price_eur),
        "risk": -0.5 * (a.downside_eur - b.downside_eur),
        "leaving": -(a.p_left * a.ev_eur - b.p_left * b.ev_eur),
    }
    gap = sol.picks[0].objective_contrib - sol.runner_up.objective_contrib
    assert sol.picks[0].player_id == 1
    assert sum(terms.values()) == pytest.approx(gap)
    text = milp._deciding(pool_, sol.picks, sol.runner_up, 1.0, 0.5, [])
    assert f"by EUR {gap:,.0f}" in text


def test_departures_are_unchanged_by_the_option():
    """price_left reweights signings only; an own player's sell and loan terms read no p_left."""
    sq = pd.DataFrame({"player_id": [9], "name": ["Own"], "sub_position": ["Left-Back"], "age": [25.0],
                       "price_eur": [3e6], "ev_eur": [2e6], "downside_eur": [0.0], "minutes_share": [0.4]})  # fmt: skip
    s_off, s_on = spec(budget=6_000_000, squad_places_free=0), spec(budget=6_000_000, squad_places_free=0, price_left=True)
    df = frame([{"player_id": 1, "price_eur": 5e6, "ev_eur": 10e6, "p_left": 0.3}])
    p_off, p_on = milp._prepare(s_off, df, sq), milp._prepare(s_on, df, sq)
    assert milp._dep_coefs(p_off, 0.5, 0.0) == milp._dep_coefs(p_on, 0.5, 0.0)


# ---------------------------------------------------------------- where W is taken


def test_binding_list_takes_W_over_the_relaxed_problem():
    """theta 1, budget EUR 2M. A (EUR 1M, w 0.5) is the pick. Dropping the budget lets in B (w 0.6, higher score)
    and C (w 0.9, lower score). W over every price is 0.9, so only C meets the floor and the objective falls: the
    budget does not bind. Measured with W fixed at the asked budget (0.5) B would get in and budget would be listed."""
    df = frame([
        {"player_id": 1, "price_eur": 1e6, "ev_eur": 2e6, "p_beat_pool": 0.5},
        {"player_id": 2, "price_eur": 5e6, "ev_eur": 10e6, "p_beat_pool": 0.6},
        {"player_id": 3, "price_eur": 10e6, "ev_eur": 10.5e6, "p_beat_pool": 0.9},
    ])  # fmt: skip
    s = spec(budget=2_000_000, theta=1.0)
    sol = solve(s, df)
    assert sol.picks[0].player_id == 1
    assert "budget" not in sol.binding_constraints
    pool_ = milp._prepare(s, df)
    fixed_w = milp._solve_once(pool_, 0.5, 0.0, relax=frozenset({"budget"}))
    assert fixed_w.ids == [2]  # W fixed at the asked budget would call the budget binding


def test_floor_picks_W_is_at_the_picks_position():
    """A two-position sign_one: W is the best w at the position the pick plays, not at the first slot."""
    df = frame([
        {"player_id": 1, "sub_position": "Left-Back", "price_eur": 1e6, "ev_eur": 1.5e6, "p_beat_pool": 0.3},
        {"player_id": 2, "sub_position": "Left-Back", "price_eur": 1e6, "ev_eur": 1.2e6, "p_beat_pool": 0.4},
        {"player_id": 3, "sub_position": "Centre-Forward", "price_eur": 1e6, "ev_eur": 5e6, "p_beat_pool": 0.8},
        {"player_id": 4, "sub_position": "Centre-Forward", "price_eur": 1e6, "ev_eur": 1.1e6, "p_beat_pool": 0.9},
    ])  # fmt: skip
    s = spec(budget=2_000_000, slots=(("Left-Back", 1), ("Centre-Forward", 1)))
    fp = floor_picks(s, df, (0.0, 0.85))
    assert fp[0.0]["id"] == 3 and fp[0.0]["W"] == pytest.approx(0.9)
    assert fp[0.85]["id"] == 3 and fp[0.85]["W"] == pytest.approx(0.9)
    one = floor_picks(spec(budget=2_000_000), df, (0.0,))
    assert one[0.0]["id"] == 1 and one[0.0]["W"] == pytest.approx(0.4)
