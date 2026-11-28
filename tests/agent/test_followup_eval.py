"""`tda eval --followup` (evals/run_eval.py run_followup): the case file, the offline router on every case, the
live path with a fake client, and the report keeping each mode's section."""

from __future__ import annotations

import importlib.util
import json

import pytest
from typer.testing import CliRunner

from backend.agent import followup as fu
from backend.config import settings
from backend.tools import registry
from tests.agent.test_followup import FakeClient, block_text, block_tool, response

_spec = importlib.util.spec_from_file_location("run_eval", settings.root / "evals" / "run_eval.py")
run_eval = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_eval)


@pytest.fixture(autouse=True)
def no_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(registry, "BACKTEST_JSON", tmp_path / "no-backtest.json")


def test_case_file_shape():
    cases = [json.loads(x) for x in run_eval.FOLLOWUP_CASES.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert 15 <= len(cases) <= 24
    assert len({c["tag"] for c in cases}) == len(cases)
    for c in cases:
        e = c["expected"]
        want = e.get("any_of") or e.get("tools")
        assert want is not None and set(want) <= set(fu.TOOL_NAMES), c["tag"]
        assert e["offline_tool"] in (None, "resolve_with", "compare_players", "why_not"), c["tag"]
        assert "budget_eur" not in e  # tests/agent/test_llm.py reads every evals/*.jsonl for that key
    used = {t for c in cases for t in (c["expected"].get("any_of") or c["expected"].get("tools") or [])}
    assert used == set(fu.TOOL_NAMES)  # every tool is exercised
    assert any(c["expected"].get("tools") == [] for c in cases)  # and a question no tool answers
    tags = {c["tag"] for c in cases}
    assert {"ambiguous-name", "bait-difference", "wages-with-figure", "why-not-spend"} <= tags  # the hard cases stay in the set
    for c in cases:
        for chk in c["expected"].get("checks") or []:
            assert chk["tool"] in fu.TOOL_NAMES and chk["path"] and "equals" in chk, c["tag"]
    assert sum(bool(c["expected"].get("checks")) for c in cases) >= 8  # decision facts the tools return


def test_offline_router_scores_every_case(tmp_path):
    out = run_eval.run_followup(live=False, out_path=tmp_path / "eval_followup.md")
    text = out.read_text(encoding="utf-8")
    cases = [json.loads(x) for x in run_eval.FOLLOWUP_CASES.read_text(encoding="utf-8").splitlines() if x.strip()]
    n = sum(bool(c["expected"]["offline_tool"]) for c in cases)  # the headline: cases the router must answer
    k = len(cases) - n
    assert "## Offline router" in text and f"**Tool choice {n}/{n} (100.0%). Grounded {n}/{n} (100.0%)." in text
    assert f"declined {k}/{k} (100.0%)" in text  # the no-tool cases, scored apart
    assert "| NO |" not in text
    assert "{" not in text.split("| Tag |", 1)[1]  # every placeholder filled


def test_live_mode_scores_tool_choice_and_cost(tmp_path):
    cases = tmp_path / "one.jsonl"
    cases.write_text(json.dumps({"tag": "cmp", "question": "Compare {pick} with {runner_up}.",
                                 "expected": {"tools": ["compare_players"], "offline_tool": "compare_players",
                                              "facts": ["{runner_up_surname}"]}}) + "\n", encoding="utf-8")  # fmt: skip

    def answer(messages):
        out = json.loads(messages[-1]["content"][-1]["content"])
        a, b = out["players"][0], out["players"][1]
        return response([block_text(f"{a['name']} costs EUR {a['price_eur']:,}; {b['name']} EUR {b['price_eur']:,}.")])

    def ask(messages):  # the fixture's names, filled in after it ran
        return response([block_tool("compare_players", {"players": [CASE_NAMES["pick"], CASE_NAMES["runner_up"]]})],
                        stop="tool_use")  # fmt: skip

    CASE_NAMES: dict = {}
    real_fixture = run_eval.followup_fixture

    def fixture(db):
        rid, names = real_fixture(db)
        CASE_NAMES.update(names)
        return rid, names

    run_eval.followup_fixture = fixture
    try:
        out = run_eval.run_followup(live=True, cases_path=cases, out_path=tmp_path / "eval_followup.md",
                                    client=FakeClient([ask, answer]))  # fmt: skip
    finally:
        run_eval.followup_fixture = real_fixture
    text = out.read_text(encoding="utf-8")
    assert "## Live: Claude chooses the tools" in text
    assert "**Tool choice 1/1 (100.0%). Grounded 1/1 (100.0%). Facts 1/1 (100.0%). Checks n/a.** No laundered figures 1/1 (100.0%)." in text
    assert "Cost: $0.00" in text and "input and" in text
    # a later offline run keeps the live section
    run_eval._merge_followup(out, "offline", "## Offline router: x")
    out.write_text(run_eval._merge_followup(out, "offline", "## Offline router: x"), encoding="utf-8")
    again = out.read_text(encoding="utf-8")
    assert "## Live: Claude chooses the tools" in again and again.count("## Offline router: x") == 1
    out.write_text(run_eval._merge_followup(out, "offline", "## Offline router: y"), encoding="utf-8")
    assert "router: x" not in out.read_text(encoding="utf-8")


def test_cli_live_without_a_key_exits_with_a_hint():
    from backend.cli import app

    r = CliRunner().invoke(app, ["eval", "--followup"])
    assert r.exit_code == 2 and "ANTHROPIC_API_KEY" in r.output and "--offline" in r.output


def test_checks_read_the_tool_output_only_when_that_tool_ran():
    from types import SimpleNamespace as NS

    exp = {"checks": [{"tool": "why_not", "path": "kept_out_by.0.filter", "equals": "budget"}]}
    ran = NS(steps=[NS(name="why_not", ok=True, output={"kept_out_by": [{"filter": "budget"}]})])
    wrong = NS(steps=[NS(name="why_not", ok=True, output={"kept_out_by": [{"filter": "age"}]})])
    failed = NS(steps=[NS(name="why_not", ok=False, output={"error": "x"})])
    other = NS(steps=[NS(name="budget_curve", ok=True, output={})])
    assert run_eval._checks(exp, ran, {}) is True
    assert run_eval._checks(exp, wrong, {}) is False
    assert run_eval._checks(exp, failed, {}) is False
    assert run_eval._checks(exp, other, {}) is None


def test_a_rejected_key_stops_the_live_eval_before_writing(tmp_path):
    import httpx
    from anthropic import AuthenticationError

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    def denied(messages):
        raise AuthenticationError("invalid x-api-key", response=httpx.Response(401, request=req), body=None)

    cases = tmp_path / "one.jsonl"
    cases.write_text(json.dumps({"tag": "t", "question": "What if the budget is 5M?",
                                 "expected": {"tools": ["resolve_with"], "offline_tool": "resolve_with"}}) + "\n",
                     encoding="utf-8")  # fmt: skip
    out = tmp_path / "eval_followup.md"
    with pytest.raises(AuthenticationError):
        run_eval.run_followup(live=True, cases_path=cases, out_path=out, client=FakeClient([denied]))
    assert not out.exists()
