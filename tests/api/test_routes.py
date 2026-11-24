"""Control panel routes. The LLM is faked by injecting parse/explain (as in tests/agent/test_orchestrator.py);
data, models, solver, queue and clock are real. No test calls the Anthropic API: ANTHROPIC_API_KEY is
removed from the environment for every test, and the no-key test uses the real parser, which raises
before any client is built.

The clock is set to 2022-07-01 in a temporary state database, so the cached 2022-07-01 model bundle is
reused (a cold cache trains it once, about 90 s).
"""

from __future__ import annotations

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
REPORT = settings.reports_dir / "backtest.json"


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
            ask = client.post("/ask", data={"query": PDF_QUERY}, headers=HX)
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
    assert "Shortlist" in html and "Formal problem" in html
    assert "Watch this problem" in html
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
        assert "Outcomes after it stay hidden until you reveal them" not in page.text
    finally:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)


def test_runs_page_without_key(tmp_path):
    app = create_app(tmp_path / "app.db", outbox_dir=tmp_path / "outbox", backtest_path=REPORT, warm=False, scheduler=False)
    with client_for(app) as client:
        for path in ("/runs", "/queue", "/backtest", "/"):
            r = client.get(path)
            assert r.status_code == 200, (path, r.text[:300])
            assert "Traceback" not in r.text
        r = client.post("/ask", data={"query": PDF_QUERY}, headers=HX)
        assert r.status_code == 200
        assert "could not finish this request" in r.text
        assert "export ANTHROPIC_API_KEY" in r.text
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
    rigor = r.text[r.text.index('id="rg-h"'):]
    assert "{&#39;" not in rigor and "[&#39;" not in rigor
    assert "price EUR" in rigor  # the runner-up line
    assert "LP file as sent to the solver" in rigor  # the LP text is pointed to, not printed twice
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
    raw = json.loads(REPORT.read_text())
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
    """The HTML of one verdict tile, from its opening tag to the closing </article>."""
    start = html.index(f'id="vt-{tile_id}"')
    return html[html.rindex("<article", 0, start) : html.index("</article>", start)]


def _hero_verdict(tile_html: str) -> re.Match:
    m = re.search(r'<span class="verdict v-(\w+) verdict-big" data-verdict="([^"]+)">', tile_html)
    assert m, "tile has no headline verdict"
    return m


def test_backtest_verdict_tiles_show_the_reports_verdicts(env):
    html = env["client"].get("/backtest").text
    raw = json.loads(REPORT.read_text())
    assert "Verdicts, 2020 to 2023" in html
    for tile_id, path in VERDICT_TILES.items():
        cell = _dig(raw, path)
        t = _tile(html, tile_id)
        cls, word = _hero_verdict(t).groups()
        assert word == cell["verdict"], tile_id
        assert f'data-verdict="{cell["verdict"]}"' in t
        assert re.search(rf">\s*{cell['verdict']}</span>", t), f"{tile_id}: verdict word not printed"
        diff = cell.get("difference", cell.get("value"))
        assert f"{abs(diff) * 100:.1f}" in t, f"{tile_id}: difference missing"
        assert f"{abs(cell['lo']) * 100:.1f}" in t and f"{abs(cell['hi']) * 100:.1f}" in t, f"{tile_id}: interval missing"
        # Ties are neutral: the tile, its chip and its interval band never take the winning style.
        if cell["verdict"] == "tie":
            assert cls == "tie" and 'class="vt vt-tie"' in t and "ibar ib-tie ibar-hero" in t
            assert "v-ahead" not in t.split('class="vt-rows"')[0] and "ib-ahead ibar-hero" not in t
            # The verdict and the interval lead; the point estimate is demoted, not the hero figure.
            hero = t.split('class="vt-rows"')[0]
            assert 'class="vt-tie-h"' in hero and 'class="vt-tie-pt num"' in hero and 'class="vt-fig' not in hero
        else:
            assert 'class="vt-fig num"' in t
        # Each figure cites the interval method of its own problem type.
        cluster = raw["report"]["intervals_method"]["cluster_squad_fill" if tile_id.startswith("squad") else "cluster_sign_one"]
        other = raw["report"]["intervals_method"]["cluster_sign_one" if tile_id.startswith("squad") else "cluster_squad_fill"]
        if tile_id.startswith("squad"):
            assert escape(cluster) in t and escape(other) not in t, f"{tile_id}: wrong interval method in its sources"
        else:
            assert escape(raw["panel"]["comparison"]["method"]) in t and escape(other) not in t, f"{tile_id}: wrong interval method"
        # Every figure carries a source naming the report, its data version and the headline windows.
        assert "reports/backtest.json" in t and raw["data_version"] in t and "1 July 2020 to 2023" in t
    # The tie styling exists, so a tie never looks like a win.
    css = (Path(__file__).resolve().parents[2] / "frontend" / "static" / "app.css").read_text()
    assert ".v-tie" in css and ".ib-tie .ib-band" in css and "var(--ok)" not in css.split(".v-tie")[1].split("}")[0]


def test_backtest_verdicts_come_from_the_report_not_the_template(tmp_path):
    """A synthetic report whose verdict words disagree with their intervals renders them unchanged."""
    raw = json.loads(REPORT.read_text())
    comp = raw["panel"]["comparison"]
    comp["agent_vs_actual"]["growth"]["verdict"] = "tie"  # interval excludes zero, report says tie
    comp["agent_vs_youngest"]["growth"].update(lo=0.02, hi=0.3, verdict="behind")
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(raw))
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    assert _hero_verdict(_tile(html, "sign_one-actual")).groups() == ("tie", "tie")
    assert 'class="vt vt-tie"' in _tile(html, "sign_one-actual")
    assert _hero_verdict(_tile(html, "sign_one-youngest")).groups() == ("behind", "behind")
    # The reading line states the interval as printed, so it never contradicts the numbers on screen.
    assert "The 95% interval excludes zero." in _tile(html, "sign_one-actual")


def test_backtest_without_comparison_still_renders(tmp_path):
    """An older report with no comparison or headline block drops the band, not the page."""
    raw = json.loads(REPORT.read_text())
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
        r = client.post("/ask", data={"query": PDF_QUERY}, headers=HX)
    assert r.status_code == 503
    assert "still training" in r.json()["detail"]
    con = connect(tmp_path / "app.db")
    assert repo.list_runs(con) == []  # nothing ran
    con.close()


def test_no_dotenv_loading():
    src = "".join(p.read_text() for p in Path(settings.root / "backend" / "api").glob("*.py"))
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
    assert "Where the pick sits" in r.text and stored["model_bundle"] in r.text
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
        assert client.post("/ask", data={"query": "Fill a centre-back and a striker with 8M EUR"}, headers=HX).status_code == 200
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
            ask = client.post("/ask", data={"query": PDF_QUERY}, headers=HX)
            con = connect(tmp / "app.db")
            yield {"client": client, "con": con, "ask": ask, "run": repo.list_runs(con)[0], "explain": explain}
            con.close()


def test_ask_shows_the_decision_before_the_explanation(deferred):
    r, run, con = deferred["ask"], deferred["run"], deferred["con"]
    assert r.status_code == 200, r.text[:500]
    assert deferred["explain"].calls == 0  # the answer came back without the explain call
    assert pick_name(con, run) in r.text and "Shortlist" in r.text and "Formal problem" in r.text
    assert f'hx-post="/explain/{run.id}"' in r.text and 'hx-trigger="load' in r.text
    assert "Writing the explanation" in r.text
    assert repo.latest_solution_for_spec(con, run.spec_id).payload["explanation_check"] == "pending"
    assert repo.get_run(con, run.id).input_tokens == 1200  # parse only, so far


def test_explain_route_fills_the_section_once_and_bills_the_run(deferred):
    client, run, con, explain = deferred["client"], deferred["run"], deferred["con"], deferred["explain"]
    r = client.post(f"/explain/{run.id}", headers=HX)
    assert r.status_code == 200 and explain.calls == 1
    html = r.text
    assert 'id="explain"' in html and "<html" not in html and "Why this pick" in html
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
        assert client.post("/ask", data={"query": PDF_QUERY}, headers=HX).status_code == 200
        run = repo.list_runs(con)[0]
        page = client.get(f"/?run_id={run.id}")
        assert f'hx-post="/explain/{run.id}"' in page.text  # a stored pending run asks again on view
        before = explain.calls
        r = client.post(f"/explain/{run.id}", headers=HX)
        assert r.status_code == 200 and explain.calls == before + 1  # a 200 fragment, so HTMX swaps it in
        assert "did not answer in time" in r.text and "card-warn" in r.text and "hx-trigger" not in r.text
        assert pick_name(con, run) not in r.text or "Why this pick" in r.text
        assert repo.latest_solution_for_spec(con, run.spec_id).payload["explanation_check"] == "unavailable"
    finally:
        explain.mode = "markdown"


def test_failure_card_retries_only_the_explanation(deferred):
    """Fix round 1 (review I2): the failure card re-runs the explain step for this run, never the ask."""
    client, con, explain = deferred["client"], deferred["con"], deferred["explain"]
    explain.mode = "timeout"
    try:
        assert client.post("/ask", data={"query": PDF_QUERY}, headers=HX).status_code == 200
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


# ---------------------------------------------------------------- pool scatter labels at 390 px


def _label_layout(html: str):
    """(x percent, anchor, narrow text) for every pick and runner-up label in a rendered scatter."""
    out = []
    for m in re.finditer(r'<text class="pt-label" x="([\d.]+)%"[^>]*text-anchor="(start|end)">(.*?)</text>', html):
        inner = re.sub(r'<tspan class="[^"]*\bpt-label-first\b[^"]*">.*?</tspan>', "", m.group(3))
        out.append((float(m.group(1)), m.group(2), re.sub(r"<[^>]+>", "", inner)))
    return out


def test_scatter_labels_fit_a_phone_width_plot(env):
    """Review I2: "Runner-up Eduardo Quaresma" ran off the card at 390 px (plot about 290 px wide)."""
    tpl = env["client"].app.state.templates.from_string(
        '{% import "partials/charts.html" as ch %}{{ ch.pool_scatter(points, 8000000, as_of, "dv") }}'
    )

    def pt(pid, name, price, ev, pick=False, ru=False):
        return {"player_id": pid, "name": name, "sub_position": "Centre-Back", "price_eur": price, "ev_eur": ev,
                "p_beat_pool": 0.6, "is_pick": pick, "is_runner_up": ru}  # fmt: skip

    pool = [pt(i, f"P{i}", 2e5 * 1.6**i, 2.2e5 * 1.6**i) for i in range(12)]
    cases = [
        [pt(90, "Eduardo Quaresma", 2.4e6, 3.1e6, ru=True), pt(91, "Radu Dragusin", 1.2e6, 1.9e6, pick=True),
         pt(92, "Goncalo Inacio", 4.0e6, 5.0e6, pick=True)],
        [pt(90, "Alexander Djiku-Wellington", 3.0e6, 3.3e6, ru=True), pt(91, "Ai Bo", 2.8e6, 2.9e6, pick=True)],
    ]  # fmt: skip
    for labelled in cases:
        html = tpl.render(points=pool + labelled, as_of="2022-07-01")
        layout = _label_layout(html)
        assert len(layout) == len(labelled)
        assert 'class="pt-label-first"' in html  # first names drop on phones
        for x, anchor, text in layout:
            w = 12 + 7.6 * len(text)  # 13 px bold Archivo, about 7.6 px a character
            left = x / 100 * 290
            assert (left + w <= 290) if anchor == "start" else (left - w >= 0), (x, anchor, text)


def test_explain_request_failure_is_a_card_not_a_500(deferred, monkeypatch):
    """Review M7: an unexpected error must still swap in (HTMX does not swap a 500), with the Retry."""
    from backend.agent import orchestrator

    def boom(run_id, **kw):
        raise RuntimeError("database disk image is malformed")

    monkeypatch.setattr(orchestrator, "explain_run", boom)
    run = deferred["run"]
    r = deferred["client"].post(f"/explain/{run.id}", headers=HX)
    assert r.status_code == 200 and "card-warn" in r.text and "RuntimeError" in r.text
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
    form = re.search(r'<form class="clock"[^>]*>', html).group(0)
    assert 'hx-disabled-elt=".clock button, .clock input"' in form
    assert 'class="clock-busy"' in html


def _reject_row(client, con, payload, dv=None):
    run = repo.list_runs(con)[0]
    pid = repo.insert_proposal(con, run.id, "shortlist_to_club", payload, dv or approvals.current_data_version(db=con))
    if dv is None:  # the open reject form on a pending draft
        form = client.get("/queue").text.split(f'id="prop-{pid}"', 1)[1].split("</article>", 1)[0]
        assert "Reason (kept with the decision)" in form and "remembered for later problems" not in form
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
    base = (settings.root / "frontend" / "templates" / "base.html").read_text()
    assert "explain-fallback" in base and "htmx.process" in base
