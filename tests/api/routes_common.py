"""Control panel routes. The LLM is faked by injecting parse/explain (as in tests/agent/test_orchestrator.py);
data, models, solver, queue and clock are real. No test calls the Anthropic API: ANTHROPIC_API_KEY is
removed from the environment for every test, and the no-key tests use the default reader, which is then the
offline reader (backend/agent/offline_parse.py), so no client is built.

The clock is set to 2022-07-01 in a temporary state database, so the cached 2022-07-01 model bundle is
reused (a cold cache trains it once, about 90 s).

Shared by the page files tests/api/test_routes_{shell,ask,queue,runs,backtest}.py (split from the
former tests/api/test_routes.py). Not a test module itself.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.app import create_app
from backend.store import repo
from backend.store.db import connect

PDF_QUERY = "We need a left back under 3M EUR who fits LaLiga"
AS_OF = date(2022, 7, 1)
MODEL = "claude-opus-5-5"
HX = {"HX-Request": "true"}
ORIGIN = "http://localhost"


def client_for(app) -> TestClient:
    """A browser on the panel's own page: Host localhost, and Origin on every request."""
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


def post_ask(client: TestClient, data: dict):
    """POST /ask as the page does (HX-Request). The pipeline runs as a job (backend/api/progress.py): run it
    inline and return the finished poll, which is exactly what the blocking /ask returned before the job."""
    from backend.api import progress

    progress.jobs_for(client.app).mode = "inline"
    r = client.post("/ask", data=data, headers=HX)
    m = re.search(r'hx-get="(/ask/job/[^"]+)"', r.text)
    return client.get(m.group(1), headers=HX) if r.status_code == 200 and m else r
# A frozen copy of reports/backtest.json (report.windows and report.all_windows dropped: the panel reads
# neither), so a backtest rewriting the live report never changes what these tests see.
REPORT = Path(__file__).parent / "fixtures" / "backtest.json"


def pdf_spec(as_of: date) -> Spec:
    return Spec(
        problem_type="sign_one",
        as_of=as_of,
        constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"),
        assumptions=["'fits LaLiga' read as the buying club playing in LaLiga (ES1)."],
        source_text=PDF_QUERY,
    )


def fake_parse(text, as_of, mem):
    return pdf_spec(as_of), Usage(MODEL, input_tokens=1200, output_tokens=300)


def grounded_explain(spec, payload):
    p = payload["picks"][0]
    text = (
        f"{p['name']} is the pick at a proxied price of EUR {p['price_eur']:,} against a budget of "
        f"EUR {payload['budget_eur']:,}, decided as of {payload['decision_date']}."
    )
    return text, Usage(MODEL, input_tokens=2500, output_tokens=450)


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """One app on a temporary store, clock at 2022-07-01, with the PDF question asked once."""
    tmp = tmp_path_factory.mktemp("api")
    db_path = tmp / "app.db"
    app = create_app(db_path, parse=fake_parse, explain=grounded_explain, outbox_dir=tmp / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with client_for(app) as client:
            r = client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
            assert r.status_code == 200 and r.headers.get("HX-Refresh") == "true"
            ask = post_ask(client, {"query": PDF_QUERY})
            con = connect(db_path)
            run = repo.list_runs(con)[0]
            yield {"client": client, "db_path": db_path, "con": con, "ask": ask, "run": run, "tmp": tmp}
            con.close()


def pick_name(con, run) -> str:
    return repo.latest_solution_for_spec(con, run.spec_id).solution.picks[0].name


OFFLINE_LINE = "Read by the offline reader (pattern matching, no Claude key set)."


def _offline_app(tmp_path):
    """The app as a fresh clone runs it without a key: no injected parse or explain, so the defaults choose."""
    return create_app(tmp_path / "app.db", outbox_dir=tmp_path / "outbox", backtest_path=REPORT, warm=False,
                      scheduler=False)  # fmt: skip


# ---------------------------------------------------------------- the ask's proposal for a squad


def squad_parse(text, as_of, mem):
    return Spec(
        problem_type="squad_fill", as_of=as_of, source_text=text,
        constraints=Constraints(budget_eur=8_000_000, slots=[PositionSlot(position="Centre-Back"),
                                PositionSlot(position="Centre-Forward")], age_max=27, target_league="ES1"),
        assumptions=["'Nobody over 27' read as age 27 or younger on the as-of date."],
    ), Usage(MODEL, input_tokens=1300, output_tokens=320)  # fmt: skip


def squad_explain(spec, payload):
    p = payload["picks"]
    return f"{p[0]['name']} and {p[1]['name']} fill the two slots.", Usage(MODEL, input_tokens=2400, output_tokens=300)
