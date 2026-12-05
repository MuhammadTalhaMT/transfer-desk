"""The public demo's seed (`demo/demo_state.db`, built by scripts/build_demo_db.py) and the Ask page it opens on.

Two parts:
- The Ask page as the demo serves it: the "Try one" chips come from backend/api/context.py EXAMPLE_QUESTIONS, and
  the note under a pick sends people to an injury record only when injuries are shown (not in public mode).
- The tracked seed's shape: Brighton & Hove Albion's profile (club 1237, Premier League, default budget EUR 20M, no
  non-EU places), the clock at 2022-07-01, four asked questions explained, one approved and sent and one rejected
  shortlist, and the Serie A striker watch replayed at +30 days with its proposal waiting in Approvals. The
  privacy scan and the `tda serve --demo` checks live in tests/api/test_agentfix_pages.py.

Data, models and templates are real; the offline reader answers (both keys are removed). No test calls an API.
"""

from __future__ import annotations

import html
import importlib.util
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.context import EXAMPLE_QUESTIONS
from backend.store import repo

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "demo" / "demo_state.db"
ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
AS_OF = date(2022, 7, 1)
BRIGHTON, PREMIER_LEAGUE, DEFAULT_BUDGET = 1237, "GB1", 20_000_000
LOCAL_NOTE = "shows his injury record"
PUBLIC_NOTE = "Ask the selling club for the contract terms and his medical history."


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


def _build_script():
    spec = importlib.util.spec_from_file_location("build_demo_db", ROOT / "scripts" / "build_demo_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_refuses_settings_that_change_what_it_records():
    b = _build_script()
    assert b.env_problems({"ANTHROPIC_API_KEY": "x", "TDA_PUBLIC": "0", "TDA_PARSER": "llm"}) == []
    for env, word in [({"API_FOOTBALL_KEY": "k"}, "API_FOOTBALL_KEY"), ({"TDA_DAILY_CAP_USD": "1.00"}, "TDA_DAILY_CAP_USD"),
                      ({"TDA_PARSER": "Offline"}, "TDA_PARSER"), ({"TDA_PUBLIC": "1"}, "TDA_PUBLIC")]:  # fmt: skip
        (line,) = b.env_problems(env)
        assert word in line, env


# ---------------------------------------------------------------- the Ask page the demo opens on


@pytest.fixture(scope="module")
def panel(tmp_path_factory):
    """One app on a temporary store set up as the seed is: clock 2022-07-01, Brighton, default budget EUR 20M."""
    from backend.api import progress

    tmp = tmp_path_factory.mktemp("demo-page")
    app = create_app(tmp / "app.db", outbox_dir=tmp / "outbox", warm=False, scheduler=False)
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        mp.delenv("API_FOOTBALL_KEY", raising=False)
        mp.delenv("TDA_PUBLIC", raising=False)
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            assert client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
            for kind, value in (("club", str(BRIGHTON)), (repo.PROFILE_BUDGET, "20")):
                assert client.post("/preferences", data={"kind": kind, "value": value}, headers=HX).status_code == 200
            progress.jobs_for(app).mode = "inline"  # the job runs inside POST /ask; the first poll gets the answer
            yield client


def _ask(client: TestClient, query: str) -> tuple[str, int]:
    """Ask as the page does (HTMX job, then its poll). Returns the answer partial and its run id."""
    r = client.post("/ask", data={"query": query}, headers=HX)
    assert r.status_code == 200, r.text[:400]
    job = r.headers.get("X-Job-Id")
    assert job, r.text[:400]
    r = client.get(f"/ask/job/{job}", headers=HX)
    m = re.search(r"[?&]run_id=(\d+)", r.headers.get("HX-Push-Url") or "")
    assert r.status_code == 200 and m, r.text[:400]
    return r.text, int(m.group(1))


@pytest.mark.parametrize("public", [False, True])
def test_empty_ask_lists_every_example_chip(panel, monkeypatch, public):
    if public:
        monkeypatch.setenv("TDA_PUBLIC", "1")
    page = panel.get("/").text
    assert page.count('class="try-ex"') == len(EXAMPLE_QUESTIONS) == 4
    for q, kind, _ in EXAMPLE_QUESTIONS:
        assert f'data-ask="{html.escape(q)}"' in page and html.escape(kind) in page, q


@pytest.mark.parametrize("public", [False, True])
def test_pick_note_names_the_injury_record_only_where_injuries_show(panel, monkeypatch, public):
    """The answer partial (HTMX) and the full Ask page of the same run: locally the note links the player report
    for his injury record; in public mode the player page has no injury section, so the note does not claim one."""
    if public:
        monkeypatch.setenv("TDA_PUBLIC", "1")
    partial, run_id = _ask(panel, EXAMPLE_QUESTIONS[0][0])
    full = panel.get(f"/?run_id={run_id}").text
    for page in (partial, full):
        assert "Not weighed in the pick: wages, contract length, release clause and injury history." in page
        if public:
            assert "injury record" not in page and PUBLIC_NOTE in page
        else:
            assert LOCAL_NOTE in page and PUBLIC_NOTE not in page


# ---------------------------------------------------------------- the tracked seed


@pytest.fixture(scope="module")
def seed():
    con = sqlite3.connect(f"file:{SEED}?mode=ro&immutable=1", uri=True)
    con.row_factory = sqlite3.Row
    yield con
    con.close()


def _prefs(con, kind: str) -> list:
    return [json.loads(r["value_json"]) for r in
            con.execute("select value_json from preferences where kind = ? and active = 1 order by id", (kind,))]


def _source(con, spec_id) -> str:
    row = con.execute("select json_extract(json, '$.source_text') from specs where id = ?", (spec_id,)).fetchone()
    return row[0] if row else ""


def test_seed_profile_is_brighton_with_a_20m_budget_and_no_non_eu_places(seed):
    (club,) = _prefs(seed, repo.CLUB_PROFILE)
    assert (club["club_id"], club["league_id"]) == (BRIGHTON, PREMIER_LEAGUE)
    assert _prefs(seed, repo.PROFILE_BUDGET) == [DEFAULT_BUDGET]
    assert _prefs(seed, repo.PROFILE_NON_EU) == []
    capped = seed.execute("select count(*) from specs where json_extract(json, '$.constraints.max_non_eu') is not null")
    assert capped.fetchone()[0] == 0


def test_seed_clock_is_back_at_1_july_2022(seed):
    (value,) = seed.execute("select value from meta where key = 'sim_clock'").fetchone()
    assert value == AS_OF.isoformat()


def test_seed_holds_the_four_asked_questions_finished_and_explained(seed):
    b = _build_script()
    assert {r["status"] for r in seed.execute("select status from runs")} == {"ok"}
    asked = seed.execute("select id, spec_id from runs where trigger = 'user' order by id").fetchall()
    assert [_source(seed, r["spec_id"]) for r in asked] == [b.LEFT_BACK, b.SQUAD_FILL, b.SAKA, b.STRIKER]
    for r in asked:
        (check,) = seed.execute("select json_extract(json, '$.explanation_check') from solutions where spec_id = ? "
                                "order by id desc limit 1", (r["spec_id"],)).fetchone()  # fmt: skip
        assert check == "passed", r["id"]


def test_seed_asks_were_read_and_explained_by_claude(seed):
    """The seed shows what the agent does with a key: each asked run is billed and names a Claude model, never the
    offline reader (a keyless or capped build would still export, with every cost at 0). The README's cost per run
    is read from these rows."""
    rows = seed.execute("select id, model, cost_usd from runs where trigger = 'user' order by id").fetchall()
    assert len(rows) == 4
    for r in rows:
        models = set((r["model"] or "").split(","))
        assert r["cost_usd"] > 0 and models and "offline-rules" not in models and all(m.startswith("claude") for m in models), dict(r)


def test_seed_has_no_explanation_left_for_a_visitor_to_pay_for(seed):
    """A re-solve whose answer changed stores its explanation as pending, written when someone opens it. The build
    explains each one, so the first visitor of the day does not spend the key on it."""
    checks = {r[0] for r in seed.execute("select json_extract(json, '$.explanation_check') from solutions")}
    assert checks and checks <= {"passed", "skipped"}, checks


def test_seed_queue_has_one_sent_and_one_rejected_shortlist(seed):
    by = dict(seed.execute("select status, count(*) from proposals group by status").fetchall())
    assert by.get("sent") == 1 and by.get("rejected") == 1, by
    (rejected,) = seed.execute("select id from proposals where status = 'rejected'").fetchone()
    assert any(v.get("proposal_id") == rejected for v in _prefs(seed, "exclude_player"))


def test_seed_replayed_the_striker_watch_and_its_proposal_waits(seed):
    b = _build_script()
    watches = {r["id"]: _source(seed, r["spec_id"]) for r in seed.execute("select id, spec_id from watches where active = 1")}
    striker = [wid for wid, text in watches.items() if text == b.STRIKER]
    assert len(striker) == 1 and len(watches) == 2, watches
    waiting = [r for r in seed.execute("select p.id, p.payload_json, r.trigger from proposals p join runs r on r.id = p.run_id "
                                       "where p.status = 'pending'")
               if json.loads(r["payload_json"]).get("watch_id") == striker[0]]  # fmt: skip
    assert waiting and {r["trigger"] for r in waiting} == {"event"}, waiting
