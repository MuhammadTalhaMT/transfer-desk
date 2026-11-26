"""Setting the clock back, then replaying again (backend/scheduler/replay.py).

A watch re-solved at a later date keeps that answer in its state. When the clock is set back before it,
the next replay must start from an answer as of the new start, never from one made with later data: the
watch is reseeded at `start` (a baseline solve, no proposal, no model call) before its dated rows are read.
Real football data, models and solver; the LLM is faked.
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.scheduler import clock, replay
from backend.store import repo
from backend.store.db import connect

QUERY = "we need a left back under 3M EUR who fits LaLiga"
# 2023-06-01: +30 d to 2023-07-01 changes the pick from Oleg Reabciuk to Neto Borges under the fee model. Under the
# flat ratio the watch was asked on 2023-07-01, but the fee model picks Neto Borges on both 2023-07-01 and
# 2023-07-31, so that window files nothing.
AS_OF = date(2023, 6, 1)
USAGE = Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)


def fake_parse(text, as_of, mem):
    c = Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1")
    return Spec(problem_type="sign_one", as_of=as_of, constraints=c, status="ok", source_text=QUERY), USAGE


class CountingExplain:
    def __init__(self):
        self.calls = 0

    def __call__(self, spec, payload):
        self.calls += 1
        return "Explained.", USAGE


@pytest.fixture
def watched(tmp_path):
    con = connect(tmp_path / "app.db")
    first = run_request(QUERY, AS_OF, parse=fake_parse, explain=CountingExplain(), db=con)
    assert first.status == "ok" and first.solution.picks, first.error
    wid = replay.add_watch(repo.get_run(con, first.run_id).spec_id, db=con)
    clock.set(AS_OF, db=con)
    yield con, first, wid
    con.close()


def _run_as_of(con, run_id: int) -> date:
    return repo.get_spec(con, repo.get_run(con, run_id).spec_id).as_of


def test_rewind_then_replay_again_files_the_change_again(watched):
    """The demo can be repeated: back to the start date, +30 d, the same change is proposed again."""
    con, first, wid = watched
    counting = CountingExplain()
    one = replay.advance(30, db=con, explain=counting)
    assert len(one) == 1
    clock.set(AS_OF, db=con)
    two = replay.advance(30, db=con, explain=counting)
    assert len(two) == 1 and two != one
    p1, p2 = repo.get_proposal(con, one[0]), repo.get_proposal(con, two[0])
    assert p2.payload["previous_pick"] == ", ".join(k.name for k in first.solution.picks)
    assert p2.payload["previous_pick_ids"] == [int(k.player_id) for k in first.solution.picks]
    assert _run_as_of(con, p2.payload["previous_run_id"]) == AS_OF  # the baseline is as of the new start
    assert p2.payload["player_ids"] == p1.payload["player_ids"]
    assert p1.status == "stale" and p2.status == "pending"
    assert counting.calls == 0  # neither the reseed nor the replay calls the model


def test_deeper_rewind_never_starts_from_a_later_answer(watched):
    """Set back before the watch's own date: its state and any new proposal's 'Was' run are as of the new start
    or earlier, so no answer made with later data reaches the screen."""
    con, _, wid = watched
    assert len(replay.advance(30, db=con, explain=CountingExplain())) == 1
    back = date(2023, 5, 1)  # a month before the watch's own date, as 2023-06-01 was before 2023-07-01
    clock.set(back, db=con)
    made = replay.advance(15, db=con, explain=CountingExplain())
    now = clock.get(db=con)
    state = replay.watch_state(wid, db=con)
    assert date.fromisoformat(state["as_of"]) <= now
    assert _run_as_of(con, state["run_id"]) <= now
    for pid in made:
        p = repo.get_proposal(con, pid)
        assert _run_as_of(con, p.payload["previous_run_id"]) == back
    # the watch's hash matches the state it now holds
    w = next(w for w in repo.list_watches(con) if w.id == wid)
    assert w.last_solution_hash == state["solution_hash"]


def test_schedule_resolve_after_rewind_starts_from_the_clock(watched):
    """The scheduled job at a rewound clock compares against an answer as of the clock, not a later one."""
    con, _, wid = watched
    assert len(replay.advance(30, db=con, explain=CountingExplain())) == 1
    clock.set(AS_OF, db=con)
    assert replay.resolve_all("schedule", db=con, explain=CountingExplain()) == []
    assert replay.watch_state(wid, db=con)["as_of"] == AS_OF.isoformat()


def test_event_replay_defers_the_explanation(watched):
    """A clock advance whose pick changed stores the explanation as pending (made when the run is opened):
    no model call inside the /clock request."""
    con, _, _ = watched
    counting = CountingExplain()
    ids = replay.advance(30, db=con, explain=counting)
    assert len(ids) == 1 and counting.calls == 0
    run = repo.get_run(con, repo.get_proposal(con, ids[0]).run_id)
    assert repo.latest_solution_for_spec(con, run.spec_id).payload["explanation_check"] == "pending"
