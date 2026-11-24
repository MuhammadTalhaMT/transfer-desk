"""backtest_spec cites a window only once every outcome it was scored on is dated before the decision.

A window's outcome is the latest valuation in [as_of + 640, as_of + 821) days (`growth_window`), so a
window is knowable from as_of + 821 days, not from as_of + 24 months. Review finding A-I1.
"""

from __future__ import annotations

import json
from datetime import date

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.models.cohorts import growth_window
from backend.tools import registry

DV = "2026-06-12-c629edba"


def _spec(as_of: date) -> Spec:
    return Spec(
        problem_type="sign_one",
        as_of=as_of,
        constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"),
        status="ok",
        source_text="test",
    )


def _report() -> dict:
    metric = {"n": 10, "growth": 0.1, "beat_rate": 0.6, "hit_rate": 0.5, "left_share": 0.1}
    agg = {"questions": 2, "agent": {"beat_n": 2, "beats": 1}, "actual": {"beat_n": 2, "beats": 1}}
    windows = [
        {"as_of": f"{y}-07-01", "metrics": {"agent": metric, "actual": metric},
         "squad_metrics": {"agent": metric, "actual": metric}, "positions": {"sign_one": {"Left-Back": agg}}}
        for y in range(2018, 2024)
    ]  # fmt: skip
    return {"data_version": DV, "report": {"data_version": DV, "generated": "2026-11-25", "windows": windows}}


def _call(tmp_path, as_of: date) -> dict:
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(_report()))
    return registry.backtest_spec(_spec(as_of), path=path, current_data_version=DV)


def test_window_with_open_outcomes_is_not_cited(tmp_path):
    """At 1 July 2022 the 2020 window's outcomes run to 29 September 2022, so it is not evidence yet."""
    out = _call(tmp_path, date(2022, 7, 1)).data
    assert out["available"] is True
    assert [w["as_of"] for w in out["windows"]] == ["2018-07-01", "2019-07-01"]
    assert all(w["outcome_date"] <= "2022-07-01" for w in out["windows"])


def test_window_is_cited_once_its_outcome_window_has_closed(tmp_path):
    closes = growth_window(date(2020, 7, 1), None)[1]
    assert closes == date(2022, 9, 30)
    res = _call(tmp_path, closes)
    out = res.data
    assert [w["as_of"] for w in out["windows"]] == ["2018-07-01", "2019-07-01", "2020-07-01"]
    assert out["windows"][-1]["outcome_date"] == "2022-09-30"
    assert out["outcomes_through"] == "2022-09-30"
    assert "2022-09-30" in res.citations[0].key
    day_before = _call(tmp_path, date(2022, 9, 29)).data
    assert [w["as_of"] for w in day_before["windows"]] == ["2018-07-01", "2019-07-01"]


def test_no_window_closed_names_when_the_first_one_does(tmp_path):
    out = _call(tmp_path, date(2020, 7, 1)).data
    assert out["available"] is False
    assert "2020-09-29" in out["reason"]  # 2018-07-01 + 821 days (2020 is a leap year)
