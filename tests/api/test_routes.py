"""Control panel routes. The LLM is faked by injecting parse/explain (as in tests/agent/test_orchestrator.py);
data, models, solver, queue and clock are real. No test calls the Anthropic API: ANTHROPIC_API_KEY is
removed from the environment for every test, and the no-key tests use the default reader, which is then the
offline reader (backend/agent/offline_parse.py), so no client is built.

The clock is set to 2022-07-01 in a temporary state database, so the cached 2022-07-01 model bundle is
reused (a cold cache trains it once, about 90 s).
"""

from __future__ import annotations

import html as html_lib
import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from backend.agent import memory
from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.app import create_app
from backend.approvals import approvals
from backend.config import settings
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


# ---------------------------------------------------------------- the brief's three


def test_ask_renders_shortlist(env):
    r, con, run = env["ask"], env["con"], env["run"]
    assert r.status_code == 200, r.text[:500]
    assert run.status == "ok" and run.trigger == "user"
    name = pick_name(con, run)
    html = r.text
    assert name in html
    assert "Source" in html
    assert 'id="result"' in html and "<html" not in html  # the HTMX partial, not the page
    # the rail of shirts, the plain verdict line and the formal problem behind Expert
    assert 'class="hanger pick"' in html and "Review in Queue" in html and 'id="verdict"' in html
    assert "The problem, written down" in html and 'id="askExpert"' in html
    assert "Watch this problem" in html
    # each pick's name links to its profile page (GET /players/{player_id})
    pick = repo.latest_solution_for_spec(con, run.spec_id).solution.picks[0]
    link = f"/players/{pick.player_id}?run_id={run.id}"
    assert f'<a class="nm-a" href="{link}">' in html
    profile_page = env["client"].get(link)
    assert profile_page.status_code == 200 and f'<a href="/?run_id={run.id}">Back to the answer</a>' in profile_page.text
    # the scatter got the eligible pool, and the model bundle is named in derivations
    assert "test_as_of=2022-07-01" in html
    # the answer was queued as a draft, logged as the run's propose_action call
    props = repo.list_proposals(con)
    assert [p.kind for p in props] == ["shortlist_to_club"] and props[0].run_id == run.id
    assert props[0].payload["player_name"] == name
    assert "propose_action" in [t.tool for t in repo.list_tool_calls(con, run.id)]
    assert "{&#39;" not in html and "[&#39;" not in html  # typed rigor goes through rigor_view too


def test_reveal_blocked_live(env):
    client, run = env["client"], env["run"]
    assert client.post("/clock", data={"date": date.today().isoformat(), "action": "set"}, headers=HX).status_code == 200
    try:
        r = client.post(f"/reveal/{run.id}", headers=HX)
        assert r.status_code == 400
        assert "clock in the past" in r.json()["detail"]
        page = client.get("/runs")
        # live mode: the snapshot ends before today, so the banner names the data end, not a set clock
        # (review C-I2; before that fix this page showed no banner at all)
        assert "The clock is not set" in page.text
        assert "Outcomes after this date stay hidden" not in page.text
        assert 'class="mb-dot"' in page.text  # the strip shows, so the menu button's dot does too
        assert 'id="latestBtn"' not in page.text  # nothing to clear: the clock is already clear
    finally:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)


OFFLINE_LINE = "Read by the offline reader (pattern matching, no Claude key set)."


def _offline_app(tmp_path):
    """The app as a reviewer runs it without a key: no injected parse or explain, so the defaults choose."""
    return create_app(tmp_path / "app.db", outbox_dir=tmp_path / "outbox", backtest_path=REPORT, warm=False,
                      scheduler=False)  # fmt: skip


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


def test_offline_reader_asks_then_solves(tmp_path, monkeypatch):
    """No key: an ambiguous position is asked about (with the label on the question), and the answer solves it."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TDA_PARSER", raising=False)
    app = _offline_app(tmp_path)
    query = "We need a full back under 3M EUR who fits LaLiga"
    with client_for(app) as client:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        r = post_ask(client, {"query": query})
        assert r.status_code == 200
        assert "One question before solving" in r.text and "Left-Back or Right-Back" in r.text
        assert OFFLINE_LINE in r.text
        r = post_ask(client, {"query": query, "clarification": "Left-Back"})
        assert r.status_code == 200
        assert "One question before solving" not in r.text
        con = connect(tmp_path / "app.db")
        run = repo.list_runs(con)[0]
        spec = repo.get_spec(con, run.spec_id)
        assert run.status == "ok" and [s.position for s in spec.constraints.slots] == ["Left-Back"]
        assert OFFLINE_LINE in r.text
        con.close()


def test_tda_parser_offline_without_key_keeps_the_no_key_wording(tmp_path, monkeypatch):
    """TDA_PARSER=offline with no key: the missing key is the reason that matters, so the line says so."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_PARSER", "offline")
    app = _offline_app(tmp_path)
    with client_for(app) as client:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        r = post_ask(client, {"query": PDF_QUERY})
        assert OFFLINE_LINE in r.text and "TDA_PARSER=offline is set" not in r.text


def test_forced_offline_reader_wording(tmp_path, monkeypatch):
    """The forced path (TDA_PARSER=offline with a key set) names that switch everywhere, never a missing key. No key
    is set in tests, so the reason is patched to "forced"."""
    from backend.agent import offline_parse

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_PARSER", "offline")
    monkeypatch.setattr(offline_parse, "reason", lambda env=None: "forced")
    app = _offline_app(tmp_path)
    with client_for(app) as client:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        r = post_ask(client, {"query": PDF_QUERY})
        assert "TDA_PARSER=offline is set" in r.text and OFFLINE_LINE not in r.text
        assert "Summarising the solver output above (TDA_PARSER=offline is set)" in r.text
        assert "no Claude key" not in r.text.replace(OFFLINE_LINE, "")
        con = connect(tmp_path / "app.db")
        run = repo.list_runs(con)[0]
        con.close()
        ex = client.post(f"/explain/{run.id}", headers=HX)
        assert "Summary from the figures (TDA_PARSER=offline)" in ex.text
        assert "No Claude key is set" not in ex.text and "Unset TDA_PARSER" in ex.text


def test_rejected_key_keeps_the_error_card(tmp_path, monkeypatch):
    """A key that the API rejects is an error card as before: no silent fall back to the offline reader."""
    import anthropic
    import httpx

    from backend.agent import llm

    def rejected(text, as_of, memory, vocab=None):
        req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        raise anthropic.AuthenticationError("invalid x-api-key", response=httpx.Response(401, request=req), body=None)

    from backend.agent import offline_parse

    monkeypatch.delenv("TDA_PARSER", raising=False)
    monkeypatch.setattr(offline_parse, "use_offline", lambda env=None: False)  # as with a key set, without setting one
    monkeypatch.setattr(llm, "parse_request", rejected)
    app = _offline_app(tmp_path)  # nothing injected: the default selection picks the (rejecting) live parser
    with client_for(app) as client:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        r = post_ask(client, {"query": PDF_QUERY})
        assert r.status_code == 200
        assert "could not finish this request" in r.text
        assert "offline reader" not in r.text
        runs = client.get("/runs")
        assert runs.status_code == 200 and "error" in runs.text


# ---------------------------------------------------------------- reveal


def test_reveal_in_past_shows_real_outcome(env):
    client, run = env["client"], env["run"]
    r = client.post(f"/reveal/{run.id}", headers=HX)
    assert r.status_code == 200, r.text[:500]
    assert "Actual market value" in r.text
    assert ("Beat the pool median" in r.text) or ("Did not beat the pool median" in r.text)
    assert "2024-" in r.text  # the outcome valuation is dated about 24 months later
    assert "Reveal what happened" not in r.text  # the button is gone once revealed
    # every reveal figure carries a source mark, and the block names the outcome snapshot
    for label in ("Outcome valuation", "Realised value change", "Minutes"):
        assert f"Source for {label}" in r.text, label
    assert "Outcomes come from the active data snapshot" in r.text
    # the outcome came from the realised_outcome tool, logged on the run it reveals
    calls = [t for t in repo.list_tool_calls(env["con"], run.id) if t.tool == "realised_outcome"]
    assert calls and calls[-1].row_count == 1
    # and it is the label p_beat_pool was trained on: beat_label over the cohort at as_of
    from backend.models.cohorts import build_cohort
    from backend.tools import registry

    pick = repo.latest_solution_for_spec(env["con"], run.spec_id).solution.picks[0]
    cur = registry.duck()
    try:
        row = build_cohort(cur, AS_OF, cache=True).set_index("player_id").loc[pick.player_id]
    finally:
        cur.close()
    expected = "Beat the pool median" if row["y_beat"] == 1.0 else "Did not beat the pool median"
    assert expected in r.text


def test_reveal_unknown_run_is_400(env):
    r = env["client"].post("/reveal/9999", headers=HX)
    assert r.status_code == 400 and "R-9999" in r.json()["detail"]


# ---------------------------------------------------------------- base keys on every page


def test_base_keys_and_banner_on_every_page(env):
    client, run = env["client"], env["run"]
    dv = approvals.current_data_version(db=env["con"])
    for path in ("/", f"/?run_id={run.id}", "/runs", f"/runs/{run.id}", "/queue", "/backtest"):
        r = client.get(path)
        assert r.status_code == 200, (path, r.text[:300])
        assert "SIMULATED CLOCK: 2022-07-01" in r.text, path
        assert "CLOCK UNKNOWN" not in r.text, path
        assert f"data {dv}" in r.text, path
        assert 'value="2022-07-01"' in r.text, path  # the clock form


def test_ask_page_rerenders_a_stored_run(env):
    r = env["client"].get(f"/?run_id={env['run'].id}")
    assert r.status_code == 200
    assert pick_name(env["con"], env["run"]) in r.text
    assert "Reveal what happened" in r.text  # clock in the past, run stored, not revealed yet


def test_rigor_shows_text_not_python_reprs(env):
    """The runner-up Pick and the binding-constraint list are nested in rigor; they must render as text."""
    r = env["client"].get(f"/?run_id={env['run'].id}")
    rigor = r.text[r.text.index("Assumptions, disagreements and open questions"):]
    assert "{&#39;" not in rigor and "[&#39;" not in rigor
    assert "price EUR" in rigor  # the runner-up line
    assert r.text.count("LP file as sent to the solver") == 1  # the LP text is printed once, in the formal card
    assert rigor.count("x_") < 50


def test_run_detail_lists_tool_calls(env):
    r = env["client"].get(f"/runs/{env['run'].id}")
    assert r.status_code == 200
    for tool in ("query_players", "estimate_value", "solve_spec", "propose_action"):
        assert tool in r.text
    assert "{&#39;" not in r.text and "[&#39;" not in r.text  # arguments print as JSON, not Python reprs
    assert env["client"].get("/runs/9999").status_code == 404


# ---------------------------------------------------------------- backtest


def test_backtest_shows_real_numbers(env):
    r = env["client"].get("/backtest")
    assert r.status_code == 200
    html = r.text
    assert "No backtest report yet" not in html
    assert "no data" not in html
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    panel, headline = raw["panel"], raw["headline"]
    # Beat rate: pooled 2020 to 2023 figure, picks still valued, beside the leavers-as-losses rate.
    assert f"{100 * headline['sign_one']['agent']['beat_rate']:.1f}%" in html
    assert f"{100 * panel['comparison']['leavers_lost']['agent']['beat_rate']:.1f}%" in html
    assert "picks still valued" in html and "leavers counted as losses" in html
    # Coverage: whole pool and agent picks over the headline windows, plus agent picks over all windows.
    assert f"{100 * headline['coverage_pool']:.1f}%" in html
    assert f"{100 * headline['coverage_picks']:.1f}%" in html
    assert f"{100 * panel['coverage_80']:.1f}%" in html
    assert "2020 to 2023" in html


# ---------------------------------------------------------------- backtest verdict band

VERDICT_TILES = {
    "sign_one-actual": ("panel", "comparison", "agent_vs_actual", "growth"),
    "sign_one-youngest": ("panel", "comparison", "agent_vs_youngest", "growth"),
    "squad_fill-actual": ("headline", "intervals", "squad_fill", "valued", "diff", "actual", "growth"),
    "squad_fill-youngest": ("headline", "intervals", "squad_fill", "valued", "diff", "youngest", "growth"),
}


def _dig(d, path):
    for k in path:
        d = d[k]
    return d


def _tile(html: str, tile_id: str) -> str:
    """The HTML of one verdict group: the <tbody> holding its headline row and its other measures."""
    start = html.index(f'id="vt-{tile_id}"')
    return html[html.rindex("<tbody", 0, start) : html.index("</tbody>", start)]


def _hero_verdict(tile_html: str) -> str:
    m = re.search(r'<tbody id="vt-[^"]+" data-verdict="([^"]+)">', tile_html)
    assert m, "tile has no headline verdict"
    return m.group(1)


def test_backtest_verdict_tiles_show_the_reports_verdicts(env):
    html = env["client"].get("/backtest").text
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    assert "Verdicts, 2020 to 2023" in html
    for tile_id, path in VERDICT_TILES.items():
        cell = _dig(raw, path)
        t = _tile(html, tile_id)
        assert _hero_verdict(t) == cell["verdict"], tile_id
        hero = t.split("</tr>", 1)[0]
        assert re.search(rf"<i></i>{cell['verdict']}</span>", hero), f"{tile_id}: verdict word not printed"
        diff = cell.get("difference", cell.get("value"))
        assert f"{abs(diff) * 100:.1f}" in hero, f"{tile_id}: difference missing"
        assert f"{abs(cell['lo']) * 100:.1f}" in hero and f"{abs(cell['hi']) * 100:.1f}" in hero, f"{tile_id}: interval missing"
        # Ties are neutral: the pill never takes the winning style.
        pill = re.search(r'<span class="pill (\w+)"><i></i>' + cell["verdict"], hero).group(1)
        assert pill == {"ahead": "ok", "behind": "bad"}.get(cell["verdict"], "idle"), tile_id
        # Each figure cites the interval method of its own problem type.
        other = raw["report"]["intervals_method"]["cluster_sign_one" if tile_id.startswith("squad") else "cluster_squad_fill"]
        if tile_id.startswith("squad"):
            assert escape(raw["report"]["intervals_method"]["cluster_squad_fill"]) in t and escape(other) not in t, tile_id
        else:
            assert escape(raw["panel"]["comparison"]["method"]) in t and escape(other) not in t, tile_id
        # Every figure carries a source naming the report, its data version and the headline windows.
        assert "reports/backtest.json" in t and raw["data_version"] in t and "1 July 2020 to 2023" in t


def test_backtest_verdicts_come_from_the_report_not_the_template(tmp_path):
    """A synthetic report whose verdict words disagree with their intervals renders them unchanged."""
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    comp = raw["panel"]["comparison"]
    comp["agent_vs_actual"]["growth"]["verdict"] = "tie"  # interval excludes zero, report says tie
    comp["agent_vs_youngest"]["growth"].update(lo=0.02, hi=0.3, verdict="behind")
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(raw))
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    assert _hero_verdict(_tile(html, "sign_one-actual")) == "tie"
    assert '<span class="pill idle"><i></i>tie' in _tile(html, "sign_one-actual").split("</tr>", 1)[0]
    assert _hero_verdict(_tile(html, "sign_one-youngest")) == "behind"
    # The row states the interval as printed, so it never contradicts the numbers on screen.
    assert "the interval excludes zero" in _tile(html, "sign_one-actual").split("</tr>", 1)[0]


def test_backtest_without_comparison_still_renders(tmp_path):
    """An older report with no comparison or headline block drops the band, not the page."""
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    raw["panel"].pop("comparison")
    raw.pop("headline")
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(raw))
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200 and "No backtest report yet" not in r.text
    assert 'class="verdicts"' not in r.text
    assert f"{100 * raw['panel']['coverage_80']:.1f}%" in r.text


def test_backtest_missing_report_is_empty_state(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=tmp_path / "none.json", warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200 and "uv run tda backtest" in r.text


# ---------------------------------------------------------------- queue


def test_approve_ask_proposal_writes_outbox(env):
    client, con = env["client"], env["con"]
    p = repo.list_proposals(con, "pending")[0]
    r = client.post(f"/proposals/{p.id}/approve", headers=HX)
    assert r.status_code == 200, r.text[:300]
    assert f'id="prop-{p.id}"' in r.text and "sent" in r.text
    assert (env["tmp"] / "outbox" / f"{p.id}.md").exists()
    again = client.post(f"/proposals/{p.id}/approve", headers=HX)
    assert again.status_code == 200  # a repeated approval is a no-op, not an error
    assert len([d for d in repo.list_decisions(con, p.id) if d.action == "approve"]) == 1


def test_stale_proposal_never_500(env):
    client, con = env["client"], env["con"]
    pid = repo.insert_proposal(con, env["run"].id, "shortlist_to_club", {"title": "Old draft", "player_id": 1}, "2020-01-01-oldsnap")
    r = client.post(f"/proposals/{pid}/approve", headers=HX)
    assert r.status_code == 200
    assert "Stale, re-solve" in r.text
    assert repo.get_proposal(con, pid).status == "stale"
    r = client.post(f"/proposals/{pid}/send", headers=HX)
    assert r.status_code == 409 and "stale" in r.json()["detail"]
    assert client.post("/proposals/9999/approve", headers=HX).status_code == 404


def test_reject_remembers_player_and_note_removes_it(env):
    client, con = env["client"], env["con"]
    run = env["run"]
    sol = repo.latest_solution_for_spec(con, run.spec_id).solution
    ru = sol.runner_up or sol.top_alternatives[0]
    pid = repo.insert_proposal(con, run.id, "shortlist_to_club", {"title": "Runner-up draft", "player_id": ru.player_id,
                               "player_name": ru.name}, approvals.current_data_version(db=con))  # fmt: skip
    r = client.post(f"/proposals/{pid}/reject", data={"reason": "Too old for our model"}, headers=HX)
    assert r.status_code == 200 and "Too old for our model" in r.text
    q = client.get("/queue")
    assert "Remembered" in q.text and ru.name in q.text
    note = next(n for n in memory.apply(pdf_spec(AS_OF), db=con).applied_from_memory if f"(player {ru.player_id})" in n)
    r = client.post("/preferences/remove", data={"note": note}, headers=HX)
    assert r.status_code == 200 and r.text == ""
    assert not [p for p in repo.list_preferences(con, "exclude_player") if p.value["player_id"] == ru.player_id]
    assert client.post("/preferences/remove", data={"note": note}, headers=HX).status_code == 404


def test_club_profile_form_sets_parser_line(env):
    client, con = env["client"], env["con"]
    r = client.post("/preferences", data={"kind": "club_league", "value": "ES1"}, follow_redirects=False)
    assert r.status_code == 303
    line = repo.club_profile_line(con)
    assert line and line.startswith("Our club plays in") and line.endswith("(ES1)")
    q = client.get("/queue")
    assert "Club profile" in q.text and "(ES1)" in q.text
    bad = client.post("/preferences", data={"kind": "club_league", "value": "XX9"}, follow_redirects=False)
    assert bad.status_code == 400


def test_club_picker_sets_the_club_and_its_league(env, monkeypatch):
    """Queue > Club profile > Your club. The clock is 2022-07-01, so the list is the 2022/23 season: Elche
    (1531) is listed under LaLiga that season and is saved with ES1, read from the list (memory's own
    latest-league lookup is stubbed out, since Elche's latest league game is also in ES1). Moving the clock to
    2023-07-01, after Elche went down, keeps the saved club as the selected first option. The league form at the
    end drops the club, in `finally`, so the module's shared store goes back to a league-only profile."""
    from backend.agent import memory

    client, con = env["client"], env["con"]
    monkeypatch.setattr(memory, "club_latest_league", lambda club_id: None)
    try:
        q = client.get("/queue")
        assert 'id="club-id"' in q.text and '<optgroup label="LaLiga (ES1)">' in q.text and "2022/23 season" in q.text
        assert '<option value="1531" >Elche CF</option>' in q.text
        assert 'aria-label="Save club"' in q.text and 'aria-label="Save league"' in q.text
        r = client.post("/preferences", data={"kind": "club", "value": "1531"}, follow_redirects=False)
        assert r.status_code == 303
        prof = memory.club_profile(db=con)
        assert prof["club_id"] == 1531 and prof["club_name"] == "Elche CF" and prof["league_id"] == "ES1"
        q = client.get("/queue")
        assert '<option value="1531" selected>Elche CF</option>' in q.text
        assert "Club: Elche CF, LaLiga (ES1)" in q.text and "Or only the league (clears the club)" in q.text
        bad = client.post("/preferences", data={"kind": "club", "value": "abc"}, follow_redirects=False)
        assert bad.status_code == 400 and "numeric id" in bad.text
        assert client.post("/preferences", data={"kind": "club", "value": "999999999"}, follow_redirects=False).status_code == 400
        assert memory.club_profile(db=con)["club_id"] == 1531  # a refused save keeps the profile

        client.post("/clock", data={"date": "2023-07-01", "action": "set"}, headers=HX)
        q = client.get("/queue")
        assert "2023/24 season" in q.text and ">Elche CF</option>" in q.text
        first = re.search(r'<select class="input" id="club-id"[^>]*>\s*<option value="(\d+)" selected>([^<]+)</option>', q.text)
        assert first and first.groups() == ("1531", "Elche CF")  # not listed in 2023/24, still shown as saved
        assert q.text.count(">Elche CF</option>") == 1
    finally:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        client.post("/preferences", data={"kind": "club_league", "value": "ES1"}, follow_redirects=False)
    prof = memory.club_profile(db=con)
    assert prof["league_id"] == "ES1" and "club_id" not in prof


def test_watch_this_problem(env):
    client, run = env["client"], env["run"]
    r = client.post("/watches", data={"run_id": run.id}, headers=HX)
    assert r.status_code == 200 and re.search(r"W-\d{4}", r.text)
    q = client.get("/queue")
    assert PDF_QUERY in q.text and pick_name(env["con"], run) in q.text


# ---------------------------------------------------------------- clock and warm-up


def test_clock_rejects_out_of_range_dates(env):
    r = env["client"].post("/clock", data={"date": "2099-01-01", "action": "set"}, headers=HX)
    assert r.status_code == 400 and "clock" in r.json()["detail"]
    assert "SIMULATED CLOCK: 2022-07-01" in env["client"].get("/runs").text


def test_ask_while_models_warm_is_503(tmp_path):
    class Busy:
        def pending(self, as_of):
            return {"month": as_of.replace(day=1), "started": 0.0, "status": "warming"}

        def start(self, as_of):
            pass

        def snapshot(self):
            return []

    app = create_app(tmp_path / "app.db", parse=fake_parse, explain=grounded_explain, warm=False, scheduler=False)
    with client_for(app) as client:
        app.state.warmer = Busy()
        r = post_ask(client, {"query": PDF_QUERY})
    assert r.status_code == 503
    assert "still training" in r.json()["detail"]
    con = connect(tmp_path / "app.db")
    assert repo.list_runs(con) == []  # nothing ran
    con.close()


def test_no_dotenv_loading():
    src = "".join(p.read_text(encoding="utf-8") for p in Path(settings.root / "backend" / "api").glob("*.py"))
    assert "dotenv" not in src and "load_dotenv" not in src


def test_lifespan_with_scheduler_starts_and_stops(tmp_path, monkeypatch):
    monkeypatch.delenv("TDA_NO_SCHEDULER", raising=False)
    app = create_app(tmp_path / "app.db", parse=fake_parse, explain=grounded_explain, warm=False, scheduler=True)
    with client_for(app) as client:
        assert client.get("/status").json()["scheduler"] is True


# ---------------------------------------------------------------- request guard (cross-site writes)


def test_cross_site_post_is_403_and_changes_nothing(env):
    client = env["client"]
    before = client.get("/status").json()["sim_clock"]
    evil = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
    r = client.post("/clock", data={"date": "2016-07-01", "action": "set"}, headers=evil)
    assert r.status_code == 403 and "Nothing changed" in r.json()["detail"]
    r = client.post("/clock", data={"date": "2016-07-01", "action": "set"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert client.get("/status").json()["sim_clock"] == before
    # no Origin and no Referer: refused as well
    bare = TestClient(client.app, base_url=ORIGIN)
    assert bare.post("/clock", data={"date": "2016-07-01", "action": "set"}).status_code == 403
    assert client.get("/status").json()["sim_clock"] == before


def test_same_origin_post_still_works(env):
    client = env["client"]
    r = client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)  # Origin: localhost
    assert r.status_code == 200
    # a form post without Origin but with the panel's Referer is accepted too
    ref = TestClient(client.app, base_url=ORIGIN, headers={"Referer": f"{ORIGIN}/queue"})
    assert ref.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200


def test_foreign_host_header_is_refused(env):
    other = TestClient(env["client"].app, base_url="http://attacker.example")
    assert other.get("/queue").status_code == 400
    for host in ("http://127.0.0.1:8000", "http://[::1]:8000"):
        assert TestClient(env["client"].app, base_url=host).get("/status").status_code == 200


# ---------------------------------------------------------------- the run page draws only stored data


def test_stored_run_page_never_rescores(env, monkeypatch):
    from backend.tools import registry

    def boom(*a, **k):
        raise AssertionError("the run page must not rescore the pool")

    monkeypatch.setattr(registry, "estimate_value", boom)
    monkeypatch.setattr(registry, "bundle_for", boom)
    r = env["client"].get(f"/?run_id={env['run'].id}")
    assert r.status_code == 200
    stored = repo.latest_solution_for_spec(env["con"], env["run"].spec_id).payload["view"]
    assert stored["pool_points"] and stored["model_bundle"].startswith("test_as_of=2022-07-01")
    # a run that stored scores draws "Best deals" on the face in place of the old price-against-value scatter
    assert 'id="deals"' in r.text and 'id="scatter"' not in r.text and stored["model_bundle"] in r.text
    pick = stored["players"][str(repo.latest_solution_for_spec(env["con"], env["run"].spec_id).solution.picks[0].player_id)]
    assert pick["club_name"] in r.text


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


def test_squad_proposal_lists_each_price_and_the_total(tmp_path):
    app = create_app(tmp_path / "app.db", parse=squad_parse, explain=squad_explain, outbox_dir=tmp_path / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with client_for(app) as client:
        assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
        assert post_ask(client, {"query": "Fill a centre-back and a striker with 8M EUR"}).status_code == 200
        con = connect(tmp_path / "app.db")
        try:
            (prop,) = repo.list_proposals(con)
            run = repo.list_runs(con)[0]
            srow = repo.latest_solution_for_spec(con, run.spec_id)
        finally:
            con.close()
        pl = prop.payload
        assert "price_eur" not in pl  # never one summed figure labelled Price
        assert pl["solution_id"] == srow.id and pl["data_version"] == run.data_version and pl["source"] == "ask"
        prices = [round(p.price_eur) for p in srow.solution.picks]
        assert [p["price_eur"] for p in pl["picks"]] == prices and pl["total_price_eur"] == sum(prices)
        assert all(p["citations"] for p in pl["picks"])
        page = client.get("/queue").text
        assert "Total" in page and "<dt>Price</dt>" not in page
        for p in srow.solution.picks:
            assert p.name in page
        # each pick carries its own P(beat pool) with a source mark, not only the squad total
        assert 'class="prop-picks"' in page
        for p in pl["picks"]:
            assert f'Source for Beats pool, {p["name"]}' in page
            assert f"{round(p['p_beat_pool'] * 100)}%" in page


def test_favicon_is_served(env):
    r = env["client"].get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in r.text


# ---------------------------------------------------------------- warm state follows the snapshot


def test_warmer_is_keyed_by_data_version(monkeypatch, tmp_path):
    import threading

    from backend.api.warm import Warmer
    from backend.tools import registry

    dv = {"v": "snap-a"}
    gate = threading.Event()
    trained = []
    monkeypatch.setattr(registry, "data_version", lambda: dv["v"])
    monkeypatch.setattr(registry, "BUNDLE_DIR", tmp_path)
    monkeypatch.setattr(registry, "duck", lambda: type("C", (), {"close": lambda self: None})())

    def fake_bundle(cur, as_of):
        gate.wait(5)
        trained.append((dv["v"], as_of))

    monkeypatch.setattr(registry, "bundle_for", fake_bundle)
    w = Warmer(enabled=True)
    assert w.pending(AS_OF) is not None  # snap-a: nothing on disk, starts warming
    gate.set()
    for _ in range(200):
        if not w.pending(AS_OF):
            break
        threading.Event().wait(0.01)
    assert w.pending(AS_OF) is None  # snap-a ready
    gate.clear()
    dv["v"] = "snap-b"  # the scheduler switched snapshots
    st = w.pending(AS_OF)
    assert st is not None and st["data_version"] == "snap-b"  # a new key warms; the ask gets 503
    gate.set()


def test_reveal_tool_outside_the_cohort_uses_the_cohort_median():
    """A pick below the cohort's 900-minute floor is judged against the same cohort median."""
    from backend.models.cohorts import build_cohort
    from backend.tools import registry
    from backend.tools.reveal import realised_outcome

    cur = registry.duck()
    try:
        cohort = build_cohort(cur, AS_OF, cache=True)
        inside = set(cohort["player_id"].astype(int))
        rows = cur.execute(
            """
            select v.player_id, max(v.date) as d from player_valuations v
            where v.date < date '2022-07-01' and v.date >= date '2022-01-01' and v.market_value_in_eur > 0
            group by v.player_id order by v.player_id limit 4000
            """
        ).fetchall()
        outside = [int(r[0]) for r in rows if int(r[0]) not in inside]
        res = realised_outcome(AS_OF, [{"player_id": pid, "sub_position": "Centre-Back"} for pid in outside[:40]], con=cur)
    finally:
        cur.close()
    assert res.row_count == len(res.data) > 0
    valued = [r for r in res.data if not r["left"]]
    assert valued, "expected at least one outside-cohort player still valued at +24 months"
    for r in res.data:
        assert r["in_cohort"] is False
        if r["left"]:
            assert r["beat_pool"] is None
        else:
            assert r["beat_pool"] == (r["realised_growth"] > r["pool_median_growth"])


# ---------------------------------------------------------------- async explain (decision first, explanation after)


class SwitchableExplain:
    """The injected explainer for one app: counts calls; `mode` picks a markdown answer or a timeout."""

    def __init__(self):
        self.calls, self.mode = 0, "markdown"

    def __call__(self, spec, payload):
        self.calls += 1
        if self.mode == "timeout":
            import anthropic
            import httpx2

            raise anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
        p = payload["picks"][0]
        text = (
            f"**{p['name']}** is the pick at a proxied price of EUR {p['price_eur']:,}.\n\n"
            f"- Budget EUR {payload['budget_eur']:,}\n"
            f"- Decided as of {payload['decision_date']}\n\n"
            "Untrusted text stays text: <script>alert(1)</script> **<b>x</b>**"
        )
        return text, Usage(MODEL, input_tokens=2500, output_tokens=450)


@pytest.fixture(scope="module")
def deferred(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("api-deferred")
    explain = SwitchableExplain()
    app = create_app(tmp / "app.db", parse=fake_parse, explain=explain, outbox_dir=tmp / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with client_for(app) as client:
            client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
            ask = post_ask(client, {"query": PDF_QUERY})
            con = connect(tmp / "app.db")
            yield {"client": client, "con": con, "ask": ask, "run": repo.list_runs(con)[0], "explain": explain}
            con.close()


def test_ask_shows_the_decision_before_the_explanation(deferred):
    r, run, con = deferred["ask"], deferred["run"], deferred["con"]
    assert r.status_code == 200, r.text[:500]
    assert deferred["explain"].calls == 0  # the answer came back without the explain call
    assert pick_name(con, run) in r.text and 'class="hanger pick"' in r.text and "The problem, written down" in r.text
    assert f'hx-post="/explain/{run.id}"' in r.text and 'hx-trigger="load' in r.text
    assert "Writing the explanation" in r.text
    assert repo.latest_solution_for_spec(con, run.spec_id).payload["explanation_check"] == "pending"
    assert repo.get_run(con, run.id).input_tokens == 1200  # parse only, so far


def test_explain_route_fills_the_section_once_and_bills_the_run(deferred):
    client, run, con, explain = deferred["client"], deferred["run"], deferred["con"], deferred["explain"]
    r = client.post(f"/explain/{run.id}", headers=HX)
    assert r.status_code == 200 and explain.calls == 1
    html = r.text
    assert 'id="explain"' in html and "<html" not in html and "In the agent&#39;s words" in html
    name = pick_name(con, run)
    assert f"<strong>{escape(name)}</strong>" in html  # markdown bold rendered, not printed
    assert "**" not in html and "<ul" in html and "<li>Budget EUR 3,000,000</li>" in html
    assert "<script>" not in html and "&lt;script&gt;" in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert "hx-trigger" not in html  # filled: no further request
    run_row = repo.get_run(con, run.id)
    assert (run_row.input_tokens, run_row.output_tokens) == (3700, 750)
    assert "explain" in client.get(f"/runs/{run.id}").text
    again = client.post(f"/explain/{run.id}", headers=HX)
    assert again.status_code == 200 and explain.calls == 1 and f"<strong>{escape(name)}</strong>" in again.text
    page = client.get(f"/?run_id={run.id}")
    assert f"<strong>{escape(name)}</strong>" in page.text and f'hx-post="/explain/{run.id}"' not in page.text


def test_explain_timeout_shows_the_failure_card(deferred):
    client, con, explain = deferred["client"], deferred["con"], deferred["explain"]
    explain.mode = "timeout"
    try:
        assert post_ask(client, {"query": PDF_QUERY}).status_code == 200
        run = repo.list_runs(con)[0]
        page = client.get(f"/?run_id={run.id}")
        assert f'hx-post="/explain/{run.id}"' in page.text  # a stored pending run asks again on view
        before = explain.calls
        r = client.post(f"/explain/{run.id}", headers=HX)
        assert r.status_code == 200 and explain.calls == before + 1  # a 200 fragment, so HTMX swaps it in
        assert "did not answer in time" in r.text and "explain-failed" in r.text and "hx-trigger" not in r.text
        assert pick_name(con, run) not in r.text or "In the agent&#39;s words" in r.text
        assert repo.latest_solution_for_spec(con, run.spec_id).payload["explanation_check"] == "unavailable"
    finally:
        explain.mode = "markdown"


def test_failure_card_retries_only_the_explanation(deferred):
    """Fix round 1 (review I2): the failure card re-runs the explain step for this run, never the ask."""
    client, con, explain = deferred["client"], deferred["con"], deferred["explain"]
    explain.mode = "timeout"
    try:
        assert post_ask(client, {"query": PDF_QUERY}).status_code == 200
        run = repo.list_runs(con)[0]
        card = client.post(f"/explain/{run.id}", headers=HX)
        assert f'hx-post="/explain/{run.id}/retry"' in card.text and "Retry the explanation" in card.text
        assert "Ask again" not in card.text
    finally:
        explain.mode = "markdown"
    runs_before, parse_tokens = len(repo.list_runs(con)), repo.get_run(con, run.id).input_tokens
    calls = explain.calls
    r = client.post(f"/explain/{run.id}/retry", headers=HX)
    assert r.status_code == 200 and explain.calls == calls  # the retry itself calls nothing
    assert f'hx-post="/explain/{run.id}"' in r.text and 'hx-trigger="load' in r.text  # the pending state
    filled = client.post(f"/explain/{run.id}", headers=HX)
    assert explain.calls == calls + 1 and "<strong>" in filled.text
    assert len(repo.list_runs(con)) == runs_before  # no new run: the ask was not re-run
    assert repo.get_run(con, run.id).input_tokens == parse_tokens + 2500  # only the explain was added
    # a passed explanation is never reopened or billed again
    again = client.post(f"/explain/{run.id}/retry", headers=HX)
    assert again.status_code == 200 and "hx-trigger" not in again.text and explain.calls == calls + 1


def test_explain_retry_unknown_run_is_404_and_guarded(deferred):
    client = deferred["client"]
    assert client.post("/explain/999999/retry", headers=HX).status_code == 404
    bare = TestClient(client.app, base_url=ORIGIN)  # no Origin header
    assert bare.post(f"/explain/{deferred['run'].id}/retry", headers=HX).status_code == 403


def test_explain_unknown_run_is_404(deferred):
    assert deferred["client"].post("/explain/99999", headers=HX).status_code == 404


def test_explain_is_a_guarded_write(deferred):
    bare = TestClient(deferred["client"].app, base_url=ORIGIN)  # no Origin header
    assert bare.post(f"/explain/{deferred['run'].id}", headers=HX).status_code == 403


# ---------------------------------------------------------------- pool scatter labels stay inside the plot


def test_scatter_labels_stay_inside_the_plot():
    """Review I2: "Runner-up Eduardo Quaresma" ran off the card at 390 px. The scatter is one viewBox that
    scales with the card, so a label that fits the viewBox fits the phone: it flips sides at the edges."""
    from backend.api.context import scatter_view

    def pt(pid, name, price, ev, pick=False, ru=False):
        return {"player_id": pid, "name": name, "price_eur": price, "ev_eur": ev, "is_pick": pick, "is_runner_up": ru}

    pool = [pt(i, f"P{i}", 2e5 * 1.6**i, 2.2e5 * 1.6**i) for i in range(12)]
    cases = [
        [pt(90, "Eduardo Quaresma", 2.4e6, 3.1e6, ru=True), pt(91, "Radu Dragusin", 1.2e6, 1.9e6, pick=True)],
        [pt(90, "Alexander Djiku-Wellington", 2.1e5, 3.3e5, ru=True), pt(91, "Bo Verylongsurnameforthetest", 9.9e6, 2.9e7, pick=True)],
    ]  # fmt: skip
    for labelled in cases:
        sc = scatter_view(pool + labelled, 8_000_000)
        labels = [d["label"] for d in sc["dots"] if "label" in d]
        assert len(labels) == len(labelled)
        for lb in labels:
            x0, _, x1, _ = lb["box"]
            assert x0 >= sc["l"] and x1 <= sc["w"] - sc["r"], lb


def _label_clear(sc):
    """Each label box stays in the plot, covers no dot (its own included) and misses the other label."""
    rad = {"pk": 8, "ru": 7}
    labelled = [d for d in sc["dots"] if "label" in d]
    for d in labelled:
        x0, y0, x1, y1 = d["label"]["box"]
        assert x0 >= sc["l"] and x1 <= sc["w"] - sc["r"] and y0 >= sc["t"] and y1 <= sc["h"] - sc["b"], d["label"]
        for o in sc["dots"]:
            cx, cy = min(max(o["x"], x0), x1), min(max(o["y"], y0), y1)
            assert ((o["x"] - cx) ** 2 + (o["y"] - cy) ** 2) ** 0.5 >= rad.get(o["kind"], 4.5), (d["surname"], "covers", o["name"])
    if len(labelled) == 2:
        a, b = labelled[0]["label"]["box"], labelled[1]["label"]["box"]
        assert min(a[2], b[2]) <= max(a[0], b[0]) or min(a[3], b[3]) <= max(a[1], b[1]), "labels overlap"


def test_scatter_labels_cover_no_dot_and_no_label():
    """The striker ask: "Bowie" sat on Fernandez's hollow circle. Labels try the four sides of their dot and
    take one that covers nothing; checked on the live geometry and on tighter clusters."""
    from backend.api.context import scatter_view

    def pt(pid, name, price, ev, pick=False, ru=False):
        return {"player_id": pid, "name": name, "price_eur": price, "ev_eur": ev, "is_pick": pick, "is_runner_up": ru}

    pool = [pt(i, f"P{i}", 3e5 * 1.25**i, 2.6e5 * 1.25**i) for i in range(30)]
    cases = [
        [pt(90, "Kieron Bowie", 6.53e6, 8.80e6, pick=True), pt(91, "Roberto Fernández", 9.33e6, 11.05e6, ru=True)],
        [pt(90, "Kieron Bowie", 6.53e6, 8.80e6, pick=True), pt(91, "Roberto Fernández", 7.0e6, 9.4e6, ru=True)],
        [pt(90, "Long Surname Pick", 6.0e6, 6.1e6, pick=True), pt(91, "Ru Neighbour", 6.4e6, 6.0e6, ru=True)],
        [pt(90, "Edge Pick", 1.9e7, 2.4e7, pick=True), pt(91, "Low Runner", 3.1e5, 2.9e5, ru=True)],
    ]  # fmt: skip
    for labelled in cases:
        _label_clear(scatter_view(pool + labelled, 20_000_000))


def test_explain_request_failure_is_a_card_not_a_500(deferred, monkeypatch):
    """Review M7: an unexpected error must still swap in (HTMX does not swap a 500), with the Retry."""
    from backend.agent import orchestrator

    def boom(run_id, **kw):
        raise RuntimeError("database disk image is malformed")

    monkeypatch.setattr(orchestrator, "explain_run", boom)
    run = deferred["run"]
    r = deferred["client"].post(f"/explain/{run.id}", headers=HX)
    assert r.status_code == 200 and "explain-failed" in r.text and "RuntimeError" in r.text
    assert f'hx-post="/explain/{run.id}/retry"' in r.text and "hx-trigger" not in r.text


def test_ordered_list_renders_with_its_start_number(env):
    tpl = env["client"].app.state.templates.get_template("partials/explain.html")
    from backend.agent import prose

    text = "3. Third\n4. Fourth"
    html = tpl.render(explanation=text, explanation_blocks=prose.blocks(text), explanation_check="passed",
                      explanation_issue=None, run_id=1)  # fmt: skip
    assert '<ol start="3">' in html


# ---------------------------------------------------------------- final-review fix wave (F3)


def _fresh(tmp_path, **kw):
    """An app on an empty store: no watches, no runs, so an advance re-solves nothing and trains nothing."""
    return create_app(tmp_path / "app.db", parse=fake_parse, explain=grounded_explain, outbox_dir=tmp_path / "outbox",
                      backtest_path=REPORT, warm=False, scheduler=False, **kw)  # fmt: skip


def test_every_response_refuses_framing(env):
    """Review C-I5: no other site may frame the panel and steer a click onto Approve, Ask or +30 d."""
    client, run = env["client"], env["run"]
    responses = [
        client.get("/queue"),
        client.get("/static/app.css"),
        client.post(f"/explain/{run.id}", headers=HX),
        client.post("/clock", data={"date": "2016-07-01"}, headers={"Origin": "https://evil.example"}),
    ]
    assert responses[-1].status_code == 403
    for r in responses:
        assert r.headers.get("x-frame-options") == "DENY", r.url
        assert r.headers.get("content-security-policy") == "frame-ancestors 'none'", r.url


def test_wildcard_allowed_host_is_dropped(monkeypatch, tmp_path):
    """Review C-Minor 1: TDA_ALLOWED_HOSTS=* would turn the Host check (the DNS rebinding guard) off."""
    from backend.api.app import allowed_hosts

    monkeypatch.setenv("TDA_ALLOWED_HOSTS", "*, *.example.test ,panel.example.test")
    hosts = allowed_hosts()
    assert not [h for h in hosts if "*" in h]
    assert "panel.example.test" in hosts and "localhost" in hosts
    evil = TestClient(_fresh(tmp_path), base_url="http://evil.example:8000", headers={"Origin": "http://evil.example:8000"})
    assert evil.post("/clock", data={"date": "2016-07-01"}).status_code == 400


def test_unset_clock_shows_the_decision_date_banner(tmp_path):
    """Review C-I2: with no clock set an ask is decided as of the data end, and the page must say so."""
    from backend.api import routes

    app = _fresh(tmp_path)
    with client_for(app) as client:
        con = connect(tmp_path / "app.db")
        try:
            eff = routes.decision_date(con)
        finally:
            con.close()
        assert eff < date.today()  # the pinned snapshot ends before today
        for path in ("/", "/queue", "/runs", "/backtest"):
            html = client.get(path).text
            assert f"SIMULATED CLOCK: {eff.isoformat()}" in html, path
            assert "The clock is not set" in html, path
            assert f'value="{date.today().isoformat()}"' in html, path  # the input still posts today


def test_advance_moves_a_set_clock(tmp_path):
    """Review C-I3: the +30 d button, end to end, on a store with no watches."""
    with client_for(_fresh(tmp_path)) as client:
        assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
        r = client.post("/clock", data={"advance_days": "30"}, headers=HX)
        assert r.status_code == 200 and r.headers.get("HX-Refresh") == "true"
        assert client.get("/status").json()["sim_clock"] == "2022-07-31"


def test_advance_with_no_clock_set_says_so(tmp_path):
    with client_for(_fresh(tmp_path)) as client:
        r = client.post("/clock", data={"advance_days": "30"}, headers=HX)
        assert r.status_code == 400 and "Set the clock to a past date first" in r.json()["detail"]
        assert client.get("/status").json()["simulated"] is False


def test_advance_refuses_bad_day_counts(tmp_path):
    with client_for(_fresh(tmp_path)) as client:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        for days in ("99999999999", "400", "-3", "x"):
            r = client.post("/clock", data={"advance_days": days}, headers=HX)
            assert r.status_code == 400, days
        assert client.get("/status").json()["sim_clock"] == AS_OF.isoformat()


def test_second_advance_while_one_runs_is_409(tmp_path):
    from backend.api import routes

    with client_for(_fresh(tmp_path)) as client:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        assert routes.ADVANCE_LOCK.acquire(blocking=False)
        try:
            r = client.post("/clock", data={"advance_days": "30"}, headers=HX)
            assert r.status_code == 409 and "already running" in r.json()["detail"]
            r = client.post("/clock", data={"date": "2021-07-01", "action": "set"}, headers=HX)
            assert r.status_code == 409  # a plain Set waits for the replay too
        finally:
            routes.ADVANCE_LOCK.release()
        assert client.get("/status").json()["sim_clock"] == AS_OF.isoformat()


def test_advance_failure_is_a_sentence_naming_the_clock(tmp_path, monkeypatch):
    from backend.scheduler import clock, replay

    def half_done(days, *, db=None, explain=None):
        clock.set(date(2022, 7, 31), db=db)
        raise RuntimeError("watch W-0001 could not be solved")

    with client_for(_fresh(tmp_path)) as client:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        monkeypatch.setattr(replay, "advance", half_done)
        r = client.post("/clock", data={"advance_days": "30"}, headers=HX)
        assert r.status_code == 500
        detail = r.json()["detail"]
        assert "2022-07-31" in detail and "RuntimeError" in detail and "Nothing changed" not in detail


def test_clock_form_disables_itself_while_a_request_runs(env):
    html = env["client"].get("/queue").text
    form = re.search(r'<form id="clockForm"[^>]*>', html).group(0)
    assert 'hx-disabled-elt="#clockForm button"' in form and 'hx-indicator="#clockBusy"' in form
    assert 'class="clock-busy" id="clockBusy"' in html


# ---------------------------------------------------------------- sidebar (pages, club card, clock menu)


def _menu(html):
    assert 'id="hmenu"' in html, "the sidebar menu is missing"
    return '<div class="hmenu" id="hmenu"' + html.split('<div class="hmenu" id="hmenu"', 1)[1].split("</header>", 1)[0]


def test_sidebar_holds_the_pages_the_badge_and_one_menu(env):
    """The sidebar holds the pages (one current), the Queue badge and the one menu for the clock and the view."""
    html = env["client"].get("/queue").text
    header = html.split('<header class="sb" id="sidebar">', 1)[1].split("</header>", 1)[0]
    nav = re.search(r'<nav class="sb-nav" aria-label="Pages">(.*?)</nav>', header, re.S).group(1)
    assert [t for t in re.findall(r"<a class=\"sb-link\" href=\"([^\"]+)\"", nav)] == ["/", "/queue", "/backtest", "/replay", "/runs"]
    queue_link = re.search(r'<a class="sb-link" href="/queue" aria-current="page">(.*?)</a>', nav, re.S).group(1)
    assert '<span class="sb-lbl">Queue</span><span class="badge" id="qbadge"' in queue_link
    assert nav.count('aria-current="page"') == 1
    btn = re.search(r'<button type="button" class="mbtn" id="menuBtn"[^>]*>', header).group(0)
    assert 'aria-haspopup="menu"' in btn and 'aria-expanded="false"' in btn and 'aria-controls="hmenu"' in btn
    label = header.split(btn, 1)[1].split("</button>", 1)[0]
    assert "1 Jul <span class=\"mb-cc\">20</span>22" in label
    assert 'class="mb-dot"' in label  # the clock is in the past, so the strip and the dot both show
    # the menu starts closed: no inline style opens it, and the CSS hides it until the button opens it
    menu_tag = re.search(r'<div class="hmenu" id="hmenu"[^>]*>', header).group(0)
    assert "style=" not in menu_tag and "hidden" not in menu_tag.replace('aria-hidden', '')
    css = (Path(__file__).resolve().parents[2] / "frontend/static/app.css").read_text(encoding="utf-8")
    hmenu_rule = re.search(r"(?m)^\.hmenu\{([^}]*)\}", css).group(1)
    assert "visibility:hidden" in hmenu_rule
    assert re.search(r'role="menuitemradio" aria-checked="true" data-theme-set="light"', html)
    # the old header controls are gone, not stacked under the new ones
    for gone in ('id="themeBtn"', 'class="hctl"', 'class="hbtn', '<header class="top">', '<nav class="tabs"'):
        assert gone not in html, gone


def test_header_menu_holds_the_clock_and_theme_groups(env):
    menu = _menu(env["client"].get("/").text)
    assert 'role="menu" aria-label="Clock and view"' in menu
    form_tag = re.search(r'<form id="clockForm"[^>]*>', menu).group(0)
    assert "role=" not in form_tag and "aria-label" not in form_tag  # role="group" on a <form> is invalid ARIA
    clock = re.search(r'<form id="clockForm"[^>]*>(.*?)</form>', menu, re.S).group(1)
    grp_at = clock.find('<div class="clock-grp" role="group" aria-label="Clock">')
    assert 0 <= grp_at < clock.index('<div class="hm-row">')  # the group wraps the date row inside the form
    row = re.search(r'<div class="hm-row">(.*?)</div>', clock, re.S).group(1)
    assert row.index('id="dateBtn"') < row.index('id="plus30"')  # date and +30 d share one row
    assert 'role="menuitem" id="dateBtn" aria-haspopup="dialog" aria-expanded="false"' in row
    assert 'data-cur="2022-07-01"' in row and 'id="dateLbl"' in row
    assert re.search(r'role="menuitem" id="plus30" name="advance_days" value="30"', row)
    latest = re.search(r'<button[^>]*id="latestBtn"[^>]*>([^<]*)</button>', clock)
    assert latest and latest.group(1) == "Use latest data"  # shown while the clock is set
    assert f'data-today="{date.today().isoformat()}"' in latest.group(0) and 'role="menuitem"' in latest.group(0)
    assert "Back to today" not in menu
    for gid, label, values in (("themeSeg", "Theme", ("light", "dark")),):
        grp = re.search(rf'<div class="mseg" role="group" aria-label="{label}" id="{gid}">(.*?)</div>', menu, re.S)
        assert grp, gid
        radios = re.findall(r'<button type="button" role="menuitemradio" aria-checked="(true|false)" data-[a-z-]+="([a-z]+)"', grp.group(1))
        assert [v for _, v in radios] == list(values) and [c for c, _ in radios] == ["true", "false"], gid
    assert "aria-pressed" not in menu  # menu children are menu items, not toggle buttons


# ---------------------------------------------------------------- help leaf: Simple and Expert in every "?"


def test_header_has_no_detail_group(env):
    """The page-wide Simple/Expert switch is gone: each "?" carries both readings instead."""
    html = env["client"].get("/").text
    menu = _menu(html)
    assert 'id="modeSeg"' not in html and 'aria-label="Detail level"' not in menu and "data-mode=" not in html
    assert 'class="mb-mode"' not in html and 'class="mm-s"' not in html and "is-expert" not in html
    assert "tda-mode" not in html.split("<body", 1)[0]  # the pre-paint script reads the theme only
    css = (Path(__file__).resolve().parents[2] / "frontend/static/app.css").read_text(encoding="utf-8")
    assert "is-expert" not in css and ".mb-mode" not in css


def _qs(html):
    return re.findall(r'<button type="button" class="q"[^>]*>', html)


def test_every_help_button_has_a_simple_and_an_expert_panel(env):
    run = env["run"]
    pages = {"ask": f"/?run_id={run.id}", "backtest": "/backtest", "runs": f"/runs?run_id={run.id}"}
    for name, path in pages.items():
        qs = _qs(env["client"].get(path).text)
        assert qs, f"no help buttons on {name}"
        for b in qs:
            body = html_lib.unescape(re.search(r'data-b="([^"]*)"', b).group(1))
            assert body.strip(), (name, b[:120])
            assert "λ" not in body and "κ" not in body, (name, "Greek letter in the Simple text", body[:80])
            x = re.search(r"data-x='([^']*)'", b)
            assert x, (name, "no Expert panel", b[:160])
            lines = json.loads(html_lib.unescape(x.group(1)))
            assert isinstance(lines, list) and 1 <= len(lines) <= 6, (name, lines)
            flat = json.dumps(lines, ensure_ascii=False)
            assert "&#" not in flat and "&amp;" not in flat and "&quot;" not in flat, (name, "escaped twice", lines)
            for ln in lines:
                assert (isinstance(ln, str) and ln.strip()) or (isinstance(ln, dict) and set(ln) == {"f"} and ln["f"].strip())
    # the explanation's "?" (no model call in these fixtures, so render the partial directly)
    from backend.agent import prose

    tpl = env["client"].app.state.templates.get_template("partials/explain.html")
    text = "He is the best value for the money."
    exp = _qs(tpl.render(explanation=text, explanation_blocks=prose.blocks(text), explanation_check="passed",
                         explanation_issue=None, run_id=1))  # fmt: skip
    assert len(exp) == 1 and "data-x='" in exp[0] and "data-b=" in exp[0]
    # every q() call in the templates passes expert=, including the ones these fixtures do not render
    root = Path(__file__).resolve().parents[2] / "frontend/templates"
    for f in root.rglob("*.html"):
        src = f.read_text(encoding="utf-8")
        for mt in re.finditer(r"m\.q\(", src):
            i, d = mt.end(), 1
            while d:
                d += {"(": 1, ")": -1}.get(src[i], 0)
                i += 1
            assert "expert=" in src[mt.start():i], (f.name, src[mt.start():mt.start() + 60])


def test_help_leaf_tabs_carry_tab_roles(env):
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    pop = re.search(r'<div class="pop" id="pop"[^>]*>(.*?)<div class="src" id="popS">', html, re.S)
    assert pop and 'role="dialog"' in pop.group(0)
    body = pop.group(1)
    assert re.search(r'<div class="mseg pop-tabs" id="popTabs" role="tablist" aria-label="[^"]+"', body)
    tabs = re.findall(r'<button type="button" role="tab" id="(popTab[SX])" aria-selected="(true|false)" aria-controls="(pop[BX])" tabindex="(-?\d)">(\w+)</button>', body)
    assert tabs == [("popTabS", "true", "popB", "0", "Simple"), ("popTabX", "false", "popX", "-1", "Expert")]
    assert re.search(r'id="popB" role="tabpanel" aria-labelledby="popTabS"', body)
    assert re.search(r'id="popX" role="tabpanel" aria-labelledby="popTabX"[^>]*hidden', body)


def test_working_panels_have_their_own_toggles(env):
    ask = env["client"].get(f"/?run_id={env['run'].id}").text
    bt = env["client"].get("/backtest").text
    for html, bid, panel in ((ask, "showWork", "askExpert"), (bt, "btWork", "btExpert")):
        btn = re.search(rf'<button type="button" class="btn btn-ghost work-btn" id="{bid}"[^>]*>', html)
        assert btn, bid
        tag = btn.group(0)
        assert f'aria-controls="{panel}"' in tag and 'aria-expanded="false"' in tag
        assert 'data-show="Show the working"' in tag and 'data-hide="Hide the working"' in tag
        assert re.search(rf'<div class="expert" id="{panel}"', html), panel
    assert "The Expert view shows" not in bt


def test_example_questions_ask_through_the_solve_form(env):
    """An ask takes 7 to 14 s: an example must show Solve's busy state and block repeat clicks. Each example is
    a plain form post without JS; app.js sends it through #askForm, whose hx-disabled-elt covers every example."""
    html = env["client"].get("/").text
    form = re.search(r'<form class="qrow" id="askForm"[^>]*>', html).group(0)
    assert 'hx-indicator="#solveBtn"' in form
    assert 'hx-disabled-elt="#solveBtn, .examples button"' in form
    ex = html.split('<div class="tryone examples">', 1)[1].split("</ul>", 1)[0]
    forms = re.findall(r'<form action="/ask" method="post"><input type="hidden" name="query" value="([^"]+)"><button type="submit" class="try-ex" data-ask="([^"]+)">', ex)
    assert len(forms) == 3 and all(a == b for a, b in forms)
    assert "hx-post" not in ex  # no request of their own: they go through #askForm
    js = (Path(__file__).resolve().parents[2] / "frontend/static/js/app.js").read_text(encoding="utf-8")
    assert '.examples [data-ask]' in js and "af.requestSubmit()" in js


def test_strip_and_dot_absent_when_the_clock_is_today(env):
    """No route can produce today's date with the pinned snapshot (it ends before today), so render base.html
    directly: the strip and the menu dot share one rule and both stay away when the date is today."""
    tpl = env["client"].app.state.templates.get_template("base.html")
    today = date.today()
    html = tpl.render(page="ask", today=today, sim_clock=today, decision_date=today, simulated=False, data_version="v1",
                      data_end=today, pending_count=0)  # fmt: skip
    assert "SIMULATED CLOCK" not in html and "CLOCK UNKNOWN" not in html
    assert 'class="mb-dot"' not in html and 'id="latestBtn"' not in html
    past = tpl.render(page="ask", today=today, sim_clock=AS_OF, decision_date=AS_OF, simulated=True, data_version="v1",
                      data_end=today, pending_count=0)  # fmt: skip
    assert "SIMULATED CLOCK: 2022-07-01" in past and "Outcomes after this date stay hidden." in past
    assert 'class="mb-dot"' in past and 'id="latestBtn"' in past
    unknown = tpl.render(page="ask", today=today)  # a route that forgot sim_clock: fail closed, dot included
    assert "CLOCK UNKNOWN" in unknown and 'class="mb-dot"' in unknown


_T = date.today()
_DATA_END = date(2026, 6, 12)
_MISSING = object()


@pytest.mark.parametrize(
    "sim_clock, decision_date, simulated, today, strip",
    [
        (_T, _T, False, _T, None),  # live, clock on today
        (_T, _MISSING, _MISSING, _T, None),  # bare contract, today
        (AS_OF, AS_OF, True, _T, "SIMULATED CLOCK"),  # clock set in the past
        (AS_OF, _MISSING, _MISSING, _T, "SIMULATED CLOCK"),  # set, extra keys omitted
        (_T, _DATA_END, False, _T, "SIMULATED CLOCK"),  # unset, data ends before today
        (_T, None, False, _T, None),  # unset, no data end given: falls back to sim_clock (today)
        (_T, _DATA_END, True, _T, None),  # decision_date only counts while unset
        (AS_OF, _T, False, _T, None),  # unset wins: decided as of today
        (None, _MISSING, _MISSING, _T, "CLOCK UNKNOWN"),
        (_MISSING, _MISSING, _MISSING, _T, "CLOCK UNKNOWN"),  # route forgot sim_clock
        (_MISSING, _DATA_END, False, _T, "SIMULATED CLOCK"),  # unset with a data end still names it
        (AS_OF, AS_OF, True, _MISSING, "CLOCK UNKNOWN"),  # route forgot today
        (AS_OF, AS_OF, True, None, "CLOCK UNKNOWN"),
        (_T, _MISSING, _MISSING, (lambda: _T), None),  # today as a callable
        (AS_OF, _MISSING, _MISSING, (lambda: _T), "SIMULATED CLOCK"),
    ],
)
def test_menu_dot_shows_exactly_when_the_strip_does(env, sim_clock, decision_date, simulated, today, strip):
    """The dot on the menu button and the red strip under the bar run on one rule, so for every combination
    of the base contract's clock keys (including missing ones) they appear together or not at all."""
    tpl = env["client"].app.state.templates.get_template("base.html")
    ctx = {"page": "ask", "data_version": "v1", "pending_count": 0}
    for k, v in (("sim_clock", sim_clock), ("decision_date", decision_date), ("simulated", simulated), ("today", today)):
        if v is not _MISSING:
            ctx[k] = v
    html = tpl.render(**ctx)
    # the strip is the role=status block; the phone sheet heading repeats its label, so match the block
    found = re.search(r'<div class="clock( clock-unknown)?" role="status"><div class="wrap">\s*<b id="clockTxt">([A-Z ]+)', html)
    has_dot = 'class="mb-dot"' in html
    assert has_dot == bool(found)
    assert ('class="hm-clock"' in html) == has_dot  # the phone sheet heading follows the same rule
    if strip is None:
        assert not found
    else:
        assert found and found.group(2).strip() == strip
        heading = re.search(r'<div class="hm-clock" aria-hidden="true">([^<]*)</div>', html).group(1)
        assert heading == re.search(r'<b id="clockTxt">([^<]*)</b>', html).group(1)  # same words as the strip


def _reject_row(client, con, payload, dv=None):
    run = repo.list_runs(con)[0]
    pid = repo.insert_proposal(con, run.id, "shortlist_to_club", payload, dv or approvals.current_data_version(db=con))
    if dv is None:  # the open reject form on a pending draft
        form = client.get("/queue").text.split(f'id="prop-{pid}"', 1)[1].split("</article>", 1)[0]
        assert "Why reject it? Required; it is kept with the decision" in form and 'name="reason"' in form and "required" in form
        assert "remembered for later problems" not in form
    r = client.post(f"/proposals/{pid}/reject", data={"reason": "Too old for our model"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    return pid, r.text


def test_reject_copy_says_what_memory_did(env):
    """Review C-I4: the closed row states the exclusion only when one was made."""
    client, con = env["client"], env["con"]
    # one named player: excluded
    one = {"title": "One", "player_id": 900001, "player_name": "Single Pick", "picks": [{"player_id": 900001, "name": "Single Pick"}]}
    pid, html = _reject_row(client, con, one)
    assert "Single Pick is excluded from later problems" in html and "Remembered" in html
    # two picks: nobody excluded
    two = {"title": "Two", "picks": [{"player_id": 900002, "name": "Pick A"}, {"player_id": 900003, "name": "Pick B"}]}
    _, html = _reject_row(client, con, two)
    assert "Nothing was added to memory" in html and "excluded from later problems" not in html
    # stale: nothing recorded
    stale = {"title": "Stale", "player_id": 900004, "player_name": "Old Pick"}
    _, html = _reject_row(client, con, stale, dv="2020-01-01-oldsnap")
    assert "Nothing was added to memory" in html
    # forgotten afterwards: the row says so instead of claiming nothing was added
    for pref in repo.list_preferences(con, "exclude_player"):
        if pref.value.get("proposal_id") == pid:
            memory.remove_preference(pref.id, db=con)
    q = client.get("/queue").text
    assert "Single Pick was excluded from later problems, then removed from memory" in q
    assert "becomes a default constraint" not in q


def test_pending_explanation_carries_its_failure_card(deferred):
    """Parked M7: a 4xx, 5xx or dead server on POST /explain must not leave the spinner up for good."""
    con, run = deferred["con"], deferred["run"]
    tpl = deferred["client"].app.state.templates.get_template("partials/explain.html")
    html = tpl.render(explanation=None, explanation_blocks=None, explanation_check="pending",
                      explanation_issue=None, run_id=run.id)  # fmt: skip
    assert '<template class="explain-fallback">' in html
    fallback = html.split('<template class="explain-fallback">', 1)[1]
    assert f'hx-post="/explain/{run.id}/retry"' in fallback and 'class="explain-issue"' in fallback
    assert "about four minutes" not in html
    assert "240 s" in html and "480 s" in html
    js = (settings.root / "frontend" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "explain-fallback" in js and "htmx.process" in js


# ---------------------------------------------------------------- Dressing Room port: new routes and blocks


def test_resolve_with_a_non_eu_cap_renders_a_linked_run_without_a_model_call(env):
    client, con, run = env["client"], env["con"], env["run"]
    before = len(repo.list_runs(con))
    r = client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "0"}, headers=HX)
    assert r.status_code == 200, r.text[:500]
    new = repo.list_runs(con)[0]
    assert len(repo.list_runs(con)) == before + 1 and new.id != run.id
    assert r.headers.get("HX-Push-Url") == f"/?run_id={new.id}"
    html = r.text
    assert 'id="result"' in html and "<html" not in html
    assert f"Re-solved from <a href=\"/?run_id={run.id}\">R-{run.id:04d}</a>" in html
    # the cap is a hard rule in the formal problem, and the segmented control shows 0 pressed
    assert "non-EU &le; 0" in html
    assert re.search(r'<button type="button" aria-pressed="true"[^>]*>0</button>', html)
    # a re-solve never spends on the explanation: the user asks for it
    assert "Write the explanation" in html and f'hx-post="/explain/{new.id}/retry"' in html
    assert f'hx-post="/explain/{new.id}"' not in html and "explain-failed" not in html
    assert repo.get_run(con, new.id).cost_usd in (0, 0.0, None)
    # the Runs page names the linked run and labels the tool row
    runs = client.get(f"/runs?run_id={new.id}").text
    assert f"Re-solve of R-{run.id:04d}" in runs and "Re-solve</span>" in runs
    # back to no cap
    assert client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": ""}, headers=HX).status_code == 200


def test_resolve_refuses_bad_caps_and_unknown_runs(env):
    client, con, run = env["client"], env["con"], env["run"]
    before = len(repo.list_runs(con))
    for bad in ("abc", "-1", "11"):  # 0 to repo.MAX_NON_EU (10) is accepted
        r = client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": bad}, headers=HX)
        assert r.status_code == 400 and "Nothing changed" in r.json()["detail"], bad
    assert client.post("/runs/999999/resolve", data={"max_non_eu": "1"}, headers=HX).status_code == 404
    assert len(repo.list_runs(con)) == before
    bare = TestClient(client.app, base_url=ORIGIN)  # no Origin header: the same-origin guard refuses it
    assert bare.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "1"}, headers=HX).status_code == 403


def test_runs_page_lists_questions_and_traces_the_selected_run(env):
    client, run = env["client"], env["run"]
    r = client.get(f"/runs?run_id={run.id}")
    assert r.status_code == 200
    html = r.text
    assert PDF_QUERY in html  # the Question column
    row = html.split(f'data-href="/runs?run_id={run.id}"', 1)[0].rsplit("<tr", 1)[1]
    assert 'aria-selected="true"' in row
    # the Gantt: each tool call as a labelled bar with its own duration, and the cost row
    assert 'class="gantt"' in html and "Find candidates" in html and "Solve" in html
    rr = repo.get_run(env["con"], run.id)
    assert "Reading the question" in html and f"{rr.input_tokens:,} / {rr.output_tokens:,}" in html
    assert client.get("/runs?run_id=999999").status_code == 404


def test_approve_keeps_the_note_and_moves_the_badge_out_of_band(env):
    """A club shortlist is written to the outbox on approval (backend/approvals OUTBOX_KINDS); the row says so,
    keeps the note, and the badge and Queue title travel out of band."""
    client, con = env["client"], env["con"]
    pid = repo.insert_proposal(con, env["run"].id, "shortlist_to_club", {"title": "Note draft", "player_id": 900010,
                               "player_name": "Note Pick"}, approvals.current_data_version(db=con))  # fmt: skip
    form = client.get("/queue").text.split(f'id="prop-{pid}"', 1)[1].split("</article>", 1)[0]
    assert "Approve and send to the club" in form and "nothing leaves it" in form
    pending = len(repo.list_proposals(con, "pending"))
    r = client.post(f"/proposals/{pid}/approve", data={"note": "Agreed with the head coach"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    html = r.text
    assert repo.get_proposal(con, pid).status == "sent"
    assert [d.reason for d in repo.list_decisions(con, pid) if d.action == "approve"] == ["Agreed with the head coach"]
    article = re.search(r"<article[^>]*>", html).group(0)
    assert 'data-acted="approve"' in article and "is-sent" not in article  # app.js plays the leaving shirts
    assert "Written to the outbox" in html and "Sent to the club" in html
    badge = re.search(r'<span class="badge" id="qbadge"[^>]*>', html).group(0)
    assert 'hx-swap-oob="true"' in badge
    title = re.search(r'<h1 id="qTitle"[^>]*>(.*?)</h1>', html, re.S)
    assert title and 'hx-swap-oob="true"' in title.group(0)
    left = pending - 1
    assert (f"{left} waiting for you" if left else "Nothing waiting") in title.group(1)
    assert "undo" not in html.lower() and client.post(f"/proposals/{pid}/undo", headers=HX).status_code == 404
    # a reload shows the row settled as sent, with no motion pending
    q = client.get("/queue").text.split(f'id="prop-{pid}"', 1)[0].rsplit("<article", 1)[1]
    assert "is-sent" in q and "data-acted" not in q


def test_other_kinds_wait_for_send_after_approval(env):
    client, con = env["client"], env["con"]
    pid = repo.insert_proposal(con, env["run"].id, "watch_change", {"title": "Watch change", "player_id": 900011,
                               "player_name": "Watch Pick"}, approvals.current_data_version(db=con))  # fmt: skip
    r = client.post(f"/proposals/{pid}/approve", data={"note": ""}, headers=HX)
    assert r.status_code == 200 and repo.get_proposal(con, pid).status == "approved"
    assert "Send to the club" in r.text and f'hx-post="/proposals/{pid}/send"' in r.text
    sent = client.post(f"/proposals/{pid}/send", headers=HX)
    assert sent.status_code == 200 and repo.get_proposal(con, pid).status == "sent"
    assert 'data-acted="send"' in sent.text and "is-sent" not in re.search(r"<article[^>]*>", sent.text).group(0)


def _report_dir(tmp_path, sweep: dict | None):
    d = tmp_path / "reports"
    d.mkdir()
    (d / "backtest.json").write_text(REPORT.read_text(encoding="utf-8"))
    if sweep is not None:
        (d / "sweep.json").write_text(json.dumps(sweep))
    return d / "backtest.json"


SWEEP = {
    "generated": "2026-11-25T10:00:00", "data_version": "dv-test", "tune_years": [2018, 2019], "holdout_years": [2020, 2021, 2022, 2023],
    "weights": {"default": {"lam": 1.0, "kappa": 0.5}, "chosen": {"lam": 0.5, "kappa": 0.5}, "rule": "best tune-years beat rate",
                "grid": [{"lam": lam, "kappa": k, "tune_beat": 0.70 + 0.01 * i, "tune_n": 400, "holdout_beat": 0.80, "holdout_n": 900,
                          "tune_left": 30 + i, "holdout_left": 70}
                         for i, (lam, k) in enumerate((lam, k) for lam in (0.0, 0.5, 1.0, 2.0) for k in (0.0, 0.5, 1.0))]},
    "min_minutes": {"default": 900, "chosen": 900, "rule": "best tune-years beat rate",
                    "grid": [{"value": v, "tune_beat": 0.7, "tune_n": 400, "pool_size_mean": 60} for v in (450, 900, 1350, 1800)]},
    "horizon_months": {"default": 24, "role": "robustness: the success definition, not tuned",
                       "grid": [{"value": v, "agent_beat": 0.8, "actual_beat": 0.7, "n": 900} for v in (12, 24, 36)]},
}  # fmt: skip


def test_backtest_why_these_numbers_reads_the_sweep_when_present(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, SWEEP), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert table.count("Backed by test") == 4 and "Sweep next" not in table  # 80% range, minutes, months, weights
    assert "450, 900, 1,350, 1,800" in table and "12, 24, 36 months" in table and "&ldquo;best tune-years beat rate&rdquo;" in table
    assert "&lambda; 0.5, &kappa; 0.5" in table and "2018 and 2019" in table
    grid = html.split('class="sweep"', 1)[1].split("</div>", 1)[0]
    assert grid.count('class="c run') == 12 and "chosen" in grid and "70.0%" in grid
    assert "30 picks left the covered leagues" in grid and "70 left" in grid  # tune_left and holdout_left in the tooltip
    assert "reports/sweep.json" in html


def test_backtest_why_these_numbers_says_sweep_next_when_absent(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, None), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert table.count("Sweep next") == 3 and table.count("Backed by test") == 1  # only the 80% range is tested
    assert "Convention" in table and "1,000 resamples" in table
    grid = html.split('class="sweep"', 1)[1].split("</div>", 1)[0]
    assert "not run yet" in grid and 'class="c run' not in grid


def test_backtest_bars_and_honest_read_come_from_the_report(env):
    html = env["client"].get("/backtest").text
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    so = raw["headline"]["sign_one"]
    bars = html.split('id="bars"', 1)[1].split("</section>", 1)[0]
    for k in ("agent", "youngest", "actual", "random", "most_minutes", "max_mv"):
        assert f"{100 * so[k]['beat_rate']:.1f}%" in bars, k
    assert 'class="bar-row agent"' in bars and 'class="bar-row club"' in bars
    yv = raw["panel"]["comparison"]["agent_vs_youngest"]["beat_rate"]["verdict"]
    if yv == "tie":
        assert "tied with &#34;sign the youngest player you can afford&#34;" in bars or 'tied with "sign the youngest' in bars


# ---------------------------------------------------------------- fix round: squad labels, citations, record line


SQUAD_Q = "Fill a centre-back and a striker with 8M EUR, nobody over 27"


def infeasible_parse(text, as_of, mem):
    # 50,000 EUR: under the fee model Dani Castellano (valued 150,000 EUR) is priced near 85,000 EUR on 2022-07-01,
    # so a 100,000 EUR budget found an EU left-back; under the flat ratio 100,000 EUR bought nobody
    c = Constraints(budget_eur=50_000, slots=[PositionSlot(position="Left-Back")], max_non_eu=0, target_league="ES1")
    return Spec(problem_type="sign_one", as_of=as_of, constraints=c, source_text=text), Usage(MODEL, input_tokens=900, output_tokens=200)


@pytest.fixture(scope="module")
def squad_env(tmp_path_factory):
    """Its own app and store: a squad ask with its explanation written, and one infeasible run."""
    from backend.agent.orchestrator import run_request

    tmp = tmp_path_factory.mktemp("squad")
    db_path = tmp / "app.db"
    app = create_app(db_path, parse=squad_parse, explain=squad_explain, outbox_dir=tmp / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with client_for(app) as client:
            assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
            assert post_ask(client, {"query": SQUAD_Q}).status_code == 200
            con = connect(db_path)
            run = repo.list_runs(con)[0]
            assert client.post(f"/explain/{run.id}", headers=HX).status_code == 200
            bad = run_request("A left-back for 50,000 euros, no non-EU places", AS_OF, parse=infeasible_parse, explain=None, db=con)
            yield {"client": client, "con": con, "run": run, "infeasible": bad.run_id, "tmp": tmp, "db_path": db_path}
            con.close()


def _squad(squad_env):
    con, run = squad_env["con"], squad_env["run"]
    srow = repo.latest_solution_for_spec(con, run.spec_id)
    return srow, squad_env["client"].get(f"/?run_id={run.id}").text


def _rails(html: str) -> list[str]:
    return html.split('<div class="rail-wrap">')[1:]


def test_squad_labels_follow_each_picks_own_position(squad_env):
    srow, html = _squad(squad_env)
    picks = srow.solution.picks
    order = [p.sub_position for p in picks]  # the solver's pick order; each rail follows its pick
    assert sorted(order) == ["Centre-Back", "Centre-Forward"]
    nouns = [o.lower() for o in order]
    rails = _rails(html)
    assert len(rails) == 2
    for rail, noun, other in zip(rails, nouns, nouns[::-1]):
        rail = rail.split('<div class="actions">', 1)[0]
        n = rail.count('<article class="hanger')
        assert rail.count(f"chance to beat a typical {noun}</span>") == n, noun
        assert f"chance to beat a typical {other}" not in rail
    # the pool chip is counted per position from the stored pool
    pts = srow.payload["view"]["pool_points"]
    chips = html.split('id="chips"', 1)[1].split("</div>", 1)[0]
    for pos, plural in (("Centre-Back", "centre-backs"), ("Centre-Forward", "centre-forwards")):
        mine = [p for p in pts if p["sub_position"] == pos]
        reach = sum(1 for p in mine if p["price_eur"] <= 8_000_000)
        assert f"{len(mine):,} {plural}, {reach:,} affordable" in chips, pos
    # "Best deals" draws one panel per picked position, each cut at the money left after the other pick
    deals = html.split('id="deals"', 1)[1].split("</section>", 1)[0]
    assert deals.count('<div class="deal-panel"') == 2
    for pos in order:
        assert f"<h4>{pos}</h4>" in deals, pos
    # one record line per position, each from that position's headline row
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    lines = re.findall(r'<p class="record">(.*?)</p>', html, re.S)
    assert len(lines) == 2
    for line, pos in zip(lines, order):
        key, noun = pos.lower().replace("-", "_"), pos.lower()
        row = raw["headline"]["sign_one"]["by_position"][key]
        assert f"{pos}, asked as a one-player question." in line
        assert f"{row['questions']:,} past {noun} questions" in line
        assert f"in {100 * row['agent']['beat_rate']:.0f}% of the {row['agent']['valued']:,} picks still in the data" in line


def test_squad_sensitivity_counts_the_solvers_own_changed_flags(squad_env):
    srow, html = _squad(squad_env)
    sens = srow.solution.sensitivity
    changed = sum(1 for c in sens if c["changed"])
    assert f"{changed} of {len(sens)} settings change the picks" in html


def test_sens_view_uses_changed_even_when_the_top_pick_is_the_same():
    from backend.api import context as cx

    sol = {"picks": [{"player_id": 1}, {"player_id": 2}], "runner_up": None,
           "sensitivity": [{"lam": 1.0, "kappa": 0.5, "top_pick_id": 1, "top_pick_name": "A B", "changed": False},
                           {"lam": 2.0, "kappa": 0.5, "top_pick_id": 1, "top_pick_name": "A B", "changed": True},
                           {"lam": 0.0, "kappa": 0.5, "top_pick_id": 9, "top_pick_name": "C D", "changed": True}]}  # fmt: skip
    v = cx.sens_view(sol, 1.0, 0.5, squad=True)
    assert v["changed"] == 2 and v["total"] == 3
    cls = {c["lam"]: c["cls"] for r in v["rows"] for c in r["cells"] if c}
    assert cls == {0.0: "m", 1.0: "k", 2.0: "m"}
    # a stored cell without the flag falls back to comparing the top pick
    old = {"picks": [{"player_id": 1}], "runner_up": {"player_id": 9},
           "sensitivity": [{"lam": 0.0, "kappa": 0.0, "top_pick_id": 9, "top_pick_name": "C D"}]}  # fmt: skip
    assert cx.sens_view(old, 1.0, 0.5)["rows"][0]["cells"][0]["cls"] == "r"


def test_squad_budget_ghost_sits_at_the_total_with_him_in_place():
    from backend.api import context as cx

    spec = Spec(problem_type="squad_fill", as_of=AS_OF, source_text="x",
                constraints=Constraints(budget_eur=30_000_000, slots=[PositionSlot(position="Centre-Back"),
                                        PositionSlot(position="Centre-Forward")]))  # fmt: skip
    sol = {"picks": [{"name": "Ann Back", "sub_position": "Centre-Back", "price_eur": 23_330_000},
                     {"name": "Cee Forward", "sub_position": "Centre-Forward", "price_eur": 6_000_000}],
           "deciding_constraint": "budget: Dee Striker scores EUR 9,000,000 against EUR 8,000,000 for Cee Forward but costs "
                                  "EUR 7,470,000, EUR 800,000 over the EUR 6,670,000 available. Higher-scoring candidates "
                                  "kept out by one constraint: budget 2."}  # fmt: skip
    pool = [{"name": "Dee Striker", "sub_position": "Centre-Forward", "price_eur": 7_470_000}]
    v = cx.budget_view(spec, sol, pool)
    g = v["ghost"]
    assert g["total_with"] == 30_800_000 and g["replaces_surname"] == "Forward" and g["noun"] == "centre-forward"
    assert g["available"] == 6_670_000 and g["sentence"].endswith("available.")
    assert v["ghost_pct"] > v["cap_pct"]  # over the line on the total scale, as the text says
    html = Path(__file__).parents[2] / "frontend" / "templates" / "partials" / "result.html"
    assert "in {{ gh.replaces_surname }}'s place the total would be" in html.read_text(encoding="utf-8")


def test_every_number_on_every_shirt_cites_its_source(squad_env):
    srow, html = _squad(squad_env)
    hangers = [p for rail in _rails(html) for p in rail.split('<div class="actions">', 1)[0].split('<article class="hanger')[1:]]
    assert len(hangers) >= 3
    for h in hangers:
        name = re.search(r'aria-label="Rank \d+, ([^"]+)"', '<article class="hanger' + h).group(1)
        for label in (f"Price of {name}", f"Value in 2 years of {name}", f"Plays regularly, {name}",
                      f"Chance to beat a typical"):  # fmt: skip
            assert f"Source for {label}" in h, (name, label)
        assert "no source" not in h


def test_sign_one_verdict_and_hangers_cite_their_sources(env):
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    verdict = html.split('id="verdict"', 1)[1].split("</div>", 1)[0]
    assert re.search(r'Source for Why [^"]+ first', verdict) and "Solver output" in verdict
    hangers = html.split('<div class="actions">', 1)[0].split('<article class="hanger')[1:]
    assert len(hangers) > 1
    for h in hangers[1:]:  # not only the first shirt
        assert "Source for Price of " in h and "Source for Value in 2 years of " in h and "Source for Plays regularly, " in h


def test_record_line_names_its_denominator_and_backtest_date(env):
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    row = raw["headline"]["sign_one"]["by_position"]["left_back"]
    n, valued = row["questions"], row["agent"]["valued"]
    line = re.search(r'<p class="record">(.*?)</p>', html, re.S).group(1)
    assert "<b>Backtest of 25 Nov 2026</b>" in line and raw["data_version"] in line
    assert (f"beat the median left-back in {100 * row['agent']['beat_rate']:.0f}% of the {valued:,} picks still in the data "
            f"({n - valued:,} of {n:,} left the covered leagues)") in line  # fmt: skip
    assert "headline.sign_one.by_position.left_back" in line


def test_record_note_when_the_report_is_newer_than_the_explanation(squad_env, tmp_path):
    import os
    import time

    from backend.api import context as cx

    con, run = squad_env["con"], squad_env["run"]
    copy = tmp_path / "backtest.json"
    copy.write_text(REPORT.read_text(encoding="utf-8"))
    old = time.time() - 3 * 24 * 3600
    os.utime(copy, (old, old))
    assert cx.ask_context(con, run.id, report_path=copy)["record_stale"] is False
    os.utime(copy, None)  # rewritten after the run: same generated date, newer file
    ctx = cx.ask_context(con, run.id, report_path=copy)
    assert ctx["record_stale"] is True and ctx["explanation"]
    app = create_app(squad_env["db_path"], backtest_path=copy, warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get(f"/?run_id={run.id}").text
    assert "The explanation below was written against an earlier backtest" in html
    # rule 1: the run's stored backtest is on another snapshot
    payload = {"backtest": {"data_version": "older", "generated": "2026-11-25"}}
    assert cx.report_is_newer(json.loads(REPORT.read_text(encoding="utf-8")), None, payload, "2099-01-01 00:00:00")
    # rule 2: the run was created on an earlier day than the report
    assert cx.report_is_newer({"report": {"generated": "2026-11-25"}}, None, {}, "2026-11-24 23:00:00")
    assert not cx.report_is_newer({"report": {"generated": "2026-11-25"}}, None, {}, "2026-11-26 01:00:00")
    assert not cx.report_is_newer(None, None, {}, "2026-11-24 23:00:00")


def test_record_view_reads_denominators_and_falls_back_without_them():
    from backend.api import context as cx

    rep = {"data_version": "dv", "report": {"generated": "2026-11-05", "headline_years": [2020, 2021, 2023]},
           "headline": {"sign_one": {"by_position": {"left_back": {"questions": 230, "agent": {"beat_rate": 0.865, "valued": 207},
                                                                    "actual": {"beat_rate": 0.75, "valued": 225}}}}}}  # fmt: skip
    r = cx.record_view(rep, {}, "Left-Back")
    assert (r["n"], r["valued"], r["left"], r["label"], r["years"]) == (230, 207, 23, "5 Nov 2026", None)  # no raw list
    stored = {"backtest": {"generated": "2026-11-01", "data_version": "dv",
                           "positions": {"Left-Back": {"questions": 333, "agent_beat_rate": 0.84, "actual_beat_rate": 0.77}}}}  # fmt: skip
    f = cx.record_view(None, stored, "Left-Back")
    assert f["from_report"] is False and f["valued"] is None and f["n"] == 333 and f["label"] == "1 Nov 2026"


# ---------------------------------------------------------------- fix round: re-solve to Queue, cap control


def test_resolved_run_files_its_own_shortlist_once(squad_env):
    client, con, run = squad_env["client"], squad_env["con"], squad_env["run"]
    r = client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "0"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    new = repo.list_runs(con)[0]
    html = r.text
    assert f'<form class="to-queue" method="post" action="/runs/{new.id}/queue">' in html
    assert "File in Queue and review" in html and "Not in the Queue until you file it" in html
    # a normal run keeps the plain link
    assert '<a class="btn btn-primary" href="/queue" id="toQueue">' in client.get(f"/?run_id={run.id}").text
    before = len(repo.list_proposals(con))
    bare = TestClient(client.app, base_url=ORIGIN)
    assert bare.post(f"/runs/{new.id}/queue", follow_redirects=False).status_code == 403
    q = client.post(f"/runs/{new.id}/queue", follow_redirects=False)
    assert q.status_code == 303 and q.headers["location"] == "/queue"
    mine = [p for p in repo.list_proposals(con) if p.run_id == new.id]
    assert len(repo.list_proposals(con)) == before + 1 and len(mine) == 1
    assert mine[0].kind == "shortlist_to_club" and mine[0].payload["source"] == "ask"
    assert f"Re-solved from R-{run.id:04d} with at most 0 non-EU players." in mine[0].payload["reason"]
    # idempotent: a second post files nothing new, and the page now names the draft
    assert client.post(f"/runs/{new.id}/queue", follow_redirects=False).status_code == 303
    assert len(repo.list_proposals(con)) == before + 1
    page = client.get(f"/?run_id={new.id}").text
    assert f"Filed in the Queue as P-{mine[0].id:04d}" in page and ">Review in Queue<" in page
    assert client.post("/runs/999999/queue", follow_redirects=False).status_code == 404
    assert client.post(f"/runs/{squad_env['infeasible']}/queue", follow_redirects=False).status_code == 400


def test_cap_control_offers_every_cap_the_route_accepts(squad_env):
    from backend.api import routes

    html = squad_env["client"].get(f"/?run_id={squad_env['run'].id}").text
    seg = html.split('id="euSeg"', 1)[1].split("</div>", 1)[0]
    labels = re.findall(r"<button[^>]*>([^<]+)</button>", seg)
    assert labels == ["No cap"] + [str(i) for i in range(routes.MAX_NON_EU + 1)]


def test_infeasible_run_still_shows_the_cap_control(squad_env):
    rid = squad_env["infeasible"]
    html = squad_env["client"].get(f"/?run_id={rid}").text
    assert "No player satisfies every rule" in html
    seg = html.split('id="euSeg"', 1)[1].split("</div>", 1)[0]
    assert seg.count(f'hx-post="/runs/{rid}/resolve"') == repo.MAX_NON_EU + 1 and " disabled>" not in seg  # every cap but the current 0
    assert "No selection meets every rule with 0 non-EU places free" in html


def test_queue_reason_names_the_question_once_with_its_clarification():
    from backend.api import context as cx

    spec = Spec(problem_type="sign_one", as_of=AS_OF, source_text="x",
                constraints=Constraints(budget_eur=15_000_000, slots=[PositionSlot(position="Left-Back")]))  # fmt: skip
    q = f"a left back  under 3M who fits LaLiga{cx.CLARIFY_MARKER} 30M"
    lead = cx.ask_lead(spec, q)
    assert lead == 'Answer to "a left back under 3M who fits LaLiga" (clarified: 30M) as of 2022-07-01, budget EUR 15.0M.'
    assert lead.count("Answer to") == 1
    assert cx.ask_lead(spec, "plain question") == 'Answer to "plain question" as of 2022-07-01, budget EUR 15.0M.'


# ---------------------------------------------------------------- fix round: unreadable reports never 500


@pytest.mark.parametrize("sweep", [
    "{not json",
    {"weights": {"default": 1.0, "grid": []}},
    {"weights": {"default": 1.0, "chosen": {"lam": 1.0, "kappa": 0.5}, "grid": [{"lam": 1.0, "kappa": 0.5, "tune_beat": 0.8}]}},
    {"weights": {"chosen": [1.0, 0.5], "grid": [{"lam": 1.0, "kappa": 0.5, "tune_beat": 0.8}]}},
    {"weights": {"chosen": {"lam": 1.0, "kappa": 0.5}}},
    {"weights": {"chosen": {"lam": 1.0, "kappa": 0.5}, "grid": [{"lam": 1.0, "kappa": 0.5}]}, "min_minutes": {"grid": "x"}},
    {"weights": {"chosen": {"lam": 1.0, "kappa": 0.5}, "grid": [{"lam": 1.0, "kappa": 0.5}]}, "tune_years": "2018"},
    [1, 2],
], ids=["garbage", "default-number", "default-number-full", "chosen-list", "no-grid", "bad-block", "bad-years", "list"])
def test_malformed_sweep_falls_back_to_sweep_next_with_a_note(tmp_path, sweep):
    path = _report_dir(tmp_path, None)
    (path.parent / "sweep.json").write_text(sweep if isinstance(sweep, str) else json.dumps(sweep))
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200
    table = r.text.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert table.count("Sweep next") == 3
    assert "reports/sweep.json is there but could not be read" in r.text


def test_absent_sweep_has_no_unreadable_note_and_cites_the_code_constants(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, None), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    assert "could not be read" not in html
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert "900 minutes" in table and "Source: backend/agent/spec.py, Constraints.min_prev_minutes default" in table
    assert "24 months" in table and "Source: backend/agent/rigor.py, GROWTH_HORIZON_MONTHS" in table
    assert "&lambda; 0.5, &kappa; 0.0" in table and "Source: backend/agent/spec.py, Weights defaults" in table
    # the not-yet-run grid outlines the cell the code uses today
    assert 'class="c cur" aria-label="λ 0.5, κ 0, not run yet"' in html


@pytest.mark.parametrize("body", ["{half a report", json.dumps({"panel": [1]}), json.dumps({"panel": {"windows": [{}]}})],
                         ids=["garbage", "panel-list", "missing-keys"])
def test_unreadable_backtest_report_never_500(tmp_path, body):
    path = tmp_path / "backtest.json"
    path.write_text(body)
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200 and "The backtest report could not be read" in r.text


def test_settle_view_ignores_an_infinite_mover_count():
    from backend.api import context as cx

    for bad in (float("inf"), float("-inf"), float("nan")):
        v = cx.settle_view({"adaptation_rate": 0.5, "adaptation_n": bad, "league_id": "NL1"}, "LaLiga", "ES1")
        assert v["n"] is None
    assert cx.settle_view({"adaptation_rate": 0.5, "adaptation_n": 19, "league_id": "NL1"}, "LaLiga", "ES1")["n"] == 19


@pytest.mark.parametrize("adopted, shown, note", [
    (None, "&lambda; 0.5, &kappa; 0.5", False),  # an older file: the chosen cell stands in
    ({"lam": 0.5, "kappa": 0.5}, "&lambda; 0.5, &kappa; 0.5", False),
    ({"lam": 1.0, "kappa": 0.5}, "&lambda; 1.0, &kappa; 0.5", True),  # chosen but not adopted: say so
])
def test_weights_row_shows_the_setting_in_use(tmp_path, adopted, shown, note):
    sweep = json.loads(json.dumps(SWEEP))
    if adopted is not None:
        sweep["weights"]["adopted"] = adopted
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, sweep), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert shown in table
    assert ("not adopted" in table) is note


# ---------------------------------------------------------------- the Ask URL keeps the run (Phase C)


def status_parse(text, as_of, mem):
    """One parse per status: a question first, an answer once clarified, an infeasible ask, and a failure."""
    from backend.api import context as cx

    use = Usage(MODEL, input_tokens=900, output_tokens=200)
    if text.startswith("CLARIFY") and cx.CLARIFY_MARKER not in text:
        c = Constraints(budget_eur=0, slots=[PositionSlot(position="Left-Back")])
        return Spec(problem_type="sign_one", as_of=as_of, constraints=c, status="needs_clarification",
                    clarification_question="What is the transfer budget?", source_text=text), use  # fmt: skip
    if text.startswith("INFEASIBLE"):
        return infeasible_parse(text, as_of, mem)
    if text.startswith("NOBODY"):  # nobody at the position is 15: the age rule leaves an empty pool
        c = Constraints(budget_eur=20_000_000, slots=[PositionSlot(position="Left-Back")], age_min=15, age_max=15, target_league="ES1")
        return Spec(problem_type="sign_one", as_of=as_of, constraints=c, source_text=text), use
    if text.startswith("PRIOR"):  # a run stored at the earlier hand-set default weights
        from backend.agent.spec import Weights

        return pdf_spec(as_of).model_copy(update={"source_text": text, "weights": Weights(lam=1.0, kappa=0.5)}), use
    if text.startswith("BOOM"):
        raise RuntimeError("stub parse failure")
    return pdf_spec(as_of).model_copy(update={"source_text": text}), use


@pytest.fixture(scope="module")
def status_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("status")
    app = create_app(tmp / "app.db", parse=status_parse, explain=None, outbox_dir=tmp / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with client_for(app) as client:
            assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
            yield {"client": client, "db_path": tmp / "app.db"}


def _pushed(r) -> int:
    url = r.headers.get("HX-Push-Url") or ""
    m = re.fullmatch(r"/\?run_id=(\d+)", url)
    assert m, url
    return int(m.group(1))


def test_ask_pushes_the_run_url_for_every_status(status_env):
    """Reload or a shared link reopens the run, not the empty page: /ask answers with HX-Push-Url /?run_id=N."""
    client = status_env["client"]
    con = connect(status_env["db_path"])
    try:
        seen = {}
        for q in ("A left back under 3M who fits LaLiga", "CLARIFY a left back", "INFEASIBLE left back", "BOOM left back"):
            r = post_ask(client, {"query": q})
            assert r.status_code == 200, r.text[:300]
            rid = _pushed(r)
            run = repo.get_run(con, rid)
            assert run is not None and run.status, rid
            seen[q.split()[0]] = (rid, run.status)
        assert seen["CLARIFY"][1] == "needs_clarification" and seen["BOOM"][1] == "error"
        # answering the question is a new run, and its URL is pushed too
        r = post_ask(client, {"query": "CLARIFY a left back", "clarification": "3M"})
        assert r.status_code == 200 and _pushed(r) > seen["BOOM"][0]
        assert repo.get_run(con, _pushed(r)).status == "ok"
        # a plain form post (no JS) is a full page, so it needs no header
        assert "HX-Push-Url" not in client.post("/ask", data={"query": "A left back"}).headers
    finally:
        con.close()


def test_run_url_reopens_every_status(status_env):
    client = status_env["client"]
    ids = {}
    for q in ("A left back under 3M who fits LaLiga", "CLARIFY a left back", "INFEASIBLE left back", "BOOM left back"):
        ids[q.split()[0]] = _pushed(post_ask(client, {"query": q}))
    pages = {k: client.get(f"/?run_id={v}") for k, v in ids.items()}
    for k, r in pages.items():
        assert r.status_code == 200 and "Traceback" not in r.text, k
    ok = pages["A"].text
    assert 'id="askExpert"' in ok and "class=\"hanger pick" in ok
    clar = pages["CLARIFY"].text
    assert "What is the transfer budget?" in clar and 'name="clarification"' in clar
    assert '<input type="hidden" name="query" value="CLARIFY a left back">' in clar
    inf = pages["INFEASIBLE"].text
    assert 'id="euSeg"' in inf  # the infeasible card keeps the control that can fix it
    assert "stub parse failure" in pages["BOOM"].text
    # the question run's form still answers it
    r = post_ask(client, {"query": "CLARIFY a left back", "clarification": "3M"})
    assert r.status_code == 200 and "class=\"hanger pick" in r.text
    # Back after htmx's history cache is gone: htmx swaps this answer into <body>, so it must be the full page
    restore = HX | {"HX-History-Restore-Request": "true"}
    for url in (f"/?run_id={ids['A']}", f"/runs?run_id={ids['A']}"):
        page = client.get(url, headers=restore).text
        assert "<html" in page and '<nav class="sb-nav"' in page, url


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


def test_scatter_label_that_cannot_fit_pokes_out_least():
    """Every side off the plot (a long name on a tiny plot corner): take the side least outside, never a far one."""
    from backend.api.context import scatter_view

    def pt(pid, name, price, ev, pick=False):
        return {"player_id": pid, "name": name, "price_eur": price, "ev_eur": ev, "is_pick": pick, "is_runner_up": False}

    name = "Averyveryveryveryveryveryveryveryveryveryverylongsurnamethatcannotfitanywhere"
    sc = scatter_view([pt(1, "A", 1e6, 1e6), pt(2, "B", 2e6, 2e6), pt(3, "Z " + name, 1.5e6, 1.5e6, pick=True)], 2e6)
    lab = next(d["label"] for d in sc["dots"] if "label" in d)
    x0, y0, x1, y1 = lab["box"]
    out = max(0, sc["l"] - x0) + max(0, x1 - (sc["w"] - sc["r"])) + max(0, sc["t"] - y0) + max(0, y1 - (sc["h"] - sc["b"]))
    width = x1 - x0
    assert out < width - (sc["w"] - sc["l"] - sc["r"]) / 2, lab  # less than the far side would poke out


def test_candidates_row_counts_zero_and_mismatch():
    from backend.api.context import candidates_view

    spec = pdf_spec(AS_OF)
    aged = spec.model_copy(update={"constraints": spec.constraints.model_copy(update={"age_min": 23, "age_max": 23})})
    form = {"variables": "One binary x_i for each of 482 candidates"}
    assert "the age rule leaves 0." in candidates_view(form, aged, 0, 0, "centre-forwards")
    assert "0 of them affordable" not in candidates_view(form, aged, 0, 0, "centre-forwards")
    assert candidates_view({"variables": "each of 0 candidates"}, aged, 37, 5, "centre-forwards") is None
    plain = candidates_view(form, spec, 470, 31, "left-backs")
    assert plain.startswith("482 left-backs in the pool; 470 have a price and a value, 31 of them affordable"), plain


def test_age_rule_that_leaves_nobody_says_zero(status_env):
    """An empty stored pool is a count, not a missing one: the Candidates row says the age rule leaves 0."""
    from backend.api import context as cx

    client = status_env["client"]
    rid = _pushed(post_ask(client, {"query": "NOBODY left back"}))
    con = connect(status_env["db_path"])
    try:
        ctx = cx.ask_context(con, rid)
    finally:
        con.close()
    assert ctx.get("pool_points") == [], (ctx["spec"].status, ctx.get("pool_points"))
    assert "the age rule leaves 0." in (ctx.get("candidates_text") or ""), ctx.get("candidates_text")
    assert "the age rule leaves 0." in client.get(f"/?run_id={rid}").text


def test_weights_row_names_the_earlier_default(status_env):
    client = status_env["client"]
    old = client.get(f"/?run_id={_pushed(post_ask(client, {'query': 'PRIOR left back'}))}").text
    row = re.search(r"<dt>Weights</dt><dd>(.*?)</dd>", old).group(1)
    assert "the earlier hand-set default, which reports/sweep.md calls the prior" in row and "set for this question" not in row
    new = client.get(f"/?run_id={_pushed(post_ask(client, {'query': 'A left back under 3M'}))}").text
    assert "the default, tuned on the 2018 and 2019 backtest windows" in new


# ---------------------------------------------------------------- the ask flow: charts, clarification, progress


def test_stored_run_face_has_deals_money_steps_and_the_low_end_line(env):
    """The PDF run draws "Best deals" and "What more money buys" from the stored view, puts the low-end line on
    the pick card, and closes its steps under a summary rebuilt from the run's own tool_calls rows."""
    from backend.api import context as cx

    con, run = env["con"], env["run"]
    ctx = cx.ask_context(con, run.id, report_path=REPORT)
    deals, mc, steps = ctx["deals"], ctx["money_curve"], ctx["steps"]
    assert deals and len(deals["panels"]) == 1
    pn = deals["panels"][0]
    for lay in ("in", "all"):
        for sz in ("w", "m", "n"):
            dots = pn["layouts"][lay][sz]["dots"]
            assert [d["c"] for d in dots].count("pk") == 1  # the pick is marked once in every drawing
    tip = next(iter(pn["tips"].values())) if isinstance(pn["tips"], dict) else pn["tips"][0]
    assert tip["src"] and {r[0] for r in tip["rows"]} >= {"Value in 2 years", "Fee", "Minutes bonus", "Risk"}
    assert mc and mc["asked"] is not None and len(mc["steps"]) >= 2
    assert all(s["src"].startswith("Re-solve of this question") for s in mc["tips"])
    rows = {t.tool for t in repo.list_tool_calls(con, run.id)}
    assert steps and [s["key"] for s in steps["stages"]] == [k for k in ("parse_request", "query_players", "estimate_value", "squad_as_of", "solve_spec", "budget_curve", "player_history", "backtest_spec") if k in rows]
    assert all(s["source"].startswith("tool_calls row") for s in steps["stages"])
    html = env["client"].get(f"/?run_id={run.id}").text
    assert 'id="money"' in html and 'id="runSummary"' in html and 'aria-controls="stepsBox"' in html
    assert re.search(r'<span class="lowline">Low end EUR [\d.]+[MK]?, (below|above|at) his EUR [\d.]+[MK]? fee</span>', html)
    assert "—" not in html.split('id="charts"', 1)[1]  # no em dashes in the new sections


def test_steps_view_groups_rows_per_stage_and_names_them():
    from types import SimpleNamespace as NS

    from backend.api.context import steps_view

    def row(i, tool, n=None, ms=10):
        return NS(id=i, tool=tool, row_count=n, duration_ms=ms)

    v = steps_view([row(1, "parse_request", ms=4200), row(2, "query_players", 320, 250), row(3, "solve_spec", 1),
                    row(4, "player_history", 40), row(5, "player_history", 41), row(6, "explain")])  # fmt: skip
    assert [s["key"] for s in v["stages"]] == ["parse_request", "query_players", "solve_spec", "player_history"]
    assert v["stages"][1]["detail"] == "320 in the pool" and v["stages"][1]["source"] == "tool_calls row 2"
    assert v["stages"][3]["detail"] == "2 players" and v["stages"][3]["source"] == "tool_calls rows 4 to 5"
    assert v["total_ms"] == 4200 + 250 + 10 + 20 and v["n"] == 4
    assert steps_view([row(1, "explain")]) is None


def test_curve_view_steps_marks_the_asked_budget_and_names_where_nobody_fits():
    from backend.api.context import curve_view

    def pt(b, obj, pid=None, asked=False):
        return {"budget_eur": b, "objective_eur": obj, "asked": asked,
                "picks": [{"player_id": pid, "name": f"Player {pid}", "sub_position": "Left-Back"}] if pid else []}  # fmt: skip

    curve = [pt(1e6, None), pt(2e6, 5e5, 1), pt(3e6, 9e5, 2, asked=True), pt(4e6, 9e5, 2), pt(6e6, 2e6, 3)]
    pool = [{"player_id": 1, "price_eur": 1.5e6}, {"player_id": 2, "price_eur": 2.5e6}, {"player_id": 3, "price_eur": 5e6}]
    v = curve_view(curve, pool, "2022-07-01")
    assert v["n"] == 4 and v["asked"] == 1 and v["nobody"] == "EUR 1.00M"
    assert [s["names"] for s in v["steps"]] == ["3", "2", "same pick", "3"] or [s["changed"] for s in v["steps"]] == [True, True, False, True]
    w = v["sizes"]["w"]
    assert [d["c"] for d in w["dots"]].count("pk") == 1 and w["bud_x"] is not None
    assert any(lab["cur"] for lab in w["labels"])  # the asked budget's pick is always labelled
    assert v["tips"][2]["note"] == "Same pick as the step before."
    assert curve_view([pt(1e6, None)], pool, "2022-07-01") is None and curve_view(None, pool, "2022-07-01") is None


def test_squad_view_reads_every_departure_loans_and_empty_places():
    from backend.api.context import squad_view

    sf = {"position": "Left-Back", "as_of": "2022-07-01", "places": 3, "held": 3, "minutes_source": "appearances: club 150",
          "rows": [{"player_id": 9, "name": "New Back", "age": 20.4, "minutes_share": None, "status": "signing"},
                   {"player_id": 7, "name": "Old Back", "age": 29, "minutes_share": 0.7, "status": "holding"}],
          "departures": [{"player_id": 5, "name": "Gone Mid", "age": 30, "sub_position": "Defensive Midfield", "price_eur": 1.6e7,
                          "ev_eur": 7e6, "minutes_share": 0.53, "objective_contrib": 6e6, "mode": "sell"},
                         {"player_id": 6, "name": "Lent Wing", "age": 21, "sub_position": "Left Winger", "price_eur": 2e6,
                          "ev_eur": 1e6, "minutes_share": 0.1, "objective_contrib": -2e5, "mode": "loan"}],
          "cells": [{"player_id": 7, "name": "Old Back", "pos": "Left-Back", "age": 29, "status": "holding"},
                    {"player_id": 5, "name": "Gone Mid", "pos": "Defensive Midfield", "age": 30, "status": "sold"},
                    {"player_id": 6, "name": "Lent Wing", "pos": "Left Winger", "age": 21, "status": "sold", "mode": "loan"},
                    {"player_id": 9, "name": "New Back", "pos": "Left-Back", "age": 20, "status": "signing"},
                    {"player_id": None, "name": None, "pos": None, "age": None, "status": None}]}  # fmt: skip
    v = squad_view(sf, {"picks": [{"player_id": 9, "price_eur": 1.2e7, "club_name": "Rennes"}]})
    assert [r["status"] for r in v["rows"]] == ["signing", "holding"] and v["rows"][0]["share"] is None
    assert [(d["name"], d["mode"]) for d in v["deps"]] == [("Gone Mid", "sold"), ("Lent Wing", "loaned")]
    assert v["dep"]["ev"] == 7e6 and v["dep"]["share"] == 0.53 and v["dep"]["obj"] == 6e6
    assert [c["mode"] for c in v["cells"] if c["status"] == "sold"] == ["sold", "loaned"] and v["cells"][-1]["status"] == "empty"
    lede = "".join(x["t"] for x in v["lede"])
    assert "Gone Mid and Lent Wing" in lede and "departures that keep the best total score" in lede
    assert squad_view(None, {}) is None and squad_view({"rows": []}, {}) is None


def test_clarify_view_lists_the_asked_slot_first_and_the_later_gaps():
    from backend.api.context import clarify_view

    spec = Spec(problem_type="sign_one", as_of=AS_OF, constraints=Constraints(budget_eur=3e6, slots=[]), status="needs_clarification",
                clarification_question="Which position?", source_text="someone under 3M")  # fmt: skip
    c = {"slot": "position", "missing": ["position", "league"], "question": "Which position should I fill?",
         "options": [{"value": f"P{i}", "label": f"P{i}"} for i in range(10)], "understood": [{"slot": "budget", "label": "Budget", "value": "EUR 3,000,000"}]}  # fmt: skip
    v = clarify_view(c, spec)
    assert v["missing"] == "Position" and v["later"] == ["Your league"] and len(v["options"]) == 8 and len(v["more"]) == 2
    assert v["why"] and v["first"] == "someone under 3M" and v["understood"][0]["label"] == "Budget"
    assert clarify_view(None, spec) is None and clarify_view({"slot": "budget"}, spec) is None


def test_progress_partial_shows_the_running_step_and_the_clarified_answer():
    from jinja2 import Environment, FileSystemLoader, StrictUndefined

    from backend.api.app import FRONTEND

    env = Environment(loader=FileSystemLoader(FRONTEND / "templates"), autoescape=True, undefined=StrictUndefined)
    st = [{"key": "parse_request", "label": "Reading your question", "state": "done", "ms": 4210, "detail": None, "source": "tool_calls row 52"},
          {"key": "query_players", "label": "Building the pool", "state": "running", "ms": None, "detail": None, "source": None},
          {"key": "squad_as_of", "label": "Reading your squad", "state": "skipped", "ms": None, "detail": None, "source": None},
          {"key": "solve_spec", "label": "Solving", "state": "waiting", "ms": None, "detail": None, "source": None}]  # fmt: skip
    html = env.get_template("partials/progress.html").render(job="J1", query="someone under 3M\n\nAnswer to your question: Left-Back", stages=st, done=False)
    assert html.lstrip().startswith('<div id="result" class="result progress"')  # app.js applies polls in place by this prefix
    assert 'hx-get="/ask/job/J1"' in html and 'hx-trigger="every 500ms"' in html
    assert '<h2 id="work-h" aria-live="polite">Building the pool</h2>' in html
    assert "<span>Your answer</span>Left-Back" in html and "<span>You asked</span>someone under 3M" in html
    assert "Reading your squad" not in html and "4.2 s" in html and "tool_calls row 52" in html
    done = env.get_template("partials/progress.html").render(job="J1", query="q", stages=[dict(s, state="done") for s in st], done=False)
    assert "Putting the answer together" in done


def test_hx_ask_returns_progress_then_the_answer_and_unknown_jobs_404(env):
    from backend.api import progress

    client = env["client"]
    progress.jobs_for(client.app).mode = "inline"
    r = client.post("/ask", data={"query": PDF_QUERY}, headers=HX)
    assert r.status_code == 200 and 'class="result progress"' in r.text and r.headers.get("X-Job-Id")
    done = client.get(f"/ask/job/{r.headers['X-Job-Id']}", headers=HX)
    assert done.status_code == 200 and 'class="result progress"' not in done.text and 'id="runSummary"' in done.text
    assert client.get("/ask/job/no-such-job", headers=HX).status_code == 404


def test_offline_offer_names_its_reason(env):
    """The re-solve offer and the pending line carry a forced variant (TDA_PARSER=offline with a key)."""
    tpl = env["client"].app.state.templates.get_template("partials/explain.html")
    base = dict(explanation=None, explanation_blocks=None, explanation_issue=None, run_id=1,
                explanation_requested=False, explain_offline_now=True)  # fmt: skip
    offer_key = tpl.render(explanation_check="unavailable", explain_offline_reason="no_key", **base)
    offer_forced = tpl.render(explanation_check="unavailable", explain_offline_reason="forced", **base)
    assert "No Claude key is set" in offer_key
    assert "TDA_PARSER=offline is set" in offer_forced and "No Claude key" not in offer_forced
    pend = tpl.render(explanation_check="pending", explain_offline_reason="forced", **(base | {"explanation_requested": True}))
    assert "(TDA_PARSER=offline is set)" in pend and "no Claude key" not in pend
