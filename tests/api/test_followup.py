"""The follow-up box on the Ask answer: POST /runs/{run_id}/followup and GET /runs/{run_id}/followup render
partials/followup.html. The model is a fake client (`followup.make_client` is patched); data, value model and
solver are real. With no key and no patched client the offline reader answers."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent import followup as fu
from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.app import create_app
from backend.store import repo
from backend.store.db import connect
from tests.agent.test_followup import FakeClient, block_text, block_tool, last_tool_result, response

AS_OF = date(2022, 7, 1)
QUERY = "We need a left back under 3M EUR who fits LaLiga"
MODEL = "claude-opus-5-5"
HX = {"HX-Request": "true"}
ORIGIN = "http://localhost"
REPORT = Path(__file__).parent / "fixtures" / "backtest.json"


def fake_parse(text, as_of, mem):
    spec = Spec(problem_type="sign_one", as_of=as_of, source_text=QUERY,
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")],
                                        target_league="ES1"))  # fmt: skip
    return spec, Usage(MODEL, input_tokens=10, output_tokens=5)


def fake_explain(spec, payload):
    return "Explained.", Usage(MODEL, input_tokens=10, output_tokens=5)


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")
    monkeypatch.setattr(fu, "make_client", None)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    from backend.api import progress

    tmp = tmp_path_factory.mktemp("fu-api")
    db_path = tmp / "app.db"
    app = create_app(db_path, parse=fake_parse, explain=fake_explain, outbox_dir=tmp / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
            progress.jobs_for(app).mode = "inline"
            r = client.post("/ask", data={"query": QUERY}, headers=HX)
            m = re.search(r'hx-get="(/ask/job/[^"]+)"', r.text)
            ask = client.get(m.group(1), headers=HX)
            con = connect(db_path)
            run = repo.list_runs(con)[0]
            sol = repo.latest_solution_for_spec(con, run.spec_id).solution
            yield {"client": client, "con": con, "ask": ask, "run": run, "sol": sol}
            con.close()


def test_the_answer_offers_the_follow_up_box(env):
    html, run = env["ask"].text, env["run"]
    assert 'id="followup"' in html
    assert f'hx-post="/runs/{run.id}/followup"' in html and 'name="question"' in html
    assert f'maxlength="{fu.MAX_QUESTION_CHARS}"' in html


def test_follow_up_answer_lists_its_tool_calls_and_cost(env, monkeypatch):
    client, con, run, sol = env["client"], env["con"], env["run"], env["sol"]
    pick, runner = sol.picks[0].name, sol.runner_up.name

    def answer(messages):
        a = last_tool_result(messages)["players"][0]
        return response([block_text(f"{a['name']} costs EUR {a['price_eur']:,}.")])

    fake = FakeClient([response([block_tool("compare_players", {"players": [pick, runner]})], stop="tool_use"), answer])
    monkeypatch.setattr(fu, "make_client", lambda: fake)
    r = client.post(f"/runs/{run.id}/followup", data={"question": f"compare {pick} with {runner}"}, headers=HX)
    assert r.status_code == 200, r.text[:400]
    html = r.text
    assert html.lstrip().startswith("<section") and 'id="followup"' in html and "<html" not in html
    assert "Claude picks the tools" in html and "No Claude key is set" not in html
    f = repo.list_followups(con, run.id)[-1]
    assert f.status == "ok"
    assert pick in html and f"compare {pick} with {runner}" in html
    # the chat bubble shows no trace footer; the tool call and the cost are stored on the follow-up's run (Activity)
    assert "How this was answered" not in html and 'class="fu-how"' not in html
    assert "compare_players" in [c.tool for c in repo.list_tool_calls(con, f.run_id)]
    cost = repo.get_run(con, f.run_id).cost_usd
    assert cost > 0 and f"${cost:.4f}" not in html
    assert f'href="/runs/{f.run_id}"' not in html  # no link in the bubble; the follow-up's own run is in Activity
    assert client.get(f"/runs/{f.run_id}").status_code == 200
    # the Runs detail page shows the follow-up's tool calls like any run
    page = client.get(f"/runs/{f.run_id}")
    assert page.status_code == 200 and "compare_players" in page.text and "followup_model" in page.text
    # and the Runs list, where the follow-up (no Spec) is now the newest run
    assert repo.list_runs(con)[0].id >= f.run_id
    assert client.get("/runs").status_code == 200
    assert client.get(f"/runs?run_id={f.run_id}").status_code == 200


def test_resolve_with_links_to_its_new_run(env, monkeypatch):
    client, con, run = env["client"], env["con"], env["run"]

    def answer(messages):
        out = last_tool_result(messages)
        return response([block_text(f"At EUR {out['budget_eur']:,} the solver picks {out['picks'][0]['name']}.")])

    fake = FakeClient([response([block_tool("resolve_with", {"budget_eur": 6_000_000})], stop="tool_use"), answer])
    monkeypatch.setattr(fu, "make_client", lambda: fake)
    r = client.post(f"/runs/{run.id}/followup", data={"question": "what if the budget is 6M"}, headers=HX)
    assert r.status_code == 200
    step = repo.list_followups(con, run.id)[-1].steps[0]
    assert step["name"] == "resolve_with" and step["run_id"]
    assert f'"/?run_id={step["run_id"]}"' in r.text  # the bubble's "Use" button (or "Open R-xxxx") opens the re-solve


def test_ungrounded_answer_shows_the_reason_not_the_text(env, monkeypatch):
    client, run = env["client"], env["run"]
    bad = response([block_text("He is worth EUR 99,123,456.")])
    monkeypatch.setattr(fu, "make_client", lambda: FakeClient([bad, bad]))
    r = client.post(f"/runs/{run.id}/followup", data={"question": "what is he worth"}, headers=HX)
    assert r.status_code == 200
    assert "He is worth EUR 99,123,456" not in r.text and "so it is not shown" in r.text
    assert "fu-failed" in r.text and "The tool results are on this run in Activity." in r.text


def test_offline_reader_answers_without_a_key(env):
    client, con, run, sol = env["client"], env["con"], env["run"], env["sol"]
    r = client.post(f"/runs/{run.id}/followup", data={"question": f"why not {sol.runner_up.name}?"}, headers=HX)
    assert r.status_code == 200
    f = repo.list_followups(con, run.id)[-1]
    assert f.reader == "offline" and [s["name"] for s in f.steps] == ["why_not"]
    assert "why_not" in [c.tool for c in repo.list_tool_calls(con, f.run_id)]  # the trace lives on the run (Activity)
    assert "No Claude key is set" in r.text and "Billed" not in r.text and "Claude picks the tools" not in r.text


def test_earlier_follow_ups_come_back_with_the_page(env):
    client, con, run = env["client"], env["con"], env["run"]
    stored = repo.list_followups(con, run.id)
    assert stored
    r = client.get(f"/runs/{run.id}/followup", headers=HX)
    assert r.status_code == 200
    for f in stored:
        assert f.question in r.text


def test_bad_question_and_unknown_run(env):
    client, con, run = env["client"], env["con"], env["run"]
    n = len(repo.list_followups(con, run.id))
    r = client.post(f"/runs/{run.id}/followup", data={"question": "   "}, headers=HX)
    assert r.status_code == 200 and "Type a follow-up question." in r.text
    r = client.post(f"/runs/{run.id}/followup", data={"question": "x" * (fu.MAX_QUESTION_CHARS + 1)}, headers=HX)
    assert r.status_code == 200 and str(fu.MAX_QUESTION_CHARS) in r.text
    assert len(repo.list_followups(con, run.id)) == n  # nothing stored
    assert client.post("/runs/999999/followup", data={"question": "why not him"}, headers=HX).status_code == 404
    assert client.get("/runs/999999/followup", headers=HX).status_code == 404
