"""Club profile (/club and the sidebar drawer): the typed club and the defaults for every question, through POST /preferences.

App, store, templates and data are real; the clock is 2022-07-01 on a temporary store. Each test starts from an
empty profile. No test calls the Anthropic API.
"""

from __future__ import annotations

import html
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.agent import memory
from backend.api.app import create_app
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
BETIS = 150


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(scope="module")
def app_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("club_profile")
    db_path = tmp / "app.db"
    app = create_app(db_path, outbox_dir=tmp / "outbox", warm=False, scheduler=False)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        r = client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
        assert r.status_code == 200
        con = connect(db_path)
        yield client, con
        con.close()


@pytest.fixture
def env(app_env):
    client, con = app_env
    for p in repo.list_preferences(con):
        repo.deactivate_preference(con, p.id)
    yield client, con


def post(client, **data):
    return client.post("/preferences", data=data, follow_redirects=False)


def field_error(page: str, err_id: str) -> str | None:
    m = re.search(rf'<p class="small err-msg cp-err" id="{err_id}" role="alert">([^<]*)</p>', page)
    return html.unescape(m.group(1)) if m else None


# ---------------------------------------------------------------- each field saves, shows and clears


def test_budget_saves_shows_and_clears(env):
    client, con = env
    assert post(client, kind="profile_budget", value="2.5").status_code == 303
    assert memory.profile_defaults(db=con)["profile_budget"] == 2_500_000
    q = client.get("/club").text
    assert 'id="pf-budget"' in q and 'value="2.5"' in q and "Default budget EUR 2.50M" in q
    assert post(client, kind="profile_budget", value="").status_code == 303
    assert "profile_budget" not in memory.profile_defaults(db=con)
    assert "Default budget EUR" not in client.get("/club").text


def test_budget_refused_shows_next_to_the_field_and_saves_nothing(env):
    client, con = env
    post(client, kind="profile_budget", value="4")
    r = post(client, kind="profile_budget", value="900")
    assert r.status_code == 400
    msg = field_error(r.text, "pf-budget-err")
    assert msg and "outside 0.1M to 500M" in msg
    assert 'value="900"' in r.text  # the refused input is kept in the field
    assert 'aria-invalid="true"' in r.text
    assert memory.profile_defaults(db=con)["profile_budget"] == 4_000_000
    hx = client.post("/preferences", data={"kind": "profile_budget", "value": "abc"}, headers=HX)
    assert hx.status_code == 400 and memory.profile_defaults(db=con)["profile_budget"] == 4_000_000


def test_positions_save_show_and_clear(env):
    client, con = env
    r = client.post("/preferences", data={"kind": "profile_positions", "positions": ["Left-Back", "Centre-Back"]},
                    follow_redirects=False)  # fmt: skip
    assert r.status_code == 303
    assert memory.profile_defaults(db=con)["profile_positions"] == ["Centre-Back", "Left-Back"]
    q = client.get("/club").text
    assert '<input type="checkbox" name="positions" value="Left-Back" checked>' in q
    assert '<input type="checkbox" name="positions" value="Goalkeeper" >' in q
    assert "Positions needed: Centre-Back, Left-Back" in q
    assert post(client, kind="profile_positions").status_code == 303  # nothing ticked clears
    assert "profile_positions" not in memory.profile_defaults(db=con)


def test_positions_refuse_an_unknown_one(env):
    client, con = env
    r = client.post("/preferences", data={"kind": "profile_positions", "positions": ["Sweeper"]}, follow_redirects=False)
    assert r.status_code == 400 and "Sweeper is not a position" in (field_error(r.text, "cp-pos-err") or "")
    assert "profile_positions" not in memory.profile_defaults(db=con)


def test_non_eu_saves_shows_refuses_and_clears(env):
    client, con = env
    assert post(client, kind="profile_non_eu", value="2").status_code == 303
    q = client.get("/club").text
    assert 'id="pf-noneu"' in q and "Non-EU places left: 2" in q and 'aria-label="About: Non-EU places left"' in q
    r = post(client, kind="profile_non_eu", value="11")
    assert r.status_code == 400 and "0 to 10" in (field_error(r.text, "pf-noneu-err") or "")
    assert memory.profile_defaults(db=con)["profile_non_eu"] == 2
    assert post(client, kind="profile_non_eu", value="").status_code == 303
    assert "profile_non_eu" not in memory.profile_defaults(db=con)


def test_squad_places_only_with_a_real_club(env):
    client, con = env
    assert 'id="pf-squad"' not in client.get("/club").text  # not offered without a real club
    r = post(client, kind="profile_squad_places", value="3")
    assert r.status_code == 400 and "club from the list" in r.text
    assert post(client, kind="club", value=str(BETIS)).status_code == 303
    q = client.get("/club").text
    assert 'id="pf-squad"' in q and 'aria-label="About: Free squad places"' in q
    assert post(client, kind="profile_squad_places", value="3").status_code == 303
    assert "Free squad places: 3" in client.get("/club").text
    r = post(client, kind="profile_squad_places", value="26")
    assert r.status_code == 400 and "0 to 25" in (field_error(r.text, "pf-squad-err") or "")
    assert memory.profile_defaults(db=con)["profile_squad_places"] == 3
    assert post(client, kind="profile_squad_places", value="").status_code == 303
    assert "profile_squad_places" not in memory.profile_defaults(db=con)


# ---------------------------------------------------------------- the typed club


def test_typed_club_shows_in_the_club_line(env):
    client, con = env
    assert post(client, kind="own_club", name="Atletico Barrio", league="ES1").status_code == 303
    q = client.get("/club").text
    assert 'Every question is read with: "Our club, Atletico Barrio, plays in LaLiga (ES1)".' in q
    assert 'value="Atletico Barrio"' in q and "Club: Atletico Barrio (typed), LaLiga (ES1)" in q
    assert "the squad places rule stays off for it" in q
    assert 'id="pf-squad"' not in q
    assert memory.club_profile(db=con).get("club_id") is None


def test_typed_club_refused_without_a_name_or_league(env):
    client, con = env
    r = post(client, kind="own_club", name="   ", league="ES1")
    assert r.status_code == 400 and "type your club's name" in (field_error(r.text, "own-err") or "")
    r = post(client, kind="own_club", name="x" * 61, league="ES1")
    assert r.status_code == 400 and "keep it to 60" in (field_error(r.text, "own-err") or "")
    r = post(client, kind="own_club", name="Atletico Barrio", league="")
    assert r.status_code == 400 and "choose the league" in (field_error(r.text, "own-err") or "")
    assert memory.club_profile(db=con) is None


def test_typed_club_name_is_escaped(env):
    client, con = env
    name = "<script>alert(1)</script>"
    assert post(client, kind="own_club", name=name, league="ES1").status_code == 303
    q = client.get("/club").text
    assert "<script>alert(1)</script>" not in q
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in q
    r = post(client, kind="own_club", name=name + "x" * 60, league="ES1")  # a refused draft is escaped too
    assert r.status_code == 400 and "<script>alert(1)</script>" not in r.text


def test_switching_typed_and_real_club(env):
    client, con = env
    post(client, kind="own_club", name="Atletico Barrio", league="ES1")
    post(client, kind="club", value=str(BETIS))
    prof = memory.club_profile(db=con)
    assert prof["club_id"] == BETIS and "own_club_name" not in prof
    q = client.get("/club").text
    assert 'id="own-name" name="name" type="text"' in q and "Atletico Barrio" not in q
    post(client, kind="own_club", name="Atletico Barrio", league="ES1")
    prof = memory.club_profile(db=con)
    assert prof.get("club_id") is None and prof["own_club_name"] == "Atletico Barrio"


def test_existing_club_errors_still_refuse(env):
    client, con = env
    bad = post(client, kind="club", value="abc")
    assert bad.status_code == 400 and "numeric" in bad.text
    assert post(client, kind="club_league", value="XX9").status_code == 400
    assert memory.club_profile(db=con) is None


def test_applied_profile_line_can_be_removed_from_the_answer(env):
    """The "from memory" chip under an answer posts its line to /preferences/remove (partials/result.html)."""
    client, con = env
    post(client, kind="club", value=str(BETIS))
    post(client, kind="profile_budget", value="3")
    post(client, kind="profile_non_eu", value="1")
    post(client, kind="profile_squad_places", value="2")
    client.post("/preferences", data={"kind": "profile_positions", "positions": ["Left-Back", "Right-Back"]},
                follow_redirects=False)  # fmt: skip
    assert memory.profile_defaults(db=con)["profile_positions"] == ["Left-Back", "Right-Back"]
    for note, kind in (("Budget EUR 3.00M from your club profile.", "profile_budget"),
                       ("Non-EU places 1 from your club profile.", "profile_non_eu"),
                       ("Free squad places 2 from your club profile.", "profile_squad_places"),
                       ("Positions Left-Back, Right-Back from your club profile.", "profile_positions")):  # fmt: skip
        r = client.post("/preferences/remove", data={"note": note}, headers=HX)
        assert r.status_code == 200
        assert kind not in memory.profile_defaults(db=con)


def test_a_kind_with_no_field_keeps_the_plain_400(env):
    client, con = env
    r = post(client, kind="age_max", value="7")
    assert r.status_code == 400 and "outside 15 to 45" in r.text and "Club profile" not in r.text


def test_a_stale_profile_line_does_not_remove_the_new_default(env):
    """An old answer says "Budget EUR 3.00M"; the default is now 5M. Its chip must not remove the 5M default."""
    client, con = env
    post(client, kind="profile_budget", value="5")
    r = client.post("/preferences/remove", data={"note": "Budget EUR 3.00M from your club profile."}, headers=HX)
    assert r.status_code == 404
    assert memory.profile_defaults(db=con)["profile_budget"] == 5_000_000
    r = client.post("/preferences/remove", data={"note": "Budget EUR 5.00M from your club profile."}, headers=HX)
    assert r.status_code == 200 and "profile_budget" not in memory.profile_defaults(db=con)


def test_a_league_error_marks_the_league_select(env):
    client, _ = env
    r = post(client, kind="own_club", name="Atletico Barrio", league="")
    assert r.status_code == 400
    assert re.search(r'<select class="input" id="own-league"[^>]*aria-invalid="true" aria-describedby="own-err"', r.text)
    assert not re.search(r'id="own-name"[^>]*aria-invalid', r.text)
    r = post(client, kind="own_club", name="   ", league="ES1")
    assert re.search(r'id="own-name"[^>]*aria-invalid="true"', r.text)
    assert not re.search(r'id="own-league"[^>]*aria-invalid', r.text)
