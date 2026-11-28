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
    keep |= set(cases[cases["to_club_name"].str.contains("Betis", na=False) & (cases["as_of"] == "2018-07-01")]["key"])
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
    raw = json.loads((settings.reports_dir / "backtest.json").read_text(encoding="utf-8"))
    h = raw["headline"]["sign_one"]
    assert f'+{round(h["agent"]["growth"] * 100)}%' in _text(html)
    assert f'+{round(h["actual"]["growth"] * 100)}%' in _text(html)
    assert raw["panel"]["comparison"]["method"] in html_lib.unescape(html)
    assert "—" not in html  # no em dashes on the page


def test_page_states_the_rule_and_the_limits(client):
    t = _text(client.get("/replay").text)
    assert "most expensive priced real signing" in t
    assert "Affordable is not the same as available" in t
    assert "whether his club would sell is not modelled" in t
    assert st.LEAK_TEST in t


def test_default_story_is_the_first_featured(client, featured):
    html = client.get("/replay").text
    assert f'data-key="{featured[0]["key"]}"' in html


def test_story_by_key(client, featured):
    mbappe = next(f for f in featured if f["year"] == 2018)
    r = client.get("/replay", params={"story": mbappe["key"]})
    assert r.status_code == 200
    t = _text(r.text)
    assert "Kylian Mbappé" in t and "Harry Kane" in t and "Paris Saint-Germain" in t
    assert "EUR 180.00M" in t  # the real fee, beside the proxied budget
    m = re.search(r'<script type="application/json" id="storyData">(.*?)</script>', r.text, re.S)
    data = json.loads(m.group(1))
    assert data["as_of"] == "2018-07-01"
    assert data["club"]["name"] == "Kylian Mbappé" and data["agent"]["after"]


def test_same_player_story_says_so(client, featured):
    f = next(f for f in featured if f["year"] == 2019)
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


@pytest.fixture(scope="module")
def odd(tmp_path_factory):
    """A slice holding one empty_pool row and one row computed on another data version."""
    tmp = tmp_path_factory.mktemp("replay-odd")
    shutil.copy(settings.reports_dir / "backtest.json", tmp / "backtest.json")
    raw = pd.read_parquet(settings.reports_dir / st.CASES_NAME)
    sign = raw[(raw["problem_type"] == "sign_one") & raw["player_id"].notna()]
    empty = sign[sign["status"] == "empty_pool"].head(1)
    other = sign[sign["status"] == "optimal"].sample(1, random_state=9).copy()
    other["data_version"] = "2000-01-01-old"
    pd.concat([empty, other]).to_parquet(tmp / st.CASES_NAME)
    db = tmp_path_factory.mktemp("replay-odd-db") / "app.db"
    app = create_app(db, backtest_path=tmp / "backtest.json", warm=False, scheduler=False)
    with client_for(app) as c:
        yield c, st.story_key(empty.iloc[0]), st.story_key(other.iloc[0])


def test_featured_rule_says_priced(client):
    html = html_lib.unescape(client.get("/replay").text)
    assert "most expensive priced real signing" in _text(html)
    assert "Priced means the player had a market value before 1 July" in html  # the "?" text


def test_no_pick_is_worded_per_status(odd):
    c, empty_key, _ = odd
    r = c.get(f"/replay?story={empty_key}")
    assert r.status_code == 200
    text = _text(r.text)
    assert "No pick" in text and "in the as-of pool fitted this budget" in text
    assert "The solver stopped with status" not in text


def test_data_version_mismatch_shows_a_note(odd, client, featured):
    c, _, other_key = odd
    text = _text(c.get(f"/replay?story={other_key}").text)
    assert "This case was computed on data 2000-01-01-old" in text
    assert "uv run tda backtest" in text
    assert "This case was computed on data" not in _text(client.get(f"/replay?story={featured[2]['key']}").text)


def test_snapshot_open_error_shows_a_plain_message(client, monkeypatch):
    import backend.data.duck as duck

    def boom(*a, **k):
        raise FileNotFoundError("no snapshot")

    monkeypatch.setattr(duck, "open_duck", boom)
    r = client.get("/replay")
    assert r.status_code == 200
    text = _text(r.text)
    assert "This replay cannot be drawn right now" in text and "uv run tda fetch" in text
    assert "Six summers, one rule" in text  # the rest of the page still renders


def test_snapshot_read_error_shows_a_plain_message(client, monkeypatch):
    import duckdb

    def boom(*a, **k):
        raise duckdb.IOException("read failed")

    monkeypatch.setattr(st, "story", boom)
    r = client.get("/replay")
    assert r.status_code == 200
    assert "This replay cannot be drawn right now" in _text(r.text)


def test_story_without_a_fee_says_none_was_recorded(tmp_path):
    """A movers question with no fee row (NaN) or a free transfer (0) shows no fee, not NaN, 0 or "real fee paid".

    The real-signing citation follows how the move was found: a transfers row, or a first league appearance."""
    shutil.copy(settings.reports_dir / "backtest.json", tmp_path / "backtest.json")
    raw = pd.read_parquet(settings.reports_dir / st.CASES_NAME)
    rows = raw[(raw["problem_type"] == "sign_one") & (raw["status"] == "optimal")].sample(2, random_state=3).copy()
    rows["fee_check"] = [float("nan"), 0.0]
    # the first is a move found by a first league appearance only, the second a free transfer with a row
    rows["has_transfer_row"] = [False, True]
    rows["detected_by"] = ["appearance", "transfer_row"]
    rows.to_parquet(tmp_path / st.CASES_NAME)
    keys = [st.story_key(r) for r in rows[["as_of", "player_id", "to_club_id"]].to_dict("records")]
    app = create_app(tmp_path / "app.db", backtest_path=tmp_path / "backtest.json", warm=False, scheduler=False)
    with client_for(app) as c:
        for key in keys:
            t = _text(c.get("/replay", params={"story": key}).text)
            assert "no fee recorded (free, loan or undisclosed)" in t
            assert "Real fee paid" not in t and "nan" not in t.lower().split() and "EUR 0" not in t
        appearance, free = (html_lib.unescape(c.get("/replay", params={"story": k}).text) for k in keys)
        club = rows.iloc[0]["to_club_name"]
        assert f"first league appearance for {club} on" in appearance and "appearances table" in appearance
        assert "fee paid" not in appearance and "transfers row:" not in appearance
        name = rows.iloc[0]["name"]
        assert f"{name} first played for them on" in _text(appearance) and "The club signed" not in _text(appearance)
        assert "The club signed" in _text(free)
        assert "No fee was recorded for this move" in appearance and "The fee the club really paid" not in appearance
        assert "transfers row:" in free and "no fee recorded (backend/backtest/windows.py" in free and "fee paid" not in free
        name = rows.iloc[0]["name"]
        t = _text(c.get("/replay", params={"player": name, "part": "results"}).text)
        assert "no fee recorded (free, loan or undisclosed)" in t


# ---------------------------------------------------------------- the card pair (wave 2 restyle)


def _pair(html: str) -> str:
    return html.split('<div class="rp-pair', 1)[1].split('<p class="rp-honest">', 1)[0]


def test_story_shows_a_card_pair_with_both_players_photos(client, featured, monkeypatch):
    """The two players sit on a card pair, each with photo_view's picture (or initials) and a credit that names its
    real source: never "None"."""
    from backend.data.photos import api_football_ids

    mbappe = next(f for f in featured if f["year"] == 2018)
    head = api_football_ids.ApiImage("player", 342229, 278, "name")
    monkeypatch.setattr(api_football_ids, "headshot_for", lambda pid: head if int(pid) == 342229 else None)
    html = client.get("/replay", params={"story": mbappe["key"]}).text
    pair = _pair(html)
    assert pair.count('<section class="rp-card ') == 2 and "rp-shirt" not in html
    assert pair.count('class="ph-pt rp-ph"') == 2  # a picture slot on each card, initials under any image
    assert not re.search(r"\bNone\b", _text(pair))
    assert 'id="rpClubH"' in pair and 'id="rpAgentH"' in pair


def test_page_sheets_load_in_the_page_blocks(client):
    html = client.get("/replay").text
    head = html.split("</head>", 1)[0]
    assert "/replay.css" in head  # page_css block, not inside <main>
    assert "/js/replay.js" not in html.split("<main", 1)[1]
