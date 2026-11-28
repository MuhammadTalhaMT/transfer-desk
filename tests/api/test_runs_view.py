"""The desk views (backend/api/runs_view.py) and the pages that read them: Approvals cards with player photos and
counters, Activity rows with pick names and the answer check, run detail with the answer and its approval status,
and the club drawer's players-used line. Real data, models and solver; the parse and explanation are injected
(tests/api/routes_common.py), so no test calls the Anthropic API."""

from __future__ import annotations

import re
from datetime import date

from backend.api import runs_view as rv
from backend.approvals import approvals
from backend.store import repo

from tests.api.routes_common import (  # noqa: F401  (no_key and the env fixtures are used by pytest)
    AS_OF,
    HX,
    PDF_QUERY,
    env,
    no_key,
    pick_name,
)


# ---------------------------------------------------------------- pure helpers


def test_positions_phrase_reads_like_a_person_wrote_it():
    assert rv._positions_phrase(["Centre-Back", "Centre-Back"]) == "Two centre-backs"
    assert rv._positions_phrase(["Left-Back"]) == "Left-back"
    assert rv._positions_phrase(["Centre-Back", "Centre-Forward"]).startswith("A centre-back and a ")
    assert rv._positions_phrase([None]) is None and rv._positions_phrase([]) is None
    # Mixed squads: a repeated position is counted, and "an" goes before a vowel.
    assert rv._positions_phrase(["Centre-Back", "Centre-Back", "Left-Back"]) == "Two centre-backs and a left-back"
    assert rv._positions_phrase(["Attacking Midfield", "Centre-Forward"]).startswith("An attacking ")


def test_payload_picks_tolerates_hand_written_payloads():
    assert rv._payload_picks({}) == []
    assert rv._payload_picks({"title": "x", "player_id": 1}) == [{"player_id": 1, "name": "", "price_eur": None}]
    two = {"picks": [{"player_id": 1, "name": "A"}, {"player_id": 2, "name": "B"}, "junk"]}
    assert [k["name"] for k in rv._payload_picks(two)] == ["A", "B"]


def test_avatar_without_an_id_shows_initials_and_no_credit():
    a = rv.avatar(None, "Single Pick", date(2022, 7, 1))
    assert a["shown"] is False and a["initials"] == "SP" and a["source"] is None


# ---------------------------------------------------------------- Approvals


def test_proposal_card_carries_photos_names_and_the_budget(env):
    con, run = env["con"], env["run"]
    p = next(p for p in repo.list_proposals(con) if p.run_id == run.id)
    card = next(c for c in rv.approvals_view(con)["proposals"] if c["id"] == p.id)
    name = pick_name(con, run)
    assert card["names_line"] == name and card["avatars"][0]["name"] == name
    assert card["avatars"][0]["source"] in ("api_football", "wikimedia", None)
    assert card["pos_phrase"] == "Left-back"
    assert card["budget_eur"] == 3_000_000 and card["total_eur"] == p.payload["price_eur"]
    assert card["request"] == PDF_QUERY and card["photo_as_of"] == AS_OF.isoformat()
    assert card["avatars_before"] == []


def test_counts_follow_the_statuses(env):
    con = env["con"]
    c = rv.counts(con)
    st = [p.status for p in repo.list_proposals(con)]
    assert c["waiting"] == st.count("pending") and c["approved"] == st.count("approved") + st.count("sent")
    assert c["rejected"] == st.count("rejected") and c["total"] == len(st)


def test_approvals_page_shows_counters_avatars_and_a_review_link(env):
    client, con, run = env["client"], env["con"], env["run"]
    html = client.get("/queue").text
    c = rv.counts(con)
    counters = re.search(r'<div class="q-counts" id="qCounts"[^>]*>(.*?)<!-- /qCounts -->', html, re.S).group(1)
    for label, key in (("Waiting", "waiting"), ("Approved", "approved"), ("Rejected", "rejected")):
        assert re.search(rf">{label}</span>\s*<b[^>]*>{c[key]}</b>", counters), label
    assert "Nothing is sent to the club until you approve it." in html
    p = next(p for p in repo.list_proposals(con, "pending") if p.run_id == run.id)
    art = html.split(f'id="prop-{p.id}"', 1)[1].split("</article>", 1)[0]
    assert f'href="/?run_id={run.id}"' in art and ">Review<" in art  # Review opens the full answer on Ask
    assert client.get(f"/?run_id={run.id}").status_code == 200
    assert 'class="avs' in art and pick_name(con, run) in art
    assert "None" not in re.sub(r"<[^>]+>", " ", art)  # no credit or value prints the word None


def test_a_decision_sends_the_counters_out_of_band(env):
    client, con = env["client"], env["con"]
    pid = repo.insert_proposal(con, env["run"].id, "watch_change", {"title": "Counter draft", "player_id": 900020,
                               "player_name": "Counter Pick"}, approvals.current_data_version(db=con))  # fmt: skip
    r = client.post(f"/proposals/{pid}/reject", data={"reason": "Not this one"}, headers=HX)
    assert r.status_code == 200
    oob = re.search(r'<div class="q-counts" id="qCounts" hx-swap-oob="true">(.*?)<!-- /qCounts -->', r.text, re.S)
    assert oob and re.search(rf">Rejected</span>\s*<b[^>]*>{rv.counts(con)['rejected']}</b>", oob.group(1))
    assert r.text.lstrip().startswith("<article")  # the row first, so htmx swaps it in place


def test_watch_note_links_to_approvals(env):
    r = env["client"].post("/watches", data={"run_id": env["run"].id}, headers=HX)
    assert r.status_code == 200 and "See it in Approvals" in r.text and "Queue" not in r.text


# ---------------------------------------------------------------- Activity


def test_run_row_names_the_pick_and_the_check(env):
    con, run = env["con"], env["run"]
    row = rv.run_row(con, repo.get_run(con, run.id))
    assert row["pick_names"] == [pick_name(con, run)]
    srow = repo.latest_solution_for_spec(con, run.spec_id)
    assert row["explanation_check"] == rv.answer_check(srow.payload)


def test_activity_totals_count_only_checked_answers(env):
    con = env["con"]
    v = rv.activity_view(con)
    rows = v["runs"]
    t = v["totals"]
    assert t["requests"] == len(rows) and t["asked"] == sum(1 for r in rows if r["trigger"] == "user")
    checked = [r for r in rows if r["explanation_check"] in ("passed", "failed")]
    assert t["checked"] == len(checked) and t["passed"] == sum(1 for r in checked if r["explanation_check"] == "passed")
    assert abs(t["cost_usd"] - sum(r["cost_usd"] or 0 for r in rows)) < 1e-9


def test_activity_page_shows_tiles_and_the_answer_per_row(env):
    client, con, run = env["client"], env["con"], env["run"]
    client.post(f"/explain/{run.id}", headers=HX)  # the deferred explanation, checked against the solver output
    html = client.get("/runs").text
    t = rv.activity_view(con)["totals"]
    assert ">Answers checked<" in html and f"{t['passed']}/{t['checked']}" in html
    assert ">Requests<" in html and ">Total AI cost<" in html and ">Average time<" in html
    row = html.split(f'data-href="/?run_id={run.id}"', 1)[1].split("</tr>", 1)[0]
    assert f"Answer: {pick_name(con, run)}" in row
    assert f'<a class="ac-open" href="/?run_id={run.id}">Open answer</a>' in row  # the full answer on Ask
    assert f'<a href="/runs?run_id={run.id}" title="Show its steps and cost"' in row  # the trace stays a click away


# ---------------------------------------------------------------- Run detail


def test_run_detail_shows_the_request_the_pick_and_the_approval(env):
    client, con, run = env["client"], env["con"], env["run"]
    v = rv.run_detail_view(con, run.id, None)
    assert v["answer"]["question"] == PDF_QUERY and v["answer"]["picks"][0]["name"] == pick_name(con, run)
    assert v["answer"]["read_as"][:2] == ["Sign one player", "Left-Back"]
    assert {a["id"] for a in v["approval"]} == {p.id for p in repo.list_proposals(con) if p.run_id == run.id}
    html = client.get(f"/runs/{run.id}").text
    for text in ("The request", "How we read it", "What the agent did", "Alternatives considered", "Estimated fee",
                 "Worth in 2 years", "Chance he outgrows peers", "Chance he plays", "Back to Activity"):
        assert text in html, text
    assert PDF_QUERY in html and pick_name(con, run) in html
    assert 'class="uncited"' not in html  # every figure carries its source


def test_run_detail_names_the_reviewers_note(env):
    client, con, run = env["client"], env["con"], env["run"]
    pid = repo.insert_proposal(con, run.id, "watch_change", {"title": "Noted draft", "player_id": 900030,
                               "player_name": "Noted Pick"}, approvals.current_data_version(db=con))  # fmt: skip
    client.post(f"/proposals/{pid}/reject", data={"reason": "Wrong profile for us"}, headers=HX)
    entry = next(a for a in rv.approval_status(con, run.id) if a["id"] == pid)
    assert entry["status"] == "rejected" and entry["decisions"][-1]["reason"] == "Wrong profile for us"
    html = client.get(f"/runs/{run.id}").text
    assert "Wrong profile for us" in html and f'href="/queue#prop-{pid}"' in html


def test_run_detail_of_a_run_with_no_answer_still_renders(env):
    con = env["con"]
    rid = repo.insert_run(con, "user")
    repo.update_run(con, rid, status="error", error="The parse failed.")
    assert rv.run_detail_view(con, rid, None)["answer"]["spec"] is None
    r = env["client"].get(f"/runs/{rid}")
    assert r.status_code == 200 and "Traceback" not in r.text and "The parse failed." in r.text
    assert "Alternatives considered" not in r.text
