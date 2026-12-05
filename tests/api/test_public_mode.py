"""Public mode (backend/api/public.py, env TDA_PUBLIC): the clock is fixed, its controls are not rendered, the player
page has no injuries section and every full page carries the shared-demo note. Each page test also runs without the
flag, so the local panel is shown unchanged.

Data, clock and templates are real. No test calls the Anthropic API or API-Football: both keys are removed.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.public import is_public
from backend.scheduler import clock
from backend.store.db import connect

ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
AS_OF = date(2022, 7, 1)
ALBA = 69751  # the player tests/api/test_profile.py reads: injury rows before 2022-07-01
CLOCK_FIXED = "The clock is fixed on this public demo. Run it locally to replay other dates."
SHARED_NOTE = "Shared demo: everyone sees the same answers. It resets every night at 00:00 UTC."


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """One app on a temporary store, the clock set to 2022-07-01 (locally, before any test turns the flag on)."""
    tmp = tmp_path_factory.mktemp("public")
    db_path = tmp / "app.db"
    app = create_app(db_path, outbox_dir=tmp / "outbox", warm=False, scheduler=False)
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        mp.delenv("API_FOOTBALL_KEY", raising=False)
        mp.delenv("TDA_PUBLIC", raising=False)
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            r = client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
            assert r.status_code == 200
            yield {"client": client, "db_path": db_path, "app": app}


def _clock(db_path):
    con = connect(db_path)
    try:
        return clock.get(db=con), clock.is_simulated(db=con)
    finally:
        con.close()


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("TDA_PUBLIC", "1")


@pytest.fixture
def local(monkeypatch):
    monkeypatch.delenv("TDA_PUBLIC", raising=False)


@pytest.mark.parametrize("value, expected", [
    ("1", True), ("true", True), ("TRUE", True), ("Yes", True), (" yes ", True),
    ("0", False), ("false", False), ("no", False), ("", False), (None, False),
])  # fmt: skip
def test_is_public_reads_the_flag(value, expected):
    assert is_public({} if value is None else {"TDA_PUBLIC": value}) is expected


def test_is_public_reads_the_process_environment(monkeypatch):
    monkeypatch.setenv("TDA_PUBLIC", "true")
    assert is_public() is True
    monkeypatch.delenv("TDA_PUBLIC")
    assert is_public() is False


def test_clock_post_refused_in_public(env, public, monkeypatch):
    started = []
    monkeypatch.setattr(env["app"].state.warmer, "start", lambda *a, **k: started.append(a))
    before = _clock(env["db_path"])
    assert before == (AS_OF, True)
    for data in ({"advance_days": "30"}, {"date": "2020-07-01", "action": "set"}, {"date": ""}):
        r = env["client"].post("/clock", data=data, headers=HX)
        assert r.status_code == 403, (data, r.status_code, r.text)
        assert r.json()["detail"] == CLOCK_FIXED
        assert _clock(env["db_path"]) == before
    r = env["client"].post("/clock", data={"advance_days": "30"}, follow_redirects=False)  # a plain form post
    assert r.status_code == 403 and _clock(env["db_path"]) == before
    assert started == []


def test_clock_post_allowed_locally(env, local):
    r = env["client"].post("/clock", data={"date": "2021-07-01", "action": "set"}, headers=HX)
    try:
        assert r.status_code == 200 and r.headers.get("HX-Refresh") == "true"
        assert _clock(env["db_path"]) == (date(2021, 7, 1), True)
    finally:
        r = env["client"].post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        assert r.status_code == 200 and _clock(env["db_path"]) == (AS_OF, True)


@pytest.mark.parametrize("url", ["/", "/replay"])
def test_clock_controls_hidden_in_public(env, public, url):
    r = env["client"].get(url)
    assert r.status_code == 200
    assert 'action="/clock"' not in r.text and 'hx-post="/clock"' not in r.text
    assert 'id="plus30"' not in r.text and 'id="dateBtn"' not in r.text
    assert 'id="themeSeg"' in r.text and "hm-fixed" not in r.text  # the menu keeps only the theme row


@pytest.mark.parametrize("url", ["/", "/replay"])
def test_clock_controls_shown_locally(env, local, url):
    r = env["client"].get(url)
    assert r.status_code == 200
    assert 'action="/clock"' in r.text and 'hx-post="/clock"' in r.text


def test_injuries_hidden_in_public(env, public):
    r = env["client"].get(f"/players/{ALBA}")
    assert r.status_code == 200
    assert 'id="pfInj"' not in r.text


def test_injuries_shown_locally(env, local):
    r = env["client"].get(f"/players/{ALBA}")
    assert r.status_code == 200
    assert 'id="pfInj"' in r.text


def test_shared_note_in_public(env, public):
    for url in ("/", "/replay", f"/players/{ALBA}"):
        r = env["client"].get(url)
        assert r.status_code == 200 and SHARED_NOTE in r.text, url


def test_shared_note_absent_locally(env, local):
    r = env["client"].get("/")
    assert r.status_code == 200 and SHARED_NOTE not in r.text


QUEUE_LOCAL = "Advance the clock to replay dated rows against your watches."
QUEUE_PUBLIC = ("The clock is fixed on this public demo, so watches do not replay here. Run it locally to replay "
                "dated rows against your watches.")


def test_queue_empty_state_fits_a_fixed_clock(env, monkeypatch):
    """No proposal is filed in this store, so Approvals shows its empty state; only its last sentence changes."""
    monkeypatch.setenv("TDA_PUBLIC", "1")
    r = env["client"].get("/queue")
    assert r.status_code == 200 and "No proposals yet" in r.text
    assert QUEUE_PUBLIC in r.text and QUEUE_LOCAL not in r.text
    monkeypatch.delenv("TDA_PUBLIC")
    r = env["client"].get("/queue")
    assert r.status_code == 200 and "No proposals yet" in r.text
    assert QUEUE_LOCAL in r.text and QUEUE_PUBLIC not in r.text


def test_replay_club_placeholder_names_no_club(env, local):
    r = env["client"].get("/replay")
    assert r.status_code == 200
    assert 'placeholder="Any club"' in r.text and 'placeholder="Real Betis"' not in r.text
