import sqlite3
from datetime import date

import pytest

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.store.db import connect

TABLES = {"specs", "solutions", "runs", "tool_calls", "proposals", "decisions", "preferences", "watches", "meta"}


def pdf_query_spec() -> Spec:
    return Spec(
        problem_type="sign_one",
        as_of=date(2022, 7, 1),
        constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"),
        source_text="we need a left back under 3M EUR who fits LaLiga",
    )


def test_spec_roundtrip():
    s = pdf_query_spec()
    assert Spec.model_validate_json(s.model_dump_json()) == s


def test_schema_applies(tmp_path):
    con = connect(tmp_path / "s.db")
    names = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    assert TABLES <= names
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_proposal_status_check(tmp_path):
    con = connect(tmp_path / "s.db")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("insert into proposals(kind, payload_json, status) values ('x','{}','done')")


def test_source_leagues_default_and_roundtrip():
    from datetime import date

    from backend.agent.spec import Constraints, PositionSlot, Spec

    c = Constraints(budget_eur=1, slots=[PositionSlot(position="Goalkeeper")])
    assert c.source_leagues == []
    s = Spec(problem_type="sign_one", as_of=date(2022, 7, 1),
             constraints=c.model_copy(update={"source_leagues": ["GB1"]}))
    assert Spec.model_validate_json(s.model_dump_json()).constraints.source_leagues == ["GB1"]


def test_max_non_eu_defaults_to_no_cap_and_roundtrips():
    s = pdf_query_spec()
    assert s.constraints.max_non_eu is None
    capped = s.model_copy(update={"constraints": s.constraints.model_copy(update={"max_non_eu": 1})})
    assert Spec.model_validate_json(capped.model_dump_json()).constraints.max_non_eu == 1
    old = s.model_dump(mode="json")
    del old["constraints"]["max_non_eu"]  # a Spec stored before the field existed still loads
    assert Spec.model_validate(old).constraints.max_non_eu is None


def test_max_non_eu_rejects_a_bool():
    """Lax int parsing would turn a JSON `true` into one non-EU place."""
    from pydantic import ValidationError

    c = pdf_query_spec().constraints.model_dump(mode="json")
    with pytest.raises(ValidationError):
        Constraints.model_validate(c | {"max_non_eu": True})
    with pytest.raises(ValidationError):
        Constraints.model_validate_json(Constraints.model_validate(c).model_dump_json().replace(
            '"max_non_eu":null', '"max_non_eu":true'))
    assert Constraints.model_validate(c | {"max_non_eu": 2}).max_non_eu == 2
