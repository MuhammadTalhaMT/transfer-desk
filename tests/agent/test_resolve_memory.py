"""A re-solve starts from the source run's Spec as parsed (before memory) and applies the memory active now, once.

So a preference removed since the source run no longer applies, a preference added since does, and the
re-solve stores its own un-baked Spec as `parsed_spec`, so a re-solve of it, or a watch made from it, does the
same. A profile default that closed a gap in the source parse still closes it; one removed since makes the
re-solve refuse, with nothing written.

The LLM is faked (tests/agent/test_club_profile_defaults.py); data and models are real (2022-07-01 left-backs).
"""

from __future__ import annotations

import pytest

from backend.agent import memory
from backend.agent.orchestrator import resolve_run, run_request
from backend.scheduler import replay
from backend.store import repo
from tests.agent.test_club_profile_defaults import (  # noqa: F401
    AS_OF,
    USAGE,
    db,
    fake_explain,
    no_budget_parse,
    spec,
)

QUERY = "we need a left back under 3M EUR who fits LaLiga"


def _ask(con, parse=None, text=QUERY):
    res = run_request(text, AS_OF, parse=parse or (lambda t, a, m: (spec(t), USAGE)), explain=fake_explain, db=con)
    assert res.status == "ok", (res.error, res.spec and res.spec.clarification_question)
    return res


def _parsed(con, run_id: int) -> dict:
    run = repo.get_run(con, run_id)
    return repo.latest_solution_for_spec(con, run.spec_id).payload["parsed_spec"]


def _runs(con) -> int:
    return con.execute("select count(*) from runs").fetchone()[0]


def test_removed_exclusion_no_longer_applies_on_resolve(db):  # noqa: F811
    first = _ask(db)
    top = first.solution.picks[0].player_id
    pref = memory.add_preference("exclude_player", top, db=db)
    second = _ask(db)
    assert top in second.spec.constraints.exclude_player_ids
    memory.remove_preference(pref, db=db)
    again = resolve_run(second.run_id, {"budget_eur": 3_000_000}, db=db)
    assert again.status == "ok", again.error
    assert top not in again.spec.constraints.exclude_player_ids
    assert not any("excluded" in ln for ln in again.spec.applied_from_memory)


def test_removed_profile_non_eu_no_longer_applies_on_budget_resolve(db):  # noqa: F811
    pref = memory.add_preference("profile_non_eu", "1", db=db)
    first = _ask(db)
    assert first.spec.constraints.max_non_eu == 1
    memory.remove_preference(pref, db=db)
    again = resolve_run(first.run_id, {"budget_eur": 4_000_000}, db=db)
    assert again.status == "ok", again.error
    assert again.spec.constraints.max_non_eu is None
    assert not any("Non-EU places" in ln for ln in again.spec.applied_from_memory)


def test_memory_added_since_the_source_still_applies(db):  # noqa: F811
    first = _ask(db)
    top = first.solution.picks[0].player_id
    memory.add_preference("exclude_player", top, db=db)
    again = resolve_run(first.run_id, {"budget_eur": 3_000_000}, db=db)
    assert top in again.spec.constraints.exclude_player_ids
    assert top not in [p.player_id for p in again.solution.picks]


def test_resolve_stores_an_unbaked_parsed_spec_for_chains_and_watches(db):  # noqa: F811
    first = _ask(db)
    top = first.solution.picks[0].player_id
    pref = memory.add_preference("exclude_player", top, db=db)
    cap = memory.add_preference("profile_non_eu", "1", db=db)
    mid = resolve_run(first.run_id, {"budget_eur": 3_500_000}, db=db)
    assert mid.status == "ok", mid.error
    assert top in mid.spec.constraints.exclude_player_ids and mid.spec.constraints.max_non_eu == 1
    stored = _parsed(db, mid.run_id)
    assert stored["constraints"]["exclude_player_ids"] == [] and stored["constraints"]["max_non_eu"] is None
    assert stored["applied_from_memory"] == []
    assert stored["constraints"]["budget_eur"] == 3_500_000  # the override is part of the re-solve's own Spec

    memory.remove_preference(pref, db=db)
    memory.remove_preference(cap, db=db)
    last = resolve_run(mid.run_id, {"budget_eur": 3_000_000}, db=db)  # a re-solve of a re-solve
    assert last.status == "ok", last.error
    assert top not in last.spec.constraints.exclude_player_ids and last.spec.constraints.max_non_eu is None
    assert sum(a.startswith("Budget set to") for a in last.spec.assumptions) <= 1

    wid = replay.add_watch(repo.get_run(db, mid.run_id).spec_id, db=db)  # a watch seeded from the re-solve
    base = replay.watch_state(wid, db=db)["base_spec"]
    assert base["constraints"]["exclude_player_ids"] == [] and base["applied_from_memory"] == []


def test_removed_age_cap_no_longer_applies_on_resolve(db):  # noqa: F811
    pref = memory.add_preference(memory.AGE_MAX, 24, db=db)
    first = _ask(db)
    assert first.spec.constraints.age_max == 24
    memory.remove_preference(pref, db=db)
    budget = resolve_run(first.run_id, {"budget_eur": 3_000_000}, db=db)
    assert budget.status == "ok", budget.error
    assert budget.spec.constraints.age_max is None
    assert not any("Maximum age" in ln for ln in budget.spec.applied_from_memory)
    older = resolve_run(first.run_id, {"age_min": 26}, db=db)  # above the removed cap: not an empty range
    assert older.status == "ok", older.error
    assert older.spec.constraints.age_min == 26 and older.spec.constraints.age_max is None
    note = next(a for a in older.spec.assumptions if a.startswith("Age range set to"))
    assert "24" not in note.split("(was")[0]


def test_active_age_cap_still_refuses_an_empty_range(db):  # noqa: F811
    memory.add_preference(memory.AGE_MAX, 24, db=db)
    first = _ask(db)
    before = _runs(db)
    with pytest.raises(ValueError, match="empty"):
        resolve_run(first.run_id, {"age_min": 26}, db=db)
    assert _runs(db) == before


def test_profile_budget_that_closed_the_parse_gap_still_works_on_resolve(db):  # noqa: F811
    memory.add_preference("profile_budget", "3", db=db)
    first = _ask(db, parse=no_budget_parse, text="we need a left back who fits LaLiga")
    assert first.spec.constraints.budget_eur == 3_000_000
    over = resolve_run(first.run_id, {"budget_eur": 4_000_000}, db=db)
    assert over.status == "ok", (over.error, over.spec.clarification_question)
    assert over.spec.constraints.budget_eur == 4_000_000
    other = resolve_run(first.run_id, {"max_non_eu": 2}, db=db)
    assert other.status == "ok", (other.error, other.spec.clarification_question)
    assert other.spec.constraints.budget_eur == 3_000_000
    assert "Budget EUR 3.00M from your club profile." in other.spec.applied_from_memory


def test_removed_profile_budget_refuses_the_resolve_and_writes_nothing(db):  # noqa: F811
    pref = memory.add_preference("profile_budget", "3", db=db)
    first = _ask(db, parse=no_budget_parse, text="we need a left back who fits LaLiga")
    memory.remove_preference(pref, db=db)
    before = _runs(db)
    with pytest.raises(ValueError, match="budget"):
        resolve_run(first.run_id, {"max_non_eu": 2}, db=db)
    assert _runs(db) == before
    ok = resolve_run(first.run_id, {"budget_eur": 2_000_000}, db=db)  # naming the budget answers it
    assert ok.status == "ok", (ok.error, ok.spec.clarification_question)
