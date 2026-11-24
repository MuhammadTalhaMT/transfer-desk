"""`registry._meta_active` reads the same state database as the rest of the app, including `TDA_STATE_DB`."""

from __future__ import annotations

import dataclasses
import sqlite3

from backend.tools import registry


def _state_db(path, version: str | None):
    con = sqlite3.connect(path)
    con.execute("create table meta (key text primary key, value text)")
    if version:
        con.execute("insert into meta values (?, ?)", (registry.ACTIVE_KEY, version))
    con.commit()
    con.close()
    return path


def test_meta_active_follows_tda_state_db(tmp_path, monkeypatch):
    monkeypatch.setenv("TDA_STATE_DB", str(_state_db(tmp_path / "scratch.db", "scratch-version")))
    assert registry._meta_active() == "scratch-version"


def test_meta_active_ignores_default_state_db_when_overridden(tmp_path, monkeypatch):
    # stand-in for state/app.db carrying a version the scratch server must not pick up
    default = _state_db(tmp_path / "default.db", "default-version")
    monkeypatch.setattr(registry, "settings", dataclasses.replace(registry.settings, state_db=default))
    monkeypatch.setenv("TDA_STATE_DB", str(tmp_path / "missing.db"))
    assert registry._meta_active() is None
    assert not (tmp_path / "missing.db").exists()  # read only: never created


def test_meta_active_defaults_to_settings_state_db(tmp_path, monkeypatch):
    default = _state_db(tmp_path / "default.db", "default-version")
    monkeypatch.setattr(registry, "settings", dataclasses.replace(registry.settings, state_db=default))
    monkeypatch.delenv("TDA_STATE_DB", raising=False)
    assert registry._meta_active() == "default-version"
