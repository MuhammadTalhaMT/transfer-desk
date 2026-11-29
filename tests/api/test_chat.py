"""The Transfer Agent chat column: the conversation bound to its root run, the suggestions from the stored run, the
Before/After of a re-solve from two stored runs (backend/api/revision.py), "Use this pick" and Undo as GETs of the
stored runs, and the HTMX answer of POST /runs/{id}/queue. No key: the offline reader answers, so nothing is paid."""

from __future__ import annotations

import json
import re

from backend.agent import followup as fu
from backend.api import context as cx
from backend.api import revision as rv
from backend.store import repo
from tests.api.test_followup import AS_OF, HX, env, no_key  # noqa: F401  (fixtures)


def _ask(client, run_id, q):
    r = client.post(f"/runs/{run_id}/followup", data={"question": q}, headers=HX)
    assert r.status_code == 200, r.text[:400]
    return r


def _curve(con, run_id):
    run = repo.get_run(con, run_id)
    row = repo.latest_solution_for_spec(con, run.spec_id)
    return (row.payload.get("view") or {}).get("budget_curve")


def _cheaper_budget(env):
    """A budget below the asked one at which the stored curve picks someone else (the cheaper chip's figure)."""
    con, run, sol = env["con"], env["run"], env["sol"]
    chips = fu.followup_suggestions(repo.get_spec(con, run.spec_id), sol, _curve(con, run.id), offline=True)
    cheap = next((c for c in chips if c["label"] == "Cheaper option"), None)
    assert cheap is not None, chips
    return cheap


# ---------------------------------------------------------------- suggestions


def test_suggestions_come_from_the_run_and_route_to_the_offline_tools(env):
    con, run, sol = env["con"], env["run"], env["sol"]
    spec = repo.get_spec(con, run.spec_id)
    chips = fu.followup_suggestions(spec, sol, _curve(con, run.id), offline=True)
    labels = [c["label"] for c in chips]
    assert f"Why not {sol.runner_up.name}?" in labels and "Compare top 2" in labels
    # offline: only what the offline reader answers, and each question routes to the tool it names
    assert {c["tool"] for c in chips} <= {"resolve_with", "why_not", "compare_players"}
    for c in chips:
        tool, inp = fu.route_offline(c["question"])
        assert tool == c["tool"], (c, tool, inp)
    cmp_ = next(c for c in chips if c["label"] == "Compare top 2")
    assert fu.route_offline(cmp_["question"])[1]["players"] == [sol.picks[0].name, sol.runner_up.name]


def test_cheaper_chip_is_a_lower_curve_step_that_changes_the_pick(env):
    con, run, sol = env["con"], env["run"], env["sol"]
    cheap = _cheaper_budget(env)
    budget = fu.route_offline(cheap["question"])[1]["budget_eur"]
    spec = repo.get_spec(con, run.spec_id)
    assert budget < spec.constraints.budget_eur
    pt = next(p for p in _curve(con, run.id) if abs(float(p["budget_eur"]) - budget) < 1)
    assert {q["player_id"] for q in pt["picks"]} != {p.player_id for p in sol.picks}
    # no lower step that changes the pick: no chip
    same = [dict(p, picks=[{"player_id": sol.picks[0].player_id}]) for p in _curve(con, run.id)]
    assert not any(c["label"] == "Cheaper option" for c in fu.followup_suggestions(spec, sol, same, offline=True))


def test_online_suggestions_add_history_and_age_only_with_an_age_ceiling(env):
    con, run, sol = env["con"], env["run"], env["sol"]
    spec = repo.get_spec(con, run.spec_id)
    labels = [c["label"] for c in fu.followup_suggestions(spec, sol, None, offline=False)]
    assert "How did he do last season?" in labels and "Someone older is fine" not in labels
    aged = spec.model_copy(update={"constraints": spec.constraints.model_copy(update={"age_max": 23})})
    older = next(c for c in fu.followup_suggestions(aged, sol, None, offline=False) if c["label"] == "Someone older is fine")
    assert "26" in older["question"]
    asked = fu.followup_suggestions(spec, sol, None, offline=True, asked=[f"  why NOT {sol.runner_up.name}? "])
    assert not any(c["label"].startswith("Why not") for c in asked)


def test_the_box_shows_the_suggestions_offline_aware(env, monkeypatch):
    client, run, sol = env["client"], env["run"], env["sol"]
    html = client.get(f"/runs/{run.id}/followup", headers=HX).text
    assert 'class="ag-sugg"' in html and "Compare top 2" in html
    assert "How did he do last season?" not in html  # the offline reader cannot answer it
    assert f'data-q="Compare {sol.picks[0].name} and {sol.runner_up.name}"' in html
    monkeypatch.setattr(fu, "make_client", lambda: None)  # a key path (patched client factory): every chip
    html = client.get(f"/runs/{run.id}/followup", headers=HX).text
    assert "How did he do last season?" in html


# ---------------------------------------------------------------- the conversation and its root


def test_the_answer_carries_the_section_for_the_column(env):
    html, run = env["ask"].text, env["run"]
    m = re.search(r'<section id="followup"[^>]*>', html)
    assert m and f'data-chat-run="{run.id}"' in m.group(0) and 'data-lazy="1"' in m.group(0)
    assert f'data-src="/runs/{run.id}/followup"' in html
    # the pick card's entry: the strip and the two slots js/chat.js fills
    assert 'id="agEntry"' in html and f'data-card-run="{run.id}"' in html
    assert "Not sure about him?" in html and "Change this pick" in html


def test_the_ask_page_always_has_the_column_shell(env):
    client = env["client"]
    page = client.get("/").text  # no answer yet: the shell is there, closed, with nothing to change
    assert 'class="shell has-aside"' in page and 'id="agCol"' in page and 'id="agBody"' in page
    assert "/static/chat.css" in page and "/static/js/chat.js" in page and 'id="followup"' not in page
    assert "Transfer Agent" in page and "Changes this pick when you ask." in page
    assert page.count('id="agPill"') == 1 and 'aria-label="Resize the Transfer Agent panel"' in page
    full = client.get(f"/?run_id={env['run'].id}").text
    assert full.count('id="followup"') == 1 and full.count('id="fu-list"') == 1


def test_a_re_solve_from_a_follow_up_belongs_to_the_root_conversation(env):
    client, con, run = env["client"], env["con"], env["run"]
    cheap = _cheaper_budget(env)
    r = _ask(client, run.id, cheap["question"])
    f = repo.list_followups(con, run.id)[-1]
    new = fu.last_resolve_run(f.steps)
    assert new and new != run.id
    assert fu.chat_root(con, new) == run.id and fu.chat_root(con, run.id) == run.id
    assert f'data-after-run="{new}"' in r.text
    # the card can show the re-solve while the chat stays on the root
    box = client.get(f"/runs/{new}/followup", headers=HX).text
    assert f'data-chat-run="{run.id}"' in box and f'data-card-run="{new}"' in box
    assert f'hx-post="/runs/{run.id}/followup"' in box and cheap["question"] in box
    # a rules-panel re-solve is its own conversation
    rr = client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "0"}, headers=HX)
    assert rr.status_code == 200
    other = repo.list_runs(con)[0].id
    assert other not in (run.id, new) and fu.chat_root(con, other) == other


def test_the_answer_bubble_has_a_lead_and_details_and_keeps_its_trace_in_activity(env):
    client, con, run, sol = env["client"], env["con"], env["run"], env["sol"]
    r = _ask(client, run.id, f"why not {sol.runner_up.name}?")
    f = repo.list_followups(con, run.id)[-1]
    item = fu.followup_view(con, f)
    assert item["lead"] and item["lead"] == fu.lead_and_details(item["answer_paras"])[0]
    assert item["reader"] == "offline" and item["duration"]
    assert f'<p class="ag-lead">{item["lead"]}' in r.text.replace("&#39;", "'")
    # the bubble carries no trace footer: no steps, no reader line, no cost, no Activity link for the follow-up
    assert "How this was answered" not in r.text and 'class="fu-how"' not in r.text and 'class="ag-rmeta"' not in r.text
    assert f'href="/runs/{f.run_id}">R-{f.run_id:04d} in Activity</a>' not in r.text and "Offline reader" not in r.text
    # the trace is still stored on the follow-up's run, which Activity serves
    assert client.get(f"/runs/{f.run_id}").status_code == 200
    assert f"About <a href=\"/runs/{run.id}\">R-{run.id:04d}</a>" in r.text


def test_lead_splits_at_a_sentence_not_at_a_figure():
    lead, rest = fu.lead_and_details(["Re-solved as run R-0012 with a budget of EUR 2,500,000. Jesus Vazquez at EUR 2.45M.", "More."])
    assert lead == "Re-solved as run R-0012 with a budget of EUR 2,500,000." and rest == ["Jesus Vazquez at EUR 2.45M.", "More."]
    assert fu.lead_and_details([]) == (None, [])


def test_the_column_says_when_the_clock_differs_from_the_run(env):
    client, run = env["client"], env["run"]
    assert "The decision date is now" not in client.get(f"/runs/{run.id}/followup", headers=HX).text
    client.post("/clock", data={"date": "2022-07-15", "action": "set"}, headers=HX)
    try:
        html = client.get(f"/runs/{run.id}/followup", headers=HX).text
        assert "The decision date is now 15 Jul 2022" in html and "decided as of 1 Jul 2022" in html
    finally:
        client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)


# ---------------------------------------------------------------- Before/After from two stored runs


def test_revision_compares_the_two_stored_picks(env):
    client, con, run, sol = env["client"], env["con"], env["run"], env["sol"]
    cheap = _cheaper_budget(env)
    r = _ask(client, run.id, cheap["question"])
    new = fu.last_resolve_run(repo.list_followups(con, run.id)[-1].steps)
    v = rv.revision_view(con, run.id, new)
    after = repo.latest_solution_for_spec(con, repo.get_run(con, new).spec_id).solution
    assert v["kind"] == "one" and not v["same"]
    assert v["before"]["players"][0]["name"] == sol.picks[0].name and v["after"]["players"][0]["name"] == after.picks[0].name
    price = next(t for t in v["tiles"] if t["key"] == "price")
    assert price["before"] == sol.picks[0].price_eur and price["after"] == after.picks[0].price_eur and price["changed"]
    assert "budget:" in (v["change"] or "")
    html = r.text
    sn_new, sn_old = cx.surname(after.picks[0].name), cx.surname(sol.picks[0].name)
    assert f'hx-get="/?run_id={new}" hx-select="#result" hx-target="#result" hx-swap="outerHTML" hx-push-url="true"' in html
    assert f"Use {sn_new}" in html and f"Keep {sn_old}" in html and f"Undo: back to {sn_old}" in html
    assert f'hx-get="/?run_id={run.id}"' in html  # Undo is a GET of the root run, never a POST /resolve
    assert 'class="ag-old"' in html and "Before and after" in html
    assert "a draft already sent for approval stays in Approvals" in html
    assert "/resolve" not in html.split('class="ag-tpl-ba"', 1)[1]
    # the changed price carries its source mark
    ba = html.split('class="ag-tpl-ba"', 1)[1].split("</template>", 1)[0]
    assert "Source for Price of " + after.picks[0].name in ba and "uncited" not in ba
    # "Use this pick" fetches the stored run's page: it shows the new pick, and stores nothing new
    n = len(repo.list_runs(con))
    page = client.get(f"/?run_id={new}")
    assert page.status_code == 200 and after.picks[0].name in page.text and len(repo.list_runs(con)) == n


def test_revision_of_the_same_pick_offers_nothing_to_use(env):
    con, run = env["con"], env["run"]
    v = rv.revision_view(con, run.id, run.id)
    assert v["same"] and v["kind"] == "one"
    from jinja2 import Environment, FileSystemLoader, StrictUndefined

    from backend.api.app import FRONTEND

    t = Environment(loader=FileSystemLoader(FRONTEND / "templates"), autoescape=True, undefined=StrictUndefined)
    mod = t.get_template("partials/revision.html").module
    assert "Use " not in str(mod.actions(v)) and "Same pick as before" in str(mod.actions(v))
    assert str(mod.templates(v)).strip() == ""
    assert rv.revision_view(con, run.id, 999999) is None


# ---------------------------------------------------------------- Send for approval answers in place


def test_queue_answers_htmx_in_place_and_keeps_the_redirect(env):
    client, con, run = env["client"], env["con"], env["run"]
    cheap = _cheaper_budget(env)
    _ask(client, run.id, cheap["question"])
    new = fu.last_resolve_run(repo.list_followups(con, run.id)[-1].steps)
    if cx.ask_proposal_id(con, new) is not None:  # an earlier test filed it: use a fresh re-solve
        _ask(client, run.id, cheap["question"].replace("?", " please?"))
        new = fu.last_resolve_run(repo.list_followups(con, run.id)[-1].steps)
    assert cx.ask_proposal_id(con, new) is None
    before = len(repo.list_proposals(con, "pending"))
    r = client.post(f"/runs/{new}/queue", headers=HX)
    assert r.status_code == 200
    trig = json.loads(r.headers["HX-Trigger"])["tda:queued"]
    pid = cx.ask_proposal_id(con, new)
    assert trig["new"] is True and trig["proposal_id"] == pid and trig["run_id"] == new and f"P-{pid:04d}" in trig["text"]
    assert len(repo.list_proposals(con, "pending")) == before + 1
    assert 'id="qbadge"' in r.text and 'hx-swap-oob="true"' in r.text and f">{before + 1}</span>" in r.text
    assert f"Sent for approval as P-{pid:04d}" in r.text and 'href="/queue"' in r.text
    # a second post files nothing and the badge stays
    r2 = client.post(f"/runs/{new}/queue", headers=HX)
    assert json.loads(r2.headers["HX-Trigger"])["tda:queued"]["new"] is False
    assert len(repo.list_proposals(con, "pending")) == before + 1 and f">{before + 1}</span>" in r2.text
    assert "Already in Approvals" in r2.text
    # a plain form post still goes to the Queue
    r3 = client.post(f"/runs/{new}/queue", follow_redirects=False)
    assert r3.status_code == 303 and r3.headers["location"] == "/queue"
    # the conversation now says where the draft is
    box = client.get(f"/runs/{run.id}/followup", headers=HX).text
    assert f"In Approvals as P-{pid:04d}" in box


def test_the_original_pick_reads_review_in_approvals(env):
    client, con, run = env["client"], env["con"], env["run"]
    pid = cx.ask_proposal_id(con, run.id)
    box = client.get(f"/runs/{run.id}/followup", headers=HX).text
    assert pid is not None  # a fresh ask files its draft (routes.py, POST /ask)
    assert f"In Approvals as P-{pid:04d}. <a href=\"/queue\">Review in Approvals</a>" in box
