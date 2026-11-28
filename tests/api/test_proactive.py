"""The agent's proactive moment on the Queue (backend/api/proactive.py, partials/proposal_row.html).

A real watch: the 2023-07-18 left-back ask ("under 3M EUR, fits LaLiga"), saved as a watch with the clock at
its date. "+30 d" replays real dated rows from 2023-07-18 to 2023-08-17 and the pick changes from Oleg Reabciuk
to Neto Borges. The window is chosen so Reabciuk's paid move (Olympiacos to Spartak Moscow, 2023-08-07) falls
inside it and the 90-day rule takes him out of the new run, so the "Left the pool" row is on the card. Under the
flat ratio the window was 2023-07-01 to 2023-07-31; under the fee model Neto Borges is the pick at both ends of
it, so nothing is noticed. The fee model's pick is Reabciuk on 2023-07-18 and 2023-07-19 only, so this start
date is tight. The LLM is faked; football data, models and solver are real.
"""

from __future__ import annotations

import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import proactive
from backend.api.app import create_app
from backend.scheduler import clock, replay
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

QUERY = "we need a left back under 3M EUR who fits LaLiga"
AS_OF = date(2023, 7, 18)
END = date(2023, 8, 17)
HX = {"HX-Request": "true"}
ORIGIN = "http://localhost"
USAGE = Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)


def lb_spec(as_of: date) -> Spec:
    c = Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1")
    return Spec(problem_type="sign_one", as_of=as_of, constraints=c, status="ok", source_text=QUERY)


def fake_parse(text, as_of, mem):
    return lb_spec(as_of), USAGE


def fake_explain(spec, payload):
    return f"{payload['picks'][0]['name']} is the pick." if payload["picks"] else "No pick.", USAGE


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """Ask at 2023-07-18, watch it, then advance 30 days over HTTP as the "+30 d" button does."""
    tmp = tmp_path_factory.mktemp("proactive")
    db_path = tmp / "app.db"
    con = connect(db_path)
    first = run_request(QUERY, AS_OF, parse=fake_parse, explain=fake_explain, db=con)
    assert first.status == "ok" and first.solution.picks, first.error
    wid = replay.add_watch(repo.get_run(con, first.run_id).spec_id, db=con)
    clock.set(AS_OF, db=con)
    app = create_app(db_path, parse=fake_parse, explain=fake_explain, outbox_dir=tmp / "outbox", warm=False,
                     scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            adv = client.post("/clock", data={"advance_days": "30"}, headers=HX)
            yield {"con": con, "client": client, "first": first, "wid": wid, "advance": adv}
    con.close()


def _noticed_pid(env) -> int:
    ps = [p for p in repo.list_proposals(env["con"], "pending") if p.payload.get("watch_id") == env["wid"]]
    assert len(ps) == 1
    return ps[0].id


# ---------------------------------------------------------------- the stored payload


def test_change_payload_names_the_previous_run_and_picks(env):
    """resolve_watch keeps what the watch held before the re-solve, so the Queue can show before and after."""
    p = repo.get_proposal(env["con"], _noticed_pid(env))
    first = env["first"]
    assert p.payload["previous_run_id"] == first.run_id
    assert p.payload["previous_pick_ids"] == [int(k.player_id) for k in first.solution.picks]
    assert p.payload["previous_pick"] == ", ".join(k.name for k in first.solution.picks)
    assert p.payload["player_ids"] != p.payload["previous_pick_ids"]


# ---------------------------------------------------------------- the /clock response


def test_clock_advance_reports_new_proposals_in_hx_trigger(env):
    r = env["advance"]
    assert r.status_code == 200 and r.headers.get("HX-Refresh") == "true"
    trig = json.loads(r.headers["HX-Trigger"])
    info = trig["tda:noticed"]
    assert info["count"] == 1 and info["proposal_ids"] == [_noticed_pid(env)]
    assert info["from"] == AS_OF.isoformat() and info["to"] == END.isoformat()


def test_clock_advance_with_the_same_pick_stays_quiet(tmp_path):
    """Asked at 2023-07-28, +10 d: real dated rows arrive and the re-solve keeps Neto Borges. No proposal,
    no HX-Trigger (no toast), and the watch notes that it checked and nothing changed."""
    start, end = date(2023, 7, 28), date(2023, 8, 7)
    con = connect(tmp_path / "app.db")
    first = run_request(QUERY, start, parse=fake_parse, explain=fake_explain, db=con)
    wid = replay.add_watch(repo.get_run(con, first.run_id).spec_id, db=con)
    clock.set(start, db=con)
    app = create_app(tmp_path / "app.db", parse=fake_parse, explain=fake_explain, warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        r = client.post("/clock", data={"advance_days": "10"}, headers=HX)
        html = client.get("/queue").text
    try:
        assert r.status_code == 200 and r.headers.get("HX-Refresh") == "true" and "HX-Trigger" not in r.headers
        assert repo.list_proposals(con) == []
        chk = replay.watch_state(wid, db=con)["last_check"]
        assert chk["changed"] is False and chk["as_of"] == end.isoformat() and chk["events_total"] > 0
        assert f"Checked {end.isoformat()} after {chk['events_total']} new dated rows" in html and "no change" in html
        line = re.search(r'<p class="nt-check.*?</p>', html, re.S).group(0)
        assert 'class="cite-btn"' in line and "no source" not in line
    finally:
        con.close()


def test_clock_advance_without_a_change_sends_no_trigger(tmp_path):
    """No watch, nothing re-solved: the response carries no noticed event, so no toast shows."""
    con = connect(tmp_path / "app.db")
    clock.set(AS_OF, db=con)
    con.close()
    app = create_app(tmp_path / "app.db", parse=fake_parse, explain=fake_explain, warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        r = client.post("/clock", data={"advance_days": "30"}, headers=HX)
    assert r.status_code == 200 and "HX-Trigger" not in r.headers


# ---------------------------------------------------------------- the view


def test_noticed_view_before_and_after_from_the_stored_runs(env):
    con, first = env["con"], env["first"]
    p = repo.get_proposal(con, _noticed_pid(env))
    v = proactive.noticed_view(con, p)
    assert v is not None and v["kind"] == "changed" and v["trigger"] == "event"
    assert v["interval"] == (AS_OF.isoformat(), END.isoformat())
    old = first.solution.picks[0]
    assert v["before"]["names"] == [old.name] and v["before"]["run_id"] == first.run_id
    assert v["before"]["score"] == pytest.approx(old.objective_contrib)
    new_sol = repo.latest_solution_for_spec(con, repo.get_run(con, p.run_id).spec_id).solution
    assert v["after"]["names"] == [k.name for k in new_sol.picks] and v["after"]["run_id"] == p.run_id
    assert v["after"]["score"] == pytest.approx(sum(k.objective_contrib for k in new_sol.picks))
    assert v["after"]["as_of"] == END.isoformat() and v["before"]["as_of"] == AS_OF.isoformat()
    # each side cites its own run's data version (the "before" run may predate a data_version change)
    assert v["before"]["data_version"] == repo.get_run(con, first.run_id).data_version
    assert v["after"]["data_version"] == repo.get_run(con, p.run_id).data_version
    # each pick scored in both runs, read from the stored runs (never recomputed)
    rows = {r["name"]: r for r in v["players"]}
    assert rows[old.name]["role"] == "old" and rows[new_sol.picks[0].name]["role"] == "new"
    assert rows[old.name]["before"] == pytest.approx(old.objective_contrib)
    assert rows[new_sol.picks[0].name]["after"] == pytest.approx(new_sol.picks[0].objective_contrib)
    # an old pick with no score in the new run, because the live pool's 90-day rule took him out (a paid move
    # on 2023-08-07), says so with his transfers row; the new pick has no such note
    gone = rows[old.name]
    if gone["after"] is None:
        assert gone["left"] and gone["left"]["table"] == "transfers" and gone["left"]["date"] < END.isoformat()
        assert f"player_id={gone['id']},transfer_date={gone['left']['date']}" in gone["left"]["citations"][0]["key"]
    assert rows[new_sol.picks[0].name].get("left") is None


def test_noticed_events_are_real_rows_in_plain_words(env):
    con = env["con"]
    p = repo.get_proposal(con, _noticed_pid(env))
    v = proactive.noticed_view(con, p)
    assert v["events_total"] == p.payload["events_total"] and v["events"]
    picked = set(p.payload["previous_pick_ids"]) | set(p.payload["player_ids"])
    stored_mine = [e for e in p.payload["events"] if e["player_id"] in picked]
    if stored_mine:  # the picks' own rows are the ones written out, all of them
        assert [(e["player_id"], e["date"]) for e in v["events"]] == [(e["player_id"], e["date"]) for e in stored_mine]
    assert len(v["events"]) + len(v["pool_events"]) == min(len(p.payload["events"]), len(v["events"]) + proactive.POOL_LISTED)
    assert all(e["role"] == "pool" for e in v["pool_events"])
    cur = registry.duck()
    try:
        for e in v["events"] + v["pool_events"]:
            assert e["date"] in e["text"] and e["table"] in ("player_valuations", "transfers")
            assert AS_OF.isoformat() <= e["date"] < END.isoformat()
            assert (e["role"] != "pool") == (e["player_id"] in picked)
            assert any(c["table"] == e["table"] for c in e["citations"])
            if e["table"] == "transfers":
                row = cur.execute("select from_club_name, to_club_name from transfers where player_id = ? and "
                                  "cast(transfer_date as date) = ?", [e["player_id"], e["date"]]).fetchone()  # fmt: skip
                assert row is not None and row[0] in e["text"] and row[1] in e["text"]
            else:
                prior = cur.execute("select market_value_in_eur from player_valuations where player_id = ? and "
                                    "cast(date as date) < ? order by date desc limit 1", [e["player_id"], e["date"]]).fetchone()  # fmt: skip
                assert (" from EUR " in e["text"]) == (prior is not None)
    finally:
        cur.close()
    assert "\u2014" not in json.dumps(v, ensure_ascii=False)


def test_valuation_sentence_reads_the_prior_row(env):
    """Player 594227 (Bjorn Meijer) has a valuation dated 2022-09-07: the sentence names the value before it."""
    cur = registry.duck()
    try:
        prior, new = cur.execute(
            "select (select market_value_in_eur from player_valuations where player_id = 594227 and cast(date as date) "
            "< date '2022-09-07' order by date desc limit 1), market_value_in_eur from player_valuations where "
            "player_id = 594227 and cast(date as date) = date '2022-09-07'").fetchone()  # fmt: skip
        ev = {"table": "player_valuations", "player_id": 594227, "player_name": "Bjorn Meijer", "date": "2022-09-07",
              "market_value_eur": int(new)}  # fmt: skip
        out = proactive.event_view(cur, ev, "pool", "2026-06-12-x", date(2022, 9, 30))
    finally:
        cur.close()
    word = "rose" if new > prior else "fell" if new < prior else "was confirmed"
    assert out["text"].startswith(f"Bjorn Meijer's market value {word}") and "on 2022-09-07" in out["text"]
    assert len([c for c in out["citations"] if c["table"] == "player_valuations"]) == 2


def test_a_user_proposal_is_not_noticed(env):
    con = env["con"]
    run_id = env["first"].run_id
    pid = repo.insert_proposal(con, run_id, "shortlist_to_club", {"title": "From the ask", "player_name": "X"},
                               registry.data_version())  # fmt: skip
    try:
        assert proactive.noticed_view(con, repo.get_proposal(con, pid)) is None
    finally:
        con.execute("delete from proposals where id = ?", (pid,))
        con.commit()


# ---------------------------------------------------------------- the page


def test_queue_shows_the_agent_noticed_block(env):
    con = env["con"]
    pid = _noticed_pid(env)
    v = proactive.noticed_view(con, repo.get_proposal(con, pid))
    html = env["client"].get("/queue").text
    art = re.search(rf'<article[^>]*id="prop-{pid}".*?</article>', html, re.S).group(0)
    assert "The agent noticed" in art and 'class="nt' in art
    for name in v["before"]["names"] + v["after"]["names"]:
        assert name in art
    assert "Was" in art and "Now" in art  # never colour alone
    assert v["events"][0]["text"].split(" on ")[0].replace("'", "&#39;") in art
    assert f"{v['events_total']} dated rows" in art
    assert 'data-confirm="approve"' in art and 'data-confirm="reject"' in art
    assert "\u2014" not in art
    # every number on the card carries a source mark: the row count and the verdict's four scores
    count = re.search(r'<p class="small nt-count">.*?</p>', art, re.S).group(0)
    assert 'class="cite-btn"' in count and "no source" not in count
    table = re.search(r'<table class="nt-scores">.*?</table>', art, re.S).group(0)
    shown = sum(x is not None for r in v["players"] for x in (r["before"], r["after"]))
    left = sum(1 for r in v["players"] if r.get("left"))
    assert table.count('class="cite-btn"') == shown + left
    assert table.count("Left the pool") == left and table.count("not stored") == 2 * len(v["players"]) - shown - left
    verdict = re.search(r'<p class="small nt-verdict">.*?</p>', art, re.S)
    if verdict:  # shown when both picks have a score in both runs
        assert verdict.group(0).count('class="cite-btn"') == 4 and "no source" not in verdict.group(0)
    # the noticed row leads the pending ones
    first_art = re.search(r'<article[^>]*id="prop-(\d+)"', html).group(1)
    assert int(first_art) == pid


def test_queue_links_proactive_assets(env):
    """Both assets are served from /static (base.html links them on every page)."""
    c = env["client"]
    assert c.get("/static/proactive.css").status_code == 200
    assert c.get("/static/js/proactive.js").status_code == 200


def test_watch_shows_checked_no_change_after_a_quiet_resolve(env):
    """A re-solve whose answer is the same files nothing, and the watch says when it last checked."""
    con, wid = env["con"], env["wid"]
    before = {p.id for p in repo.list_proposals(con)}
    w = next(w for w in repo.list_watches(con) if w.id == wid)
    assert replay.resolve_watch(w, END, "schedule", db=con, explain=fake_explain) is None
    assert {p.id for p in repo.list_proposals(con)} == before
    checks = proactive.watch_checks(con)
    assert checks[wid]["changed"] is False and checks[wid]["as_of"] == END.isoformat()
    html = env["client"].get("/queue").text
    assert f"Checked {END.isoformat()}" in html and "no change" in html


def test_approve_keeps_the_noticed_block(env):
    pid = _noticed_pid(env)
    r = env["client"].post(f"/proposals/{pid}/approve", data={"note": ""}, headers=HX)
    assert r.status_code == 200
    assert "The agent noticed" in r.text and f'id="prop-{pid}"' in r.text


def test_verdict_line_cites_all_four_scores(tmp_path):
    """Asked at 2023-06-01, +30 d: the pick changes from Oleg Reabciuk to Neto Borges and both are scored
    in both stored runs, so the verdict sentence shows four scores, each with its source mark."""
    start = date(2023, 6, 1)
    con = connect(tmp_path / "app.db")
    first = run_request(QUERY, start, parse=fake_parse, explain=fake_explain, db=con)
    replay.add_watch(repo.get_run(con, first.run_id).spec_id, db=con)
    clock.set(start, db=con)
    app = create_app(tmp_path / "app.db", parse=fake_parse, explain=fake_explain, warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        r = client.post("/clock", data={"advance_days": "30"}, headers=HX)
        pid = json.loads(r.headers["HX-Trigger"])["tda:noticed"]["proposal_ids"][0]
        html = client.get("/queue").text
    try:
        v = proactive.noticed_view(con, repo.get_proposal(con, pid))
        assert all(x is not None for row in v["players"] for x in (row["before"], row["after"]))
        art = re.search(rf'<article[^>]*id="prop-{pid}".*?</article>', html, re.S).group(0)
        verdict = re.search(r'<p class="small nt-verdict">.*?</p>', art, re.S).group(0)
        assert verdict.count('class="cite-btn"') == 4 and "no source" not in verdict
    finally:
        con.close()
