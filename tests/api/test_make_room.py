"""POST /runs/{id}/resolve with a squad_places_free override (the "make room" rule). The LLM is faked; data,
models and solver are real. The club profile is the demo club, Real Betis (club 150, LaLiga), on 2022-07-01."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent import memory
from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import progress
from backend.api.app import create_app
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
HX = {"HX-Request": "true"}
ORIGIN = "http://localhost"
REPORT = Path(__file__).parent / "fixtures" / "backtest.json"
QUERY = "We need a left-back aged 23 or younger, budget 15 million euros, our squad is full"


def full_squad_parse(text, as_of, mem):
    spec = Spec(
        problem_type="sign_one",
        as_of=as_of,
        constraints=Constraints(budget_eur=15_000_000, slots=[PositionSlot(position="Left-Back")], age_max=23,
                                squad_places_free=0),  # fmt: skip
        source_text=text,
    )
    return spec, Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)


def no_explain(spec, payload):
    raise AssertionError("these tests never write an explanation")


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("make-room")
    db_path = tmp / "app.db"
    app = create_app(db_path, parse=full_squad_parse, explain=no_explain, outbox_dir=tmp / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            con = connect(db_path)
            memory.use_demo_club(db=con)
            assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
            progress.jobs_for(app).mode = "inline"  # POST /ask runs the job before it returns its progress partial
            ask = client.post("/ask", data={"query": QUERY}, headers=HX)
            assert ask.status_code == 200
            assert client.get(f"/ask/job/{ask.headers['X-Job-Id']}", headers=HX).status_code == 200
            run = repo.list_runs(con)[0]
            yield {"client": client, "con": con, "run": run}
            con.close()


def solved(con, run_id: int):
    run = repo.get_run(con, run_id)
    return repo.get_spec(con, run.spec_id), repo.latest_solution_for_spec(con, run.spec_id)


def test_the_ask_makes_room_with_one_departure(env):
    spec, row = solved(env["con"], env["run"].id)
    assert spec.constraints.squad_places_free == 0 and spec.constraints.club_id == 150
    assert row.solution.status == "optimal" and len(row.solution.outgoing) == 1
    assert row.payload["view"]["squad"]["outgoing"][0]["name"] == row.solution.outgoing[0].name
    assert row.payload["solution_json"]["squad"]["outgoing"][0]["mode"] in {"sell", "loan"}


def test_resolve_with_free_places_drops_the_departure(env):
    client, con, run = env["client"], env["con"], env["run"]
    r = client.post(f"/runs/{run.id}/resolve", data={"squad_places_free": "1"}, headers=HX)
    assert r.status_code == 200, r.text[:500]
    new = repo.list_runs(con)[0]
    spec, row = solved(con, new.id)
    assert spec.constraints.squad_places_free == 1 and spec.constraints.club_id == 150
    assert row.solution.status == "optimal" and row.solution.outgoing == []
    assert row.payload["overrides"] == {"squad_places_free": 1}
    assert any(a.startswith("Squad places set to 1 free registration place (was 0 free registration places)")
               for a in spec.assumptions)  # fmt: skip
    assert repo.get_run(con, new.id).cost_usd in (0, 0.0, None)  # no model call


def test_cap_only_post_keeps_the_squad_rule(env):
    client, con, run = env["client"], env["con"], env["run"]
    assert client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "1"}, headers=HX).status_code == 200
    spec, row = solved(con, repo.list_runs(con)[0].id)
    assert spec.constraints.max_non_eu == 1 and spec.constraints.squad_places_free == 0
    assert len(row.solution.outgoing) == 1
    # both at once; an empty cap beside a squad value leaves the cap alone
    assert client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "", "squad_places_free": "2"}, headers=HX).status_code == 200
    spec, _ = solved(con, repo.list_runs(con)[0].id)
    assert spec.constraints.max_non_eu is None and spec.constraints.squad_places_free == 2  # the source run had no cap
    assert client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "2", "squad_places_free": "1"}, headers=HX).status_code == 200
    spec, _ = solved(con, repo.list_runs(con)[0].id)
    assert (spec.constraints.max_non_eu, spec.constraints.squad_places_free) == (2, 1)


def test_off_switches_the_rule_off(env):
    client, con, run = env["client"], env["con"], env["run"]
    assert client.post(f"/runs/{run.id}/resolve", data={"squad_places_free": "off"}, headers=HX).status_code == 200
    spec, row = solved(con, repo.list_runs(con)[0].id)
    assert spec.constraints.squad_places_free is None
    assert row.solution.outgoing == [] and "squad" not in row.payload["view"]
    assert "squad" not in row.payload["solution_json"]


def test_resolve_refuses_bad_squad_places(env):
    client, con, run = env["client"], env["con"], env["run"]
    before = len(repo.list_runs(con))
    for bad in ("abc", "-1", "26", "1.5"):
        r = client.post(f"/runs/{run.id}/resolve", data={"squad_places_free": bad}, headers=HX)
        assert r.status_code == 400 and "Nothing changed" in r.json()["detail"], bad
    assert client.post("/runs/999999/resolve", data={"squad_places_free": "1"}, headers=HX).status_code == 404
    assert len(repo.list_runs(con)) == before
