"""`connect()` resolves the same state database as the panel: `TDA_STATE_DB` when set (review B-I5)."""

from __future__ import annotations

from backend.store import db as store_db


def test_connect_honours_tda_state_db(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch.db"
    monkeypatch.setenv("TDA_STATE_DB", str(scratch))
    con = store_db.connect()
    try:
        assert con.execute("pragma database_list").fetchone()["file"] == str(scratch)
    finally:
        con.close()
    assert store_db.state_db_path() == scratch


def test_explicit_path_wins_over_the_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("TDA_STATE_DB", str(tmp_path / "env.db"))
    own = tmp_path / "own.db"
    con = store_db.connect(own)
    try:
        assert con.execute("pragma database_list").fetchone()["file"] == str(own)
    finally:
        con.close()
    assert not (tmp_path / "env.db").exists()


def test_default_without_the_variable(monkeypatch):
    monkeypatch.delenv("TDA_STATE_DB", raising=False)
    assert store_db.state_db_path() == store_db.settings.state_db
