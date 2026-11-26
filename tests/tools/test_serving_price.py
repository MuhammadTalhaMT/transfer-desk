"""The live pool is priced for the buying club named on the Spec (fee model only; flat ignores the buyer)."""

from __future__ import annotations

from datetime import date

import numpy as np

import backend.data.price as price
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.tools import registry

AS_OF = date(2021, 7, 1)
MAN_CITY, COPENHAGEN = 281, 190


def _spec(club_id: int | None) -> Spec:
    return Spec(
        problem_type="sign_one",
        as_of=AS_OF,
        constraints=Constraints(budget_eur=30_000_000, slots=[PositionSlot(position="Centre-Forward")],
                                target_league="GB1", club_id=club_id),
        status="ok",
        source_text="test",
    )


def _prices(club_id):
    d = registry.query_players(_spec(club_id)).data
    return d.set_index("player_id")["price_eur"]


def test_serving_prices_follow_the_buyer(monkeypatch):
    monkeypatch.setattr(price, "PRICE_MODEL", "fee_model")
    city, cph, none = _prices(MAN_CITY), _prices(COPENHAGEN), _prices(None)
    common = city.index.intersection(cph.index).intersection(none.index)
    assert len(common) > 100
    # a rich English buyer pays more than a Danish one for the same player (test_fee_model shows the direction)
    assert (city.loc[common] > cph.loc[common]).mean() > 0.9
    assert not np.allclose(city.loc[common], none.loc[common])


def test_flat_serving_prices_ignore_the_buyer(monkeypatch):
    monkeypatch.setattr(price, "PRICE_MODEL", "flat")
    city, cph = _prices(MAN_CITY), _prices(COPENHAGEN)
    common = city.index.intersection(cph.index)
    np.testing.assert_array_equal(city.loc[common].to_numpy(), cph.loc[common].to_numpy())
