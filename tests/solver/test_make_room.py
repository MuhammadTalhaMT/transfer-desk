"""The squad rule ("make room"): signings need registration places, and the solver picks who leaves.

Brute force enumerates every signing set and every sell/loan/stay assignment of the own players who hold a
place, applying the constraints independently of the solver code (registration places from
`backend.data.squad.holds_place`, the rule under test elsewhere).
"""

from __future__ import annotations

import itertools
import json
import random
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from backend.agent.spec import Constraints, PositionSlot, Spec, Weights
from backend.data.squad import holds_place
from backend.solver.milp import solve
from backend.solver.solution import Solution

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = date(2022, 7, 1)


@pytest.fixture(scope="module")
def real() -> pd.DataFrame:
    return pd.read_parquet(FIXTURES / "pool_2022_lb.parquet")


def _rows(base: pd.Series, specs: list[dict]) -> pd.DataFrame:
    out = []
    for d in specs:
        r = base.copy()
        for k, v in d.items():
            r[k] = v
        out.append(r)
    return pd.DataFrame(out).reset_index(drop=True)


def candidates(real: pd.DataFrame, seed: int, ages: list[float]) -> pd.DataFrame:
    rng = random.Random(seed)
    rows = []
    for k, age in enumerate(ages):
        price = rng.uniform(1, 9) * 1e6
        rows.append({
            "player_id": 1000 + k, "name": f"Cand {k}", "sub_position": "Left-Back" if k < 3 else "Centre-Forward",
            "foot": "left", "age": age, "price_eur": price, "ev_eur": price * rng.uniform(0.7, 1.6),
            "p_fit": rng.uniform(0.2, 0.9), "downside_eur": price * rng.uniform(0.05, 0.4), "is_eu": True,
        })  # fmt: skip
    return _rows(real.iloc[0], rows)


def squad(real: pd.DataFrame, seed: int, ages: list[float]) -> pd.DataFrame:
    rng = random.Random(seed + 99)
    rows = []
    for k, age in enumerate(ages):
        price = rng.uniform(0.5, 12) * 1e6
        rows.append({
            "player_id": 500 + k, "name": f"Own {k}", "sub_position": "Central Midfield", "age": age,
            "price_eur": price, "ev_eur": price * rng.uniform(0.6, 1.4), "downside_eur": price * rng.uniform(0.05, 0.4),
            "p_fit": 0.5, "minutes_share": rng.uniform(0, 1),
        })  # fmt: skip
    return _rows(real.iloc[0], rows)


def make_spec(problem_type: str, slots, free: int | None, league="ES1", budget=12_000_000, lam=0.5, kappa=0.5) -> Spec:
    return Spec(
        problem_type=problem_type,
        as_of=AS_OF,
        constraints=Constraints(budget_eur=budget, slots=[PositionSlot(position=p, count=c) for p, c in slots],
                                target_league=league, squad_places_free=free, club_id=1),  # fmt: skip
        weights=Weights(lam=lam, kappa=kappa),
    )


def brute_force(cands: pd.DataFrame, own: pd.DataFrame, s: Spec) -> float | None:
    c, w = s.constraints, s.weights
    league, free = c.target_league, c.squad_places_free
    need = {sl.position: sl.count for sl in c.slots}
    movers = [r for r in own.itertuples() if holds_place(league, AS_OF, r.age, own=True)]
    best = None
    recs = list(cands.itertuples())
    for k in range(1, len(recs) + 1):
        for combo in itertools.combinations(recs, k):
            if sum(r.price_eur for r in combo) > c.budget_eur:
                continue
            if s.problem_type == "sign_one":
                if k != 1 or combo[0].sub_position not in need:
                    continue
            else:
                counts = {p: sum(r.sub_position == p for r in combo) for p in need}
                if counts != need or any(r.sub_position not in need for r in combo):
                    continue
            sign = sum(r.ev_eur - r.price_eur + w.lam * r.p_fit * r.price_eur - w.kappa * r.downside_eur for r in combo)
            places = sum(holds_place(league, AS_OF, r.age, own=False) for r in combo)
            for moves in itertools.product((None, "sell", "loan"), repeat=len(movers)):
                gone = sum(m is not None for m in moves)
                if gone != max(0, places - free):  # players leave only to make room, exactly as many as needed
                    continue
                dep = 0.0
                for r, m in zip(movers, moves):
                    if m == "sell":
                        dep += r.price_eur - r.ev_eur - w.lam * r.minutes_share * r.price_eur + w.kappa * r.downside_eur
                    elif m == "loan":
                        dep += -w.lam * r.minutes_share * r.price_eur
                val = sign + dep
                best = val if best is None else max(best, val)
    return best


CASES = [
    ("sign_one", (("Left-Back", 1),)),
    ("squad_fill", (("Left-Back", 1), ("Centre-Forward", 1))),
    ("squad_fill", (("Left-Back", 2), ("Centre-Forward", 1))),
]


@pytest.mark.parametrize("league", ["ES1", "GB1", "IT1"])
@pytest.mark.parametrize("free", [0, 1, 2])
@pytest.mark.parametrize("case", range(len(CASES)))
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_objective_matches_brute_force(real, league, free, case, seed):
    cand_ages = [19.5, 24.0, 31.0, 20.2, 27.0, 22.1]  # GB1 2022/23: 19.5 and 20.2 are under-21, 22.1 is not
    own_ages = [21.0, 22.5, 25.0, 29.0, 33.0]
    cands, own = candidates(real, seed, cand_ages), squad(real, seed, own_ages)
    if seed == 3:  # own players worth far more than their price: a loan beats a sale
        own["ev_eur"] = own["price_eur"] * 2.5
    problem_type, slots = CASES[case]
    s = make_spec(problem_type, slots, free, league=league, budget=14_000_000)
    expected = brute_force(cands, own, s)
    sol = solve(s, cands, own)
    if expected is None:
        assert sol.status == "infeasible"
        return
    assert sol.status == "optimal"
    assert sol.objective_value == pytest.approx(expected, rel=1e-6, abs=1e-3)
    # the reported answer is consistent with its own objective and with the rule
    total = sum(p.objective_contrib for p in sol.picks) + sum(d.objective_contrib for d in sol.outgoing)
    assert total == pytest.approx(sol.objective_value, rel=1e-9, abs=1e-6)
    places = sum(holds_place(league, AS_OF, next(r.age for r in cands.itertuples() if r.player_id == p.player_id), own=False)
                 for p in sol.picks)  # fmt: skip
    assert len(sol.outgoing) == max(0, places - free)
    assert all(holds_place(league, AS_OF, d.age, own=True) for d in sol.outgoing)
    if seed == 3 and sol.outgoing:
        assert {d.mode for d in sol.outgoing} == {"loan"}


def test_gb1_cut_splits_the_synthetic_candidates():
    # season 2022/23: under-21 means born on or after 1 January 2001
    assert holds_place("GB1", AS_OF, 20.2, own=False) is False
    assert holds_place("GB1", AS_OF, 22.1, own=False) is True


def test_departures_only_to_make_room(real):
    cands = candidates(real, 3, [24.0, 25.0, 26.0, 27.0, 28.0, 29.0])
    own = squad(real, 3, [25.0, 26.0, 27.0, 28.0, 29.0])
    own.loc[0, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [50e6, 1e6, 0.0, 5e6]  # a "profitable" sale
    for (problem_type, slots), league in itertools.product(CASES, ["ES1", "GB1"]):
        n = 1 if problem_type == "sign_one" else sum(c for _, c in slots)
        sol = solve(make_spec(problem_type, slots, n, league=league, budget=30_000_000), cands, own)
        assert sol.status == "optimal" and sol.outgoing == []
        assert not any(c["departure_ids"] for c in sol.sensitivity)
        assert not any(c["departures_changed"] for c in sol.sensitivity)
        assert "squad_places" not in sol.binding_constraints
    sol = solve(make_spec("sign_one", CASES[0][1], 0, budget=30_000_000), cands, own)
    assert [(d.player_id, d.mode) for d in sol.outgoing] == [(500, "sell")]  # needed now, so the best sale goes
    assert "squad_places" in sol.binding_constraints  # a profitable sale still counts as the rule shaping the answer
    assert sol.deciding_constraint.endswith("squad_places: no free place, so Own 0 is sold to make room.")


def test_gb1_under_21_signing_licenses_no_departure(real):
    """Premier League: an under-21 signing holds no place, so a profitable sale is still not made."""
    cands = candidates(real, 8, [19.5, 20.2, 19.8])  # all under-21 in 2022/23
    own = squad(real, 8, [25.0, 26.0, 27.0, 28.0, 29.0])
    own.loc[0, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [50e6, 1e6, 0.0, 5e6]  # a "profitable" sale
    for problem_type, slots in [CASES[0], (("squad_fill", (("Left-Back", 2),)))]:
        sol = solve(make_spec(problem_type, slots, 0, league="GB1", budget=30_000_000), cands, own)
        assert sol.status == "optimal" and sol.outgoing == [], problem_type
        assert sol.objective_value == pytest.approx(sum(p.objective_contrib for p in sol.picks))
        assert "squad_places" not in sol.binding_constraints
        assert not any(c["departure_ids"] for c in sol.sensitivity)
    # one over-21 signing beside an under-21 one needs exactly one place
    mixed = candidates(real, 8, [19.5, 23.0])  # two left-backs, both signed
    sol = solve(make_spec("squad_fill", (("Left-Back", 2),), 0, league="GB1", budget=30_000_000), mixed, own)
    assert [(d.player_id, d.mode) for d in sol.outgoing] == [(500, "sell")]

def test_laliga_under_23_own_player_never_frees_a_place(real):
    cands = candidates(real, 4, [24.0, 25.0, 26.0, 27.0, 28.0, 29.0])
    own = squad(real, 4, [19.0, 21.0, 22.9, 30.0, 31.0])
    own.loc[0:2, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [40e6, 1e6, 0.0, 4e6]  # tempting sales
    sol = solve(make_spec("squad_fill", CASES[1][1], 0, budget=30_000_000), cands, own)
    assert sol.status == "optimal" and len(sol.outgoing) == 2
    assert {d.player_id for d in sol.outgoing} == {503, 504}
    only_young = own.iloc[0:3]
    bad = solve(make_spec("sign_one", CASES[0][1], 0, budget=30_000_000), cands, only_young)
    assert bad.status == "infeasible" and "squad_places" in bad.binding_constraints


def test_infeasible_when_nobody_can_leave_says_so(real):
    cands = candidates(real, 5, [24.0, 25.0, 26.0, 27.0, 28.0, 29.0])
    empty = squad(real, 5, [25.0]).iloc[0:0]
    sol = solve(make_spec("squad_fill", CASES[1][1], 0, budget=30_000_000), cands, empty)
    assert sol.status == "infeasible"
    assert sol.binding_constraints == ["squad_places"]
    text = sol.deciding_constraint
    assert text.startswith("squad_places: free 2 more places (or allow 2 more departures)")
    assert "no squad player holds a place that a departure would free" in text
    one = squad(real, 5, [30.0])
    sol = solve(make_spec("squad_fill", CASES[1][1], 0, budget=30_000_000), cands, one)
    assert sol.status == "infeasible"
    assert sol.deciding_constraint.startswith("squad_places: free 1 more place (or allow 1 more departure)")
    assert "even if every one of the 1 squad player who hold a place leaves" in sol.deciding_constraint


def test_departure_ties_break_by_lower_player_id_and_lp_names(real):
    cands = candidates(real, 6, [24.0, 25.0, 26.0, 27.0, 28.0, 29.0])
    own = squad(real, 6, [26.0, 26.0, 26.0])
    for col in ("price_eur", "ev_eur", "minutes_share", "downside_eur"):
        own[col] = own[col].iloc[0]
    sol = solve(make_spec("sign_one", CASES[0][1], 0, budget=30_000_000), cands, own)
    assert [d.player_id for d in sol.outgoing] == [500]
    assert "sell_500" in sol.lp_text and "loan_502" in sol.lp_text
    assert "squad_places" in sol.lp_text and "departures_cap" in sol.lp_text
    d = sol.outgoing[0]
    assert {c.table for c in d.citations} >= {"players", "appearances"}
    assert d.minutes_share == pytest.approx(own["minutes_share"].iloc[0])
    cell = sol.sensitivity[0]
    assert set(cell) >= {"departure_ids", "departures_changed"}
    assert "departures_switch" not in sol.lp_text  # with no free place, D <= P needs no binary
    one = solve(make_spec("squad_fill", CASES[1][1], 1, budget=30_000_000), cands, own)
    assert "departures_switch" in one.lp_text and "make_room" in one.lp_text


def _one_own(real, seed, **cols):
    own = squad(real, seed, [27.0, 28.0])
    for k, v in cols.items():
        own[k] = v
    return own


def test_sensitivity_values_count_a_sell_loan_switch(real):
    # sell - loan = price - ev + kappa * downside, so the mode turns on kappa: 10 - 10.5 + kappa * 2
    cands = candidates(real, 9, [24.0, 25.0, 26.0])
    own = squad(real, 9, [27.0])
    own.loc[0, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [10e6, 10.5e6, 0.5, 2e6]
    sol = solve(make_spec("sign_one", CASES[0][1], 0, budget=30_000_000, lam=0.5, kappa=0.5), cands, own)
    assert [(d.player_id, d.mode) for d in sol.outgoing] == [(500, "sell")]
    cells = {(c["lam"], c["kappa"]): c for c in sol.sensitivity}
    assert cells[(0.0, 0.0)]["departure_ids"] == [500] and cells[(0.0, 0.0)]["departures_changed"] is True  # loan
    assert cells[(2.0, 1.0)]["departure_ids"] == [500] and cells[(2.0, 1.0)]["departures_changed"] is False  # sell
    assert cells[(0.5, 0.5)]["departures_changed"] is False


def test_sensitivity_values_and_the_lam_zero_tie(real):
    # base lam 0.5: 501 loaned (-0.5M) beats 500 loaned (-4M); at lam 0 every loan costs 0, so the tie goes to 500
    cands = candidates(real, 10, [24.0, 25.0, 26.0])
    own = squad(real, 10, [27.0, 28.0])
    own.loc[0, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [10e6, 12e6, 0.8, 0.0]
    own.loc[1, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [10e6, 11e6, 0.1, 0.0]
    sol = solve(make_spec("sign_one", CASES[0][1], 0, budget=30_000_000, lam=0.5, kappa=0.0), cands, own)
    assert [(d.player_id, d.mode) for d in sol.outgoing] == [(501, "loan")]
    assert sol.outgoing[0].objective_contrib == pytest.approx(-0.5e6)
    cells = {(c["lam"], c["kappa"]): c for c in sol.sensitivity}
    assert cells[(0.0, 0.0)]["departure_ids"] == [500] and cells[(0.0, 0.0)]["departures_changed"] is True
    assert cells[(2.0, 0.0)]["departure_ids"] == [501] and cells[(2.0, 0.0)]["departures_changed"] is False
    for c in sol.sensitivity:
        assert c["changed"] == (c["pick_ids"] != [p.player_id for p in sol.picks])


def test_gb1_gap_uses_the_same_quantity_as_the_ranking(real):
    """An under-21 signing wins on score plus departures; the gap printed must not be negative."""
    cands = candidates(real, 11, [19.5, 25.0])
    cands.loc[0, ["price_eur", "ev_eur", "p_fit", "downside_eur"]] = [2e6, 5e6, 0.0, 0.0]  # score 3M, no place needed
    cands.loc[1, ["price_eur", "ev_eur", "p_fit", "downside_eur"]] = [2e6, 6e6, 0.0, 0.0]  # score 4M, needs a place
    own = squad(real, 11, [27.0])
    own.loc[0, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [5e6, 10e6, 1.0, 0.0]  # loan -5M, sell -10M
    sol = solve(make_spec("sign_one", CASES[0][1], 0, league="GB1", budget=10_000_000, lam=1.0, kappa=0.0), cands, own)
    assert sol.status == "optimal" and [p.player_id for p in sol.picks] == [1000] and sol.outgoing == []
    assert sol.runner_up.player_id == 1001
    text = sol.deciding_constraint
    assert text.startswith("weights: Cand 0 leads Cand 1 by EUR 4,000,000;"), text
    assert "EUR -" not in text and "departures (squad places), by EUR 5,000,000" in text


def test_milp_objective_is_checked_against_the_departure_plan(real, monkeypatch):
    """A sign error in the departure terms makes the MILP disagree with the plan, and the solve stops."""
    from backend.solver import milp

    cands = candidates(real, 3, [24.0, 25.0, 26.0])
    own = squad(real, 3, [27.0, 28.0])
    s = make_spec("sign_one", CASES[0][1], 0, budget=30_000_000)
    assert solve(s, cands, own).status == "optimal"
    good = milp._dep_terms
    monkeypatch.setattr(milp, "_dep_terms", lambda moves, sell_c, loan_c: [-t for t in good(moves, sell_c, loan_c)])
    with pytest.raises(RuntimeError, match="differs from the signings plus the departure plan"):
        solve(s, cands, own)


def test_own_player_is_not_a_signing(real):
    cands = candidates(real, 7, [24.0, 25.0, 26.0, 27.0, 28.0, 29.0])
    own = squad(real, 7, [26.0, 27.0])
    own.loc[0, "player_id"] = 1000  # the best-placed candidate id is also an own player
    sol = solve(make_spec("squad_fill", CASES[1][1], 2, budget=30_000_000), cands, own)
    assert 1000 not in {p.player_id for p in [*sol.picks, *sol.top_alternatives]}


# ---------------------------------------------------------------- unset: byte-identical to before the rule


def test_unset_rule_reproduces_the_solutions_from_before_the_rule(real):
    """`solutions_before_make_room.json` was written by the solver before the squad rule existed."""
    golden = json.loads((FIXTURES / "solutions_before_make_room.json").read_text(encoding="utf-8"))
    own = squad(real, 1, [25.0, 30.0])
    for name, case in golden.items():
        s = Spec.model_validate_json(case["spec"])
        assert s.constraints.squad_places_free is None
        assert s.model_dump_json() == case["spec"], name
        assert solve(s, real).model_dump_json() == case["solution"], name
        # a squad frame alone changes nothing while squad_places_free is unset
        assert solve(s, real, own).model_dump_json() == case["solution"], name
        assert Solution.model_validate_json(case["solution"]).outgoing == []


@pytest.mark.parametrize("league,cand_ages,free", [
    ("ES1", [24.0, 25.0, 26.0], 3),  # K = 1, P = 1, F = 3
    ("GB1", [19.5, 20.2, 19.8], 2),  # under-21 picks: P = 0, F > K
    ("IT1", [24.0, 25.0, 26.0], 25),
])
def test_more_free_places_than_signings_and_squad_stays_feasible(real, league, cand_ages, free):
    """F > P + K: with z = 0 the departures_cap row must still hold (big-M K + F)."""
    cands = candidates(real, 12, cand_ages)
    own = squad(real, 12, [27.0])
    own.loc[0, ["price_eur", "ev_eur", "minutes_share", "downside_eur"]] = [50e6, 1e6, 0.0, 5e6]  # a "profitable" sale
    for problem_type, slots in [CASES[0], ("squad_fill", (("Left-Back", 2),))]:
        s = make_spec(problem_type, slots, free, league=league, budget=30_000_000)
        expected = brute_force(cands, own, s)
        sol = solve(s, cands, own)
        assert sol.status == "optimal", (problem_type, sol.deciding_constraint)
        assert sol.objective_value == pytest.approx(expected, rel=1e-6, abs=1e-3)
        assert sol.outgoing == [] and "squad_places" not in sol.binding_constraints
        unset = solve(make_spec(problem_type, slots, None, league=league, budget=30_000_000), cands, own)
        assert [p.player_id for p in sol.picks] == [p.player_id for p in unset.picks]
