"""Control panel routes, Runs: the runs list, the trace and run detail.

Control panel routes. The LLM is faked by injecting parse/explain (as in tests/agent/test_orchestrator.py);
data, models, solver, queue and clock are real. No test calls the Anthropic API: ANTHROPIC_API_KEY is
removed from the environment for every test, and the no-key tests use the default reader, which is then the
offline reader (backend/agent/offline_parse.py), so no client is built.

The clock is set to 2022-07-01 in a temporary state database, so the cached 2022-07-01 model bundle is
reused (a cold cache trains it once, about 90 s).

Shared fixtures and helpers: tests/api/routes_common.py (split from the former tests/api/test_routes.py).
"""

from __future__ import annotations

import re

from backend.store import repo
from backend.store.db import connect

from tests.api.routes_common import (  # noqa: F401  (no_key and the env fixtures are used by pytest)
    AS_OF,
    HX,
    OFFLINE_LINE,
    PDF_QUERY,
    _offline_app,
    client_for,
    env,
    no_key,
    post_ask,
)


def test_runs_page_without_key(tmp_path, monkeypatch):
    """No ANTHROPIC_API_KEY: every page renders and an ask is answered by the offline reader, labelled as such."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TDA_PARSER", raising=False)
    app = _offline_app(tmp_path)
    with client_for(app) as client:
        for path in ("/runs", "/queue", "/backtest", "/"):
            r = client.get(path)
            assert r.status_code == 200, (path, r.text[:300])
            assert "Traceback" not in r.text
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        r = post_ask(client, {"query": PDF_QUERY})
        assert r.status_code == 200
        assert "could not finish this request" not in r.text
        assert "export ANTHROPIC_API_KEY" not in r.text
        assert OFFLINE_LINE in r.text
        assert "set ANTHROPIC_API_KEY for the full reader" in r.text
        assert "Check the \u201cUnderstood as\u201d chips above" in r.text
        con = connect(tmp_path / "app.db")
        run = repo.list_runs(con)[0]
        assert run.status == "ok" and run.cost_usd == 0
        srow = repo.latest_solution_for_spec(con, run.spec_id)
        assert srow.payload["reader"] == "offline" and srow.payload["reader_reason"] == "no_key"
        assert srow.solution.picks, "the offline reader's Spec was solved"
        # The deferred explanation is the figure-only summary, labelled, and passes the number check.
        assert "Summary from the figures" in r.text
        ex = client.post(f"/explain/{run.id}", headers=HX)
        assert ex.status_code == 200
        assert "Summary from the figures (no Claude key set)" in ex.text
        assert "In the agent's words" not in ex.text
        srow = repo.latest_solution_for_spec(con, run.spec_id)
        assert srow.payload["explanation_check"] == "passed" and srow.payload["explained_by"] == "offline"
        calls = {c.tool: c.args for c in repo.list_tool_calls(con, run.id)}
        assert calls["parse_request"]["model"] == "offline-rules" and calls["parse_request"]["cost_usd"] == 0
        assert calls["parse_request"]["reader"] == "offline"
        assert calls["explain"]["model"] == "offline-rules" and calls["explain"]["cost_usd"] == 0
        trace = client.get(f"/runs/{run.id}")
        assert trace.status_code == 200 and "offline-rules" in trace.text
        con.close()


def test_run_detail_lists_tool_calls(env):
    r = env["client"].get(f"/runs/{env['run'].id}")
    assert r.status_code == 200
    for tool in ("query_players", "estimate_value", "solve_spec", "propose_action"):
        assert tool in r.text
    assert "{&#39;" not in r.text and "[&#39;" not in r.text  # arguments print as JSON, not Python reprs
    assert env["client"].get("/runs/9999").status_code == 404


def test_runs_page_lists_questions_and_traces_the_selected_run(env):
    client, run = env["client"], env["run"]
    r = client.get(f"/runs?run_id={run.id}")
    assert r.status_code == 200
    html = r.text
    assert PDF_QUERY in html  # the Question column
    row = html.split(f'data-href="/?run_id={run.id}"', 1)[0].rsplit("<tr", 1)[1]  # a row opens the full answer
    assert 'aria-selected="true"' in row
    # the Gantt: each tool call as a labelled bar with its own duration, and the cost row
    assert 'class="gantt"' in html and "Find candidates" in html and "Solve" in html
    rr = repo.get_run(env["con"], run.id)
    assert "Reading the question" in html and f"{rr.input_tokens:,} / {rr.output_tokens:,}" in html
    assert client.get("/runs?run_id=999999").status_code == 404


def test_runs_rows_swap_the_trace_in_place(env):
    """A run row loads its trace into #runDetail with HTMX (URL pushed), the plain link stays the no-JS path."""
    run = env["run"]
    html = env["client"].get("/runs").text
    a = re.search(rf'<a href="/runs\?run_id={run.id}"[^>]*>', html).group(0)
    for attr in (f'hx-get="/runs?run_id={run.id}"', 'hx-target="#runDetail"', 'hx-select="#runDetail"',
                 'hx-swap="outerHTML"', 'hx-push-url="true"', 'hx-indicator="#runDetail"',
                 'hx-sync="closest tbody:replace"'):  # fmt: skip
        assert attr in a, attr
    assert html.count('<div id="runDetail" class="run-detail" data-run="') == 1
    assert 'aria-live' not in html.split('<div id="runDetail"', 1)[1].split(">", 1)[0]  # focus moves instead
    assert 'id="tr-h" tabindex="-1"' in html
    assert 'class="row-spin"' in html
    detail = html.split('<div id="runDetail"', 1)[1]
    assert 'id="tr-h"' in detail  # the latest run's trace sits inside the swapped block
