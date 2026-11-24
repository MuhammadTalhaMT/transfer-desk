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
