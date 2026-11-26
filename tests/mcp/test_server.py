"""MCP server tests: in-process `mcp.client.Client` against `build_server`, a temp SQLite file, no Anthropic calls."""

from __future__ import annotations

import json

import pytest
from mcp.client import Client

from backend.agent.spec import Spec
from backend.data.citation import Citation
from backend.mcp_server.server import ALLOWED_PROPOSAL_KINDS, TOOL_NAMES, build_server
from backend.solver.solution import Pick, Solution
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
        "query_players", "player_history", "estimate_value", "style_similarity", "squad_as_of", "solve_spec",
        "budget_curve", "backtest_spec", "propose_action", "list_watches",
    }  # fmt: skip
    assert not any("approve" in n or "decide" in n for n in names)


FORBIDDEN_WORDS = ("approve", "decide", "send", "status")


async def test_no_tool_offers_approval_send_or_status_change(served):
    server, _, _ = served
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    for t in tools:
        text = (t.name + " " + (t.description or "")).lower()
        props = " ".join((t.input_schema or {}).get("properties", {}).keys()).lower()
        for w in ("approve", "decide", "send ", "status"):
            assert w not in props, (t.name, w)
        for w in ("approve", "decide"):
            # descriptions may only say that the server cannot approve
            assert w not in text.replace("this server cannot approve", "").replace("approves or rejects it in the control panel", ""), (t.name, w)
        assert "send" not in props and "recipient" not in props and "filename" not in props
    assert FORBIDDEN_WORDS  # documented above


def _seed_run(path, *, status="ok", solved=True, data_version="dv-test") -> int:
    db = connect(path)
    spec = Spec.model_validate(SPEC)
    spec_id = repo.insert_spec(db, spec)
    run_id = repo.insert_run(db, "user", data_version)
    cite = Citation(table="players", key="k", as_of=spec.as_of, data_version=data_version or "dv-test")
    pick = Pick(player_id=7, name="A Player", sub_position="Left-Back", price_eur=1e6, ev_eur=2e6, growth_q10=0.0,
                growth_q50=0.1, growth_q90=0.3, p_fit=0.7, p_beat_pool=0.8, objective_contrib=1.0, citations=[cite])
    sol = Solution(status="optimal" if solved else "infeasible", picks=[pick] if solved else [])
    repo.insert_solution(db, spec_id, sol)
    repo.update_run(db, run_id, spec_id=spec_id, status=status)
    db.close()
    return run_id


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


async def test_propose_action_builds_payload_from_stored_solution(served):
    server, _, path = served
    target = _seed_run(path)
    async with Client(server) as client:
        r = await client.call_tool("propose_action", {"kind": "shortlist_to_club", "run_id": target, "note": " look at him "})
    out = _payload(r)["data"]
    assert not r.is_error and out["status"] == "pending"
    db = connect(path)
    p = repo.get_proposal(db, out["proposal_id"])
    assert p.status == "pending" and p.decided_at is None and p.run_id == target and p.data_version == "dv-test"
    assert p.payload["source"] == "mcp" and p.payload["player_ids"] == [7] and p.payload["data_version"] == "dv-test"
    assert p.payload["untrusted_note"] == "look at him"
    assert p.payload["picks"][0]["price_eur"] == 1e6 and p.payload["picks"][0]["citations"]
    assert repo.list_decisions(db, p.id) == []
    assert [x.status for x in repo.list_proposals(db)] == ["pending"]


async def test_propose_action_has_no_client_payload_or_status(served):
    server, _, path = served
    target = _seed_run(path)
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools["propose_action"].input_schema["properties"]) == {"kind", "run_id", "note"}
        # extra keys a client might try are not part of the contract and change nothing
        r = await client.call_tool(
            "propose_action",
            {"kind": "shortlist_to_club", "run_id": target, "payload": {"status": "approved", "file": "x"}, "status": "approved"},
        )
    db = connect(path)
    props = repo.list_proposals(db)
    assert all(p.status == "pending" and "approved" not in json.dumps(p.payload) for p in props)
    assert not r.is_error or props == []


@pytest.mark.parametrize("kind", ["offer_draft", "approve", "", "SHORTLIST_TO_CLUB"])
async def test_unknown_kind_refused(served, kind):
    server, _, path = served
    target = _seed_run(path)
    async with Client(server) as client:
        r = await client.call_tool("propose_action", {"kind": kind, "run_id": target})
    assert r.is_error and "Allowed kinds" in r.content[0].text and "Traceback" not in r.content[0].text
    assert repo.list_proposals(connect(path)) == []


async def test_allowed_kinds_constant():
    assert ALLOWED_PROPOSAL_KINDS == ("shortlist_to_club",)


async def test_unknown_run_refused(served):
    server, _, path = served
    async with Client(server) as client:
        r = await client.call_tool("propose_action", {"kind": "shortlist_to_club", "run_id": 999})
    assert r.is_error and "No run with id 999" in r.content[0].text
    assert repo.list_proposals(connect(path)) == []


@pytest.mark.parametrize("kwargs", [{"status": "error"}, {"solved": False}, {"data_version": None}])
async def test_run_without_ok_solution_refused(served, kwargs):
    server, _, path = served
    target = _seed_run(path, **kwargs)
    async with Client(server) as client:
        r = await client.call_tool("propose_action", {"kind": "shortlist_to_club", "run_id": target})
    assert r.is_error and "Traceback" not in r.content[0].text
    assert repo.list_proposals(connect(path)) == []


async def test_long_note_refused(served):
    server, _, path = served
    target = _seed_run(path)
    async with Client(server) as client:
        r = await client.call_tool("propose_action", {"kind": "shortlist_to_club", "run_id": target, "note": "x" * 501})
    assert r.is_error and "500" in r.content[0].text
    assert repo.list_proposals(connect(path)) == []


async def test_session_run_closes_error_after_failed_call(served):
    server, session, path = served
    async with Client(server) as client:
        await client.call_tool("list_watches", {})
        await client.call_tool("player_history", {"player_id": 1, "as_of": "1900-01-01"})
    session.close()
    runs = repo.list_runs(connect(path))
    assert runs[0].status == "error"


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
    assert call.citations and [c.model_dump(mode="json") for c in call.citations] == out["citations"]


async def test_player_history_real_slice(served):
    server, _, _ = served
    async with Client(server) as client:
        pool = _payload(await client.call_tool("query_players", {"spec": SPEC}))["data"]
        r = await client.call_tool("player_history", {"player_id": pool[0]["player_id"], "as_of": "2022-07-01"})
    out = _payload(r)
    assert not r.is_error and out["data"]["player_id"] == pool[0]["player_id"] and out["citations"]


@pytest.mark.parametrize("as_of", ["2013-06-30", "1900-01-01", "2031-01-01", "9999-12-31"])
@pytest.mark.parametrize("tool", ["player_history", "estimate_value"])
async def test_out_of_range_as_of_refused_without_work(served, tool, as_of):
    server, _, path = served
    args = {"player_id": 1, "as_of": as_of} if tool == "player_history" else {"player_ids": [1], "as_of": as_of}
    async with Client(server) as client:
        r = await client.call_tool(tool, args)
    assert r.is_error and "supported range" in r.content[0].text and "Traceback" not in r.content[0].text


async def test_estimate_value_before_trainable_date_refused(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("estimate_value", {"player_ids": [1], "as_of": "2015-07-01"})
    assert r.is_error and "2018-07-01" in r.content[0].text


async def test_estimate_value_real_slice(served):
    server, _, path = served
    async with Client(server) as client:
        pool = _payload(await client.call_tool("query_players", {"spec": SPEC}))["data"]
        ids = [p["player_id"] for p in pool[:3]]
        r = await client.call_tool("estimate_value", {"player_ids": ids, "as_of": "2022-07-01", "target_league": "ES1"})
    out = _payload(r)
    assert not r.is_error and 0 < out["row_count"] <= 3 and out["citations"]
    assert {"player_id"} <= set(out["data"][0])
    db = connect(path)
    calls = repo.list_tool_calls(db, repo.list_runs(db)[0].id)
    assert calls[-1].tool == "estimate_value" and calls[-1].citations


async def test_estimate_value_too_many_ids_refused(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("estimate_value", {"player_ids": list(range(501)), "as_of": "2022-07-01"})
    assert r.is_error and "500" in r.content[0].text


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


async def test_style_similarity_without_a_reference_is_refused(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("style_similarity", {"spec": SPEC})
    assert r.is_error and "similar_to" in r.content[0].text and "Traceback" not in r.content[0].text


async def test_style_similarity_real_slice(served):
    server, _, path = served
    async with Client(server) as client:
        pool = _payload(await client.call_tool("query_players", {"spec": SPEC}))["data"]
        spec = {**SPEC, "constraints": {**SPEC["constraints"], "similar_to": pool[0]["player_id"]}}
        r = await client.call_tool("style_similarity", {"spec": spec})
    out = _payload(r)
    assert not r.is_error and out["citations"] and out["threshold"] is not None
    assert out["reference"]["player_id"] == pool[0]["player_id"]
    assert len(out["data"]) <= 50 and {"player_id", "style_similarity"} <= set(out["data"][0])
    sims = [x["style_similarity"] for x in out["data"] if x["style_similarity"] is not None]
    assert sims == sorted(sims, reverse=True)
    json.dumps(out, allow_nan=False)  # JSON safe: no NaN
    db = connect(path)
    calls = repo.list_tool_calls(db, repo.list_runs(db)[0].id)
    assert [c.tool for c in calls][-1] == "style_similarity" and calls[-1].result_hash and calls[-1].citations


async def test_squad_as_of_real_slice(served):
    server, _, path = served
    async with Client(server) as client:
        r = await client.call_tool("squad_as_of", {"club_id": 131, "as_of": "2022-07-01", "target_league": "ES1"})
    out = _payload(r)
    assert not r.is_error and out["row_count"] > 0 and out["citations"] and len(out["data"]) <= 50
    assert {"player_id", "ev_eur", "price_eur"} <= set(out["data"][0])
    db = connect(path)
    (call,) = repo.list_tool_calls(db, repo.list_runs(db)[0].id)
    assert call.tool == "squad_as_of" and call.row_count == out["row_count"]


@pytest.mark.parametrize("as_of", ["2015-07-01", "2031-01-01", "not-a-date"])
async def test_squad_as_of_bad_date_refused(served, as_of):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("squad_as_of", {"club_id": 131, "as_of": as_of})
    assert r.is_error and "Traceback" not in r.content[0].text


async def test_budget_curve_real_slice(served):
    server, _, path = served
    async with Client(server) as client:
        r = await client.call_tool("budget_curve", {"spec": SPEC})
        solved = _payload(await client.call_tool("solve_spec", {"spec": SPEC}))
    out = _payload(r)
    assert not r.is_error and out["row_count"] == len(out["data"]) >= 9
    assert out["citations"] == solved["citations"] and out["citations"]  # the same as solve_spec
    assert [p for p in out["data"] if p["asked"]][0]["budget_eur"] == 3_000_000
    json.dumps(out, allow_nan=False)
    db = connect(path)
    assert [c.tool for c in repo.list_tool_calls(db, repo.list_runs(db)[0].id)] == ["budget_curve", "solve_spec"]


async def test_budget_curve_malformed_spec_is_plain_error(served):
    server, _, _ = served
    async with Client(server) as client:
        r = await client.call_tool("budget_curve", {"spec": {"problem_type": "nonsense"}})
    assert r.is_error and "Traceback" not in r.content[0].text


# ---- review B-I2: dates are checked against the active snapshot, as the panel does

def test_mcp_checks_dates_against_the_active_snapshot(monkeypatch):
    import dataclasses

    from backend.agent.validator import load_vocab
    from backend.mcp_server import server
    from backend.tools import registry

    pinned = load_vocab()
    later = pinned.data_end.replace(year=pinned.data_end.year + 1)
    monkeypatch.setattr(registry, "vocab", lambda: dataclasses.replace(pinned, data_end=later))
    assert server._check_range(later) == later
