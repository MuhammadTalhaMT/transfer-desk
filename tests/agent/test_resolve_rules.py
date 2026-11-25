"""Re-solve with the rules the solver already enforces: at most N over 29, the age range and the foot. No model
call, a new linked run, the override noted in the Spec's assumptions. The LLM is faked; data, models and solver
are real (the cached 2022-07-01 bundle)."""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent import memory
from backend.agent.orchestrator import _override, defer_explain, resolve_run, run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
QUERY = "We need a left-back aged 23 or younger. Budget is 15 million euros."


def lb_spec(as_of: date, **kw) -> Spec:
    c = {"budget_eur": 15_000_000, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1", "age_max": 23}
    return Spec(problem_type="sign_one", as_of=as_of, constraints=Constraints(**(c | kw)), source_text=QUERY)


def parse(text, as_of, mem):
    return lb_spec(as_of), None


def never(*a, **k):
    raise AssertionError("no model call is allowed here")


def n_runs(con) -> int:
    return con.execute("select count(*) from runs").fetchone()[0]


@pytest.fixture(scope="module")
def src(tmp_path_factory):
    con = connect(tmp_path_factory.mktemp("rules") / "app.db")
    res = run_request(QUERY, AS_OF, parse=parse, explain=never, db=con, explain_when=defer_explain)
    assert res.status == "ok", res.error
    yield con, res
    con.close()


# ---- the override check, before any run is written


def test_override_accepts_the_new_rules():
    assert _override({"max_over_29": 0}) == {"max_over_29": 0}
    assert _override({"max_over_29": None}) == {"max_over_29": None}
    assert _override({"age_min": None, "age_max": 23}) == {"age_min": None, "age_max": 23}
    assert _override({"age_min": 23, "age_max": 29}) == {"age_min": 23, "age_max": 29}
    assert _override({"foot": "left"}) == {"foot": "left"}
    assert _override({"foot": None}) == {"foot": None}
    assert _override({"foot": "both", "max_non_eu": 2}) == {"foot": "both", "max_non_eu": 2}


@pytest.mark.parametrize("bad", [
    {"max_over_29": -1}, {"max_over_29": True}, {"max_over_29": "1"},
    {"age_max": 14}, {"age_max": 46}, {"age_min": True}, {"age_max": "23"}, {"age_min": 1.5},
    {"age_min": 30, "age_max": 23},
    {"foot": "LEFT"}, {"foot": "two"}, {"foot": 1}, {"foot": ""},
    {"source_leagues": ["GB1"]},
])  # fmt: skip
def test_override_refuses_bad_values(bad):
    with pytest.raises(ValueError):
        _override(bad)


# ---- the re-solves


def test_foot_resolve_is_a_linked_unbilled_run(src):
    con, res = src
    before = n_runs(con)
    left = resolve_run(res.run_id, {"foot": "left"}, db=con)
    assert left.status == "ok" and n_runs(con) == before + 1
    assert left.spec.constraints.foot == "left"
    assert left.spec.constraints.age_max == 23 and left.spec.constraints.max_non_eu is None  # the rest unchanged
    assert repo.get_run(con, left.run_id).cost_usd in (0, 0.0, None)
    note = [a for a in left.spec.assumptions if a.startswith("Foot set to ")]
    assert note == [f"Foot set to left-footed (was any foot) on a re-solve of run R-{res.run_id:04d}; no new parse."]
    srow = repo.latest_solution_for_spec(con, repo.get_run(con, left.run_id).spec_id)
    assert srow.payload["overrides"] == {"foot": "left"} and srow.payload["source_run_id"] == res.run_id
    feet = {(srow.payload["view"]["players"][str(p.player_id)].get("foot")) for p in left.solution.picks}
    assert feet <= {"left", "both"}
    # a chain keeps one note per rule, and "any" switches it off again
    back = resolve_run(left.run_id, {"foot": None}, db=con)
    assert back.spec.constraints.foot is None
    assert [a for a in back.spec.assumptions if a.startswith("Foot set to ")] == [
        f"Foot set to any foot (was left-footed) on a re-solve of run R-{left.run_id:04d}; no new parse."]


def test_age_resolve_replaces_both_bounds(src):
    con, res = src
    out = resolve_run(res.run_id, {"age_min": 23, "age_max": 29}, db=con)
    assert out.status == "ok"
    assert (out.spec.constraints.age_min, out.spec.constraints.age_max) == (23, 29)
    assert any(a.startswith("Age range set to 23 to 29 (was 23 or younger)") for a in out.spec.assumptions)
    srow = repo.latest_solution_for_spec(con, repo.get_run(con, out.run_id).spec_id)
    ages = [srow.payload["view"]["players"][str(p.player_id)]["age"] for p in out.solution.picks]
    assert ages and all(23 <= a <= 29 for a in ages)
    anyage = resolve_run(out.run_id, {"age_min": None, "age_max": None}, db=con)
    assert (anyage.spec.constraints.age_min, anyage.spec.constraints.age_max) == (None, None)
    assert sum(a.startswith("Age range set to ") for a in anyage.spec.assumptions) == 1


def test_over_29_resolve(src):
    con, res = src
    out = resolve_run(res.run_id, {"max_over_29": 0, "age_max": None}, db=con)
    assert out.status == "ok" and out.spec.constraints.max_over_29 == 0
    assert any(a.startswith("Over-29 limit set to none over 29 (was no limit)") for a in out.spec.assumptions)
    srow = repo.latest_solution_for_spec(con, repo.get_run(con, out.run_id).spec_id)
    assert all(srow.payload["view"]["players"][str(p.player_id)]["age"] < 30 for p in out.solution.picks)


def test_merged_age_range_must_not_be_empty(src):
    con, res = src  # the source asks for 23 or younger
    before = n_runs(con)
    with pytest.raises(ValueError, match="age range 25 to 23 is empty"):
        resolve_run(res.run_id, {"age_min": 25}, db=con)
    assert n_runs(con) == before


def test_memory_age_cap_that_empties_the_range_is_refused(tmp_path):
    con = connect(tmp_path / "app.db")
    try:
        res = run_request(QUERY, AS_OF, parse=parse, explain=never, db=con, explain_when=defer_explain)
        memory.add_preference("age_max", 20, db=con)  # a stated preference since the run
        before = n_runs(con)
        with pytest.raises(ValueError, match="maximum age 20"):
            resolve_run(res.run_id, {"age_min": 23, "age_max": 29}, db=con)
        assert n_runs(con) == before
    finally:
        con.close()


def test_squad_places_without_a_club_is_refused_before_a_run(src):
    con, res = src  # the store has no club profile
    before = n_runs(con)
    with pytest.raises(ValueError, match="club profile"):
        resolve_run(res.run_id, {"squad_places_free": 1}, db=con)
    assert n_runs(con) == before


def test_unsolved_run_still_fails_cleanly(tmp_path):
    con = connect(tmp_path / "app.db")
    try:
        def vague(text, as_of, mem):
            return lb_spec(as_of).model_copy(update={"status": "needs_clarification", "clarification_question": "Which side?"}), None

        res = run_request("a full back", AS_OF, parse=vague, db=con)
        with pytest.raises(ValueError, match="no solved Spec"):
            resolve_run(res.run_id, {"foot": "left"}, db=con)
    finally:
        con.close()


def test_override_caps_squad_places_at_a_whole_squad_list():
    """Above MAX_SQUAD_PLACES the validator would store a clarification run; refuse first, so nothing is written."""
    from backend.agent.validator import MAX_SQUAD_PLACES

    assert _override({"squad_places_free": MAX_SQUAD_PLACES}) == {"squad_places_free": MAX_SQUAD_PLACES}
    with pytest.raises(ValueError, match=str(MAX_SQUAD_PLACES)):
        _override({"squad_places_free": MAX_SQUAD_PLACES + 1})


def test_squad_places_above_the_list_writes_no_run(src):
    con, res = src
    before = n_runs(con)
    with pytest.raises(ValueError, match="at most 25"):
        resolve_run(res.run_id, {"squad_places_free": 26}, db=con)
    assert n_runs(con) == before
