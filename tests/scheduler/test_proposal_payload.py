"""One `shortlist_to_club` payload builder for the ask, the MCP server and the watch replay.

Real football data and models; the LLM is faked by injected parse/explain callables. A watch is forced to
re-propose by giving it a hash no solve can produce, so no clock advance is needed.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.app import create_app
from backend.api import context as cx
from backend.approvals import approvals
from backend.approvals.payload import SHARED_KEYS, eur
from backend.mcp_server.server import _propose
from backend.scheduler import replay
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
USAGE = Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)
ONE = "we need a left back under 3M EUR who fits LaLiga"
SQUAD = "Fill a centre-back and a striker with 8M EUR, nobody over 27"


def parse(text, as_of, mem):
    if text == ONE:
        c = Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1")
        return Spec(problem_type="sign_one", as_of=as_of, constraints=c, status="ok", source_text=text), USAGE
    c = Constraints(budget_eur=8_000_000, slots=[PositionSlot(position="Centre-Back"), PositionSlot(position="Centre-Forward")],
                    age_max=27, target_league="ES1")  # fmt: skip
    return Spec(problem_type="squad_fill", as_of=as_of, constraints=c, source_text=text,
                assumptions=["'Nobody over 27' read as age 27 or younger on the as-of date."]), USAGE  # fmt: skip


def explain(spec, payload):
    return ", ".join(p["name"] for p in payload["picks"]) + " is the answer.", USAGE


def replay_proposal(con, query: str) -> tuple[repo.ProposalRow, object]:
    """Solve `query`, watch it, force a re-solve that proposes, and return that proposal and the re-solve result."""
    res = run_request(query, AS_OF, parse=parse, explain=explain, db=con)
    assert res.status == "ok" and res.solution.status == "optimal", res.error
    wid = replay.add_watch(repo.get_run(con, res.run_id).spec_id, db=con)
    repo.set_watch_hash(con, wid, "forced-change")
    w = next(x for x in repo.list_watches(con) if x.id == wid)
    pid = replay.resolve_watch(w, AS_OF, "schedule", db=con, explain=explain, why="as a check")
    assert pid is not None
    return repo.get_proposal(con, pid), res


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "app.db")
    yield con
    con.close()


def queue_page(db_path) -> str:
    """The Queue page (drafts and the Watches list) rendered by the panel on this database."""
    app = create_app(db_path, outbox_dir=db_path.parent / "outbox", warm=False, scheduler=False)
    with TestClient(app, base_url="http://localhost", headers={"Origin": "http://localhost"}) as client:
        r = client.get("/queue")
    assert r.status_code == 200, r.text[:500]
    return r.text


@pytest.mark.parametrize("query", [ONE, SQUAD], ids=["sign_one", "squad_fill"])
def test_three_callers_build_the_same_payload(db, tmp_path, query):
    """The replay's draft, the ask's draft and the MCP draft for one stored run agree on every shared key."""
    from_replay, _ = replay_proposal(db, query)
    run_id = from_replay.run_id
    from_ask = repo.get_proposal(db, cx.queue_shortlist(db, run_id, query))
    from_mcp = repo.get_proposal(db, _propose("shortlist_to_club", run_id, None, db=db).data["proposal_id"])

    def shared(p):
        return {k: p.payload.get(k) for k in SHARED_KEYS}

    assert shared(from_replay) == shared(from_ask) == shared(from_mcp)
    assert {from_replay.kind, from_ask.kind, from_mcp.kind} == {"shortlist_to_club"}
    assert (from_replay.payload["source"], from_ask.payload["source"], from_mcp.payload["source"]) == ("watch", "ask", "mcp")
    srow = repo.latest_solution_for_spec(db, repo.get_run(db, run_id).spec_id)
    assert shared(from_ask)["solution_id"] == srow.id and shared(from_ask)["picks"][0]["citations"]
    page = queue_page(tmp_path / "app.db")  # all three drafts render, under StrictUndefined
    for p in srow.solution.picks:
        assert p.name in page
    if query == SQUAD:
        assert "Total" in page and "<dt>Price</dt>" not in page
        assert "Centre-Back, Centre-Forward" in page  # the Watches list position text


def test_replay_squad_proposal_shows_every_price_and_the_total(db):
    p, _ = replay_proposal(db, SQUAD)
    run = repo.get_run(db, p.run_id)
    picks = repo.latest_solution_for_spec(db, run.spec_id).solution.picks
    assert len(picks) == 2
    pl = p.payload
    prices = [round(x.price_eur) for x in picks]
    assert [x["price_eur"] for x in pl["picks"]] == prices
    assert pl["total_price_eur"] == sum(prices)
    assert pl["player_ids"] == [int(x.player_id) for x in picks]
    assert "price_eur" not in pl and "player_id" not in pl and "p_beat_pool" not in pl  # no top pick standing in for the squad
    assert pl["watch_id"] and pl["previous_pick"] and pl["trigger"] == "schedule"
    md = approvals.outbox_markdown(p, approvals.effective_payload(db, p))  # the file an approval writes
    for x, price in zip(picks, prices):
        assert f"{x.name} {eur(price)}" in md
    assert f"total {eur(sum(prices))}" in md
