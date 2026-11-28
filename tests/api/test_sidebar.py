"""The sidebar (base.html): page links with the current one marked, the club card fed by base_ctx, and the club
profile drawer (GET /club/panel, saves through POST /preferences with HX-Target cpBody).

App, store, templates and data are real; the clock is 2022-07-01 on a temporary store. Each test starts from an
empty profile. No test calls the Anthropic API.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.agent import memory
from backend.api import context as cx
from backend.api.app import create_app
from backend.data.photos import api_football_ids
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
DRAWER = HX | {"HX-Target": "cpBody", "HX-Current-URL": f"{ORIGIN}/"}
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(scope="module")
def app_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sidebar")
    db_path = tmp / "app.db"
    app = create_app(db_path, outbox_dir=tmp / "outbox", warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
        con = connect(db_path)
        yield client, con
        con.close()


@pytest.fixture
def env(app_env):
    client, con = app_env
    for p in repo.list_preferences(con):
        repo.deactivate_preference(con, p.id)
    yield client, con


def sidebar(page: str) -> str:
    return page.split('<header class="sb" id="sidebar">', 1)[1].split("</header>", 1)[0]


def card(page: str) -> str:
    return page.split('<div class="sb-club" id="sbClub"', 1)[1].split("<!-- /sbClub -->", 1)[0]


def fact(html: str, label: str) -> str:
    m = re.search(rf"<dt>{label}</dt>\s*<dd[^>]*>(.*?)</dd>", html, re.S)
    assert m, label
    return re.sub(r"<[^>]+>", "", m.group(1)).strip()


# ---------------------------------------------------------------- links and the current page


@pytest.mark.parametrize("url, current", [("/", "/"), ("/queue", "/queue"), ("/backtest", "/backtest"),
                                          ("/replay", "/replay"), ("/runs", "/runs")])  # fmt: skip
def test_sidebar_marks_the_current_page(env, url, current):
    client, _ = env
    r = client.get(url)
    assert r.status_code == 200
    sb = sidebar(r.text)
    nav = re.search(r'<nav class="sb-nav" aria-label="Pages">(.*?)</nav>', sb, re.S).group(1)
    assert re.findall(r'<a class="sb-link" href="([^"]+)"', nav) == ["/", "/queue", "/backtest", "/replay", "/runs"]
    marked = re.findall(r'<a class="sb-link" href="([^"]+)" aria-current="page"', nav)
    assert marked == [current]
    assert [g for g in re.findall(r'<p class="sb-gh"[^>]*>([^<]+)</p>', nav)] == ["Decide", "Review"]
    # the wordmark goes home and keeps an accessible name; the page title keeps the product's name
    assert re.search(r'<a class="sb-logo" href="/" aria-label="Transfer Desk, Ask"', sb)
    assert "<title>" in r.text and "Transfer Decision Agent</title>" in r.text


def test_run_detail_marks_runs(env):
    client, _ = env
    tpl = client.app.state.templates.get_template("base.html")
    html = tpl.render(page="run", today=date.today(), sim_clock=AS_OF, decision_date=AS_OF, simulated=True)
    nav = sidebar(html)
    assert re.findall(r'<a class="sb-link" href="([^"]+)" aria-current="page"', nav) == ["/runs"]


def test_sidebar_carries_the_badge_menu_and_collapse_button(env):
    client, _ = env
    sb = sidebar(client.get("/queue").text)
    assert re.search(r'<a class="sb-link" href="/queue" aria-current="page">.*?<span class="badge" id="qbadge"', sb, re.S)
    btn = re.search(r'<button type="button" class="sb-col" id="sbCol"[^>]*>', sb).group(0)
    for attr in ('aria-expanded="true"', 'aria-controls="sidebar"', 'aria-label="Collapse sidebar"', 'title="Collapse sidebar ([)"'):
        assert attr in btn, attr
    assert sb.index('id="sbClub"') < sb.index('id="menuBtn"') < sb.index('id="hmenu"')  # card, then the clock menu
    for gone in ('class="top"', 'class="tab-ink"', '<nav class="tabs"'):
        assert gone not in client.get("/").text, gone


def test_pre_paint_script_reads_the_sidebar_state():
    base = (ROOT / "frontend/templates/base.html").read_text(encoding="utf-8")
    head = base.split("<script>", 1)[1].split("</script>", 1)[0]
    assert 'localStorage.getItem("tda-sidebar")' in head and "dataset.sb" in head
    assert 'localStorage.getItem("tda-theme")' in head  # the theme is still set before paint


def test_sidebar_css_has_tokens_in_all_three_theme_blocks():
    css = (ROOT / "frontend/static/app.css").read_text(encoding="utf-8")
    blocks = [css.split(":root{", 1)[1].split("}", 1)[0],
              css.split('@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){', 1)[1].split("}", 1)[0],
              css.split(':root[data-theme="dark"]{', 1)[1].split("}", 1)[0]]  # fmt: skip
    for b in blocks:
        for tok in ("--sb-bg", "--sb-ink", "--sb-muted", "--sb-line", "--sb-hover", "--sb-accent", "--sb-accent-soft",
                    "--sb-tip-bg", "--sb-tip-ink"):  # fmt: skip
            assert tok + ":" in b, tok
    assert "header.top" not in css and "nav.tabs" not in css and ".tab-ink" not in css
    base = (ROOT / "frontend/templates/base.html").read_text(encoding="utf-8")
    assert "/sidebar.css" in base


# ---------------------------------------------------------------- the club card


def test_card_says_no_club_set_when_the_profile_is_empty(env):
    client, _ = env
    c = card(client.get("/").text)
    assert "No club set" in c and "Set your club" in c
    assert "Non-EU places" not in c  # no facts to show for a profile that does not exist


def test_card_shows_the_stored_profile(env):
    client, con = env
    memory.use_demo_club(db=con)
    memory.add_preference(repo.PROFILE_NON_EU, "2", db=con)
    memory.add_preference(repo.PROFILE_SQUAD_PLACES, "3", db=con)
    memory.add_preference(repo.PROFILE_BUDGET, "2.5", db=con)
    for url in ("/", "/backtest", "/runs"):
        c = card(client.get(url).text)
        assert "Real Betis Balompié" in c and "LaLiga" in c, url
        assert fact(c, "Non-EU places") == "2 free"
        assert fact(c, "Squad places") == "3 free"
        assert fact(c, "Default budget") == "EUR 2.5M"
        assert ">Edit<" in c and ">Switch club<" in c
        assert 'class="crest"' in c and ">RB<" in c  # the initials, alone or under the crest as its fallback
        crest = cx.club_card(con)["crest"]
        if crest:
            assert f'<img src="{crest["url"]}"' in c and "onerror=" in c, url
        else:
            assert "<img" not in c, url


def test_card_shows_the_crest_image_when_set_and_falls_back_to_initials(env, monkeypatch):
    """club_card.crest set: an <img> over the initials, whose onerror drops it so the initials show; unset: initials."""
    client, con = env
    memory.use_demo_club(db=con)
    url = "https://media.api-sports.io/football/teams/543.png"
    monkeypatch.setattr(api_football_ids, "crest_for", lambda club_id: SimpleNamespace(url=url))
    c = card(client.get("/").text)
    assert f'<img src="{url}"' in c and "onerror=" in c
    assert '<span class="crest" data-img title="Crest: API-Football"' in c and '<span class="crest-ini">RB</span>' in c
    monkeypatch.setattr(api_football_ids, "crest_for", lambda club_id: None)
    c = card(client.get("/").text)
    assert "<img" not in c and '<span class="crest" aria-hidden="true">RB</span>' in c


def test_card_unset_defaults_say_so(env):
    client, con = env
    memory.use_demo_club(db=con)
    c = card(client.get("/").text)
    assert fact(c, "Non-EU places") == "no limit"
    assert fact(c, "Squad places") == "rule off"
    assert fact(c, "Default budget") == "not set"


def test_card_for_a_typed_club(env):
    client, con = env
    memory.add_preference(memory.OWN_CLUB, {"name": "Atletico Barrio", "league_id": "ES1"}, db=con)
    c = card(client.get("/").text)
    assert "Atletico Barrio" in c and "LaLiga" in c
    assert fact(c, "Squad places") == "needs a club from the list"


def test_card_numbers_name_their_source(env):
    client, con = env
    memory.use_demo_club(db=con)
    memory.add_preference(repo.PROFILE_NON_EU, "1", db=con)
    c = card(client.get("/").text)
    for kind in ("profile_non_eu", "profile_squad_places", "profile_budget"):
        assert re.search(rf'<div class="sb-fact" title="[^"]*{kind}[^"]*">', c), kind


def test_base_renders_without_a_club_card(env):
    """Callers that pass only the base clock keys (preview renders, older tests) still get a page."""
    client, _ = env
    tpl = client.app.state.templates.get_template("base.html")
    html = tpl.render(page="ask", today=date.today())
    assert 'id="menuBtn"' in html and 'id="sbClub"' not in html


# ---------------------------------------------------------------- the drawer


def test_club_panel_returns_the_one_form_with_drawer_ids(env):
    client, _ = env
    r = client.get("/club/panel")
    assert r.status_code == 200
    p = r.text
    assert 'id="dr-club-id"' in p and 'id="dr-pf-budget"' in p and 'id="dr-pf-noneu"' in p
    assert 'id="club-id"' not in p and 'id="pf-budget"' not in p  # no id clashes with Queue's own copy
    assert p.count('hx-post="/preferences"') == p.count('action="/preferences"') >= 5
    assert 'hx-target="#cpBody"' in p
    assert 'aria-label="About: Non-EU places left"' in p  # the existing help leaf comes along


def test_approvals_has_no_club_form_and_the_club_page_has_it_once(env):
    """The club profile lives in the sidebar's drawer. Approvals no longer repeats it; /club holds it as plain posts
    for a browser without JavaScript, which is where the sidebar's Edit and Switch club links go."""
    client, _ = env
    q = client.get("/queue").text
    assert 'name="kind" value="profile_budget"' not in q and 'id="club-h"' not in q
    c = client.get("/club").text
    assert c.count('name="kind" value="profile_budget"') == 1
    assert 'id="pf-budget"' in c and 'id="dr-pf-budget"' not in c
    assert 'hx-target="#cpBody"' not in c  # the page's forms stay plain posts
    assert 'href="/club" data-club-open="edit"' in sidebar(q)


def test_a_drawer_save_updates_the_drawer_and_the_card(env):
    client, con = env
    memory.use_demo_club(db=con)
    r = client.post("/preferences", data={"kind": "profile_budget", "value": "4"}, headers=DRAWER)
    assert r.status_code == 200 and "HX-Refresh" not in r.headers
    assert memory.profile_defaults(db=con)["profile_budget"] == 4_000_000
    assert 'id="dr-pf-budget"' in r.text and 'value="4"' in r.text
    oob = re.search(r'<div class="sb-club" id="sbClub" hx-swap-oob="true">', r.text)
    assert oob, "the sidebar card travels out of band"
    assert fact(card(r.text), "Default budget") == "EUR 4M"
    assert 'id="pf-budget"' not in r.text  # only the drawer's form comes back, never a page copy


def test_a_drawer_save_on_approvals_sends_only_the_drawer_and_the_card(env):
    client, con = env
    r = client.post("/preferences", data={"kind": "club", "value": "150"},
                    headers=DRAWER | {"HX-Current-URL": f"{ORIGIN}/queue"})  # fmt: skip
    assert r.status_code == 200 and memory.club_profile(db=con)["club_id"] == 150
    assert 'id="dr-pf-budget"' in r.text and 'id="pf-budget"' not in r.text
    assert r.text.count('hx-swap-oob="true"') == 1  # the sidebar card, nothing else


def test_a_refused_drawer_save_shows_inline_and_saves_nothing(env):
    client, con = env
    memory.add_preference(repo.PROFILE_BUDGET, "4", db=con)
    r = client.post("/preferences", data={"kind": "profile_budget", "value": "900"}, headers=DRAWER)
    assert r.status_code == 200  # HTMX does not swap a 4xx, so the reason comes back in the form
    assert 'id="dr-pf-budget-err" role="alert"' in r.text and "outside 0.1M to 500M" in r.text
    assert 'value="900"' in r.text
    assert memory.profile_defaults(db=con)["profile_budget"] == 4_000_000
    assert 'hx-swap-oob="true"' not in r.text  # nothing changed, so the card stays as it is


def test_a_drawer_remove_updates_the_drawer_and_the_card(env):
    client, con = env
    memory.use_demo_club(db=con)
    pid = memory.add_preference(repo.PROFILE_NON_EU, "2", db=con)
    r = client.post(f"/preferences/{pid}/remove", headers=DRAWER)
    assert r.status_code == 200 and repo.PROFILE_NON_EU not in memory.profile_defaults(db=con)
    assert 'id="dr-pf-noneu"' in r.text
    assert fact(card(r.text), "Non-EU places") == "no limit"


def test_plain_and_htmx_saves_keep_their_contract(env):
    """The /club page's own forms: a plain post redirects, an HTMX post outside the drawer refreshes."""
    client, con = env
    assert client.post("/preferences", data={"kind": "profile_budget", "value": "3"}, follow_redirects=False).status_code == 303
    r = client.post("/preferences", data={"kind": "profile_budget", "value": "3"}, headers=HX)
    assert r.status_code == 200 and r.headers.get("HX-Refresh") == "true"
    assert client.post("/preferences", data={"kind": "profile_budget", "value": "abc"}, headers=HX).status_code == 400


def test_a_refused_plain_save_comes_back_on_the_club_page(env):
    """Without JavaScript a refused save returns /club with the reason under the field and the input kept."""
    client, con = env
    r = client.post("/preferences", data={"kind": "profile_budget", "value": "900"}, follow_redirects=False)
    assert r.status_code == 400 and "<title>Club profile" in r.text
    assert 'id="pf-budget-err" role="alert"' in r.text and 'value="900"' in r.text
    assert repo.PROFILE_BUDGET not in memory.profile_defaults(db=con)


def test_a_drawer_remove_says_removed_and_a_stale_one_says_nothing(env):
    client, con = env
    memory.use_demo_club(db=con)
    pid = memory.add_preference(repo.PROFILE_BUDGET, "2", db=con)
    r = client.post(f"/preferences/{pid}/remove", headers=DRAWER)
    assert r.status_code == 200 and "Removed." in r.text and "Saved." not in r.text
    assert fact(card(r.text), "Default budget") == "not set"
    r = client.post(f"/preferences/{pid}/remove", headers=DRAWER)  # a second click on the same x
    assert r.status_code == 200 and 'id="dr-pf-budget"' in r.text
    assert "Removed." not in r.text and "Saved." not in r.text and 'hx-swap-oob="true"' not in r.text


def test_removing_a_profile_line_under_an_answer_redraws_the_card(env):
    """The chip's own swap removes the chip (an empty main body); the card comes along out of band."""
    client, con = env
    memory.use_demo_club(db=con)
    memory.add_preference(repo.PROFILE_BUDGET, "4", db=con)
    assert fact(card(client.get("/").text), "Default budget") == "EUR 4M"
    r = client.post("/preferences/remove", data={"note": "Budget EUR 4.00M from your club profile."}, headers=HX)
    assert r.status_code == 200 and repo.PROFILE_BUDGET not in memory.profile_defaults(db=con)
    assert r.text.lstrip().startswith('<div class="sb-club" id="sbClub" hx-swap-oob="true">')
    assert r.text.rstrip().endswith("<!-- /sbClub -->")  # nothing else, so the chip is replaced by nothing
    assert fact(card(r.text), "Default budget") == "not set"


def test_club_card_route_returns_the_card_alone(env):
    """Back restores an htmx snapshot with an older card; js/shell.js fetches this one in its place."""
    client, con = env
    memory.use_demo_club(db=con)
    r = client.get("/club/card")
    assert r.status_code == 200
    assert r.text.lstrip().startswith('<div class="sb-club" id="sbClub">') and "hx-swap-oob" not in r.text
    assert "Real Betis Balompié" in r.text and "<html" not in r.text


def test_drawer_forms_turn_their_buttons_off_while_they_post(env):
    client, con = env
    memory.use_demo_club(db=con)
    memory.add_preference(repo.PROFILE_BUDGET, "2", db=con)
    p = client.get("/club/panel").text
    assert p.count('hx-disabled-elt="find button"') == p.count("hx-post=") >= 6  # five saves and one forget
    assert "hx-disabled-elt" not in client.get("/club").text.split('id="club-h"', 1)[1].split("</section>", 1)[0]


def test_drawer_has_message_slots_outside_its_swapped_body():
    """A failed load or save shows in #cpErr (the page's flash is under the scrim); #cpStatus announces saves."""
    base = (ROOT / "frontend/templates/base.html").read_text(encoding="utf-8")
    drawer = base.split('id="clubDrawer"', 1)[1].split('id="cpBody"', 1)[0]
    assert 'id="cpErr" role="alert"' in drawer and 'id="cpStatus" role="status"' in drawer


def test_the_rail_answers_to_the_result_width_not_the_window():
    """The sidebar takes part of the window, so the shirt rail's breakpoint is a container query on the result."""
    css = (ROOT / "frontend/static/app.css").read_text(encoding="utf-8")
    assert ".result{container:result/inline-size}" in css
    block = css.split("@container result (max-width:", 1)[1].split("\n}\n", 1)[0]
    assert ".rail,.rail.n1,.rail.n2{display:flex" in block and "100vw" not in block
    # A phone-sized result keeps the full-width pick; a wider one caps it so more shirts show beside it.
    assert "min(calc(100cqw - 16px),560px)" in block
    assert "@container result (max-width:728px){\n  .hanger.pick{flex-basis:calc(100cqw - 16px)}" in css
    # No sheet sizes the rail or its cards by a window query: every one under frontend/static, not app.css alone.
    sheets = sorted((ROOT / "frontend/static").glob("*.css"))
    assert any(s.name == "app.css" for s in sheets)
    for sheet in sheets:
        for media in re.findall(r"@media \(max-width:(?:1100|760)px\)\{\n(.*?)\n\}", sheet.read_text(encoding="utf-8"), re.S):
            assert not re.search(r"^\s*\.(rail|hanger)[{ .,]", media, re.M), sheet.name


@pytest.mark.parametrize("name, initials", [("Real Betis Balompié", "RB"), ("1.FC Union Berlin", "UB"),
                                            ("AC Milan", "MI"), ("FC", "FC"), ("LaLiga", "LA")])  # fmt: skip
def test_club_initials(name, initials):
    from backend.api.context import club_initials

    assert club_initials(name) == initials
