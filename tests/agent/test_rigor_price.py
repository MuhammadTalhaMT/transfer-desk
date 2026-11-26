"""The rigor block's price assumption states the basis query_players priced with (`price.PRICE_MODEL`)."""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent import rigor
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.data import price


def _spec(club_id: int | None = 418) -> Spec:
    c = Constraints(budget_eur=15_000_000, slots=[PositionSlot(position="Left-Back")], club_id=club_id)
    return Spec(problem_type="sign_one", as_of=date(2021, 7, 1), constraints=c, status="ok", source_text="a left-back")


def _price_lines(block: dict) -> list[str]:
    return [a["text"] for a in block["assumptions"] if a["text"].startswith("Price is")]


@pytest.mark.parametrize("model", ["flat", "fee_model"])
@pytest.mark.parametrize("club_id", [418, None])
def test_price_assumption_follows_the_price_model(model, club_id, monkeypatch):
    monkeypatch.setattr(price, "PRICE_MODEL", model)
    lines = _price_lines(rigor.build(_spec(club_id), None, None))
    assert len(lines) == 1
    if model == "flat":
        assert lines == ["Price is the as-of market value times the median fee/value ratio of fee-paid transfers before as_of."]
    elif club_id is not None:
        assert "for the Spec's buying club" in lines[0] and price.FEE_MODEL_BASIS in lines[0]
    else:
        assert "no buying club given" in lines[0] and "Spec's buying club" not in lines[0]
        assert price.FEE_MODEL_BASIS in lines[0]
    assert "median fee/value ratio of fee-paid" not in lines[0] or model == "flat"
    assert "\u2014" not in lines[0]
