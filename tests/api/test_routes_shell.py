"""Control panel routes, the shell: base keys on every page, the clock and warm-up, the request guard, the
sidebar and its clock menu, and the help leaf.

Control panel routes. The LLM is faked by injecting parse/explain (as in tests/agent/test_orchestrator.py);
data, models, solver, queue and clock are real. No test calls the Anthropic API: ANTHROPIC_API_KEY is
removed from the environment for every test, and the no-key tests use the default reader, which is then the
offline reader (backend/agent/offline_parse.py), so no client is built.

The clock is set to 2022-07-01 in a temporary state database, so the cached 2022-07-01 model bundle is
reused (a cold cache trains it once, about 90 s).

Shared fixtures and helpers: tests/api/routes_common.py (split from the former tests/api/test_routes.py).
"""

from __future__ import annotations

import html as html_lib
import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.approvals import approvals
from backend.config import settings
from backend.store import repo
from backend.store.db import connect

from tests.api.routes_common import (  # noqa: F401  (no_key and the env fixtures are used by pytest)
    AS_OF,
    HX,
    ORIGIN,
    PDF_QUERY,
    REPORT,
    client_for,
    env,
    fake_parse,
    grounded_explain,
    no_key,
    post_ask,
)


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
    assert '<span class="sb-lbl">Approvals</span><span class="badge" id="qbadge"' in queue_link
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
