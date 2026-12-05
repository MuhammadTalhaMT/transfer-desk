"""Control panel routes, Ask: the answer, reveal, explain, re-solve, the offline reader, the squad answer, the run URL
and the Ask charts and progress.

Control panel routes. The LLM is faked by injecting parse/explain (as in tests/agent/test_orchestrator.py);
data, models, solver, queue and clock are real. No test calls the Anthropic API: ANTHROPIC_API_KEY is
removed from the environment for every test, and the no-key tests use the default reader, which is then the
offline reader (backend/agent/offline_parse.py), so no client is built.

The clock is set to 2022-07-01 in a temporary state database, so the cached 2022-07-01 model bundle is
reused (a cold cache trains it once, about 90 s).

Shared fixtures and helpers: tests/api/routes_common.py (split from the former tests/api/test_routes.py).
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.app import create_app
from backend.config import settings
from backend.store import repo
from backend.store.db import connect

from tests.api.routes_common import (  # noqa: F401  (no_key and the env fixtures are used by pytest)
    AS_OF,
    HX,
    MODEL,
    OFFLINE_LINE,
    ORIGIN,
    PDF_QUERY,
    REPORT,
    _offline_app,
    client_for,
    env,
    fake_parse,
    no_key,
    pdf_spec,
    pick_name,
    post_ask,
    squad_explain,
    squad_parse,
)


# ---------------------------------------------------------------- ask, reveal in live mode, offline reader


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
    # POST /ask already filed this run's draft, so the action reads as a review, not a send
    assert 'class="hanger pick"' in html and "Review in Approvals" in html and 'id="verdict"' in html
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
        assert "The clock is not set" in page.text
        assert "Outcomes after this date stay hidden" not in page.text
        assert 'class="mb-dot"' in page.text  # the strip shows, so the menu button's dot does too
        assert 'id="latestBtn"' not in page.text  # nothing to clear: the clock is already clear
    finally:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)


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
    # a run that stored scores draws "Best deals" on the face, not the price-against-value scatter
    assert 'id="deals"' in r.text and 'id="scatter"' not in r.text and stored["model_bundle"] in r.text
    pick = stored["players"][str(repo.latest_solution_for_spec(env["con"], env["run"].spec_id).solution.picks[0].player_id)]
    assert pick["club_name"] in r.text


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
    """The failure card re-runs the explain step for this run, never the ask."""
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
    """A long label such as "Runner-up Eduardo Quaresma" must not run off the card at 390 px. The scatter is one viewBox that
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
    """An unexpected error must still swap in (HTMX does not swap a 500), with the Retry."""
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
    a plain form post without JS; js/ask.js sends it through #askForm, whose hx-disabled-elt covers every example."""
    html = env["client"].get("/").text
    form = re.search(r'<form class="qrow" id="askForm"[^>]*>', html).group(0)
    assert 'hx-indicator="#solveBtn"' in form
    assert 'hx-disabled-elt="#solveBtn, .examples button"' in form
    ex = html.split('<div class="tryone examples">', 1)[1].split("</ul>", 1)[0]
    forms = re.findall(r'<form action="/ask" method="post"><input type="hidden" name="query" value="([^"]+)"><button type="submit" class="try-ex" data-ask="([^"]+)">', ex)
    from backend.api.context import EXAMPLE_QUESTIONS

    assert [a for a, _ in forms] == [str(escape(q)) for q, _, _ in EXAMPLE_QUESTIONS] and all(a == b for a, b in forms)
    assert "hx-post" not in ex  # no request of their own: they go through #askForm
    js = (Path(__file__).resolve().parents[2] / "frontend/static/js/ask.js").read_text(encoding="utf-8")
    assert '.examples [data-ask]' in js and "af.requestSubmit()" in js


def test_pending_explanation_carries_its_failure_card(deferred):
    """A 4xx, 5xx or dead server on POST /explain must not leave the spinner up for good."""
    con, run = deferred["con"], deferred["run"]
    tpl = deferred["client"].app.state.templates.get_template("partials/explain.html")
    html = tpl.render(explanation=None, explanation_blocks=None, explanation_check="pending",
                      explanation_issue=None, run_id=run.id)  # fmt: skip
    assert '<template class="explain-fallback">' in html
    fallback = html.split('<template class="explain-fallback">', 1)[1]
    assert f'hx-post="/explain/{run.id}/retry"' in fallback and 'class="explain-issue"' in fallback
    assert "about four minutes" not in html
    assert "240 s" in html and "480 s" in html
    js = (settings.root / "frontend" / "static" / "js" / "ask.js").read_text(encoding="utf-8")
    assert "explain-fallback" in js and "htmx.process" in js


# ---------------------------------------------------------------- re-solve with a non-EU cap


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


# ---------------------------------------------------------------- squad labels, citations, record line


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
    # one record line per position, each from that position's windows known on the run's date
    from backend.tools import registry

    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    known = registry.known_windows(raw, AS_OF)
    lines = re.findall(r'<p class="record">(.*?)</p>', html, re.S)
    assert len(lines) == 2
    for line, pos in zip(lines, order):
        noun = pos.lower()
        row = registry.position_record(known, pos)
        assert line.startswith(f"{pos}: <b>Our picks beat the typical {noun} {100 * row['agent_beat_rate']:.0f}% of the time.</b>")
        details = re.search(r'data-b="([^"]*)"', line).group(1)  # the counts sit behind the line's "?"
        assert f"{pos}, asked as a one-player question." in details
        assert f"{row['questions']:,} past {noun} questions" in details
        assert f"in {100 * row['agent_beat_rate']:.0f}% of the {row['agent_valued']:,} picks still in the data" in details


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


def test_close_call_carries_the_other_players_id():
    from backend.api import context as cx

    a = {"player_id": 1, "surname": "Pick", "sub_position": "Right Winger"}
    sol = {"picks": [a], "runner_up": None,
           "sensitivity": [{"lam": 0.0, "kappa": 0.0, "top_pick_id": 9, "top_pick_name": "Halil Akbunar", "changed": True},
                           {"lam": 1.0, "kappa": 0.0, "top_pick_id": 9, "top_pick_name": "Halil Akbunar", "changed": True},
                           {"lam": 2.0, "kappa": 0.0, "top_pick_id": 7, "top_pick_name": "C D", "changed": True},
                           {"lam": 0.0, "kappa": 0.5, "top_pick_id": 1, "top_pick_name": "A Pick", "changed": False}]}  # fmt: skip
    close = cx.verdict_view(pdf_spec(AS_OF), sol)["close"]
    assert (close["name"], close["pid"], close["n"], close["total"]) == ("Akbunar", 9, 2, 4)


def test_close_call_states_every_changed_cell_first():
    """The explanation quotes the changed cells ("changes in 3 of 4"); the card must say the same count, then how
    many of them go to the leading alternative, so the two never read as different numbers."""
    from backend.api import context as cx

    a = {"player_id": 1, "surname": "Pick", "sub_position": "Right Winger"}
    cells = [{"lam": 0.0, "kappa": 0.0, "top_pick_id": 9, "top_pick_name": "Halil Akbunar", "changed": True},
             {"lam": 1.0, "kappa": 0.0, "top_pick_id": 9, "top_pick_name": "Halil Akbunar", "changed": True},
             {"lam": 2.0, "kappa": 0.0, "top_pick_id": 7, "top_pick_name": "C D", "changed": True},
             {"lam": 0.0, "kappa": 0.5, "top_pick_id": 1, "top_pick_name": "A Pick", "changed": False}]  # fmt: skip
    v = cx.verdict_view(pdf_spec(AS_OF), {"picks": [a], "runner_up": None, "sensitivity": cells})
    assert v["close"]["changed"] == 3 and v["sens_keep"] == 1
    assert v["close"]["lead"] == "The pick changes in 3 of 4 tested weightings, 2 of them to Akbunar"
    one = cx.verdict_view(pdf_spec(AS_OF), {"picks": [a], "runner_up": None, "sensitivity": [cells[0], cells[1], cells[3]]})
    assert one["close"]["lead"] == "The pick changes to Akbunar in 2 of 3 tested weightings"


def test_close_call_name_opens_his_summary(env):
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    chip = re.search(r'<span class="tag warn">Close call(?: with |: other settings pick )(.*?)</span>', html)
    if chip is None:
        pytest.skip("this run's pick holds in every tested weighting, so there is no close-call chip")
    btn = re.search(r'<button type="button" class="pm-open tag-who" data-pm="(\d+)"', chip.group(1))
    link = re.search(r'<a class="tag-who" href="/players/(\d+)', chip.group(1))
    assert btn or link
    if btn:  # a button only when the summary it opens is on the page
        assert f'<template class="pm-data" data-pid="{btn.group(1)}">' in html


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
    from backend.tools import registry

    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    # the windows known on the run's date, pooled as the agent's backtest_spec pools them; not the headline
    row = registry.position_record(registry.known_windows(raw, AS_OF), "Left-Back")
    n, valued, rate = row["questions"], row["agent_valued"], row["agent_beat_rate"]
    line = re.search(r'<p class="record">(.*?)</p>', html, re.S).group(1)
    # one plain line on the card ...
    assert f"<b>Our picks beat the typical left-back {100 * rate:.0f}% of the time.</b>" in line
    assert "Clubs&#39; real signings did " in line or "Clubs' real signings did " in line
    # ... and the denominator, the backtest date and the data version behind its "?"
    details = re.search(r'data-b="([^"]*)"', line).group(1)
    assert "Backtest of 25 Nov 2026" in details and raw["data_version"] in details
    assert (f"beat the median left-back in {100 * rate:.0f}% of the {valued:,} picks still in the data "
            f"({n - valued:,} of {n:,} left the covered leagues)") in details  # fmt: skip
    assert f"left-back questions, {row['years']}." in details and "outcomes known by 2022-07-01" in line


def test_record_line_uses_only_windows_resolved_by_the_decision_date():
    """A 1 July 2022 decision may cite only backtest windows whose 24-month outcomes were in by then (2018 and
    2019); the headline's 2020 to 2023 windows resolve after it, so the card must never show them."""
    from backend.api import context as cx
    from backend.models.cohorts import growth_window
    from backend.tools import registry

    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    known = registry.known_windows(raw, AS_OF)
    assert [w["as_of"][:4] for w in known] == ["2018", "2019"]
    assert all(growth_window(date.fromisoformat(w["as_of"][:10]), None)[1] <= AS_OF for w in known)
    r = cx.record_view(raw, {}, "Left-Back", AS_OF, raw["data_version"])
    assert r["from_report"] and r["years"] == "2018 to 2019"
    assert r["agent"] != raw["headline"]["sign_one"]["by_position"]["left_back"]["agent"]["beat_rate"]
    # the explanation's figure: the same pooling backtest_spec stores with the run
    spec = Spec(problem_type="sign_one", as_of=AS_OF, source_text="x",
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")]))  # fmt: skip
    res = registry._backtest_evidence(spec, raw, raw["data_version"])
    tool = res.data["positions"]["Left-Back"]
    assert (r["n"], r["agent"], r["actual"]) == (tool["questions"], tool["agent_beat_rate"], tool["actual_beat_rate"])
    # another snapshot: the report is not read, the run's stored figure is
    stored = {"backtest": {"generated": "2026-11-01", "data_version": "old",
                           "positions": {"Left-Back": {"questions": 9, "agent_beat_rate": 0.5, "actual_beat_rate": 0.4}}}}  # fmt: skip
    assert cx.record_view(raw, stored, "Left-Back", AS_OF, "old")["from_report"] is False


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

    agg = {"questions": 115, "agent": {"beat_n": 100, "beats": 86, "valued": 100}, "actual": {"beat_n": 110, "beats": 80, "valued": 110}}
    rep = {"data_version": "dv", "report": {"generated": "2026-11-05", "windows": [
        {"as_of": "2018-07-01", "positions": {"sign_one": {"Left-Back": agg}}},
        {"as_of": "2019-07-01", "positions": {"sign_one": {"Left-Back": agg}}},
        {"as_of": "2021-07-01", "positions": {"sign_one": {"Left-Back": {**agg, "questions": 999}}}}]}}  # fmt: skip
    r = cx.record_view(rep, {}, "Left-Back", AS_OF, "dv")  # 2021 resolves after 1 July 2022: left out
    assert (r["n"], r["valued"], r["left"], r["label"], r["years"]) == (230, 200, 30, "5 Nov 2026", "2018 to 2019")
    assert r["agent"] == pytest.approx(172 / 200) and r["actual_valued"] == 220
    assert cx.record_view(rep, {}, "Left-Back") is None  # no date, no stored figure: nothing to show
    stored = {"backtest": {"generated": "2026-11-01", "data_version": "dv",
                           "positions": {"Left-Back": {"questions": 333, "agent_beat_rate": 0.84, "actual_beat_rate": 0.77}}}}  # fmt: skip
    f = cx.record_view(None, stored, "Left-Back")
    assert f["from_report"] is False and f["valued"] is None and f["n"] == 333 and f["label"] == "1 Nov 2026"


# ---------------------------------------------------------------- re-solve to Queue, cap control


def test_resolved_run_files_its_own_shortlist_once(squad_env):
    client, con, run = squad_env["client"], squad_env["con"], squad_env["run"]
    r = client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "0"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    new = repo.list_runs(con)[0]
    html = r.text
    assert f'<form class="to-queue" method="post" action="/runs/{new.id}/queue">' in html
    assert "Send to approvals" in html and "Not in Approvals until you send it" in html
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
    assert f"Filed in Approvals as P-{mine[0].id:04d}" in page and ">Open in Approvals<" in page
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


def test_settle_view_ignores_an_infinite_mover_count():
    from backend.api import context as cx

    for bad in (float("inf"), float("-inf"), float("nan")):
        v = cx.settle_view({"adaptation_rate": 0.5, "adaptation_n": bad, "league_id": "NL1"}, "LaLiga", "ES1")
        assert v["n"] is None
    assert cx.settle_view({"adaptation_rate": 0.5, "adaptation_n": 19, "league_id": "NL1"}, "LaLiga", "ES1")["n"] == 19


# ---------------------------------------------------------------- the Ask URL keeps the run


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
    assert "\u2014" not in html.split('id="charts"', 1)[1]  # no em dashes in the new sections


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
    assert html.lstrip().startswith('<div id="result" class="result progress"')  # js/ask.js applies polls in place by this prefix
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
