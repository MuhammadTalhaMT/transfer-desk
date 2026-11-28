"""Control panel routes, Queue: approve, reject and send, the club profile form, watches and the squad proposal.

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

from backend.agent import memory
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.app import create_app
from backend.approvals import approvals
from backend.store import repo
from backend.store.db import connect

from tests.api.routes_common import (  # noqa: F401  (no_key and the env fixtures are used by pytest)
    AS_OF,
    HX,
    PDF_QUERY,
    REPORT,
    client_for,
    env,
    no_key,
    pdf_spec,
    pick_name,
    post_ask,
    squad_explain,
    squad_parse,
)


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
    """The closed row states the exclusion only when one was made."""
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
    assert 'data-acted="approve"' in article and "is-sent" not in article  # js/queue.js plays the leaving shirts
    assert "Written to the outbox" in html and 'class="sent-tag sent-tick"' in html  # the tick the send motion shows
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


def test_queue_reason_names_the_question_once_with_its_clarification():
    from backend.api import context as cx

    spec = Spec(problem_type="sign_one", as_of=AS_OF, source_text="x",
                constraints=Constraints(budget_eur=15_000_000, slots=[PositionSlot(position="Left-Back")]))  # fmt: skip
    q = f"a left back  under 3M who fits LaLiga{cx.CLARIFY_MARKER} 30M"
    lead = cx.ask_lead(spec, q)
    assert lead == 'Answer to "a left back under 3M who fits LaLiga" (clarified: 30M) as of 2022-07-01, budget EUR 15.0M.'
    assert lead.count("Answer to") == 1
    assert cx.ask_lead(spec, "plain question") == 'Answer to "plain question" as of 2022-07-01, budget EUR 15.0M.'
