"""The live pool leaves out players a club paid a fee for in the RECENT_MOVE_DAYS before as_of.

Milos Kerkez (730861) moved AZ Alkmaar to Bournemouth on 2023-07-20 for a recorded fee: eleven days later
no club could sign him from Bournemouth, so he must not be a candidate on 2023-07-31."""

from __future__ import annotations

from datetime import date

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.tools import registry

KERKEZ = 730861


def _spec(as_of: date) -> Spec:
    return Spec(
        problem_type="sign_one",
        as_of=as_of,
        constraints=Constraints(budget_eur=30_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"),
        status="ok",
        source_text="test",
    )


def test_a_player_bought_eleven_days_before_is_left_out():
    res = registry.query_players(_spec(date(2023, 7, 31)))
    assert KERKEZ not in set(res.data["player_id"])
    dropped = res.data.attrs["recent_moves"]
    assert any(d["player_id"] == KERKEZ and d["transfer_date"] == "2023-07-20" for d in dropped)
    assert any(c.table == "transfers" and "recent" in c.key for c in res.citations)


def test_the_day_before_his_move_he_is_still_a_candidate():
    res = registry.query_players(_spec(date(2023, 7, 20)))  # the move is on as_of, so not yet visible
    assert KERKEZ in set(res.data["player_id"])
    assert all(d["player_id"] != KERKEZ for d in res.data.attrs["recent_moves"])


def test_the_rule_expires_after_the_window():
    res = registry.query_players(_spec(date(2023, 7, 20 + 0).replace(month=11)))  # 2023-11-20, 123 days later
    assert all(d["player_id"] != KERKEZ for d in res.data.attrs["recent_moves"])
