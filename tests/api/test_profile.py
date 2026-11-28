"""The player profile, GET /players/{player_id} (backend/api/profile.py, frontend/templates/player.html).

Data, clock and templates are real. No test reaches API-Football: API_FOOTBALL_KEY is removed for every test, and
the tests that set a fake key replace `api_football._http_get` and point the cache at a temporary folder.
"""

from __future__ import annotations

import json
import re
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api import profile
from backend.api.app import create_app
from backend.data import api_football
from backend.data.citation import Citation
from backend.tools import registry

ALBA = 69751  # Jordi Alba: valuations, appearances and EA rows on both sides of 2022-07-01
ALBA_DOB = date(1989, 3, 21)
AS_OF = date(2022, 7, 1)
ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
FAKE_KEY = "fake-key-for-tests-0000"


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    """Any API-Football request a test did not fake fails the test; the cache is a temporary folder."""

    def refuse(url, params, key):
        raise AssertionError(f"unexpected API-Football request to {url}")

    monkeypatch.setattr(api_football, "_http_get", refuse)
    monkeypatch.setattr(api_football, "CACHE_DIR", tmp_path / "api_football")


def _client(tmp_path_factory, clock: date | None):
    tmp = tmp_path_factory.mktemp("profile")
    app = create_app(tmp / "app.db", outbox_dir=tmp / "outbox", warm=False, scheduler=False)
    client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    if clock is not None:
        r = client.post("/clock", data={"date": clock.isoformat(), "action": "set"}, headers=HX)
        assert r.status_code == 200
    return client


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("API_FOOTBALL_KEY", raising=False)
        with _client(tmp_path_factory, None) as c:
            yield c


@pytest.fixture(scope="module")
def clocked(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("API_FOOTBALL_KEY", raising=False)
        with _client(tmp_path_factory, AS_OF) as c:
            yield c


def _first_seen_after(on: date) -> int:
    """A player whose first valuation and first appearance are both on or after `on` (so unknown before it)."""
    cur = registry.duck()
    try:
        row = cur.execute(
            """with f as (select player_id, min(d) as d from (select player_id, date as d from player_valuations
                          union all select player_id, date from appearances) group by player_id)
               select player_id from f where d >= $on order by player_id limit 1""",
            {"on": on},
        ).fetchone()
    finally:
        cur.close()
    assert row is not None
    return int(row[0])


# ---------------------------------------------------------------- renders without a key, 404s, as-of dating


def test_page_renders_without_an_api_key(live):
    r = live.get(f"/players/{ALBA}")
    assert r.status_code == 200, r.text[:500]
    html = r.text
    assert "Jordi Alba" in html and "<html" in html
    for heading in ("Market value", "By season", "Club path", "His last 12 months", "Injuries", "EA ratings",
                    "Plays like", "API-Football"):  # fmt: skip
        assert heading in html, heading
    assert "Not connected" in html  # the API-Football block, and the page still renders in full
    assert 'class="uncited"' not in html  # every figure carries a source mark
    assert 'class="vc-svg vc-w"' in html and 'class="rd"' in html  # value chart and EA radar drawn
    # the default clock is after EA's last edition: the ratings say which edition they are
    assert "EA&#39;s file ends with the edition of 26 Sep 2022" in html
    assert "\u2014" not in html.split("<main", 1)[-1]  # no em dash in the page body


def test_unknown_player_is_a_404(live, clocked):
    assert live.get("/players/999999999").status_code == 404
    later = _first_seen_after(date(2023, 1, 1))
    assert live.get(f"/players/{later}").status_code == 200
    r = clocked.get(f"/players/{later}")  # not known on 2022-07-01: the page never reveals him early
    assert r.status_code == 404
    assert "before 2022-07-01" in r.text


def _dates(obj, path=""):
    """Every date in a context, with where it sits; a Citation's own as_of and the page's as_of are the clock."""
    if isinstance(obj, Citation):
        return
    if isinstance(obj, date):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("as_of",):
                continue
            yield from _dates(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from _dates(v, f"{path}[{i}]")


def test_no_row_is_dated_on_or_after_the_clock():
    cur = registry.duck()
    try:
        # not vacuous: Alba has valuations and appearances on and after the clock
        after = {t: cur.execute(f"select count(*) from {t} where player_id = $p and date >= $d",
                                {"p": ALBA, "d": AS_OF}).fetchone()[0]
                 for t in ("player_valuations", "appearances")}  # fmt: skip
        assert after["player_valuations"] > 0 and after["appearances"] > 0, after
        ctx = profile.profile_context(cur, ALBA, AS_OF)
    finally:
        cur.close()
    found = list(_dates(ctx))
    assert len(found) > 20  # valuations, seasons, club path and the EA edition at least
    late = [(p, d) for p, d in found if d >= AS_OF]
    assert late == []
    assert ctx["value"]["rows"] and max(r["date"] for r in ctx["value"]["rows"]) < AS_OF
    assert ctx["seasons"] and max(s["last_date"] for s in ctx["seasons"]) < AS_OF
    assert ctx["ea"]["matched"] and ctx["ea"]["edition"] < AS_OF and ctx["ea"]["stale_note"] is None
    assert ctx["seasons"][0]["so_far"] is False  # 2021/22 ended on 30 June 2022, the day before the clock
    assert len(ctx["similar"]["rows"]) == profile.N_SIMILAR


def test_page_at_the_clock_renders(clocked):
    r = clocked.get(f"/players/{ALBA}")
    assert r.status_code == 200, r.text[:500]
    assert "As of 1 Jul 2022" in r.text and 'class="uncited"' not in r.text
    assert '<a href="/">Ask a question</a>' in r.text  # no run id: nothing to go back to
    assert "Back to the answer" not in clocked.get(f"/players/{ALBA}?run_id=987654").text  # unknown run


_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
         "November", "December"]  # fmt: skip


def _page_dates(html: str) -> list[tuple[str, date]]:
    """Every date printed in the profile body: text, help leaves and citation rows (their keys name row dates). Only
    each citation's "Data" row is removed: the snapshot id (2026-06-12-...) and an API fetch date are provenance."""
    body = html.split('<article class="pf"', 1)[1].split("</article>", 1)[0]
    body = re.sub(r'<span class="cite-k">Data</span> <span class="cite-v">[^<]*</span>', "", body)
    found = []
    for m in re.finditer(r"\b(\d{1,2}) (" + "|".join(_SHORT) + r") (\d{4})\b", body):
        found.append((m.group(0), date(int(m.group(3)), _SHORT.index(m.group(2)) + 1, int(m.group(1)))))
    for m in re.finditer(r"\b(" + "|".join(_LONG) + r") (\d{4})\b", body):
        found.append((m.group(0), date(int(m.group(2)), _LONG.index(m.group(1)) + 1, 1)))
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", body):
        found.append((m.group(0), date(int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    return found


# One player per template branch at the 2022-07-01 clock, found in the snapshot when this test was written.
BRANCHES = {
    ALBA: "full page",
    19896: "goalkeeper: six goalkeeping attributes on the radar",
    8733: "EA match ambiguous",
    410: "injuries not tracked (cohort under the coverage floor)",
    170468: "appearances but no valuation before the clock",
    125031: "a valuation but no appearance before the clock",
}


@pytest.mark.parametrize("pid", list(BRANCHES), ids=list(BRANCHES.values()))
def test_every_branch_renders_cited_and_nothing_after_the_clock(clocked, pid):
    r = clocked.get(f"/players/{pid}")
    assert r.status_code == 200, r.text[:500]
    html = r.text
    assert 'class="uncited"' not in html and "\u2014" not in html.split("<main", 1)[-1]
    found = _page_dates(html)
    assert found, "no date found: the scan reads nothing"
    late = [(s, d) for s, d in found if d > AS_OF]  # "before 1 Jul 2022" prints the clock itself
    assert late == []
    expect = {19896: "goalkeeping attributes", 8733: "More than one EA player", 410: "Not tracked",
              170468: "No valuation of", 125031: "No appearance of", ALBA: "Plays like"}[pid]  # fmt: skip
    assert expect in html
    assert "26 Sep 2022" not in html  # the EA file's last edition is after this clock: never named


@pytest.mark.parametrize("status", ["no_match", "error", "ok"])
def test_api_football_states_render(clocked, monkeypatch, status):
    cit = [Citation(table="api_football", key="GET /players/profiles?search=Alba", as_of=AS_OF,
                    data_version="API-Football, fetched 2026-11-26", url=api_football.DOCS_URL,
                    licence=api_football.LICENCE)]  # fmt: skip
    rec = {"status": status, "message": {"no_match": "Searched API-Football: 2 profiles match.",
                                         "error": "API-Football answered HTTP 500. The rest of the page does not use it.",
                                         "ok": None}[status],
           "api_id": 7 if status == "ok" else None, "api_name": "J. Alba" if status == "ok" else None,
           "transfers": [], "sidelined": [], "citations": cit if status != "error" else []}  # fmt: skip
    monkeypatch.setattr(api_football, "player_record", lambda *a, **k: rec)
    r = clocked.get(f"/players/{ALBA}")
    assert r.status_code == 200 and 'class="uncited"' not in r.text
    if status == "ok":
        assert "Matched to J. Alba" in r.text and "None dated before" in r.text and "None starting before" in r.text
    else:
        assert rec["message"] in r.text


# ---------------------------------------------------------------- API-Football, faked


def _fake_api(calls: list):
    profiles = {"response": [
        {"player": {"id": 101, "name": "J. Alba", "birth": {"date": ALBA_DOB.isoformat()}}},
        {"player": {"id": 102, "name": "Another Alba", "birth": {"date": "1995-01-01"}}},
    ]}  # fmt: skip
    transfers = {"response": [{"player": {"id": 101}, "transfers": [
        {"date": "2012-06-28", "type": "€ 14M", "teams": {"in": {"name": "Barcelona"}, "out": {"name": "Valencia"}}},
        {"date": "2023-07-15", "type": "Free", "teams": {"in": {"name": "Inter Miami"}, "out": {"name": "Barcelona"}}},
        {"date": "not a date", "type": "Loan", "teams": {"in": {"name": "X"}, "out": {"name": "Y"}}},
    ]}]}  # fmt: skip
    sidelined = {"response": [
        {"type": "Hamstring Injury", "start": "2021-10-01", "end": "2021-10-20"},
        {"type": "Calf Injury", "start": "2022-06-20", "end": "2022-07-20"},
        {"type": "Knee Injury", "start": "2023-02-01", "end": "2023-03-01"},
    ]}  # fmt: skip
    answers = {"/players/profiles": profiles, "/transfers": transfers, "/sidelined": sidelined}

    def fake(url, params, key):
        calls.append((url, dict(params), key))
        return answers[url.removeprefix(api_football.BASE_URL)]

    return fake


def test_api_football_filters_to_the_clock_and_never_leaks_the_key(monkeypatch, tmp_path, clocked):
    calls: list = []
    monkeypatch.setenv("API_FOOTBALL_KEY", FAKE_KEY)
    monkeypatch.setattr(api_football, "_http_get", _fake_api(calls))
    cache = tmp_path / "api_football"
    monkeypatch.setattr(api_football, "CACHE_DIR", cache)

    rec = api_football.player_record("Jordi Alba", ALBA_DOB, AS_OF)
    assert rec["status"] == "ok" and rec["api_id"] == 101
    assert [c[1] for c in calls] == [{"search": "Alba"}, {"player": 101}, {"player": 101}]
    assert all(FAKE_KEY not in c[0] and FAKE_KEY not in json.dumps(c[1]) for c in calls)  # header only
    assert [t["date"] for t in rec["transfers"]] == [date(2012, 6, 28)]  # 2023 and the undated one dropped
    sd = rec["sidelined"]
    assert [s["start"] for s in sd] == [date(2022, 6, 20), date(2021, 10, 1)]  # the 2023 spell dropped
    assert sd[0]["open"] is True and sd[0]["end"] is None  # ends after the clock: shown open, end hidden
    assert sd[1]["end"] == date(2021, 10, 20)
    assert all(c.as_of == AS_OF and c.url == api_football.DOCS_URL for c in rec["citations"])

    # cached: a second read makes no request
    n = len(calls)
    api_football.player_record("Jordi Alba", ALBA_DOB, AS_OF)
    assert len(calls) == n
    files = list(cache.glob("*.json"))
    assert len(files) == 3 and all(FAKE_KEY not in f.read_text(encoding="utf-8") for f in files)

    r = clocked.get(f"/players/{ALBA}")
    assert r.status_code == 200
    html = r.text
    assert FAKE_KEY not in html
    assert "Matched to J. Alba" in html and "Valencia to Barcelona" in html and "Inter Miami" not in html
    assert "Calf Injury" in html and "open on 1 Jul 2022" in html and "Knee Injury" not in html
    assert "Not connected" not in html


def test_api_football_without_a_key_makes_no_request():
    rec = api_football.player_record("Jordi Alba", ALBA_DOB, AS_OF)  # no_network fails on any request
    assert rec["status"] == "not_connected" and rec["transfers"] == [] and rec["citations"] == []


def test_api_football_errors_are_a_sentence_without_the_key(monkeypatch):
    monkeypatch.setenv("API_FOOTBALL_KEY", FAKE_KEY)

    def down(url, params, key):
        raise httpx.ConnectError(f"cannot reach {url} with {key}")

    monkeypatch.setattr(api_football, "_http_get", down)
    rec = api_football.player_record("Jordi Alba", ALBA_DOB, AS_OF)
    assert rec["status"] == "error" and FAKE_KEY not in rec["message"]
    assert rec["message"].startswith("the request to API-Football failed (ConnectError)")
    # remembered for ERROR_TTL_MINUTES: the next view makes no request and waits for nothing
    files = list(api_football.CACHE_DIR.glob("*.error.json"))
    assert len(files) == 1 and FAKE_KEY not in files[0].read_text(encoding="utf-8")
    assert not [f for f in api_football.CACHE_DIR.glob("*.json") if not f.name.endswith(".error.json")]
    monkeypatch.setattr(api_football, "_http_get", lambda url, params, key: pytest.fail("retried within the TTL"))
    again = api_football.player_record("Jordi Alba", ALBA_DOB, AS_OF)
    assert again["status"] == "error" and again["message"] == rec["message"]

    def refused(url, params, key):
        return {"errors": {"token": "Error/Missing application key"}, "response": []}

    monkeypatch.setattr(api_football, "ERROR_TTL_MINUTES", 0)  # the remembered failure has expired
    monkeypatch.setattr(api_football, "_http_get", refused)
    rec = api_football.player_record("Jordi Alba", ALBA_DOB, AS_OF)
    assert rec["status"] == "error" and "refused" in rec["message"] and FAKE_KEY not in rec["message"]


def test_api_football_needs_one_birth_date_match(monkeypatch):
    monkeypatch.setenv("API_FOOTBALL_KEY", FAKE_KEY)
    monkeypatch.setattr(api_football, "_http_get", lambda url, params, key: {"response": [
        {"player": {"id": 1, "name": "A", "birth": {"date": "1989-03-21"}}},
        {"player": {"id": 2, "name": "B", "birth": {"date": "1989-03-21"}}},
    ]})  # fmt: skip
    rec = api_football.player_record("Jordi Alba", ALBA_DOB, AS_OF)
    assert rec["status"] == "no_match" and "2 profiles have the birth date" in rec["message"]
