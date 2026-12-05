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


# ---------------------------------------------------------------- the club memory is fixed in public mode

CLUB_FIXED = "The club profile is fixed on this public demo. Run it locally to change it."
DRAWER = {**HX, "HX-Target": "cpBody"}


def _prefs(db_path):
    from backend.store import repo

    con = connect(db_path)
    try:
        return [(p.id, p.kind, p.value) for p in repo.list_preferences(con)]
    finally:
        con.close()


@pytest.fixture
def club_set(env, monkeypatch):
    """A club profile and a profile default, saved locally (as the demo seed does) before a test turns public on."""
    monkeypatch.delenv("TDA_PUBLIC", raising=False)
    c = env["client"]
    for data in ({"kind": "club_league", "value": "GB1"}, {"kind": "profile_budget", "value": "20"}):
        r = c.post("/preferences", data=data, headers=HX)
        assert r.status_code == 200, r.text
    return _prefs(env["db_path"])


def _memory_line(db_path) -> str:
    from backend.store import repo

    con = connect(db_path)
    try:
        return repo.club_profile_line(con)
    finally:
        con.close()


def test_preference_writes_refused_in_public(env, club_set, public):
    """The reviewer's attacks, each one request: an age cap for everyone, a renamed club, a removed profile."""
    c, before = env["client"], club_set
    line = _memory_line(env["db_path"])
    pid = before[0][0]
    attempts = [
        ("/preferences", {"kind": "age_max", "value": "16"}),
        ("/preferences", {"kind": "own_club", "name": "HACKED FC", "league": "GB1"}),
        ("/preferences", {"kind": "club_league", "value": "ES1"}),
        ("/preferences", {"kind": "profile_budget", "value": ""}),
        ("/preferences/remove", {"note": line}),
        (f"/preferences/{pid}/remove", {}),
    ]
    for url, data in attempts:
        for headers in (HX, DRAWER, {}):
            r = c.post(url, data=data, headers=headers, follow_redirects=False)
            assert r.status_code == 403, (url, data, headers, r.status_code, r.text[:200])
            assert CLUB_FIXED in r.text
            assert _prefs(env["db_path"]) == before, (url, data)


def test_preference_writes_still_work_locally(env, club_set, local):
    c = env["client"]
    r = c.post("/preferences", data={"kind": "age_max", "value": "30"}, headers=HX)
    assert r.status_code == 200
    added = [p for p in _prefs(env["db_path"]) if p not in club_set]
    assert added and added[0][1] == "age_max"
    r = c.post(f"/preferences/{added[0][0]}/remove", headers=HX)
    assert r.status_code == 200 and _prefs(env["db_path"]) == club_set


@pytest.mark.parametrize("url", ["/", "/club", "/club/card", "/club/panel", "/queue"])
def test_club_controls_hidden_in_public(env, club_set, public, url):
    r = env["client"].get(url, headers=HX if url.startswith("/club/") else {})
    assert r.status_code == 200
    assert "data-club-open" not in r.text  # Edit, Switch club, Set your club and the crest that opens the drawer
    assert 'action="/preferences' not in r.text and 'hx-post="/preferences' not in r.text  # forms and Forget
    assert "Forget:" not in r.text
    if url in ("/club", "/club/panel"):
        assert CLUB_FIXED in r.text


@pytest.mark.parametrize("url", ["/", "/club", "/club/card", "/club/panel"])
def test_club_controls_shown_locally(env, club_set, local, url):
    r = env["client"].get(url, headers=HX if url.startswith("/club/") else {})
    assert r.status_code == 200
    assert "data-club-open" in r.text or 'action="/preferences' in r.text
    assert CLUB_FIXED not in r.text


def _ask(env, query: str) -> str:
    import re

    from backend.api import progress

    progress.jobs_for(env["app"]).mode = "inline"
    r = env["client"].post("/ask", data={"query": query}, headers=HX)
    assert r.status_code == 200
    m = re.search(r'hx-get="(/ask/job/[^"]+)"', r.text)
    return env["client"].get(m.group(1), headers=HX).text if m else r.text


@pytest.mark.parametrize("public_on", [True, False])
def test_remembered_list_under_an_answer_has_no_x_in_public(env, club_set, monkeypatch, public_on):
    """The "Remembered" chip under an answer (partials/result.html): in public mode no x and no Change link, and
    the note says why; locally both stay. The offline reader answers (no key), reading the club profile."""
    if public_on:
        monkeypatch.setenv("TDA_PUBLIC", "1")
    html = _ask(env, "We need a left back")
    assert "Remembered:" in html
    assert ('hx-post="/preferences/remove"' in html or 'class="mem-edit"' in html) is not public_on
    assert (CLUB_FIXED in html) is public_on


def _proposal(db_path, player_id: int) -> int:
    from backend.approvals import approvals
    from backend.store import repo

    con = connect(db_path)
    try:
        payload = {"title": "Draft", "picks": [{"player_id": player_id, "name": "Test Player"}]}
        return repo.insert_proposal(con, None, "shortlist_to_club", payload, approvals.current_data_version(db=con))
    finally:
        con.close()


def _excluded(db_path) -> list:
    return [p for p in _prefs(db_path) if p[1] == "exclude_player"]


def test_reject_in_public_rejects_but_remembers_nothing(env, public):
    pid = _proposal(env["db_path"], 900101)
    before = _excluded(env["db_path"])
    r = env["client"].post(f"/proposals/{pid}/reject", data={"reason": "too old for our model"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    assert "Nothing was added to memory." in r.text
    assert _excluded(env["db_path"]) == before
    from backend.store import repo

    con = connect(env["db_path"])
    try:
        assert repo.get_proposal(con, pid).status == "rejected"
    finally:
        con.close()


def test_reject_locally_still_remembers_the_player(env, local):
    pid = _proposal(env["db_path"], 900102)
    r = env["client"].post(f"/proposals/{pid}/reject", data={"reason": "too old for our model"}, headers=HX)
    assert r.status_code == 200
    assert any(p[2].get("player_id") == 900102 for p in _excluded(env["db_path"]))


def test_reject_form_says_the_reason_is_not_remembered_in_public(env, monkeypatch):
    pid = _proposal(env["db_path"], 900103)
    monkeypatch.setenv("TDA_PUBLIC", "1")
    html = env["client"].get("/queue").text
    form = html[html.index(f'id="rej-{pid}-c"'):]
    form = form[:form.index("</form>")]
    assert "not added to the club memory" in form and "left out of later answers" not in form
    monkeypatch.delenv("TDA_PUBLIC")
    html = env["client"].get("/queue").text
    form = html[html.index(f'id="rej-{pid}-c"'):]
    form = form[:form.index("</form>")]
    assert "not added to the club memory" not in form and "left out of later answers" in form
