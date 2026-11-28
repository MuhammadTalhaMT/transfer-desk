"""Edge cases of the follow-up loop: ids pass the as-of test, figures the model wrote into a tool input are not
grounded, shared names return candidates, and smaller cases (router phrasings, caps, logging, billing, deadlines)."""

from __future__ import annotations

import httpx
import pytest
from anthropic import APIStatusError, AuthenticationError

from backend.agent import followup as fu
from backend.agent import llm
from backend.agent.orchestrator import _override
from backend.store import repo
from tests.agent.test_followup import (  # noqa: F401  (fixtures)
    AS_OF,
    FakeClient,
    block_text,
    block_tool,
    last_tool_result,
    no_real_backtest_report,
    parent,
    response,
)

LATER = 1463355  # Marcelo Timoran: no valuation, appearance or transfer before 2022-07-01 in the pinned data


def ctx_for(parent):
    con, run = parent
    return fu._Context(con, run.run_id, None)


# ---------------------------------------------------------------- an id is "known before" or refused


def test_an_id_unknown_before_the_decision_date_is_refused_in_every_tool(parent):
    ctx = ctx_for(parent)
    try:
        assert not ctx.known_before(LATER)
        with pytest.raises(fu.ToolInputError, match="known before 2022-07-01"):
            ctx.resolve(str(LATER))
        for name, inp in (("why_not", {"player": str(LATER)}), ("player_history", {"player": str(LATER)})):
            step, failed = fu.run_tool(ctx, name, inp)
            assert failed and "Timor" not in str(step.output), name
        pick = parent[1].solution.picks[0].name
        step, failed = fu.run_tool(ctx, "compare_players", {"players": [pick, str(LATER)]})
        assert not failed and "Timor" not in str(step.output) and step.output["not_compared"]
        # an id the data knows before the date still resolves
        assert ctx.resolve(str(parent[1].solution.picks[0].player_id))[0] == parent[1].solution.picks[0].player_id
    finally:
        ctx.close()


# ---------------------------------------------------------------- no laundered figures


def test_a_figure_written_into_a_player_name_is_not_grounded(parent):
    con, run = parent
    client = FakeClient([response([block_tool("why_not", {"player": "the 12M man"})], stop="tool_use"),
                         response([block_text("He would cost 12M.")]),
                         response([block_text("He would cost 12M.")])])  # fmt: skip
    res = fu.answer_followup(run.run_id, "why not the 12M man", db=con, client=client)
    assert res.status == "error" and "12M" in res.error


def test_a_figure_written_into_a_compare_name_is_not_grounded(parent):
    con, run = parent
    pick = run.solution.picks[0].name
    text = "One is the pick; the other would cost 37M."
    client = FakeClient([response([block_tool("compare_players", {"players": [pick, "Zz 37M"]})], stop="tool_use"),
                         response([block_text(text)]), response([block_text(text)])])  # fmt: skip
    res = fu.answer_followup(run.run_id, f"compare {pick} with Zz 37M", db=con, client=client)
    assert res.status == "error" and "37M" in res.error
    # the model still saw what it asked for
    assert "Zz 37M" in client.requests[1]["messages"][2]["content"][0]["content"]


def test_a_figure_written_into_an_input_key_is_not_grounded(parent):
    con, run = parent
    bad = response([block_text("It costs 12M.")])
    client = FakeClient([response([block_tool("resolve_with", {"fee 12M": 1})], stop="tool_use"), bad, bad])
    res = fu.answer_followup(run.run_id, "re-solve", db=con, client=client)
    assert res.steps[0].ok is False and res.status == "error" and "12M" in res.error


def test_grounding_view_drops_echoes_and_keeps_real_bounds():
    out = {"asked": "Zz 37M", "changes": {"budget_eur": 5}, "budget_eur": 3000000,
           "error": "budget_eur must be whole euros from 10,000 to 2,000,000,000, not 5"}
    g = fu._grounding_view(out, {"budget_eur": 5, "players": ["Zz 37M"]})
    assert "asked" not in g and "changes" not in g and g["budget_eur"] == 3000000
    assert "10,000 to 2,000,000,000" in g["error"] and not g["error"].rstrip().endswith("5")


def test_the_original_request_is_not_part_of_the_grounding(parent):
    con, run = parent
    client = FakeClient([response([block_text("No tool needed.")])])
    res = fu.answer_followup(run.run_id, "what are his wages", db=con, client=client)
    assert "question" not in res.corpus["run_context"]
    assert run.spec.source_text in client.requests[0]["messages"][0]["content"]  # the model still reads it


# ---------------------------------------------------------------- a shared name returns candidates


def test_why_not_silva_asks_which_one(parent):
    ctx = ctx_for(parent)
    try:
        out = fu._tool_why_not(ctx, {"player": "Silva"}).data
    finally:
        ctx.close()
    assert out["ambiguous"] and len(out["candidates"]) >= 2
    flags = {c["in_this_pool"] for c in out["candidates"]}
    assert flags == {True, False}  # the in-pool Silva is listed, not chosen silently, beside others


# ---------------------------------------------------------------- smaller cases


@pytest.mark.parametrize("q,tool,inp", [
    ("Why not spend 8M?", "resolve_with", {"budget_eur": 8_000_000}),
    ("Why not go up to 6 million?", "resolve_with", {"budget_eur": 6_000_000}),
    ("Why not someone younger?", None, {}),
    ("How does he stack up against the 3M budget?", "resolve_with", {"budget_eur": 3_000_000}),
    ("compare Reabciuk and Elmali at 5M", "compare_players", {"players": ["Reabciuk", "Elmali"]}),
    ("Would 2M wages fit?", None, {}),
    ("why not Locko?", "why_not", {"player": "Locko"}),
])  # fmt: skip
def test_router_phrasings(parent, q, tool, inp):
    ctx = ctx_for(parent)
    try:
        assert fu.route_offline(q, ctx) == (tool, inp)
    finally:
        ctx.close()


def test_percentage_points_of_a_probability_gap_are_grounded(parent):
    con, run = parent
    pick, ru = run.solution.picks[0].name, run.solution.runner_up.name
    ctx = ctx_for(parent)
    try:
        out = fu._tool_compare_players(ctx, {"players": [pick, ru]}).data
    finally:
        ctx.close()
    fit = next(b for b in out["by_figure"] if b["figure"] == "p_fit")
    pts = fit["p_gap_points_pct"]
    text = f"The fit chances differ by {pts:g} percentage points."
    assert not llm.ungrounded_in_shown(text, {"tool_results": [out]})


def test_compare_refuses_a_string_for_players(parent):
    ctx = ctx_for(parent)
    try:
        step, failed = fu.run_tool(ctx, "compare_players", {"players": "Elmali"})
    finally:
        ctx.close()
    assert failed and "list" in step.output["error"]


def test_nested_calls_are_logged_once_and_net_of_their_time(parent):
    con, run = parent
    pick, ru = run.solution.picks[0].name, run.solution.runner_up.name
    client = FakeClient([
        response([block_tool("player_history", {"player": pick}, "a"), block_tool("budget_curve", {}, "b")],
                 stop="tool_use"),
        response([block_text(f"{pick} and {ru}.")]),
    ])  # fmt: skip
    res = fu.answer_followup(run.run_id, "history and curve", db=con, client=client)
    assert res.status == "ok", res.error
    names = [c.tool for c in repo.list_tool_calls(con, res.run_id)]
    assert names.count("player_history") == 1 and names.count("budget_curve") == 1


def test_tool_call_and_resolve_caps(parent, monkeypatch):
    con, run = parent
    monkeypatch.setattr(fu, "MAX_RESOLVES", 1)
    monkeypatch.setattr(fu, "MAX_TOOL_CALLS", 3)
    uses = [block_tool("resolve_with", {"budget_eur": 4_000_000}, "a"),
            block_tool("resolve_with", {"budget_eur": 6_000_000}, "b"),
            block_tool("budget_curve", {}, "c"), block_tool("budget_curve", {}, "d")]  # fmt: skip
    client = FakeClient([response(uses, stop="tool_use"), response([block_text("Done.")])])
    res = fu.answer_followup(run.run_id, "try budgets", db=con, client=client)
    oks = [s.ok for s in res.steps]
    assert oks == [True, False, True, False]
    assert "re-solve calls" in res.steps[1].output["error"] and "tool calls" in res.steps[3].output["error"]


def test_markdown_is_stripped_before_storing(parent):
    con, run = parent
    client = FakeClient([response([block_text("**No** tool covers wages.")])])
    res = fu.answer_followup(run.run_id, "wages?", db=con, client=client)
    assert res.status == "ok" and res.answer == "No tool covers wages."


def test_max_tokens_and_api_error_after_a_billed_response_keep_the_cost(parent):
    con, run = parent
    cut = fu.answer_followup(run.run_id, "q", db=con, client=FakeClient([response([block_text("x")], stop="max_tokens")]))
    assert cut.status == "error" and "cut off" in cut.error and cut.cost_usd > 0
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    def boom(messages):
        raise APIStatusError("bad request", response=httpx.Response(400, request=req), body=None)

    client = FakeClient([response([block_tool("budget_curve", {})], stop="tool_use"), boom])
    res = fu.answer_followup(run.run_id, "curve", db=con, client=client)
    assert res.status == "error" and res.cost_usd > 0
    assert repo.get_run(con, res.run_id).cost_usd == pytest.approx(res.cost_usd)


def test_auth_error_is_marked_for_the_eval(parent):
    con, run = parent
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    def denied(messages):
        raise AuthenticationError("invalid x-api-key", response=httpx.Response(401, request=req), body=None)

    res = fu.answer_followup(run.run_id, "q", db=con, client=FakeClient([denied]))
    assert res.status == "error" and res.error_kind == "auth"


def test_deadline_stops_the_loop(parent, monkeypatch):
    con, run = parent
    monkeypatch.setattr(fu, "FOLLOWUP_TIMEOUT_S", 5.0)
    client = FakeClient([response([block_tool("budget_curve", {})], stop="tool_use")])
    res = fu.answer_followup(run.run_id, "curve", db=con, client=client)
    assert res.status == "error" and "ran out of time" in res.error and len(client.requests) == 1


def test_override_enforces_the_non_eu_cap_range():
    assert _override({"max_non_eu": repo.MAX_NON_EU})["max_non_eu"] == repo.MAX_NON_EU
    with pytest.raises(ValueError, match="at most"):
        _override({"max_non_eu": repo.MAX_NON_EU + 1})


def test_resolve_with_returns_the_solved_rules(parent):
    ctx = ctx_for(parent)
    try:
        out = fu._tool_resolve_with(ctx, {"max_non_eu": 2}).data
    finally:
        ctx.close()
    assert out["constraints"]["max_non_eu"] == 2 and "lam" in out["weights"]

