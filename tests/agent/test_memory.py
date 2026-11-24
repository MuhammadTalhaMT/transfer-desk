"""Memory tests: rejected players and stated preferences become default constraints in later Specs.

The LLM is faked by injected parse/explain callables; the data and models are real (2022-07-01 left-backs).
No test calls the Anthropic API.
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent import memory
from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.approvals import approvals
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

QUERY = "we need a left back under 3M EUR who fits LaLiga"
AS_OF = date(2022, 7, 1)
USAGE = Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)


def lb_spec(as_of: date = AS_OF, **constraints) -> Spec:
    c = {"budget_eur": 3_000_000, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1"} | constraints
    return Spec(problem_type="sign_one", as_of=as_of, constraints=Constraints(**c), status="ok", source_text=QUERY)


def fake_parse(text, as_of, mem):
    return lb_spec(as_of), USAGE


def fake_explain(spec, payload):
    p = payload["picks"][0]
    return f"{p['name']} is the pick as of {payload['decision_date']}.", USAGE


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "app.db")
    yield con
    con.close()


def test_memory_applies_exclusion(db, tmp_path):
    first = run_request(QUERY, AS_OF, parse=memory.parser(fake_parse, db=db), explain=fake_explain, db=db)
    assert first.status == "ok" and first.solution.status == "optimal", first.error
    x = first.solution.picks[0]
    pid = repo.insert_proposal(
        db, first.run_id, "shortlist_to_club",
        {"title": "Send the left-back pick to the head coach", "player_id": x.player_id, "player_name": x.name},
        first.data_version,
    )  # fmt: skip
    approvals.decide(pid, "reject", reason="Not for us", db=db, outbox_dir=tmp_path / "outbox")

    # the next Spec for the same ask, straight from apply
    spec = memory.apply(lb_spec(), db=db)
    assert x.player_id in spec.constraints.exclude_player_ids
    assert any(x.name in line for line in spec.applied_from_memory)

    # and end to end: the parse wrapper applies memory, so the rejected player is not picked again
    second = run_request(QUERY, AS_OF, parse=memory.parser(fake_parse, db=db), explain=fake_explain, db=db)
    assert second.status == "ok" and second.solution.status == "optimal", second.error
    assert x.player_id in second.spec.constraints.exclude_player_ids
    assert any(x.name in line for line in second.spec.applied_from_memory)
    assert x.player_id not in {p.player_id for p in second.solution.picks}
    stored = repo.get_spec(db, repo.get_run(db, second.run_id).spec_id)
    assert x.player_id in stored.constraints.exclude_player_ids


def test_exclusion_is_removable(db):
    pref = memory.add_preference("exclude_player", 594227, db=db)
    assert 594227 in memory.apply(lb_spec(), db=db).constraints.exclude_player_ids
    memory.remove_preference(pref, db=db)
    spec = memory.apply(lb_spec(), db=db)
    assert spec.constraints.exclude_player_ids == [] and spec.applied_from_memory == []


def test_apply_is_idempotent(db):
    memory.add_preference("exclude_player", 594227, db=db)
    once = memory.apply(lb_spec(), db=db)
    twice = memory.apply(once, db=db)
    assert twice.constraints.exclude_player_ids == once.constraints.exclude_player_ids == [594227]
    assert twice.applied_from_memory == once.applied_from_memory and len(once.applied_from_memory) == 1


def test_age_cap_preference(db):
    memory.add_preference("age_max", 28, db=db)
    spec = memory.apply(lb_spec(), db=db)
    assert spec.constraints.age_max == 28
    assert any("28" in line for line in spec.applied_from_memory)
    tighter = memory.apply(lb_spec(age_max=24), db=db)  # the ask's own tighter cap wins
    assert tighter.constraints.age_max == 24 and tighter.applied_from_memory == []
    with pytest.raises(ValueError):
        memory.add_preference("age_max", 7, db=db)


def test_club_league_profile(db):
    assert memory.club_profile_line(db=db) is None
    memory.add_preference("club_league", "ES1", db=db)
    cur = registry.duck()
    try:
        name = cur.execute("select name from competitions where competition_id = 'ES1'").fetchone()[0]
    finally:
        cur.close()
    line = memory.club_profile_line(db=db)
    assert line == f"Our club plays in {name} (ES1)"
    assert repo.club_profile_line(db) == line  # what the orchestrator passes to the parser
    memory.add_preference("club_league", "NL1", db=db)  # one profile at a time
    assert memory.club_profile_line(db=db).endswith("(NL1)")
    with pytest.raises(ValueError):
        memory.add_preference("club_league", "XX9", db=db)


def test_club_league_fills_missing_target_league(db):
    memory.add_preference("club_league", "ES1", db=db)
    spec = memory.apply(lb_spec(target_league=None), db=db)
    assert spec.constraints.target_league == "ES1" and len(spec.applied_from_memory) == 1
    stated = memory.apply(lb_spec(target_league="GB1"), db=db)  # the ask's own league wins
    assert stated.constraints.target_league == "GB1" and stated.applied_from_memory == []


def test_unknown_preference_kind(db):
    with pytest.raises(ValueError):
        memory.add_preference("vibes", "good", db=db)
