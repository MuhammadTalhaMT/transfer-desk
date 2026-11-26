"""Replay clock, watches, approval queue, upstream trigger and scheduler jobs.

The LLM is faked by injected parse/explain callables; football data and models are real. The upstream
check never touches the network: HTTP is mocked at the transport layer (`httpx.HTTPTransport.handle_request`).
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import os
import shutil
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.approvals import approvals
from backend.approvals.approvals import ProposalClosed, StaleProposal
from backend.config import settings
from backend.data import fetch
from backend.scheduler import clock, replay, start_scheduler, stop_scheduler, upstream
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

QUERY = "we need a left back under 3M EUR who fits LaLiga"
AS_OF = date(2022, 7, 1)
USAGE = Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)


def lb_spec(as_of: date) -> Spec:
    c = Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1")
    return Spec(problem_type="sign_one", as_of=as_of, constraints=c, status="ok", source_text=QUERY)


def fake_parse(text, as_of, mem):
    return lb_spec(as_of), USAGE


def fake_explain(spec, payload):
    return f"{payload['picks'][0]['name']} is the pick as of {payload['decision_date']}." if payload["picks"] else "No pick.", USAGE


class CountingExplain:
    def __init__(self):
        self.calls = 0

    def __call__(self, spec, payload):
        self.calls += 1
        return fake_explain(spec, payload)


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "app.db")
    yield con
    con.close()


@pytest.fixture(scope="module")
def watched(tmp_path_factory):
    """The 2022-07-01 left-back ask, solved once and saved as a watch, with the clock set to its date."""
    con = connect(tmp_path_factory.mktemp("state") / "app.db")
    res = run_request(QUERY, AS_OF, parse=fake_parse, explain=fake_explain, db=con)
    assert res.status == "ok" and res.solution.status == "optimal", res.error
    wid = replay.add_watch(repo.get_run(con, res.run_id).spec_id, db=con)
    clock.set(AS_OF, db=con)
    yield con, res, wid
    con.close()


# ---------------------------------------------------------------- clock


def test_clock_round_trip(db):
    assert not clock.is_simulated(db=db)
    assert clock.get(db=db) == date.today()
    clock.set(date(2021, 1, 15), db=db)
    assert clock.is_simulated(db=db) and clock.get(db=db) == date(2021, 1, 15)
    assert repo.get_meta(db, "sim_clock") == "2021-01-15"
    clock.clear(db=db)
    assert not clock.is_simulated(db=db) and clock.get(db=db) == date.today()
    with pytest.raises(ValueError):
        clock.set(date(2010, 1, 1), db=db)


# ---------------------------------------------------------------- replay


def test_replay_no_change_no_proposal(watched):
    con, _, _ = watched
    runs_before = len(repo.list_runs(con, 1000))
    assert replay.advance(0, db=con, explain=fake_explain) == []
    assert clock.get(db=con) == AS_OF
    assert len(repo.list_runs(con, 1000)) == runs_before  # nothing re-solved


def test_resolve_same_answer_no_proposal(watched):
    """A real re-solve at the same date gives the same pick: a schedule run is logged, no proposal, hash kept."""
    con, _, wid = watched
    before_hash = next(w for w in repo.list_watches(con) if w.id == wid).last_solution_hash
    runs_before = {r.id for r in repo.list_runs(con, 1000)}
    counting = CountingExplain()
    assert replay.resolve_all("schedule", db=con, explain=counting, why="as a check") == []
    assert counting.calls == 0  # unchanged pick: no explain call is billed
    new_runs = [r for r in repo.list_runs(con, 1000) if r.id not in runs_before]
    assert [(r.trigger, r.status) for r in new_runs] == [("schedule", "ok")]
    assert repo.list_proposals(con) == []
    assert next(w for w in repo.list_watches(con) if w.id == wid).last_solution_hash == before_hash
    assert replay.watch_state(wid, db=con)["run_id"] == new_runs[0].id


def test_replay_creates_proposal_on_change(watched):
    con, first, wid = watched
    start = clock.get(db=con)
    counting = CountingExplain()
    # 2022-07-01 to 2022-12-28: the pick moves from Oleg Reabciuk to Greg Taylor. Since the calibration fix in
    # 3a69e45 the pick on 2023-07-01 is Reabciuk again, so a one-year step no longer shows a change.
    ids = replay.advance(180, db=con, explain=counting)
    end = clock.get(db=con)
    assert counting.calls == 0  # the explanation waits until the run is opened (no call inside the advance)
    assert (start, end) == (AS_OF, AS_OF + timedelta(days=180))
    assert len(ids) >= 1
    for pid in ids:
        p = repo.get_proposal(con, pid)
        assert p.status == "pending" and p.data_version == registry.data_version()
        pl = p.payload
        assert pl["watch_id"] == wid
        assert pl["interval"] == [start.isoformat(), end.isoformat()]
        assert pl["events_total"] >= len(pl["events"]) >= 1
        for ev in pl["events"]:  # every replayed event is a real dated row inside [start, end)
            assert start <= date.fromisoformat(ev["date"]) < end, ev
            assert ev["table"] in {"player_valuations", "transfers"}
        assert pl["previous_pick"] == first.solution.picks[0].name
        assert pl["player_name"] and pl["player_id"] and "title" in pl and "reason" in pl
        run = repo.get_run(con, p.run_id)
        assert run.trigger == "event" and run.status == "ok"
        assert repo.get_spec(con, run.spec_id).as_of == end
    w = next(w for w in repo.list_watches(con) if w.id == wid)
    state = replay.watch_state(wid, db=con)
    assert state["as_of"] == end.isoformat() and w.last_solution_hash == state["solution_hash"]
    assert w.last_solution_hash != replay.solution_hash(first.solution)


def test_newer_answer_stales_older_draft(watched, tmp_path):
    """I-5: a second change for the same watch makes its older pending draft stale and unapprovable."""
    con, _, wid = watched
    older = [p.id for p in repo.list_proposals(con, "pending") if p.payload.get("watch_id") == wid]
    assert older
    # 2022-12-28 to 2023-01-12: the pick changes again, from Greg Taylor to Oleg Reabciuk (since the calibration
    # fix in 3a69e45; before it this step was 2023-07-01 to 2023-07-16, Neto Borges to Emanuele Valeri).
    newer = replay.advance(15, db=con, explain=fake_explain)
    assert len(newer) == 1
    for pid in older:
        assert repo.get_proposal(con, pid).status == "stale"
        with pytest.raises(StaleProposal):
            approvals.decide(pid, "approve", db=con, outbox_dir=tmp_path / "outbox")
    assert repo.get_proposal(con, newer[0]).status == "pending"
    assert not (tmp_path / "outbox").exists()


def test_event_interval_matches_what_a_solve_can_see():
    """M-1: a solve as of `end` reads date < end, so the interval is [start, end): a row dated exactly `end`
    belongs to the next advance (when it becomes visible), and a row dated exactly `start` (invisible to the
    solve at `start`) belongs to this one. Player 594227 has a valuation dated 2022-09-07."""
    d = date(2022, 9, 7)
    cur = registry.duck()
    try:
        ending = replay.find_events(cur, [594227], d - timedelta(days=10), d)
        starting = replay.find_events(cur, [594227], d, d + timedelta(days=10))
    finally:
        cur.close()
    assert [e["date"] for e in ending if e["table"] == "player_valuations"] == []
    assert [e["date"] for e in starting if e["table"] == "player_valuations"] == [d.isoformat()]


def test_solution_hash_ignores_explanation_and_dates():
    a = lb_spec(AS_OF)
    from backend.solver.solution import Pick, Solution

    def pick(pid, as_of, ev):
        cite = {"table": "players", "key": str(pid), "as_of": as_of, "data_version": "x"}
        return Pick(player_id=pid, name="P", sub_position="Left-Back", price_eur=1.0, ev_eur=ev, growth_q10=0,
                    growth_q50=0, growth_q90=0, p_fit=0.5, p_beat_pool=0.5, objective_contrib=ev, citations=[cite])  # fmt: skip

    s1 = Solution(status="optimal", picks=[pick(1, a.as_of, 2.0)], objective_value=2.0, lp_text="a")
    s2 = Solution(status="optimal", picks=[pick(1, date(2023, 7, 1), 3.0)], objective_value=3.0, lp_text="b")
    s3 = Solution(status="optimal", picks=[pick(2, a.as_of, 2.0)], objective_value=2.0)
    assert replay.solution_hash(s1) == replay.solution_hash(s2)
    assert replay.solution_hash(s1) != replay.solution_hash(s3)
    assert replay.solution_hash(Solution(status="infeasible")) != replay.solution_hash(s1)


# ---------------------------------------------------------------- approvals


def _proposal(db, dv: str, kind: str = "shortlist_to_club") -> int:
    cur = registry.duck()
    try:
        pid, name = cur.execute("select player_id, name from players where player_id = 594227").fetchone()
    finally:
        cur.close()
    run_id = repo.insert_run(db, "user", dv)
    payload = {"title": "Send the left-back pick to the head coach", "player_id": pid, "player_name": name,
               "reason": "Answer to the left-back ask."}  # fmt: skip
    return repo.insert_proposal(db, run_id, kind, payload, dv)


def test_approve_twice_noop(db, tmp_path):
    out = tmp_path / "outbox"
    pid = _proposal(db, registry.data_version())
    d1 = approvals.decide(pid, "approve", db=db, outbox_dir=out)
    d2 = approvals.decide(pid, "approve", db=db, outbox_dir=out)
    assert d1.id == d2.id and d2.repeated and not d1.repeated
    assert len(repo.list_decisions(db, pid)) == 1
    assert sorted(p.name for p in out.iterdir()) == [f"{pid}.md"]
    assert repo.get_proposal(db, pid).status == "sent"
    text = (out / f"{pid}.md").read_text(encoding="utf-8")
    assert "Bjorn Meijer" in text or "Meijer" in text
    assert chr(0x2014) not in text  # no em dashes in anything written out
    with pytest.raises(ProposalClosed):
        approvals.decide(pid, "reject", reason="changed my mind", db=db, outbox_dir=out)


def test_approve_other_kind_waits_for_send(db, tmp_path):
    out = tmp_path / "outbox"
    pid = _proposal(db, registry.data_version(), kind="bid_recommendation")
    approvals.decide(pid, "approve", db=db, outbox_dir=out)
    assert repo.get_proposal(db, pid).status == "approved" and not out.exists()
    path = approvals.send(pid, db=db, outbox_dir=out)
    assert path == out / f"{pid}.md" and repo.get_proposal(db, pid).status == "sent"
    assert approvals.send(pid, db=db, outbox_dir=out) == path and len(list(out.iterdir())) == 1


def test_edit_then_approve_uses_edit(db, tmp_path):
    out = tmp_path / "outbox"
    pid = _proposal(db, registry.data_version())
    e1 = approvals.decide(pid, "edit", edit={"note": "Call his agent first."}, db=db, outbox_dir=out)
    e2 = approvals.decide(pid, "edit", edit={"note": "Call his agent first."}, db=db, outbox_dir=out)
    assert e1.id == e2.id and repo.get_proposal(db, pid).status == "pending"
    approvals.decide(pid, "approve", db=db, outbox_dir=out)
    assert "Call his agent first." in (out / f"{pid}.md").read_text(encoding="utf-8")


def test_orphan_outbox_file_is_not_reused(db, tmp_path):
    """B-I1: a file left at outbox/<id>.md by an earlier state database (ids restart at 1) is replaced by
    this proposal's own text, never linked as its send."""
    out = tmp_path / "outbox"
    out.mkdir()
    pid = _proposal(db, registry.data_version())
    (out / f"{pid}.md").write_text("# Old send\n\n- Player: Old Player\n")
    d = approvals.decide(pid, "approve", db=db, outbox_dir=out)
    assert d.status == "sent" and d.outbox_path == out / f"{pid}.md"
    text = (out / f"{pid}.md").read_text(encoding="utf-8")
    assert "Old Player" not in text and f"Proposal P-{pid}" in text and "Meijer" in text
    assert not [f for f in out.iterdir() if f.name.startswith(".")]  # no temporary files left
    # once sent, the file is the record: a repeat approve or send leaves it as written
    (out / f"{pid}.md").write_text(text + "kept\n")
    assert approvals.decide(pid, "approve", db=db, outbox_dir=out).repeated
    assert approvals.send(pid, db=db, outbox_dir=out) == out / f"{pid}.md"
    assert (out / f"{pid}.md").read_text(encoding="utf-8").endswith("kept\n")


def test_approve_retried_after_edit_carries_the_edit(db, tmp_path, monkeypatch):
    """d-1: an approve that wrote the file and then failed to claim, retried after an edit, sends the edit."""
    out = tmp_path / "outbox"
    pid = _proposal(db, registry.data_version())
    real_claim = repo.claim_proposal
    calls = {"n": 0}

    def flaky_claim(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database is locked")
        return real_claim(*a, **k)

    monkeypatch.setattr(repo, "claim_proposal", flaky_claim)
    with pytest.raises(RuntimeError):
        approvals.decide(pid, "approve", db=db, outbox_dir=out)
    assert repo.get_proposal(db, pid).status == "pending"
    approvals.decide(pid, "edit", edit={"note": "Call his agent first."}, db=db, outbox_dir=out)
    assert approvals.decide(pid, "approve", db=db, outbox_dir=out).status == "sent"
    assert "Call his agent first." in (out / f"{pid}.md").read_text(encoding="utf-8")


def test_stale_cannot_send(db, tmp_path):
    out = tmp_path / "outbox"
    current = registry.data_version()
    old = _proposal(db, "2025-01-01-00000000")
    unmarked = _proposal(db, "2025-01-01-00000000")
    fresh = _proposal(db, current)
    assert approvals.mark_stale(current, db=db) == sorted([old, unmarked])
    repo.set_proposal_status(db, unmarked, "pending")  # stale by data_version even when the status says pending
    assert repo.get_proposal(db, old).status == "stale"
    for pid in (old, unmarked):
        with pytest.raises(StaleProposal):
            approvals.decide(pid, "approve", db=db, outbox_dir=out)
        with pytest.raises(StaleProposal):
            approvals.send(pid, db=db, outbox_dir=out)
        assert repo.get_proposal(db, pid).status == "stale"
    assert not out.exists() and repo.get_proposal(db, fresh).status == "pending"
    # a stale draft can still be rejected, and that rejection is not remembered as a player exclusion
    approvals.decide(old, "reject", reason="Stale data", db=db, outbox_dir=out)
    assert repo.get_proposal(db, old).status == "rejected"
    assert repo.list_preferences(db, "exclude_player") == []


def test_stale_marking_never_overwrites_a_decision(db, tmp_path, monkeypatch):
    """N-1: a marker that read a proposal as pending, then lost a race to approve or reject, leaves the
    decision in place. Simulated by replaying the marker's earlier read after the decisions."""
    out = tmp_path / "outbox"
    current = registry.data_version()
    sent, rejected = _proposal(db, current), _proposal(db, current)
    pending_read = repo.list_proposals(db, "pending")  # what a slow marker saw
    sent_read = repo.get_proposal(db, sent)
    assert approvals.decide(sent, "approve", db=db, outbox_dir=out).status == "sent"
    approvals.decide(rejected, "reject", reason="Not now", db=db, outbox_dir=out)

    with monkeypatch.context() as m:  # mark_stale acts on its old read
        m.setattr(repo, "list_proposals", lambda con, status=None: pending_read)
        assert approvals.mark_stale("2027-01-01-abcdef12", db=db) == []
    assert repo.get_proposal(db, sent).status == "sent" and repo.get_proposal(db, rejected).status == "rejected"

    # _refuse_if_stale on a read that predates the approval: refuses, but does not overwrite "sent"
    with pytest.raises(StaleProposal):
        approvals._refuse_if_stale(db, dataclasses.replace(sent_read, data_version="2025-01-01-00000000"), "approved")
    assert repo.get_proposal(db, sent).status == "sent" and (out / f"{sent}.md").exists()

    # the replay loop's helper: only the listed statuses are replaced
    assert repo.mark_proposal_stale(db, sent) is False and repo.mark_proposal_stale(db, sent, ("pending", "approved")) is False
    assert repo.mark_proposal_stale(db, rejected) is False and repo.get_proposal(db, rejected).status == "rejected"
    fresh = _proposal(db, current)
    assert approvals.mark_stale("2027-01-01-abcdef12", db=db) == [fresh]  # a pending one is still marked
    assert repo.get_proposal(db, fresh).status == "stale"


def test_current_data_version_follows_upstream(db):
    assert approvals.current_data_version(db=db) == registry.data_version()
    pid = _proposal(db, registry.data_version())
    repo.set_meta(db, approvals.CURRENT_DATA_VERSION, "2027-01-01-abcdef12")
    assert approvals.current_data_version(db=db) == "2027-01-01-abcdef12"
    with pytest.raises(StaleProposal):
        approvals.decide(pid, "approve", db=db)


def _race(db_path, pid, actions, out):
    """Run two decide() calls on separate connections, released together. Returns (results, errors)."""
    barrier = threading.Barrier(len(actions))
    results, errors = [None] * len(actions), [None] * len(actions)

    def worker(i, action):
        con = connect(db_path)
        try:
            barrier.wait()
            results[i] = approvals.decide(pid, action, reason="race", db=con, outbox_dir=out)
        except Exception as exc:
            errors[i] = exc
        finally:
            con.close()

    threads = [threading.Thread(target=worker, args=(i, a)) for i, a in enumerate(actions)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results, errors


def test_double_approve_race(tmp_path):
    """I-1: two simultaneous approvals give one decision row, one file, and the same decision to both."""
    path = tmp_path / "app.db"
    con = connect(path)
    out = tmp_path / "outbox"
    for _ in range(10):
        pid = _proposal(con, registry.data_version())
        results, errors = _race(path, pid, ["approve", "approve"], out)
        assert errors == [None, None]
        assert results[0].id == results[1].id and sorted(r.repeated for r in results) == [False, True]
        assert [d.action for d in repo.list_decisions(con, pid)] == ["approve"]
        assert repo.get_proposal(con, pid).status == "sent"
    assert len([f for f in out.iterdir() if f.suffix == ".md" and not f.name.startswith(".")]) == 10
    assert not [f for f in out.iterdir() if f.name.startswith(".")]  # no temporary files left
    con.close()


def test_approve_reject_race(tmp_path):
    """I-1: approve and reject at once: exactly one wins, the other is told the proposal is closed."""
    path = tmp_path / "app.db"
    con = connect(path)
    out = tmp_path / "outbox"
    for _ in range(10):
        pid = _proposal(con, registry.data_version())
        results, errors = _race(path, pid, ["approve", "reject"], out)
        won = [r for r in results if r is not None]
        assert len(won) == 1 and sum(isinstance(e, ProposalClosed) for e in errors) == 1
        status = repo.get_proposal(con, pid).status
        assert [d.action for d in repo.list_decisions(con, pid)] == [won[0].action]
        assert (out / f"{pid}.md").exists() == (status == "sent")  # a rejected draft leaves no outbox file
        assert status == ("sent" if won[0].action == "approve" else "rejected")
    con.close()


def test_failed_outbox_write_keeps_the_decision(db, tmp_path):
    """The decision is recorded before the file is written: a failed write leaves it recorded (status approved,
    failure returned), never a file for an unrecorded approval, and send() writes the file later."""
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("a file where the outbox directory should be")
    pid = _proposal(db, registry.data_version())
    d = approvals.decide(pid, "approve", db=db, outbox_dir=blocked)
    assert d.status == "approved" and d.outbox_path is None and d.outbox_error
    assert repo.get_proposal(db, pid).status == "approved"
    assert [x.action for x in repo.list_decisions(db, pid)] == ["approve"]
    assert approvals.decide(pid, "approve", db=db, outbox_dir=blocked).repeated  # no second decision
    path = approvals.send(pid, db=db, outbox_dir=tmp_path / "outbox")
    assert path.exists() and repo.get_proposal(db, pid).status == "sent"


def test_outbox_file_is_written_after_the_decision(db, tmp_path, monkeypatch):
    """Order: when the file is written the approve decision is already in the database."""
    pid = _proposal(db, registry.data_version())
    seen = {}
    real = approvals._write_outbox

    def spy(con, p, outbox_dir):
        seen["decisions"] = [x.action for x in repo.list_decisions(con, p.id)]
        seen["status"] = repo.get_proposal(con, p.id).status
        return real(con, p, outbox_dir)

    monkeypatch.setattr(approvals, "_write_outbox", spy)
    d = approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path / "outbox")
    assert seen == {"decisions": ["approve"], "status": "approved"}
    assert d.status == "sent" and d.outbox_path.exists() and d.outbox_error is None


def test_reject_multi_pick_excludes_only_named(db, tmp_path):
    """M-6: a multi-pick rejection keeps the reason but excludes only the players the user names."""
    cur = registry.duck()
    try:
        rows = cur.execute("select player_id, name from players where player_id in (594227, 805908) order by player_id").fetchall()
    finally:
        cur.close()
    run_id = repo.insert_run(db, "user", registry.data_version())
    picks = [{"player_id": pid, "name": name} for pid, name in rows]

    def multi():
        return repo.insert_proposal(db, run_id, "shortlist_to_club", {"title": "Two left-backs", "picks": picks},
                                    registry.data_version())  # fmt: skip

    p1 = multi()
    approvals.decide(p1, "reject", reason="Not this pair", db=db, outbox_dir=tmp_path)
    assert repo.list_preferences(db, "exclude_player") == []
    assert repo.list_decisions(db, p1)[0].reason == "Not this pair"

    p2 = multi()
    with pytest.raises(ValueError):
        approvals.decide(p2, "reject", reason="x", exclude_player_ids=[1], db=db, outbox_dir=tmp_path)
    assert repo.get_proposal(db, p2).status == "pending"  # a bad id is refused before anything is written
    p3 = multi()
    approvals.decide(p3, "reject", reason="Too slow", exclude_player_ids=[805908], db=db, outbox_dir=tmp_path)
    assert [p.value["player_id"] for p in repo.list_preferences(db, "exclude_player")] == [805908]


# ---------------------------------------------------------------- upstream trigger


@pytest.fixture
def manifest_copy(tmp_path):
    p = tmp_path / "manifest.json"
    shutil.copy(fetch.default_manifest_path(), p)
    return p


def _mock_transport(monkeypatch, headers_for, get_body=None):
    """Serve HEAD (and optionally GET) from functions of the file name. Anything else fails the test."""
    seen = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        seen.append((request.method, name))
        if request.method == "HEAD":
            return httpx.Response(200, headers=headers_for(name), request=request)
        if request.method == "GET" and get_body is not None:
            return httpx.Response(200, headers=headers_for(name), content=get_body(name), request=request)
        raise AssertionError(f"unexpected {request.method} {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    return seen


def _pinned_headers(manifest_path):
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = m["versions"][m["pinned"]]["files"]
    return lambda name: {"etag": files[name]["etag"], "last-modified": files[name]["last_modified"]}


@pytest.fixture
def upstream_sandbox(tmp_path, monkeypatch):
    """Keep every upstream write in tmp: state/upstream.json, state/snapshots and fetch's raw-<v> staging.

    Resets the registry to the pinned snapshot afterwards.
    """
    state = tmp_path / "state" / "upstream.json"
    monkeypatch.setattr(registry, "UPSTREAM_STATE", state)
    monkeypatch.setattr(fetch, "settings", dataclasses.replace(settings, data_dir=tmp_path / "data"))
    real_manifest = settings.data_dir / "manifest.json"
    (tmp_path / "data").mkdir()
    shutil.copy(real_manifest, tmp_path / "data" / "manifest.json")  # fetch's default manifest path now points here
    before = real_manifest.read_bytes()
    yield state
    registry.set_active_data_version(None)
    assert real_manifest.read_bytes() == before  # the tracked manifest is never rewritten
    # nothing fetched into the repo's data/ (raw-ext holds the pinned external files, not a snapshot version)
    assert not [p for p in settings.data_dir.glob("raw-*") if p.name != "raw-ext"]


def test_upstream_unchanged(db, manifest_copy, monkeypatch, upstream_sandbox):
    seen = _mock_transport(monkeypatch, _pinned_headers(manifest_copy))

    def no_fetch(*a, **k):
        raise AssertionError("fetch_snapshot must not run when upstream is unchanged")

    monkeypatch.setattr(upstream, "fetch_snapshot", no_fetch)
    before = manifest_copy.read_text(encoding="utf-8")
    assert upstream.check(db=db, manifest_path=manifest_copy, explain=fake_explain) is False
    assert sorted(seen) == sorted(("HEAD", n) for n in fetch.TABLE_FILES)
    assert manifest_copy.read_text(encoding="utf-8") == before
    assert repo.get_meta(db, upstream.LAST_CHECK) and "unchanged" in repo.get_meta(db, upstream.LAST_RESULT)


def _moved(manifest_path):
    pinned = _pinned_headers(manifest_path)
    return lambda name: {"etag": pinned(name)["etag"] + "-moved", "last-modified": "Mon, 23 Nov 2026 10:00:00 GMT"}


def test_upstream_new_headers_same_content(db, manifest_copy, monkeypatch, upstream_sandbox):
    """Headers moved but the bytes are the pinned ones: no new data_version, nothing stale, headers kept in state/."""
    moved = _moved(manifest_copy)
    seen = _mock_transport(monkeypatch, moved, get_body=lambda name: (settings.raw_dir / name).read_bytes())
    pid = _proposal(db, registry.data_version())
    before = manifest_copy.read_text(encoding="utf-8")
    assert upstream.check(db=db, manifest_path=manifest_copy, explain=fake_explain) is False
    assert {m for m, _ in seen} == {"HEAD", "GET"}
    assert repo.get_proposal(db, pid).status == "pending"
    assert manifest_copy.read_text(encoding="utf-8") == before
    state = json.loads(upstream_sandbox.read_text(encoding="utf-8"))
    assert state["files"]["games.csv.gz"]["etag"].endswith("-moved") and "active" not in state
    seen = _mock_transport(monkeypatch, moved)  # a second check sees matching headers and downloads nothing
    assert upstream.check(db=db, manifest_path=manifest_copy, explain=fake_explain) is False
    assert {m for m, _ in seen} == {"HEAD"}


def test_upstream_network_error_is_recorded(db, manifest_copy, monkeypatch, upstream_sandbox):
    def down(self, request):
        raise httpx.ConnectError("no route", request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", down)
    with pytest.raises(httpx.ConnectError):
        upstream.check(db=db, manifest_path=manifest_copy, explain=fake_explain)
    assert "failed: ConnectError" in repo.get_meta(db, upstream.LAST_RESULT)


def test_upstream_new_version_switches_and_resolves(manifest_copy, monkeypatch, upstream_sandbox, tmp_path):
    """I-6 / C-1 / N-2: a new upstream version becomes the active snapshot, old drafts go stale, watches
    re-solve on it, a watch whose draft went stale gets a fresh proposal on the new version even with the
    same picks, and a second check sends HEAD requests only."""
    con = connect(tmp_path / "app.db")
    pinned = registry.data_version()
    res = run_request(QUERY, AS_OF, parse=fake_parse, explain=fake_explain, db=con)
    assert res.status == "ok", res.error
    wid = replay.add_watch(repo.get_run(con, res.run_id).spec_id, db=con)
    clock.set(AS_OF, db=con)
    old = _proposal(con, pinned)
    top = res.solution.picks[0]
    draft_payload = {"watch_id": wid, "player_id": int(top.player_id), "player_name": top.name}
    draft = registry.propose_action(res.run_id, "shortlist_to_club", draft_payload, db=con).data["proposal_id"]

    # Same tables, but competitions.csv.gz re-compressed: new bytes, so a new content hash and data_version.
    recompressed = gzip.compress(gzip.decompress((settings.raw_dir / "competitions.csv.gz").read_bytes()), compresslevel=1, mtime=0)

    def body(name):
        return recompressed if name == "competitions.csv.gz" else (settings.raw_dir / name).read_bytes()

    moved = _moved(manifest_copy)
    seen = _mock_transport(monkeypatch, moved, get_body=body)
    counting = CountingExplain()
    assert upstream.check(db=con, manifest_path=manifest_copy, explain=counting) is True
    assert {m for m, _ in seen} == {"HEAD", "GET"}

    new = registry.data_version()
    assert new != pinned and new.startswith(pinned[:10])  # same max valuation date, new content hash
    assert repo.get_meta(con, approvals.CURRENT_DATA_VERSION) == new == approvals.current_data_version(db=con)
    state = json.loads(upstream_sandbox.read_text(encoding="utf-8"))
    assert state["active"] == new and new in state["versions"]
    assert upstream_sandbox.parent.joinpath("snapshots", f"{new}.duckdb").exists()
    assert repo.get_proposal(con, old).status == "stale" and repo.get_proposal(con, draft).status == "stale"

    # the watch was re-solved on the new snapshot; identical tables give the same pick, but its draft went
    # stale with the version change, so it gets a fresh proposal (no model call) to re-confirm
    runs = [r for r in repo.list_runs(con, 100) if r.trigger == "schedule"]
    assert [(r.status, r.data_version) for r in runs] == [("ok", new)]
    assert counting.calls == 0  # B-I6: same picks, re-confirmed on new data, no model call from the job
    stored = repo.latest_solution_for_spec(con, runs[0].spec_id)
    assert stored.payload["explanation_check"] == "skipped"
    renewed = [p for p in repo.list_proposals(con, "pending") if p.payload.get("watch_id") == wid]
    assert len(renewed) == 1 and renewed[0].data_version == new and renewed[0].run_id == runs[0].id
    assert renewed[0].payload["renews"] == draft and renewed[0].payload["player_ids"] == [int(top.player_id)]
    assert "unchanged" in renewed[0].payload["reason"] and renewed[0].payload["title"].startswith("Re-confirm")
    cites = [c for t in repo.list_tool_calls(con, runs[0].id) if t.tool == "estimate_value" for c in t.citations]
    assert cites and all(c.data_version == new for c in cites)  # the model citation names the scoring snapshot
    assert replay.watch_state(wid, db=con)["run_id"] == runs[0].id

    # within the same data_version, an unchanged answer still proposes nothing and explains nothing
    assert replay.resolve_all("schedule", db=con, explain=counting) == [] and counting.calls == 0
    assert approvals.decide(renewed[0].id, "approve", db=con, outbox_dir=tmp_path / "outbox").status == "sent"

    seen = _mock_transport(monkeypatch, moved, get_body=body)
    assert upstream.check(db=con, manifest_path=manifest_copy, explain=counting) is False
    assert {m for m, _ in seen} == {"HEAD"}  # the active version's headers are on record: no re-download
    con.close()


def test_schedule_resolve_never_calls_the_model(tmp_path):
    """B-I6: a background re-solve whose pick changed stores the answer with its explanation pending and
    makes no model call; the explanation is made once, when someone opens the run (explain_run)."""
    from backend.agent import orchestrator

    con = connect(tmp_path / "app.db")
    res = run_request(QUERY, AS_OF, parse=fake_parse, explain=fake_explain, db=con)
    wid = replay.add_watch(repo.get_run(con, res.run_id).spec_id, db=con)
    clock.set(AS_OF + timedelta(days=180), db=con)  # the left-back pick changes within these 180 days (see above)
    counting = CountingExplain()
    ids = replay.resolve_all("schedule", db=con, explain=counting, why="as a check")
    assert len(ids) == 1 and counting.calls == 0
    p = repo.get_proposal(con, ids[0])
    assert p.payload["watch_id"] == wid and repo.get_run(con, p.run_id).trigger == "schedule"
    run = repo.get_run(con, p.run_id)
    assert repo.latest_solution_for_spec(con, run.spec_id).payload["explanation_check"] == "pending"
    out = orchestrator.explain_run(p.run_id, explain=counting, db=con)  # the run page's first view
    assert counting.calls == 1 and out.explanation_check == "passed"
    con.close()


# ---------------------------------------------------------------- scheduler


def test_scheduler_registers_upstream_job():
    sched = start_scheduler()
    try:
        jobs = sched.get_jobs()
        assert [j.id for j in jobs] == ["upstream_check"]
        job = jobs[0]
        assert job.trigger.interval == timedelta(hours=6)
        assert job.next_run_time > datetime.now(timezone.utc) + timedelta(hours=5)  # does not fire at startup
    finally:
        stop_scheduler(sched)


# ---- fix round 1: the outbox after the decision is recorded

def test_any_post_claim_failure_keeps_the_decision_and_does_not_raise(db, tmp_path, monkeypatch):
    """I-1: a ValueError or sqlite3.Error from the writer takes the outbox_error path, never an exception."""
    import sqlite3

    pid = _proposal(db, registry.data_version())
    real = approvals._write_outbox
    err = {"exc": ValueError("'charmap' codec can't encode character")}

    def boom(*a, **k):
        if err["exc"]:
            raise err["exc"]
        return real(*a, **k)

    monkeypatch.setattr(approvals, "_write_outbox", boom)
    d = approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path / "outbox")
    assert d.status == "approved" and d.outbox_path is None and "ValueError" in d.outbox_error
    assert [x.action for x in repo.list_decisions(db, pid)] == ["approve"]
    err["exc"] = sqlite3.OperationalError("database is locked")
    d = approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path / "outbox")  # a repeat that fails again
    assert d.status == "approved" and "OperationalError" in d.outbox_error and d.repeated


def test_outbox_is_written_and_read_as_utf8(db, tmp_path, monkeypatch):
    """I-1: the file's encoding does not depend on the locale (cp1252 on Windows)."""
    seen = []
    real_fdopen = os.fdopen
    monkeypatch.setattr(os, "fdopen", lambda fd, mode="r", *a, **k: (seen.append(k.get("encoding")), real_fdopen(fd, mode, *a, **k))[1])
    pid = _proposal(db, registry.data_version())
    repo.insert_decision(db, pid, "edit", edit={"note": "Zażółć gęślą jaźń, 李"})
    d = approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path / "outbox")
    assert seen[-1] == "utf-8" and "李" in d.outbox_path.read_bytes().decode("utf-8")
    reads = []
    real_read = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (reads.append(k.get("encoding")) if "o2" in str(self) else None, real_read(self, *a, **k))[1])
    pid2 = _proposal(db, registry.data_version())
    approvals._write_outbox(db, repo.get_proposal(db, pid2), tmp_path / "o2")
    approvals._write_outbox(db, repo.get_proposal(db, pid2), tmp_path / "o2")  # compares with the file on disk
    assert reads == ["utf-8"]


def test_repeat_approve_after_a_failed_write_retries_and_sends(db, tmp_path):
    """I-2: the repeat finishes the send once the outbox works, and reports sent with the path."""
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("a file where the outbox directory should be")
    pid = _proposal(db, registry.data_version())
    assert approvals.decide(pid, "approve", db=db, outbox_dir=blocked).outbox_error
    out = tmp_path / "outbox"
    d = approvals.decide(pid, "approve", db=db, outbox_dir=out)
    assert d.repeated and d.status == "sent" and d.outbox_path == out / f"{pid}.md" and d.outbox_error is None
    assert repo.get_proposal(db, pid).status == "sent" and [x.action for x in repo.list_decisions(db, pid)] == ["approve"]


def test_loser_of_a_double_click_sees_sent_not_approved(db, tmp_path):
    """I-2: the claim is made (winner still writing); the second approve finishes it instead of reporting approved."""
    pid = _proposal(db, registry.data_version())
    assert repo.claim_proposal(db, pid, "approve", "approved") is not None
    d = approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path / "outbox")
    assert d.repeated and d.status == "sent" and d.outbox_path.exists()


def test_move_to_sent_never_overwrites_a_concurrent_stale(db, tmp_path, monkeypatch):
    """M-1: stale marked between the claim and the move stays stale, and no file is left for stale data."""
    pid = _proposal(db, registry.data_version())
    real = approvals._write_outbox

    def stale_meanwhile(con, p, outbox_dir):
        out = real(con, p, outbox_dir)
        assert repo.mark_proposal_stale(con, p.id, ("approved",))
        return out

    monkeypatch.setattr(approvals, "_write_outbox", stale_meanwhile)
    d = approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path / "outbox")
    assert repo.get_proposal(db, pid).status == "stale" and d.status == "stale" and d.outbox_path is None
    assert not (tmp_path / "outbox" / f"{pid}.md").exists()


def test_send_never_overwrites_a_concurrent_stale(db, tmp_path, monkeypatch):
    """M-1: the same for send()."""
    pid = _proposal(db, registry.data_version())
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("x")
    approvals.decide(pid, "approve", db=db, outbox_dir=blocked)
    real = approvals._write_outbox

    def stale_meanwhile(con, p, outbox_dir):
        out = real(con, p, outbox_dir)
        repo.mark_proposal_stale(con, p.id, ("approved",))
        return out

    monkeypatch.setattr(approvals, "_write_outbox", stale_meanwhile)
    with pytest.raises(ProposalClosed):
        approvals.send(pid, db=db, outbox_dir=tmp_path / "outbox")
    assert repo.get_proposal(db, pid).status == "stale" and not (tmp_path / "outbox" / f"{pid}.md").exists()


def test_fetch_new_closes_the_mkstemp_descriptor(tmp_path, monkeypatch):
    """M-6 (Windows): the scratch manifest's descriptor is closed before the file is used and removed."""
    import tempfile

    fds = []
    real = tempfile.mkstemp

    def spy(*a, **k):
        fd, name = real(*a, **k)
        fds.append(fd)
        return fd, name

    def check_closed(*a, **k):
        for fd in fds:
            with pytest.raises(OSError):
                os.fstat(fd)

    monkeypatch.setattr(upstream.tempfile, "mkstemp", spy)
    monkeypatch.setattr(upstream, "save_manifest", check_closed)
    monkeypatch.setattr(upstream, "fetch_snapshot", lambda *a, **k: "v1")
    monkeypatch.setattr(upstream, "load_manifest", lambda p: {"versions": {"v1": {"raw_dir": "x"}}})
    new, entry = upstream._fetch_new({"versions": {}}, {}, tmp_path / "upstream.json", tmp_path / "raw")
    assert new == "v1" and entry == {"raw_dir": "x"} and len(fds) == 1
    assert not [f for f in tmp_path.iterdir() if f.name.startswith(".fetch-manifest-")]


# ---- fix round 2

def test_repeat_approve_after_a_failed_write_refuses_when_the_data_went_stale(db, tmp_path):
    """N-1: the retry checks staleness first: StaleProposal, the proposal marked stale, no file written."""
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("a file where the outbox directory should be")
    pid = _proposal(db, registry.data_version())
    assert approvals.decide(pid, "approve", db=db, outbox_dir=blocked).outbox_error
    repo.set_meta(db, approvals.CURRENT_DATA_VERSION, "2027-01-01-abcdef12")
    out = tmp_path / "outbox"
    with pytest.raises(StaleProposal):
        approvals.decide(pid, "approve", db=db, outbox_dir=out)
    assert repo.get_proposal(db, pid).status == "stale" and not out.exists()


def test_key_and_type_errors_from_the_writer_take_the_outbox_error_path(db, tmp_path, monkeypatch):
    for exc in (KeyError("title"), TypeError("not iterable")):
        pid = _proposal(db, registry.data_version())
        monkeypatch.setattr(approvals, "outbox_markdown", lambda *a, _e=exc, **k: (_ for _ in ()).throw(_e))
        d = approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path / "outbox")
        assert d.status == "approved" and type(exc).__name__ in d.outbox_error


# ---------------------------------------------------------------- the reader label on watch re-solves


def test_watch_resolve_keeps_the_offline_reader_label(tmp_path):
    """A watch made from an offline-read question re-solves the offline reader's Spec, so its new answers carry
    the same reader label (passed through run_request's `reader` argument, not the re-solve `link`)."""
    from backend.agent.offline_parse import OFFLINE_MODEL

    def offline_parse_(text, as_of, mem):
        return lb_spec(as_of), Usage(OFFLINE_MODEL)

    con = connect(tmp_path / "app.db")
    try:
        res = run_request(QUERY, AS_OF, parse=offline_parse_, explain=fake_explain, db=con)
        assert res.status == "ok", res.error
        spec_id = repo.get_run(con, res.run_id).spec_id
        assert repo.latest_solution_for_spec(con, spec_id).payload["reader"] == "offline"
        wid = replay.add_watch(spec_id, db=con)
        assert replay.watch_state(wid, db=con)["reader"] == {"reader": "offline", "reader_reason": "no_key"}
        clock.set(AS_OF, db=con)
        runs_before = {r.id for r in repo.list_runs(con, 1000)}
        replay.resolve_all("schedule", db=con, explain=fake_explain, why="as a check")
        new = [r for r in repo.list_runs(con, 1000) if r.id not in runs_before]
        assert new, "the watch was re-solved"
        payload = repo.latest_solution_for_spec(con, new[0].spec_id).payload
        assert payload["reader"] == "offline" and payload["reader_reason"] == "no_key"
        assert "source_run_id" not in payload  # a watch re-solve is not a "what if" re-solve
        assert replay.watch_state(wid, db=con)["reader"] == {"reader": "offline", "reader_reason": "no_key"}
    finally:
        con.close()
