"""The follow-up loop (`backend/agent/followup.py`). The model is a fake client that returns scripted tool_use
blocks; the data, the value model and the solver are real (a stored run built with a fake parse)."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

from backend.agent import followup as fu
from backend.agent.cost import Usage, cost_usd
from backend.agent.orchestrator import _override, resolve_run, run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

AS_OF = date(2022, 7, 1)
QUERY = "we need a left back under 3M EUR who fits LaLiga"
MODEL = fu.followup_model()


def spec_for(as_of: date, **c) -> Spec:
    cons = {"budget_eur": 3_000_000, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1"} | c
    return Spec(problem_type="sign_one", as_of=as_of, constraints=Constraints(**cons), status="ok", source_text=QUERY)


def fake_parse(text, as_of, memory):
    return spec_for(as_of), Usage(MODEL, input_tokens=10, output_tokens=5)


def no_explain(spec, payload):
    return "Explained.", Usage(MODEL, input_tokens=10, output_tokens=5)


@pytest.fixture(scope="module", autouse=True)
def no_real_backtest_report(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "BACKTEST_JSON", tmp_path_factory.mktemp("reports") / "backtest.json")
        yield


@pytest.fixture(scope="module")
def parent(tmp_path_factory):
    con = connect(tmp_path_factory.mktemp("state") / "app.db")
    res = run_request(QUERY, AS_OF, parse=fake_parse, explain=no_explain, db=con)
    assert res.status == "ok" and res.solution.picks, res.error
    yield con, res
    con.close()


# ---------------------------------------------------------------- the fake client


def block_text(text):
    return SimpleNamespace(type="text", text=text)


def block_tool(name, inp, tid="tu_1"):
    return SimpleNamespace(type="tool_use", id=tid, name=name, input=inp)


def response(blocks, stop="end_turn", **usage):
    u = SimpleNamespace(input_tokens=usage.get("i", 100), output_tokens=usage.get("o", 20),
                        cache_read_input_tokens=usage.get("cr", 0), cache_creation_input_tokens=usage.get("cw", 0))
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=u, stop_details=None)


class FakeClient:
    """Each script item is a response or a callable(messages) -> response. Records every request."""

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[dict] = []
        self.messages = self

    def create(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        item = self.script.pop(0)
        return item(kw["messages"]) if callable(item) else item


def last_tool_result(messages) -> dict:
    content = messages[-1]["content"]
    return json.loads(content[-1]["content"])


# ---------------------------------------------------------------- the loop


def test_compare_then_grounded_answer(parent):
    con, run = parent
    pick = run.solution.picks[0].name
    runner = run.solution.runner_up.name

    def answer(messages):
        out = last_tool_result(messages)
        a, b = out["players"][0], out["players"][1]
        return response([block_text(
            f"{a['name']} costs EUR {a['price_eur']:,} against EUR {b['price_eur']:,} for {b['name']}; the solver "
            f"scores them EUR {a['score_terms']['solver_score_eur']:,} and EUR {b['score_terms']['solver_score_eur']:,}.")])

    client = FakeClient([response([block_tool("compare_players", {"players": [pick, runner]})], stop="tool_use"), answer])
    res = fu.answer_followup(run.run_id, f"compare {pick} with {runner}", db=con, client=client)
    assert res.status == "ok", res.error
    assert res.tools_used == ["compare_players"]
    assert pick in res.answer and res.reader == "claude"
    # the tools, the system prompt (cached) and the run context went to the model
    req = client.requests[0]
    assert [t["name"] for t in req["tools"]] == list(fu.TOOL_NAMES)
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert '"run_id": %d' % run.run_id in req["messages"][0]["content"]
    # the tool_result went back in one user message, and the assistant turn was kept whole
    second = client.requests[1]["messages"]
    assert second[1]["role"] == "assistant" and second[2]["content"][0]["type"] == "tool_result"
    # stored: its own run, linked, with the tool calls and the cost of both model requests
    f = repo.get_followup(con, res.followup_id)
    assert f.parent_run_id == run.run_id and f.run_id == res.run_id and f.status == "ok" and f.answer == res.answer
    assert [s["name"] for s in f.steps] == ["compare_players"] and "output" not in f.steps[0]
    calls = [c.tool for c in repo.list_tool_calls(con, res.run_id)]
    assert calls[0] == "followup" and calls.count("followup_model") == 2
    assert {"query_players", "estimate_value", "compare_players"} <= set(calls)
    r = repo.get_run(con, res.run_id)
    assert r.trigger == "user" and r.status == "ok" and r.spec_id is None
    assert r.cost_usd == pytest.approx(2 * cost_usd(Usage(MODEL, 100, 20)))
    assert res.cost_usd == pytest.approx(r.cost_usd)
    assert repo.list_followups(con, run.run_id)[-1].id == res.followup_id


def test_compare_gives_gaps_and_highest(parent):
    con, run = parent
    ctx = fu._Context(con, run.run_id, None)
    try:
        out = fu._tool_compare_players(ctx, {"players": [run.solution.picks[0].name, run.solution.runner_up.name]})
    finally:
        ctx.close()
    figures = {e["figure"]: e for e in out.data["by_figure"]}
    assert {"price_eur", "expected_value_24m_eur", "p_fit", "solver_score_eur"} <= set(figures)
    pick = out.data["players"][0]
    assert pick["is_pick"] and figures["solver_score_eur"]["highest"] == pick["name"]
    assert figures["price_eur"]["gap_eur"] == abs(out.data["players"][0]["price_eur"] - out.data["players"][1]["price_eur"])
    assert "p_gap" in figures["p_fit"]


def test_ungrounded_answer_gets_one_rewrite_then_fails(parent):
    con, run = parent
    bad = response([block_text("He would be worth EUR 99,123,456 in two years.")])
    client = FakeClient([bad, bad])
    res = fu.answer_followup(run.run_id, "is he worth it", db=con, client=client)
    assert res.status == "error" and res.answer is None
    assert "99,123,456" in res.error and "not shown" in res.error
    assert "These numbers are not in any tool result" in client.requests[1]["messages"][-1]["content"]
    assert repo.get_run(con, res.run_id).status == "error"
    assert repo.get_followup(con, res.followup_id).status == "error"


def test_rewrite_that_is_grounded_passes(parent):
    con, run = parent
    p = run.solution.picks[0]
    good = response([block_text(f"{p.name} is priced at EUR {round(p.price_eur):,}.")])
    client = FakeClient([response([block_text("He is worth EUR 99,123,456.")]), good])
    res = fu.answer_followup(run.run_id, "what does he cost", db=con, client=client)
    assert res.status == "ok" and res.answer.startswith(p.name)


def test_step_limit_stops_without_running_the_last_tool(parent):
    con, run = parent
    ask = response([block_tool("budget_curve", {})], stop="tool_use")
    client = FakeClient([ask, ask])
    res = fu.answer_followup(run.run_id, "what would more money buy", db=con, client=client, max_steps=2)
    assert res.status == "step_limit" and res.answer is None
    assert res.tools_used == ["budget_curve"]  # the second request's tool call is not run
    assert len(client.requests) == 2


def test_refusal(parent):
    con, run = parent
    r = response([], stop="refusal")
    r.stop_details = SimpleNamespace(category="cyber")
    res = fu.answer_followup(run.run_id, "anything", db=con, client=FakeClient([r]))
    assert res.status == "refused" and "declined" in res.error and "cyber" in res.error


def test_tool_error_goes_back_as_is_error(parent):
    con, run = parent
    client = FakeClient([
        response([block_tool("why_not", {"player": "Zzyzx Qwertyuiop"})], stop="tool_use"),
        response([block_text("No player by that name is in the data before the decision date.")]),
    ])
    res = fu.answer_followup(run.run_id, "why not Zzyzx", db=con, client=client)
    assert res.status == "ok"
    tr = client.requests[1]["messages"][-1]["content"][0]
    assert tr["is_error"] is True and "No player matching" in tr["content"]
    assert res.steps[0].ok is False


def test_out_of_scope_question_needs_no_tool(parent):
    con, run = parent
    client = FakeClient([response([block_text("Wages and contracts are not in this data, so I cannot say.")])])
    res = fu.answer_followup(run.run_id, "what are his wages", db=con, client=client)
    assert res.status == "ok" and res.steps == []


def test_missing_and_unsolved_runs(parent, tmp_path):
    con, run = parent
    with pytest.raises(KeyError):
        fu.answer_followup(999_999, "why not him", db=con, client=FakeClient([]))
    with pytest.raises(fu.FollowupError):
        fu.answer_followup(run.run_id, "   ", db=con, client=FakeClient([]))
    with pytest.raises(fu.FollowupError):
        fu.answer_followup(run.run_id, "x" * (fu.MAX_QUESTION_CHARS + 1), db=con, client=FakeClient([]))
    db = connect(tmp_path / "q.db")
    asked = run_request("a left back", AS_OF, db=db, explain=no_explain,
                        parse=lambda t, a, m: (spec_for(a, budget_eur=0), None))
    assert asked.status != "ok"
    n = len(repo.list_runs(db))
    with pytest.raises(fu.FollowupError):
        fu.answer_followup(asked.run_id, "why not him", db=db, client=FakeClient([]))
    assert len(repo.list_runs(db)) == n  # nothing written
    db.close()


# ---------------------------------------------------------------- the tools


def test_resolve_with_stores_a_linked_run_and_leaves_the_parent(parent):
    con, run = parent
    before = repo.latest_solution_for_spec(con, repo.get_run(con, run.run_id).spec_id)

    def answer(messages):
        out = last_tool_result(messages)
        return response([block_text(f"At a budget of EUR {out['budget_eur']:,} the pick is {out['picks'][0]['name']} "
                                    f"(run {out['run_id']}).")])

    client = FakeClient([response([block_tool("resolve_with", {"budget_eur": 6_000_000})], stop="tool_use"), answer])
    res = fu.answer_followup(run.run_id, "what if the budget is 6M", db=con, client=client)
    assert res.status == "ok", res.error
    new = res.steps[0].run_id
    assert new and new != run.run_id and str(new) in res.answer
    nr = repo.get_run(con, new)
    sol = repo.latest_solution_for_spec(con, nr.spec_id)
    assert sol.payload["source_run_id"] == run.run_id and sol.payload["overrides"] == {"budget_eur": 6_000_000}
    assert repo.get_spec(con, nr.spec_id).constraints.budget_eur == 6_000_000
    assert any(a.startswith("Budget set to EUR 6,000,000 (was EUR 3,000,000)") for a in repo.get_spec(con, nr.spec_id).assumptions)
    after = repo.latest_solution_for_spec(con, repo.get_run(con, run.run_id).spec_id)
    assert after.solution == before.solution  # the stored run is not changed
    logged = [c for c in repo.list_tool_calls(con, res.run_id) if c.tool == "resolve_with"][0]
    assert logged.args["new_run_id"] == new


def test_resolve_run_takes_budget_league_and_weights(parent):
    con, run = parent
    res = resolve_run(run.run_id, {"lam": 1.0, "kappa": 0.5}, db=con)
    assert res.status == "ok" and res.spec.weights.lam == 1.0 and res.spec.weights.kappa == 0.5
    assert any(a.startswith("Weights set to lam 1, kappa 0.5, theta 0 (was lam 0.5, kappa 0, theta 0)")
               for a in res.spec.assumptions)
    again = resolve_run(res.run_id, {"lam": 0.0}, db=con)
    assert sum(a.startswith("Weights set to ") for a in again.spec.assumptions) == 1  # a chain keeps one note
    gb = resolve_run(run.run_id, {"target_league": "GB1"}, db=con)
    assert gb.spec.constraints.target_league == "GB1"
    assert _override({"budget_eur": 5_000_000}) == {"budget_eur": 5_000_000}
    assert _override({"theta": 1}) == {"theta": 1.0}
    for bad in ({"budget_eur": 5}, {"budget_eur": True}, {"budget_eur": 5.5e6}, {"target_league": "XX9"},
                {"target_league": None}, {"lam": -1}, {"kappa": True}, {"theta": 1.5}, {"price_left": True}):
        with pytest.raises(ValueError):
            _override(bad)


def test_why_not_budget_blocked_eligible_and_out_of_pool(parent):
    con, run = parent
    ctx = fu._Context(con, run.run_id, None)
    try:
        df = ctx.pool.df
        pick = run.solution.picks[0]
        # the most expensive Left-Back with a higher score than the pick is kept out by the budget
        coef = ctx.pool.df.apply(lambda r: ctx.terms(r)["solver_score_eur"], axis=1)
        over = df[(df["price_eur"] > 3_000_000) & (coef > pick.objective_contrib)].iloc[0]
        out = fu._tool_why_not(ctx, {"player": str(int(over["player_id"]))}).data
        assert out["in_pool"] and out["kept_out_by"][0]["filter"] == "budget"
        assert out["kept_out_by"][0]["over_by_eur"] > 0
        # the runner-up is eligible: a gap to the pick by term, and the budget curve
        ru = fu._tool_why_not(ctx, {"player": run.solution.runner_up.name}).data
        assert ru["in_pool"] and "kept_out_by" not in ru
        terms = {t["term"]: t for t in ru["compared_with_pick"]["terms"]}
        assert terms["solver_score_eur"]["favours"] == pick.name and terms["solver_score_eur"]["gap_eur"] >= 0
        assert ru["budget_curve"]["grid_from_eur"] < 3_000_000 < ru["budget_curve"]["grid_to_eur"]
        # the pick himself
        assert fu._tool_why_not(ctx, {"player": pick.name}).data["player"]["is_pick"]
        # a centre-forward is out by position
        cf = ctx.cur.execute("select player_id from players where sub_position = 'Centre-Forward' limit 1").fetchone()[0]
        pos = fu._tool_why_not(ctx, {"player": str(cf)}).data
        assert not pos["in_pool"] and pos["excluded_by"][0]["filter"] == "position"
    finally:
        ctx.close()


def test_ambiguous_name_returns_candidates(parent):
    con, run = parent
    ctx = fu._Context(con, run.run_id, None)
    try:
        from collections import Counter

        from backend.data.ea import name_tokens

        counts = Counter(t for n in ctx.pool.df["name"] for t in name_tokens(n))
        common = next(t for t, k in counts.most_common() if k >= 2)  # a token two pool players share
        out = fu._tool_why_not(ctx, {"player": common}).data
    finally:
        ctx.close()
    assert out["ambiguous"] and len(out["candidates"]) >= 2
    assert sum(c["in_this_pool"] for c in out["candidates"]) >= 2  # every in-pool match is listed
    assert all({"name", "player_id", "position"} <= set(c) for c in out["candidates"])


def test_history_curve_and_backtest(parent):
    con, run = parent
    ctx = fu._Context(con, run.run_id, None)
    try:
        h = fu._tool_player_history(ctx, {"player": run.solution.picks[0].name}).data
        assert h["name"] == run.solution.picks[0].name and h["seasons"] and h["valuations"]
        assert all(v["date"] < AS_OF.isoformat() for v in h["valuations"])
        c = fu._tool_budget_curve(ctx, {}).data
        assert any(p["asked"] for p in c["points"]) and c["asked_budget_eur"] == 3_000_000
        b = fu._tool_backtest_evidence(ctx, {}).data
        assert b["available"] is False and b["reason"]
    finally:
        ctx.close()


# ---------------------------------------------------------------- without a key


@pytest.mark.parametrize("q,tool,inp", [
    ("what if the budget is 5M", "resolve_with", {"budget_eur": 5_000_000}),
    ("And with EUR 8 million?", "resolve_with", {"budget_eur": 8_000_000}),
    ("compare him with Elmali", "compare_players", {"players": ["Oleg Reabciuk", "Elmali"]}),
    ("Reabciuk vs Elmali", "compare_players", {"players": ["Reabciuk", "Elmali"]}),
    ("why not Locko?", "why_not", {"player": "Locko"}),
    ("Why didn't you pick Mauro Júnior instead?", "why_not", {"player": "Mauro Júnior"}),
    ("how did he do last season", None, {}),
])  # fmt: skip
def test_route_offline(parent, q, tool, inp):
    con, run = parent
    ctx = fu._Context(con, run.run_id, None)
    try:
        assert fu.route_offline(q, ctx) == (tool, inp)
    finally:
        ctx.close()


def test_offline_answer_is_one_tool_figures_only(parent, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    con, run = parent
    res = fu.answer_followup(run.run_id, f"why not {run.solution.runner_up.name}", db=con)
    assert res.reader == "offline" and res.status == "ok", res.error
    assert res.tools_used == ["why_not"] and res.cost_usd == 0
    assert run.solution.runner_up.name in res.answer
    assert repo.get_followup(con, res.followup_id).reader == "offline"
    assert [c.tool for c in repo.list_tool_calls(con, res.run_id)][0] == "followup"
    other = fu.answer_followup(run.run_id, "what are his wages", db=con)
    assert other.status == "ok" and other.answer == fu.OFFLINE_HANDLES and other.steps == []
    budget = fu.answer_followup(run.run_id, "what if the budget is 5M", db=con)
    assert budget.status == "ok", budget.error
    assert budget.steps[0].run_id and "EUR 5,000,000" in budget.answer
    # the compare summary quotes the 80% value range, a figure the tool returns (value_range_coverage_pct)
    pick, ru = run.solution.picks[0].name, run.solution.runner_up.name
    cmp_ = fu.answer_followup(run.run_id, f"compare {pick} with {ru}", db=con)
    assert cmp_.status == "ok", cmp_.error
    assert cmp_.tools_used == ["compare_players"] and pick in cmp_.answer and ru in cmp_.answer
    assert "80% range" in cmp_.answer


# ---------------------------------------------------------------- storage


def test_followups_table_is_added_to_an_existing_state_db(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.executescript("CREATE TABLE runs (id INTEGER PRIMARY KEY, trigger TEXT NOT NULL, status TEXT NOT NULL "
                      "DEFAULT 'running', error TEXT); INSERT INTO runs(trigger) VALUES ('user');")
    raw.commit()
    raw.close()
    con = connect(path)
    tables = {r[0] for r in con.execute("select name from sqlite_master where type = 'table'")}
    assert "followups" in tables
    assert con.execute("select count(*) from runs").fetchone()[0] == 1  # existing rows untouched
    con.close()


def test_sweep_marks_interrupted_followups(tmp_path):
    con = connect(tmp_path / "s.db")
    rid = repo.insert_run(con, "user")
    fid = repo.insert_followup(con, rid, rid, "why not him", "claude")
    repo.sweep_running(con)
    f = repo.get_followup(con, fid)
    assert f.status == "error" and f.error == repo.INTERRUPTED
    con.close()
