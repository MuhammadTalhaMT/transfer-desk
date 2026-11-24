"""MCP server tests: in-process `mcp.client.Client` against `build_server`, a temp SQLite file, no Anthropic calls."""

from __future__ import annotations

import json

import pytest
from mcp.client import Client

from backend.mcp_server.server import TOOL_NAMES, build_server
from backend.store import repo
from backend.store.db import connect

pytestmark = pytest.mark.asyncio

SPEC = {
    "problem_type": "sign_one",
    "as_of": "2022-07-01",
    "constraints": {"budget_eur": 3_000_000, "slots": [{"position": "Left-Back", "count": 1}], "target_league": "ES1"},
}


@pytest.fixture
def served(tmp_path):
    path = tmp_path / "app.db"
    server, session = build_server(path)
    yield server, session, path
    session.close()


def _payload(result) -> dict:
    return json.loads(result.content[0].text)


async def test_tool_list(served):
    server, _, _ = served
    async with Client(server) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert names == set(TOOL_NAMES)
    assert names == {
        "query_players", "player_history", "estimate_value", "solve_spec", "backtest_spec",
        "propose_action", "list_watches",
    }  # fmt: skip
    assert not any("approve" in n or "decide" in n for n in names)


async def test_list_watches_logs_under_one_session_run(served):
    server, session, path = served
    async with Client(server) as client:
        r = await client.call_tool("list_watches", {})
        await client.call_tool("list_watches", {})
    assert not r.is_error and _payload(r)["data"] == []
    db = connect(path)
    runs = repo.list_runs(db)
    assert len(runs) == 1 and runs[0].trigger == "user" and runs[0].model == "MCP session"
    calls = repo.list_tool_calls(db, runs[0].id)
    assert [c.tool for c in calls] == ["list_watches", "list_watches"]
    session.close()
    assert repo.get_run(connect(path), runs[0].id).status == "ok"


async def test_no_run_until_first_call(served):
    server, _, path = served
    async with Client(server) as client:
        await client.list_tools()
    assert repo.list_runs(connect(path)) == []


async def test_propose_action_is_pending_only(served):
    server, _, path = served
    async with Client(server) as client:
        r = await client.call_tool("propose_action", {"kind": "shortlist_note", "payload": {"player_id": 1}})
    out = _payload(r)["data"]
    assert out["status"] == "pending"
    db = connect(path)
    p = repo.get_proposal(db, out["proposal_id"])
    assert p.status == "pending" and p.kind == "shortlist_note" and p.decided_at is None
    assert p.run_id == repo.list_runs(db)[0].id
    assert repo.list_decisions(db, p.id) == []


async def test_blank_kind_is_plain_error(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("propose_action", {"kind": "  ", "payload": {}})
    assert r.is_error and "kind" in r.content[0].text and "Traceback" not in r.content[0].text


async def test_bad_date_is_plain_error(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("player_history", {"player_id": 1, "as_of": "July 2022"})
    assert r.is_error and "ISO date" in r.content[0].text and "Traceback" not in r.content[0].text


async def test_malformed_spec_is_plain_error(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("solve_spec", {"spec": {"problem_type": "sign_one"}})
    text = r.content[0].text
    assert r.is_error and "not valid" in text and "as_of" in text and "Traceback" not in text


async def test_spec_needing_clarification_is_refused(served):
    server, _, _ = served
    spec = {**SPEC, "as_of": "2031-01-01"}
    async with Client(server) as client:
        r = await client.call_tool("query_players", {"spec": spec})
    assert r.is_error and "clarification" in r.content[0].text


async def test_query_players_real_slice(served):
    server, _, path = served
    async with Client(server) as client:
        r = await client.call_tool("query_players", {"spec": SPEC})
    out = _payload(r)
    assert not r.is_error and out["row_count"] > 0 and len(out["data"]) <= 50
    assert out["citations"] and {"player_id", "name"} <= set(out["data"][0])
    db = connect(path)
    (call,) = repo.list_tool_calls(db, repo.list_runs(db)[0].id)
    assert call.tool == "query_players" and call.row_count == out["row_count"]


async def test_player_history_real_slice(served):
    server, _, _ = served
    async with Client(server) as client:
        pool = _payload(await client.call_tool("query_players", {"spec": SPEC}))["data"]
        r = await client.call_tool("player_history", {"player_id": pool[0]["player_id"], "as_of": "2022-07-01"})
    out = _payload(r)
    assert not r.is_error and out["data"]["player_id"] == pool[0]["player_id"] and out["citations"]


async def test_backtest_spec_answers_with_or_without_report(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("backtest_spec", {"spec": SPEC})
    assert not r.is_error and "available" in _payload(r)["data"]


async def test_solve_spec_real_slice(served):
    server, _, path = served
    async with Client(server) as client:
        r = await client.call_tool("solve_spec", {"spec": SPEC})
    out = _payload(r)
    assert not r.is_error and out["data"]["status"] in {"optimal", "infeasible"}
    assert out["data"]["status"] == "optimal" and len(out["data"]["picks"]) == 1
    db = connect(path)
    assert [c.tool for c in repo.list_tool_calls(db, repo.list_runs(db)[0].id)] == ["solve_spec"]
