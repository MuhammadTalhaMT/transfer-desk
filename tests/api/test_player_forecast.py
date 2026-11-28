"""Player report additions: the value forecast fan from a stored run (backend/api/profile.py `forecast_view`) and the
photo credit, which names its real source and never prints "None".

The forecast tests ask the PDF question once (tests/api/routes_common.py `env`, clock 2022-07-01, LLM faked, data,
models and solver real) and open the pick's report with `?run_id=`.
"""

from __future__ import annotations

import math
import re
from datetime import date

import pytest

from backend.api import context as cx
from backend.api import profile
from backend.data.photos import api_football_ids
from backend.store import repo

from tests.api.routes_common import env, no_key  # noqa: F401  (pytest fixtures)

AS_OF = date(2022, 7, 1)
ALBA = 69751


def _sol(env):
    run = env["run"]
    srow = repo.latest_solution_for_spec(env["con"], run.spec_id)
    return cx.solution_view(srow.solution, (srow.payload.get("view") or {}).get("players"))


def _money(n: float) -> str:
    """macros.html `money`: EUR 14.00M, EUR 850k."""
    return f"EUR {n / 1e6:.2f}M" if abs(n) >= 1e6 else f"EUR {n / 1e3:.0f}k"


def _head(html: str) -> str:
    return html.split('<header class="pf-head', 1)[1].split("</header>", 1)[0]


def _fan(html: str) -> str:
    return html.split('id="pfForecast"', 1)[1].split("</section>", 1)[0]


# ---------------------------------------------------------------- the view


def test_forecast_matches_the_pick_card(env):
    run, sol = env["run"], _sol(env)
    pick = sol["picks"][0]
    f = profile.forecast_view(env["con"], run.id, pick["player_id"], AS_OF)
    assert f["shown"] and f["role"] == "pick" and f["run_id"] == run.id
    assert f["q50"] == pytest.approx(pick["ev_eur"])
    assert f["q10"] == pytest.approx(pick["value_lo"]) and f["q90"] == pytest.approx(pick["value_hi"])
    assert f["now"] == pytest.approx(pick["ev_eur"] / math.exp(pick["growth_q50"]))
    assert f["q10"] <= f["q50"] <= f["q90"]
    assert f["horizon_months"] == cx.rigor_horizon_months()
    spec = repo.get_spec(env["con"], run.spec_id)
    assert f["run_as_of"] == spec.as_of


def test_forecast_says_why_when_it_cannot_draw(env):
    run = env["run"]
    assert profile.forecast_view(env["con"], None, ALBA, AS_OF) is None
    assert profile.forecast_view(env["con"], 987654, ALBA, AS_OF) is None
    ids = {p["player_id"] for p in _sol(env)["picks"]} | {p["player_id"] for p in _sol(env).get("top_alternatives") or []}
    other = ALBA if ALBA not in ids else 1
    f = profile.forecast_view(env["con"], run.id, other, AS_OF)
    assert f["shown"] is False and f["reason"] == "not_in_run" and f["reason_text"]
    # a page clock before the run's date cannot show a forecast made after it
    f = profile.forecast_view(env["con"], run.id, _sol(env)["picks"][0]["player_id"], date(2021, 7, 1))
    assert f["shown"] is False and f["reason"] == "after_clock"


# ---------------------------------------------------------------- the page


def test_pick_report_draws_the_fan_with_its_sources(env):
    run, pick = env["run"], _sol(env)["picks"][0]
    html = env["client"].get(f"/players/{pick['player_id']}?run_id={run.id}").text
    fan = _fan(html)
    assert "Value forecast" in html and 'class="pf-fan"' in fan
    for k in ("value_lo", "ev_eur", "value_hi"):
        assert _money(pick[k]) in fan, k  # the same three values as the pick card
    assert f"R-{run.id:04d}" in fan and 'class="uncited"' not in fan
    assert chr(0x2014) not in html.split("<main", 1)[1]  # no em dashes


def test_report_without_run_id_has_no_fan(env):
    pick = _sol(env)["picks"][0]
    html = env["client"].get(f"/players/{pick['player_id']}").text
    assert 'id="pfForecast"' not in html


# ---------------------------------------------------------------- photo credit


def _credit(html: str) -> str:
    h = _head(html)
    return h.split("<figcaption>", 1)[1].split("</figcaption>", 1)[0] if "<figcaption>" in h else ""


def test_api_football_photo_credit_names_the_provider(env, monkeypatch):
    head = api_football_ids.ApiImage("player", ALBA, 128, "name")
    monkeypatch.setattr(api_football_ids, "headshot_for", lambda pid: head)
    cap = _credit(env["client"].get(f"/players/{ALBA}").text)
    assert cap == "Photo: API-Football."
    assert "None" not in cap


@pytest.mark.parametrize("pid", [ALBA, 19896, 8733, 410, 170468, 125031])
def test_no_profile_prints_none_in_the_photo_credit(env, pid):
    cap = _credit(env["client"].get(f"/players/{pid}").text)
    assert not re.search(r"\bNone\b", cap), cap


def test_no_photo_shows_a_reason_not_none(env, monkeypatch):
    from backend.data import photos

    monkeypatch.setattr(api_football_ids, "headshot_for", lambda pid: None)
    monkeypatch.setattr(photos, "photo_for", lambda pid, as_of: None)
    cap = _credit(env["client"].get(f"/players/{ALBA}").text)
    assert cap.startswith("No photo: ") and "None" not in cap
