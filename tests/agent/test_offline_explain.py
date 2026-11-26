"""The offline summary quotes only payload figures, so the grounding check passes by construction."""

import copy
import json
from pathlib import Path

import pytest

from backend.agent import llm
from backend.agent.cost import cost_usd
from backend.agent.offline_parse import OFFLINE_MODEL, explain_offline
from backend.agent.spec import Spec

FIXTURE = Path(__file__).parent / "fixtures" / "explain_payload_left_back_2022-07-01.json"


def _sign_one() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _squad_fill() -> dict:
    p = _sign_one()
    second = copy.deepcopy(p["alternatives"][2])
    second["position"] = "Centre-Back"
    p.update(problem_type="squad_fill", budget_eur=6_000_000, picks=[p["picks"][0], second],
             positions=[{"position": "Left-Back", "count": 1}, {"position": "Centre-Back", "count": 1}])
    return p


def _spec(payload: dict) -> Spec:
    return Spec.model_validate({"problem_type": payload["problem_type"], "as_of": "2022-07-01",
                                "constraints": {"budget_eur": payload["budget_eur"], "slots": payload["positions"]}})


def _edge_payloads() -> dict[str, dict]:
    infeasible = _sign_one()
    infeasible.update(picks=[], runner_up=None, status="infeasible")
    no_runner = _sign_one()
    no_runner["runner_up"] = None
    negative = _sign_one()
    negative["picks"][0]["value_created_eur"] = -355173
    negative["picks"][0]["expected_value_24m_eur"] = 2644827
    sparse = _sign_one()
    sparse["picks"][0] = {"name": "Bjorn Meijer", "price_eur": 3000000}
    sparse.pop("sensitivity")
    return {"sign_one": _sign_one(), "squad_fill": _squad_fill(), "infeasible": infeasible, "no_runner_up": no_runner,
            "negative_value": negative, "sparse_pick": sparse}


@pytest.mark.parametrize("name", list(_edge_payloads()))
def test_summary_is_grounded(name):
    payload = _edge_payloads()[name]
    text, usage = explain_offline(_spec(payload) if payload["positions"] else None, payload)
    assert text.strip()
    assert llm.ungrounded_in_shown(text, payload) == [], text
    assert "\u2014" not in text
    assert usage.model == OFFLINE_MODEL and cost_usd(usage) == 0


def test_sign_one_quotes_the_pick():
    payload = _sign_one()
    text, _ = explain_offline(_spec(payload), payload)
    assert "Bjorn Meijer" in text and "EUR 3,000,000" in text and "82.1%" in text
    assert "Bradley Locko" in text  # runner-up
    assert "8 of 12" in text


def test_squad_fill_lists_every_pick():
    payload = _squad_fill()
    text, _ = explain_offline(_spec(payload), payload)
    assert "these signings" in text
    assert all(p["name"] in text for p in payload["picks"])


def test_infeasible_says_no_pick():
    payload = _edge_payloads()["infeasible"]
    text, _ = explain_offline(_spec(payload), payload)
    assert "no signing" in text and "EUR 3,000,000" in text


def test_negative_value_created_keeps_its_sign():
    payload = _edge_payloads()["negative_value"]
    text, _ = explain_offline(_spec(payload), payload)
    assert "EUR -355,173" in text
