"""deals_view for a squad_fill whose picks share one position (two centre-backs)."""

from datetime import date

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.context import deals_view


def _pt(pid: int, name: str, price: float, score: float, pos: str = "Centre-Back") -> dict:
    return {"player_id": pid, "name": name, "sub_position": pos, "price_eur": price, "score_eur": score,
            "ev_eur": score + price, "fit_bonus_eur": 0.0, "risk_eur": 0.0, "p_fit": 0.8}


def _spec() -> Spec:
    return Spec(problem_type="squad_fill", as_of=date(2022, 7, 1), source_text="Two centre-backs, 20 million euros",
                constraints=Constraints(budget_eur=20_000_000, slots=[PositionSlot(position="Centre-Back", count=2)]))


def test_two_picks_at_one_position_do_not_crash_and_count_the_other_pick():
    a, b = _pt(1, "Ann Alpha", 8_000_000, 3_000_000), _pt(2, "Bob Beta", 9_000_000, 2_500_000)
    pool = [a, b, _pt(3, "Cy Gamma", 5_000_000, 1_000_000), _pt(4, "Di Delta", 15_000_000, 4_000_000)]
    sol = {"picks": [a, b], "runner_up": None}
    view = deals_view(_spec(), sol, pool)
    assert view is not None
    text = repr(view)
    # The money left for the first centre-back is the budget minus the other centre-back's price.
    assert "Beta" in text
    assert "11.00M" in text


def test_a_squad_fill_with_one_pick_has_no_empty_with_clause():
    a = _pt(1, "Ann Alpha", 8_000_000, 3_000_000)
    pool = [a, _pt(3, "Cy Gamma", 5_000_000, 1_000_000)]
    view = deals_view(_spec(), {"picks": [a], "runner_up": None}, pool)
    assert view is not None
    assert "With  at" not in repr(view)
