"""The proposal's data-version stamp, the reveal gate and the /replay window filter.

- A proposal filed from the panel or the chat is stamped with its run's data_version (as the MCP path is), so
  a run answered before an upstream switch is stale in the Queue and Approve writes nothing.
- Reveal waits until the whole outcome window (as_of + 820 days, `growth_window`) is in the data, not +730.
- /replay?window=<non-ASCII digit> is no filter, not a 500.

The LLM is faked (tests/agent/test_club_profile_defaults.py); data and models are real (2022-07-01 left-backs).
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.agent.orchestrator import run_request
from backend.api import context as cx
from backend.api.app import create_app
from backend.approvals import approvals
from backend.models.cohorts import growth_window
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry
from tests.agent.test_club_profile_defaults import AS_OF, USAGE, db, fake_explain, spec  # noqa: F401

QUERY = "we need a left back under 3M EUR who fits LaLiga"
ORIGIN = "http://localhost"


def _ask(con):
    res = run_request(QUERY, AS_OF, parse=lambda t, a, m: (spec(t), USAGE), explain=fake_explain, db=con)
    assert res.status == "ok" and res.solution.picks, res.error
    return res


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


# ---------------------------------------------------------------- the proposal stamp


def test_queued_old_run_is_stamped_with_its_own_version_and_cannot_be_approved(db, tmp_path):  # noqa: F811
    res = _ask(db)
    repo.update_run(db, res.run_id, data_version="OLD-SNAPSHOT")  # answered before an upstream switch
    pid = cx.queue_shortlist(db, res.run_id, QUERY)
    p = repo.get_proposal(db, pid)
    assert p.data_version == "OLD-SNAPSHOT" == p.payload["data_version"]
    assert approvals.is_stale(p, approvals.current_data_version(db=db))
    with pytest.raises(approvals.StaleProposal):
        approvals.decide(pid, "approve", db=db, outbox_dir=tmp_path)
    assert repo.get_proposal(db, pid).status == "stale"
    assert list(tmp_path.glob("*.md")) == []


def test_queued_current_run_is_not_stale(db):  # noqa: F811
    res = _ask(db)
    pid = cx.queue_shortlist(db, res.run_id, QUERY)
    p = repo.get_proposal(db, pid)
    assert p.data_version == repo.get_run(db, res.run_id).data_version == registry.data_version()
    assert not approvals.is_stale(p, approvals.current_data_version(db=db))


def test_propose_action_refuses_a_run_with_no_data_version(db):  # noqa: F811
    res = _ask(db)
    db.execute("update runs set data_version = null where id = ?", (res.run_id,))
    db.commit()
    with pytest.raises(registry.ToolError):
        registry.propose_action(res.run_id, "shortlist_to_club", {"x": 1}, db=db)
    assert repo.list_proposals(db) == []


def test_chat_send_for_approval_stamps_the_run_version(tmp_path):
    path = tmp_path / "app.db"
    con = connect(path)
    try:
        res = _ask(con)
        repo.update_run(con, res.run_id, data_version="OLD-SNAPSHOT")
    finally:
        con.close()
    app = create_app(path, warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as c:
        r = c.post(f"/runs/{res.run_id}/queue", headers={"HX-Request": "true"})
        assert r.status_code == 200, r.text
    con = connect(path)
    try:
        (p,) = repo.list_proposals(con)
        assert p.data_version == "OLD-SNAPSHOT"
    finally:
        con.close()


# ---------------------------------------------------------------- the reveal gate


def _with_data_end(monkeypatch, end: date) -> None:
    real = registry.vocab()
    monkeypatch.setattr(registry, "vocab", lambda: dataclasses.replace(real, data_end=end))


def test_reveal_waits_for_the_whole_outcome_window(db, monkeypatch):  # noqa: F811
    res = _ask(db)
    last_day = growth_window(AS_OF, None)[1] - timedelta(days=1)
    assert last_day == AS_OF + timedelta(days=820)
    past = date(2025, 6, 1)
    _with_data_end(monkeypatch, AS_OF + timedelta(days=800))  # past +2 years, inside the window
    with pytest.raises(cx.RevealRefused) as exc:
        cx.check_reveal(db, res.run_id, past, date.today(), simulated=True)
    assert last_day.isoformat() in str(exc.value)
    _with_data_end(monkeypatch, last_day - timedelta(days=1))
    with pytest.raises(cx.RevealRefused):
        cx.check_reveal(db, res.run_id, past, date.today(), simulated=True)
    _with_data_end(monkeypatch, last_day)
    s, sol = cx.check_reveal(db, res.run_id, past, date.today(), simulated=True)
    assert s.as_of == AS_OF and sol.picks


def test_reveal_button_follows_the_same_gate(db, monkeypatch):  # noqa: F811
    """reveal_ready hides the Reveal buttons whenever POST /reveal would refuse for want of data."""
    res = _ask(db)
    last_day = cx.reveal_last_day(AS_OF)
    _with_data_end(monkeypatch, last_day - timedelta(days=1))
    assert cx.ask_context(db, res.run_id)["reveal_ready"] is False
    _with_data_end(monkeypatch, last_day)
    assert cx.ask_context(db, res.run_id)["reveal_ready"] is True


# ---------------------------------------------------------------- /replay window


@pytest.mark.parametrize("window", ["²", "٣", "١٢"])
def test_replay_non_ascii_digit_window_is_no_filter(tmp_path, window):
    app = create_app(tmp_path / "app.db", backtest_path=tmp_path / "backtest.json", warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as c:
        r = c.get("/replay", params={"window": window})
        assert r.status_code == 200, r.text
        assert c.get("/replay", params={"window": "2018"}).status_code == 200
