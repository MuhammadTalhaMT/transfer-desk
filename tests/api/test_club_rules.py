"""The Club rules section of the Ask result: instant re-solve switches for the age range, the foot, at most N over
29, the non-EU cap and the free squad places; the LaLiga non-EU hint; the pick's citizenship badge; source league
chips; and the honest "not checked" row. The LLM is faked; data, models and solver are real (2022-07-01)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent import memory
from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import context as cx
from backend.api import progress
from backend.api.app import create_app
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
HX = {"HX-Request": "true"}
ORIGIN = "http://localhost"
REPORT = Path(__file__).parent / "fixtures" / "backtest.json"
QUERY = "We need a left-back aged 23 or younger. Budget is 15 million euros."


def lb_spec(as_of: date, **kw) -> Spec:
    c = {"budget_eur": 15_000_000, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1", "age_max": 23}
    return Spec(problem_type="sign_one", as_of=as_of, constraints=Constraints(**(c | kw)), source_text=QUERY)


def parse(text, as_of, mem):
    if "full back" in text:  # a vague question: the agent asks before it solves
        return lb_spec(as_of).model_copy(update={"status": "needs_clarification",
                                                 "clarification_question": "Which side?"}), None  # fmt: skip
    if "50,000" in text:  # nobody fits (under the fee model 100,000 EUR buys Dani Castellano, an EU left-back)
        return lb_spec(as_of, budget_eur=50_000, max_non_eu=0, age_max=None), None
    return lb_spec(as_of), Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)


def no_explain(spec, payload):
    raise AssertionError("these tests never write an explanation")


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


def ask(client, query: str) -> None:
    r = client.post("/ask", data={"query": query}, headers=HX)
    assert r.status_code == 200
    assert client.get(f"/ask/job/{r.headers['X-Job-Id']}", headers=HX).status_code == 200


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("club-rules")
    db_path = tmp / "app.db"
    app = create_app(db_path, parse=parse, explain=no_explain, outbox_dir=tmp / "outbox", backtest_path=REPORT,
                     warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            con = connect(db_path)
            memory.add_preference("club_league", "ES1", db=con)  # a league, no club: the squad rule is locked
            assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
            progress.jobs_for(app).mode = "inline"
            ask(client, QUERY)
            run = repo.list_runs(con)[0]
            yield {"client": client, "con": con, "run": run, "app": app}
            con.close()


def seg(html: str, seg_id: str) -> str:
    assert f'id="{seg_id}"' in html, f"{seg_id} is missing"
    return html.split(f'id="{seg_id}"', 1)[1].split("</div>", 1)[0]


def labels(s: str) -> list[str]:
    return re.findall(r"<button[^>]*>([^<]+)</button>", s)


def pressed(s: str) -> list[str]:
    return re.findall(r'<button type="button" aria-pressed="true"[^>]*>([^<]+)</button>', s)


def spec_of(con, run_id: int) -> Spec:
    return repo.get_spec(con, repo.get_run(con, run_id).spec_id)


def resolve(env, run_id: int, data: dict):
    return env["client"].post(f"/runs/{run_id}/resolve", data=data, headers=HX)


def newest(env) -> int:
    return repo.list_runs(env["con"])[0].id


# ---- the section as rendered


def test_every_switch_is_on_the_page(env):
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    rules = html.split('<section aria-labelledby="w3">', 1)[1].split("</section>", 1)[0]
    age, foot, o29 = seg(rules, "ageSeg"), seg(rules, "footSeg"), seg(rules, "o29Seg")
    assert labels(age) == ["Any", "Up to 21", "Up to 23", "Up to 25", "Up to 27"] and pressed(age) == ["Up to 23"]
    assert labels(foot) == ["Any", "Left", "Right"] and pressed(foot) == ["Any"]
    assert labels(o29) == ["No limit", "0"] and pressed(o29) == ["No limit"]  # sign_one: 1 or more is no limit
    rid = env["run"].id
    for s in (age, foot, o29):
        assert s.count(f'hx-post="/runs/{rid}/resolve"') == len(labels(s)) - 1  # every option but the current one
        assert 'hx-disabled-elt=".rules .mini-seg button:not([data-locked])"' in s
        assert 'hx-indicator="closest .mini-seg"' in s
    # a preset sends both bounds, so the other bound never lingers
    vals = re.search(r"<button[^>]*hx-vals='([^']*)'[^>]*>Up to 25</button>", age).group(1)
    assert vals == '{"age_max": "25", "age_min": "none"}'
    # the squad rule is shown, locked, with its reason, because this run has no buying club
    sq = seg(rules, "squadSeg")
    assert labels(sq) == ["Off", "0", "1", "2", "3"] and "hx-post" not in sq and sq.count(" disabled") == 5
    assert sq.count("data-locked") == 5
    assert "Needs your club" in rules
    # the honest row: what is not checked, with Simple and Expert help
    assert "Homegrown and wage-cap rules are not checked" in rules
    nc = rules.split("Homegrown and wage-cap rules are not checked", 1)[1]
    assert 'aria-label="About: Rules not checked"' in nc and "data-x=" in nc.split("</li>", 1)[0]


def test_laliga_hint_marks_three_without_changing_the_button_label(env):
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    eu = seg(html, "euSeg")
    assert labels(eu) == ["No cap"] + [str(i) for i in range(11)]  # 0 to repo.MAX_NON_EU (review M6)
    three = re.search(r"<button[^>]*>3</button>", eu).group(0)
    assert 'data-hint="laliga"' in three and 'aria-describedby="euHint"' in three
    hint = html.split('id="euHint"', 1)[1].split("</p>", 1)[0]
    assert "LaLiga" in hint and "commonly" in hint and "five registered" in hint and "three per matchday" in hint


def test_no_laliga_hint_for_another_league(env):
    ctx = cx.ask_context(env["con"], env["run"].id, report_path=REPORT)
    other = ctx["spec"].model_copy(deep=True)
    other.constraints.target_league = "GB1"
    assert cx.rules_view(env["con"], env["run"].id, other, ctx["solution"], {})["eu_hint"] is None
    assert cx.rules_view(env["con"], env["run"].id, ctx["spec"], ctx["solution"], {})["eu_hint"]["value"] == 3


def test_pick_card_badge_matches_his_citizenship(env):
    con, rid = env["con"], env["run"].id
    srow = repo.latest_solution_for_spec(con, repo.get_run(con, rid).spec_id)
    pick = srow.solution.picks[0]
    d = srow.payload["view"]["players"][str(pick.player_id)]
    html = env["client"].get(f"/?run_id={rid}").text
    card = html.split('class="hanger pick"', 1)[1].split("</article>", 1)[0]
    badge = card.split('class="eu-badge', 1)[1].split("</span>", 1)[0]
    if d.get("is_eu") is True:
        assert "no non-EU place used" in badge
    elif d.get("is_eu") is False:
        assert d["citizenship"] in badge and "no cap set" in badge
    else:
        assert "Citizenship not recorded, counted as non-EU" in badge
    # the tagline no longer repeats the citizenship the badge carries
    tagline = card.split('class="cl tagline"', 1)[1].split("</div>", 1)[0]
    assert ", EU status unknown" not in tagline and ", non-EU" not in tagline


def test_badge_wording():
    nonu = {"player_id": 1, "name": "A B", "is_eu": False, "citizenship": "Brazil"}
    eu = {"player_id": 2, "name": "C D", "is_eu": True, "citizenship": "Spain"}
    unk = {"player_id": 3, "name": "E F", "is_eu": None, "citizenship": None}
    b = cx.eu_badges([nonu], cap=3)
    assert b["1"]["text"] == "Brazil, uses 1 of 3 non-EU places" and b["1"]["kind"] == "non"
    assert cx.eu_badges([eu], cap=3)["2"]["text"] == "Spain, EU citizen, no non-EU place used"
    assert cx.eu_badges([unk], cap=None)["3"]["text"] == "Citizenship not recorded, counted as non-EU"
    assert cx.eu_badges([nonu], cap=None)["1"]["text"] == "Brazil, takes a non-EU place (no cap set)"
    two = cx.eu_badges([nonu, unk, eu], cap=2)
    assert two["1"]["text"] == "Brazil, uses a non-EU place (2 of 2 used)"
    assert two["3"]["text"] == "Citizenship not recorded, counted as non-EU (2 of 2 used)"
    # a Cotonou (ACP) national counts as EU in LaLiga without being an EU citizen
    acp = {"player_id": 5, "name": "I J", "is_eu": True, "citizenship": "Senegal"}
    b = cx.eu_badges([acp], cap=3)["5"]
    assert b["text"] == "Senegal, Cotonou (ACP) national, no non-EU place used" and b["kind"] == "eu"
    # old runs stored before citizenship was kept: no badge
    assert cx.eu_badges([{"player_id": 4, "name": "G H"}], cap=3) == {}


def test_old_run_without_citizenship_renders_without_a_badge(env):
    ctx = cx.ask_context(env["con"], env["run"].id, report_path=REPORT)
    for rl in ctx["rails"]:
        for h in rl["hangers"]:
            h.pop("is_eu", None)
            h.pop("citizenship", None)
    ctx["rules"]["badges"] = {}
    html = env["app"].state.templates.get_template("partials/result.html").render(**ctx)
    assert "eu-badge" not in html and 'id="footSeg"' in html


def test_source_league_chips_show_when_set(env):
    ctx = cx.ask_context(env["con"], env["run"].id, report_path=REPORT)
    spec = ctx["spec"].model_copy(deep=True)
    spec.constraints.source_leagues = ["GB1", "NL1"]
    ctx["spec"] = spec
    ctx["rules"] = cx.rules_view(env["con"], env["run"].id, spec, ctx["solution"], {})
    html = env["app"].state.templates.get_template("partials/result.html").render(**ctx)
    rules = html.split('<section aria-labelledby="w3">', 1)[1].split("</section>", 1)[0]
    assert "Only from these leagues" in rules
    chips = re.findall(r'<span class="chip">(.*?)</span>', rules.split('class="lg-chips"', 1)[1])
    assert [re.sub(r"<img[^>]*>", "", c) for c in chips] == ["Premier League", "Eredivisie"]
    assert 'src="/static/vendor/flags/gb-eng.svg"' in chips[0] and 'src="/static/vendor/flags/nl.svg"' in chips[1]
    plain = env["client"].get(f"/?run_id={env['run'].id}").text
    assert "Only from these leagues" not in plain


# ---- country flags (backend/api/flags.py)

FLAG_IMG = re.compile(r'<img class="flag" src="/static/vendor/flags/([a-z-]+)\.svg" alt="" width="16" height="12"[^>]*>')


def test_pick_card_names_where_his_citizenship_came_from(env):
    """The pick card's source popovers say whether the shown citizenship is the player row's or Wikidata's, and a
    Wikidata one carries its own citation (CC0, the pinned export date) on the pick."""
    from backend.agent import orchestrator
    from backend.data.citizenship import wikidata_pin

    con, rid = env["con"], env["run"].id
    srow = repo.latest_solution_for_spec(con, repo.get_run(con, rid).spec_id)
    pid = srow.solution.picks[0].player_id
    d = srow.payload["view"]["players"][str(pid)]
    # the real run: the French pick's citizenship is the player row's, no Wikidata citation
    assert d["citizenship_source"] == "Transfermarkt" and d["citizenship_citation"] is None
    card = env["client"].get(f"/?run_id={rid}").text.split('class="hanger pick"', 1)[1].split("</article>", 1)[0]
    assert "Citizenship from the player row." in card and "wikidata_citizenship" not in card

    # a Wikidata-sourced citizenship: the stored citation reaches the pick through solution_view
    cite = orchestrator.citizenship_citation("Wikidata", pid, AS_OF, "test-version")
    assert orchestrator.citizenship_citation("Transfermarkt", pid, AS_OF, "test-version") is None
    players = {k: dict(v) for k, v in srow.payload["view"]["players"].items()}
    players[str(pid)] |= {"citizenship": "Spain", "is_eu": True, "citizenship_source": "Wikidata",
                          "citizenship_citation": cite}  # fmt: skip
    view = cx.solution_view(srow.solution, players)
    tables = [c["table"] for c in view["picks"][0]["citations"]]
    assert tables.count("wikidata_citizenship") == 1 and "players" in tables

    # and the card's popovers name it
    ctx = cx.ask_context(con, rid, report_path=REPORT)
    h = ctx["rails"][0]["hangers"][0]
    assert h["player_id"] == pid
    h.update(view["picks"][0])
    html = env["app"].state.templates.get_template("partials/result.html").render(**ctx)
    card = html.split('class="hanger pick"', 1)[1].split("</article>", 1)[0]
    on, sha = wikidata_pin()
    assert "<span class=\"cite-v\">wikidata_citizenship</span>" in card
    assert f"Wikidata export of {on}" in card and sha in card and "CC0" in card
    assert "Citizenship (Spain) from Wikidata" in card
    assert "Citizenship from the player row" not in card and "Foot and citizenship from the player row" not in card


def test_pick_card_flags_his_citizenship_and_league(env):
    """The 2022 left-back pick is a Spanish citizen who plays in the Belgian Pro League: the citizenship badge
    carries Spain's flag and the league tagline Belgium's, written out here rather than derived with the functions
    under test. Under the flat ratio the pick was French in Ligue 1, so both flags were France's."""
    con, rid = env["con"], env["run"].id
    srow = repo.latest_solution_for_spec(con, repo.get_run(con, rid).spec_id)
    d = srow.payload["view"]["players"][str(srow.solution.picks[0].player_id)]
    assert (d.get("citizenship"), d.get("league_id")) == ("Spain", "BE1")
    html = env["client"].get(f"/?run_id={rid}").text
    card = html.split('class="hanger pick"', 1)[1].split("</article>", 1)[0]
    badge = card.split('class="eu-badge', 1)[1].split("</span>", 1)[0]
    assert FLAG_IMG.findall(badge) == ["es"]
    tagline = card.split('class="cl tagline"', 1)[1].split("</div>", 1)[0]
    assert FLAG_IMG.findall(tagline) == ["be"]
    # the other hangers stay as they were: no flags on the smaller shirts
    others = [a.split("</article>", 1)[0] for a in html.split('<article class="hanger ')[1:] if not a.startswith("pick")]
    assert others and all('class="flag"' not in a for a in others)


def test_settle_section_flags_the_move_and_each_league(env):
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    w2 = html.split('<section aria-labelledby="w2">', 1)[1].split("</section>", 1)[0]
    move = w2.split('class="move"', 1)[1].split("</div>", 1)[0]
    assert FLAG_IMG.findall(move) == ["be", "es"]  # from the Belgian Pro League into LaLiga
    rows = re.findall(r'<li class="st-row[^"]*"><span class="st-lg hang">(.*?)</span><span class="st-tr"', w2)
    assert rows, "the comparison rows are on the page, the names hung in one column"
    for r in rows:
        if "Lower or uncovered leagues" in r:
            assert "<img" not in r and r.startswith('<span class="flag-gap" aria-hidden="true"></span>')
        else:
            assert len(FLAG_IMG.findall(r)) == 1, r


def test_old_run_without_flag_keys_renders_without_flags(env):
    ctx = cx.ask_context(env["con"], env["run"].id, report_path=REPORT)
    for rl in ctx["rails"]:
        for h in rl["hangers"]:
            h.pop("league_flag", None)
    for b in ctx["rules"]["badges"].values():
        b.pop("flag", None)
    for k in ("from_flag", "to_flag"):
        ctx["settle"].pop(k, None)
    for r in (ctx["settle"].get("compare") or {}).get("rows") or []:
        r.pop("flag", None)
    html = env["app"].state.templates.get_template("partials/result.html").render(**ctx)
    assert 'class="flag"' not in html and "eu-badge" in html


def test_clarification_league_answers_carry_flags(env):
    ctx = cx.ask_context(env["con"], env["run"].id, report_path=REPORT)
    spec = ctx["spec"].model_copy(update={"status": "needs_clarification", "clarification_question": "Which league?"})
    ctx["spec"], ctx["solution"], ctx["rails"] = spec, None, []
    opts = [{"value": f"{n} ({i})", "label": n} for i, n in
            [("GB1", "Premier League"), ("ES1", "LaLiga"), ("SC1", "Scottish Premiership")] + [(f"X{k}", f"L{k}") for k in range(8)]]  # fmt: skip
    ctx["clarify"] = cx.clarify_view({"slot": "league", "question": "Which league?", "options": opts}, spec)
    html = env["app"].state.templates.get_template("partials/result.html").render(**ctx)
    quick = html.split('class="quick"', 1)[1].split("</details>", 1)[0]
    buttons = re.findall(r"<button type=\"submit\">(.*?)</button>", quick)
    assert FLAG_IMG.findall(buttons[0]) == ["gb-eng"] and FLAG_IMG.findall(buttons[2]) == ["gb-sct"]
    assert all("<img" not in b for b in buttons[3:])  # unknown ids: no flag, never a guess
    assert re.sub(r"<img[^>]*>", "", buttons[1]) == "LaLiga"


# ---- the re-solves


def test_foot_switch_resolves_without_a_model_call(env):
    con, rid = env["con"], env["run"].id
    r = resolve(env, rid, {"foot": "left"})
    assert r.status_code == 200, r.text[:300]
    new = newest(env)
    assert r.headers.get("HX-Push-Url") == f"/?run_id={new}"
    s = spec_of(con, new)
    assert s.constraints.foot == "left" and s.constraints.age_max == 23 and s.constraints.max_non_eu is None
    assert repo.get_run(con, new).cost_usd in (0, 0.0, None)
    assert pressed(seg(r.text, "footSeg")) == ["Left"]
    assert f'Re-solved from <a href="/?run_id={rid}">R-{rid:04d}</a> (foot: left-footed): no model call.' in r.text
    assert any(a.startswith("Foot set to left-footed (was any foot)") for a in s.assumptions)


def test_two_footed_shows_as_its_own_option(env):
    r = resolve(env, env["run"].id, {"foot": "both"})
    assert r.status_code == 200
    assert labels(seg(r.text, "footSeg")) == ["Any", "Left", "Right", "Two-footed"]
    assert pressed(seg(r.text, "footSeg")) == ["Two-footed"]


def test_age_presets_and_the_asked_range_stay_offered(env):
    con, rid = env["con"], env["run"].id
    r = resolve(env, rid, {"age_min": "none", "age_max": "25"})
    assert r.status_code == 200
    first = newest(env)
    assert (spec_of(con, first).constraints.age_min, spec_of(con, first).constraints.age_max) == (None, 25)
    assert pressed(seg(r.text, "ageSeg")) == ["Up to 25"]
    # a chain: from the re-solve to an age outside the presets and back; the asked range is still offered
    r2 = resolve(env, first, {"age_min": "21", "age_max": "24"})
    assert r2.status_code == 200
    age = seg(r2.text, "ageSeg")
    assert labels(age) == ["Any", "Up to 21", "Up to 23", "Up to 25", "Up to 27", "21 to 24"] and pressed(age) == ["21 to 24"]
    r3 = resolve(env, newest(env), {"age_min": "none", "age_max": "none"})
    assert r3.status_code == 200 and pressed(seg(r3.text, "ageSeg")) == ["Any"]
    s = spec_of(con, newest(env))
    assert (s.constraints.age_min, s.constraints.age_max) == (None, None)
    assert sum(a.startswith("Age range set to ") for a in s.assumptions) == 1


def test_over_29_switch(env):
    con, rid = env["con"], env["run"].id
    r = resolve(env, rid, {"max_over_29": "0", "age_max": "none"})
    assert r.status_code == 200 and spec_of(con, newest(env)).constraints.max_over_29 == 0
    assert pressed(seg(r.text, "o29Seg")) == ["0"]
    r = resolve(env, newest(env), {"max_over_29": "off"})
    assert r.status_code == 200 and spec_of(con, newest(env)).constraints.max_over_29 is None


def test_a_rule_post_keeps_the_non_eu_cap(env):
    con, rid = env["con"], env["run"].id
    assert resolve(env, rid, {"max_non_eu": "1"}).status_code == 200
    capped = newest(env)
    assert resolve(env, capped, {"foot": "right"}).status_code == 200
    s = spec_of(con, newest(env))
    assert (s.constraints.max_non_eu, s.constraints.foot) == (1, "right")
    # the cap-only post with an empty value still means no cap (the old form contract)
    assert resolve(env, capped, {"max_non_eu": ""}).status_code == 200
    assert spec_of(con, newest(env)).constraints.max_non_eu is None


@pytest.mark.parametrize("data", [
    {"foot": "up"}, {"foot": "LEFTISH"},
    {"age_max": "abc"}, {"age_max": "50"}, {"age_min": "14"}, {"age_min": "30", "age_max": "23"},
    {"age_min": "25"},  # the source asks for 23 or younger, so the merged range is empty
    {"max_over_29": "-1"}, {"max_over_29": "x"}, {"max_over_29": "99"},
    {"squad_places_free": "1"},  # no club in the club profile
])  # fmt: skip
def test_bad_values_are_400_and_change_nothing(env, data):
    before = len(repo.list_runs(env["con"]))
    r = resolve(env, env["run"].id, data)
    assert r.status_code == 400, data
    detail = r.json()["detail"]
    assert detail.startswith("Not re-solved: ") and detail.endswith("Nothing changed.")
    assert len(repo.list_runs(env["con"])) == before


def test_a_run_that_asked_a_question_still_fails_cleanly(env):
    ask(env["client"], "we need a full back")
    q = newest(env)
    assert repo.get_run(env["con"], q).status == "needs_clarification"
    r = resolve(env, q, {"foot": "left"})
    assert r.status_code == 400 and "no solved Spec" in r.json()["detail"]


def test_infeasible_run_shows_every_switch(env):
    ask(env["client"], "A left-back for 50,000 euros, no non-EU places")
    bad = newest(env)
    html = env["client"].get(f"/?run_id={bad}").text
    assert "No player satisfies every rule" in html
    for sid in ("ageSeg", "footSeg", "o29Seg", "euSeg"):
        assert f'hx-post="/runs/{bad}/resolve"' in seg(html, sid), sid
    assert "Homegrown and wage-cap rules are not checked" in html


def test_squad_switch_works_with_a_club(env):
    con = env["con"]
    memory.use_demo_club(db=con)  # Real Betis, LaLiga
    try:
        ask(env["client"], QUERY)
        rid = newest(env)
        assert spec_of(con, rid).constraints.club_id == 150
        html = env["client"].get(f"/?run_id={rid}").text
        sq = seg(html, "squadSeg")
        assert pressed(sq) == ["Off"] and " disabled data-locked" not in sq and " disabled>" not in sq
        assert sq.count(f'hx-post="/runs/{rid}/resolve"') == 4
        r = resolve(env, rid, {"squad_places_free": "1"})
        assert r.status_code == 200, r.text[:300]
        s = spec_of(con, newest(env))
        assert (s.constraints.squad_places_free, s.constraints.club_id) == (1, 150)
        assert pressed(seg(r.text, "squadSeg")) == ["1"]
    finally:
        memory.add_preference("club_league", "ES1", db=con)  # back to a league with no club


def test_queue_reason_names_every_rule_a_resolve_changed():
    """The Queue reason must not imply a non-EU cap change when the re-solve changed foot or age."""
    from backend.agent.spec import Spec

    spec = Spec.model_validate({"problem_type": "sign_one", "as_of": "2022-07-01", "status": "ok",
                                "constraints": {"budget_eur": 15_000_000, "slots": [{"position": "Centre-Forward", "count": 1}],
                                                "target_league": "ES1", "age_max": 23, "foot": "left"}})
    lead = cx.ask_lead(spec, "q", 7, {"foot": "left", "age_min": None, "age_max": 23})
    assert lead.endswith("Re-solved from R-0007 with no non-EU cap (changed: age: up to 23; foot: left-footed).")
    capped = cx.ask_lead(spec.model_copy(update={"constraints": spec.constraints.model_copy(update={"max_non_eu": 0})}),
                         "q", 7, {"max_non_eu": 0})
    assert capped.endswith("Re-solved from R-0007 with at most 0 non-EU players.")
    assert cx.ask_lead(spec, "q", 7).endswith("Re-solved from R-0007 with no non-EU cap.")


def test_resolve_change_reads_age_from_the_merged_constraints():
    """A post of age_max alone keeps the run's age_min, so the text must say "20 to 23", never "up to 23"."""
    c = Constraints(budget_eur=15_000_000, slots=[PositionSlot(position="Centre-Forward", count=1)],
                    target_league="ES1", age_min=20, age_max=23)
    assert cx.resolve_change({"age_max": 23}, c) == "age: 20 to 23"
    assert cx.resolve_change({"foot": "left"}, c) == "foot: left-footed"
    assert cx.resolve_change({"age_max": 23}) == "age: up to 23"  # no Spec to merge with: the stored override only


def test_beat_floor_help_says_squad_fill_holds_on_average(env):
    """Review M6: for squad_fill the beat floor holds on average across the signings, not for each one."""
    from backend.agent.spec import Weights

    ctx = cx.ask_context(env["con"], env["run"].id, report_path=REPORT)
    tpl = env["app"].state.templates.get_template("partials/result.html")
    spec = ctx["spec"].model_copy(update={"weights": Weights(lam=0.5, kappa=0.0, theta=0.9)})
    one = tpl.render(**(ctx | {"spec": spec}))
    assert "Beat floor" in one and "must be at least 90% of the best chance" in one
    assert "on average across the signings" not in one
    squad = tpl.render(**(ctx | {"spec": spec.model_copy(update={"problem_type": "squad_fill"})}))
    assert "on average across the signings, so one signing can fall below it" in squad
    plain = tpl.render(**ctx)
    assert "Beat floor" not in plain and "\u2014" not in squad


def test_method_constants_leave_theta_out_while_it_is_zero():
    """Review M9: with the default theta 0 the weights serialise as before the floor (lam and kappa only)."""
    w = cx.method_constants()["weights"]
    assert "theta" not in w and {"lam", "kappa", "source"} <= set(w)
