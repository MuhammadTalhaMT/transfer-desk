"""GET /replay: the replay page over the backtest's sign_one rows (backend/api/replay.py, replay.html).

The app points at a temporary reports folder holding a copy of reports/backtest.json and a real slice of
reports/backtest_cases.parquet (each window's featured row plus a few others), so a rerun backtest never
changes what these tests see.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import shutil

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.backtest import stories as st
from backend.config import settings

ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}


def client_for(app) -> TestClient:
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("replay")
    shutil.copy(settings.reports_dir / "backtest.json", tmp / "backtest.json")
    raw = pd.read_parquet(settings.reports_dir / st.CASES_NAME)
    cases = st.load_cases(settings.reports_dir / st.CASES_NAME)
    keep = {f["key"] for f in st.featured(cases)}
    keep |= set(cases[(cases["to_club_name"] == "Real Betis") & (cases["as_of"] == "2018-07-01")]["key"])
    keep |= set(cases[cases["status"] == "optimal"].sample(20, random_state=1)["key"])
    keys = [st.story_key(r) if r["problem_type"] == "sign_one" and pd.notna(r["player_id"]) else None
            for r in raw[["problem_type", "as_of", "player_id", "to_club_id"]].to_dict("records")]  # fmt: skip
    raw[[k in keep for k in keys]].to_parquet(tmp / st.CASES_NAME)
    return tmp


@pytest.fixture(scope="module")
def client(reports, tmp_path_factory):
    db = tmp_path_factory.mktemp("replay-db") / "app.db"
    app = create_app(db, backtest_path=reports / "backtest.json", warm=False, scheduler=False)
    with client_for(app) as c:
        yield c


@pytest.fixture(scope="module")
def featured(reports):
    return st.featured(st.load_cases(reports / st.CASES_NAME))


def _text(html: str) -> str:
    return html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)))


def test_page_renders_featured_and_headline(client, featured):
    r = client.get("/replay")
    assert r.status_code == 200
    html = r.text
    assert "Replay a real transfer" in html
    for f in featured:
        assert f'story={f["key"]}' in html
    assert "Kylian Mbappé" in html and "Jack Grealish" in html
    raw = json.loads((settings.reports_dir / "backtest.json").read_text())
    h = raw["headline"]["sign_one"]
    assert f'+{round(h["agent"]["growth"] * 100)}%' in _text(html)
    assert f'+{round(h["actual"]["growth"] * 100)}%' in _text(html)
    assert raw["panel"]["comparison"]["method"] in html_lib.unescape(html)
    assert "—" not in html  # no em dashes on the page


def test_page_states_the_rule_and_the_limits(client):
    t = _text(client.get("/replay").text)
    assert "most expensive real signing" in t
    assert "Affordable is not the same as available" in t
    assert "whether his club would sell is not modelled" in t
    assert st.LEAK_TEST in t


def test_default_story_is_the_first_featured(client, featured):
    html = client.get("/replay").text
    assert f'data-key="{featured[0]["key"]}"' in html


def test_story_by_key(client, featured):
    werner = next(f for f in featured if f["year"] == 2020)
    r = client.get("/replay", params={"story": werner["key"]})
    assert r.status_code == 200
    t = _text(r.text)
    assert "Timo Werner" in t and "Lautaro Martínez" in t and "Chelsea" in t
    assert "EUR 53.00M" in t  # the real fee, beside the proxied budget
    m = re.search(r'<script type="application/json" id="storyData">(.*?)</script>', r.text, re.S)
    data = json.loads(m.group(1))
    assert data["as_of"] == "2020-07-01"
    assert data["club"]["name"] == "Timo Werner" and data["agent"]["after"]


def test_same_player_story_says_so(client, featured):
    f = next(f for f in featured if f["year"] == 2018)
    t = _text(client.get("/replay", params={"story": f["key"]}).text)
    assert "picked the same player" in t


def test_unknown_story_is_a_404_page(client):
    r = client.get("/replay", params={"story": "2018-07-01-1-1"})
    assert r.status_code == 404
    assert "No replay for that link" in _text(r.text)
    r = client.get("/replay", params={"story": "nonsense"})
    assert r.status_code == 404


def test_search_results(client):
    r = client.get("/replay", params={"club": "betis", "window": 2018, "part": "results"}, headers=HX)
    assert r.status_code == 200
    t = _text(r.text)
    assert "William Carvalho" in t and "Rodri" in t
    assert 'id="results"' in r.text


def test_search_no_match(client):
    t = _text(client.get("/replay", params={"player": "zzzz", "part": "results"}).text)
    assert "No answered question matches" in t


def test_missing_cases_file_is_an_empty_state(tmp_path):
    shutil.copy(settings.reports_dir / "backtest.json", tmp_path / "backtest.json")
    app = create_app(tmp_path / "app.db", backtest_path=tmp_path / "backtest.json", warm=False, scheduler=False)
    with client_for(app) as c:
        r = c.get("/replay")
    assert r.status_code == 200
    assert "uv run tda backtest" in _text(r.text)
