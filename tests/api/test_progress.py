"""Live progress for POST /ask (build contract section 2). The LLM is faked; data, models and solver are real
(2022-07-01). The worker runs inline (deterministic) or in its own thread gated by an Event; no test sleeps."""

from __future__ import annotations

import re
import threading
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import progress
from backend.api.app import create_app
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
QUERY = "We need a left back under 3M EUR who fits LaLiga"
HX = {"HX-Request": "true"}
ORIGIN = "http://localhost"
REPORT = Path(__file__).parent / "fixtures" / "backtest.json"
GATE = {"event": None}  # set to a threading.Event to hold the fake parse until the test releases it


def fake_parse(text, as_of, mem):
    gate = GATE["event"]
    if gate is not None:
        assert gate.wait(30), "the test never released the parse"
    spec = Spec(problem_type="sign_one", as_of=as_of, source_text=text,
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")],
                                        target_league="ES1"))  # fmt: skip
    return spec, Usage("claude-opus-5-5", input_tokens=100, output_tokens=20)


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture
def env(tmp_path):
    db_path = tmp_path / "app.db"
    app = create_app(db_path, parse=fake_parse, backtest_path=REPORT, warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
        yield {"app": app, "client": client, "db_path": db_path}
    GATE["event"] = None


def job_id(html: str) -> str:
    m = re.search(r'hx-get="/ask/job/([^"]+)"', html)
    assert m, html[:500]
    return m.group(1)


def test_inline_job_returns_progress_then_the_result(env):
    client, app = env["client"], env["app"]
    progress.jobs_for(app).mode = "inline"
    r = client.post("/ask", data={"query": QUERY}, headers=HX)
    assert r.status_code == 200
    assert 'hx-trigger="every 500ms"' in r.text and 'hx-swap="outerHTML"' in r.text and 'id="result"' in r.text
    job = job_id(r.text)
    assert r.headers.get("X-Job-Id") == job
    done = client.get(f"/ask/job/{job}", headers=HX)
    assert done.status_code == 200
    con = connect(env["db_path"])
    try:
        run = repo.list_runs(con)[0]
        pick = repo.latest_solution_for_spec(con, run.spec_id).solution.picks[0].name
        assert done.headers["HX-Push-Url"] == f"/?run_id={run.id}"
        assert 'id="result"' in done.text and pick in done.text and "/ask/job/" not in done.text
        again = client.get(f"/ask/job/{job}", headers=HX)  # a second poll returns the same answer, queues nothing more
        assert again.status_code == 200 and again.headers["HX-Push-Url"] == f"/?run_id={run.id}"
        assert len(repo.list_proposals(con)) == 1
    finally:
        con.close()


def test_threaded_job_shows_live_stages(env):
    client, app = env["client"], env["app"]
    jobs = progress.jobs_for(app)
    jobs.mode = "thread"
    GATE["event"] = threading.Event()
    r = client.post("/ask", data={"query": QUERY}, headers=HX)  # returns while the parse is still held
    job = job_id(r.text)
    live = client.get(f"/ask/job/{job}", headers=HX)
    assert live.status_code == 200 and f"/ask/job/{job}" in live.text
    stages = progress.stages(jobs.get(job))
    assert [s["key"] for s in stages][:3] == ["parse_request", "query_players", "estimate_value"]
    assert stages[0]["state"] == "running" and stages[0]["ms"] is None
    assert all(s["state"] == "waiting" for s in stages[1:])
    assert all(s["label"] and "\u2014" not in s["label"] for s in stages)
    GATE["event"].set()
    assert jobs.get(job).done.wait(60)
    stages = {s["key"]: s for s in progress.stages(jobs.get(job))}
    con = connect(env["db_path"])
    try:
        run = repo.list_runs(con)[0]
        rows = {c.tool: c for c in repo.list_tool_calls(con, run.id)}
    finally:
        con.close()
    for key in ("parse_request", "query_players", "estimate_value", "solve_spec", "budget_curve", "backtest_spec"):
        assert stages[key]["state"] == "done", key
        assert stages[key]["source"] == f"tool_calls row {rows[key].id}"
        assert stages[key]["ms"] == rows[key].duration_ms
    assert stages["squad_as_of"]["state"] == "skipped"
    n_pool = rows["query_players"].row_count
    assert stages["query_players"]["detail"].startswith(f"{n_pool} left-backs in ")
    assert re.fullmatch(r"\d+ affordable, 1 pick", stages["solve_spec"]["detail"])
    assert stages["budget_curve"]["detail"] == f"{rows['budget_curve'].row_count} budgets solved"
    done = client.get(f"/ask/job/{job}", headers=HX)
    assert done.headers["HX-Push-Url"] == f"/?run_id={run.id}"


def test_unknown_and_expired_jobs_are_404(env):
    client, app = env["client"], env["app"]
    r = client.get("/ask/job/nope", headers=HX)
    assert r.status_code == 404 and "no longer" in r.json()["detail"]
    jobs = progress.jobs_for(app)
    jobs.mode = "inline"
    now = [1000.0]
    jobs.clock = lambda: now[0]
    job = job_id(client.post("/ask", data={"query": QUERY}, headers=HX).text)
    now[0] += progress.JOB_TTL_S - 1
    assert client.get(f"/ask/job/{job}", headers=HX).status_code == 200
    now[0] += 2
    assert client.get(f"/ask/job/{job}", headers=HX).status_code == 404


def test_plain_form_post_stays_blocking(env):
    r = env["client"].post("/ask", data={"query": QUERY})
    assert r.status_code == 200 and "<html" in r.text and "/ask/job/" not in r.text
    assert not progress.jobs_for(env["app"]).jobs


def test_refusals_come_before_any_job(env, monkeypatch):
    client, app = env["client"], env["app"]
    assert client.post("/ask", data={"query": "  "}, headers=HX).status_code == 400
    monkeypatch.setattr(app.state.warmer, "pending", lambda as_of: {"started": 0, "month": AS_OF})
    r = client.post("/ask", data={"query": QUERY}, headers=HX)
    assert r.status_code == 503 and "still training" in r.json()["detail"]
    assert not progress.jobs_for(app).jobs


def test_same_question_while_running_returns_the_running_job(env):
    client, app = env["client"], env["app"]
    jobs = progress.jobs_for(app)
    jobs.mode = "thread"
    GATE["event"] = threading.Event()
    try:
        first = client.post("/ask", data={"query": QUERY}, headers=HX).headers["X-Job-Id"]
        second = client.post("/ask", data={"query": QUERY}, headers=HX).headers["X-Job-Id"]
        assert first == second and len(jobs.jobs) == 1
    finally:
        GATE["event"].set()
    assert jobs.get(first).done.wait(60)
    con = connect(env["db_path"])
    try:
        assert len(repo.list_runs(con)) == 1
    finally:
        con.close()


def test_running_jobs_are_capped(env):
    client, app = env["client"], env["app"]
    jobs = progress.jobs_for(app)
    jobs.mode = "thread"
    GATE["event"] = threading.Event()
    try:
        ids = [client.post("/ask", data={"query": f"{QUERY} {i}"}, headers=HX).headers["X-Job-Id"]
               for i in range(progress.MAX_RUNNING)]
        full = client.post("/ask", data={"query": f"{QUERY} one more"}, headers=HX)
        assert full.status_code == 429 and "already running" in full.json()["detail"]
    finally:
        GATE["event"].set()
    for i in ids:
        assert jobs.get(i).done.wait(60)
    assert client.post("/ask", data={"query": f"{QUERY} after"}, headers=HX).status_code == 200


def test_a_running_job_expires_after_the_run_timeout():
    now = [0.0]
    jobs = progress.Jobs(mode="thread", clock=lambda: now[0])
    hold = threading.Event()
    job = jobs.start("q", lambda j: hold.wait(30))
    now[0] += progress.RUN_TIMEOUT_S + 1
    assert jobs.get(job.id) is None and not jobs.running()
    hold.set()


def test_a_crashed_worker_still_pushes_its_run_url(env):
    client, app = env["client"], env["app"]
    jobs = progress.jobs_for(app)
    jobs.mode = "inline"

    def crash(job):
        job.record({"event": "run", "run_id": 4242})
        raise RuntimeError("worker died")

    job = jobs.start("q", crash)
    r = client.get(f"/ask/job/{job.id}", headers=HX)
    assert r.status_code == 200 and r.headers["HX-Push-Url"] == "/?run_id=4242" and "worker died" in r.text
