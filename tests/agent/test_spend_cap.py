"""The daily Claude spend cap (backend/agent/spend_cap.py): today's spend summed from `runs` in UTC, a call margin
that trips the cap before the last call could cross it, and the offline reader taking over every call site once it
trips. Each test runs on a temporary SQLite database created from backend/store/schema.sql. No test calls the
Anthropic API: the follow-up test sets a placeholder key so the cap, not the missing key, is what sends the answer
to the offline reader, and makes `llm._client` fail the test if anything asks for a client.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent import followup as fu
from backend.agent import llm, offline_parse
from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.agent.spend_cap import CALL_MARGIN_USD, cap_reached, cap_usd, spent_today_usd
from backend.api.app import create_app
from backend.config import settings
from backend.store import repo
from backend.store.db import connect

SCHEMA = Path(__file__).resolve().parents[2] / "backend" / "store" / "schema.sql"
CAP_COPY = "Today's AI budget is used up, so answers use the built-in reader until midnight UTC."
NOON = datetime(2026, 12, 6, 12, tzinfo=UTC)
KEYED = {"ANTHROPIC_API_KEY": "placeholder"}


def _db(tmp_path: Path) -> Path:
    p = tmp_path / "state.db"
    con = sqlite3.connect(p)
    con.executescript(SCHEMA.read_text())
    con.close()
    return p


def _run(p: Path, *, cost: float = 0.0, model: str | None = "claude-opus-5-5", at: str = "2026-12-06 09:00:00",
         input_tokens: int = 0, output_tokens: int = 0) -> None:  # fmt: skip
    con = sqlite3.connect(p)
    con.execute("INSERT INTO runs (trigger, model, input_tokens, output_tokens, cost_usd, status, created_at) "
                "VALUES ('user', ?, ?, ?, ?, 'ok', ?)", (model, input_tokens, output_tokens, cost, at))  # fmt: skip
    con.commit()
    con.close()


def test_no_cap_env_never_reached(tmp_path):
    p = _db(tmp_path)
    for _ in range(5):
        _run(p, cost=10.0)
    assert spent_today_usd(p, now=NOON) == pytest.approx(50.0)
    assert cap_usd(KEYED) is None
    assert cap_reached(KEYED, now=NOON, db_path=p) is False


def test_sum_counts_only_today_utc(tmp_path):
    p = _db(tmp_path)
    _run(p, cost=0.30, at="2026-12-05 23:59:59")
    _run(p, cost=0.10, at="2026-12-06 00:00:01")
    _run(p, cost=0.50, at="2026-12-07 00:00:00")  # tomorrow, should the clock ever run behind a row
    assert spent_today_usd(p, now=NOON) == pytest.approx(0.10)


def test_margin_trips_before_cap(tmp_path):
    env = KEYED | {"TDA_DAILY_CAP_USD": "1.00"}
    assert CALL_MARGIN_USD == 0.20
    (tmp_path / "over").mkdir()
    (tmp_path / "under").mkdir()
    over, under = _db(tmp_path / "over"), _db(tmp_path / "under")
    _run(over, cost=0.81)
    _run(under, cost=0.79)
    assert cap_reached(env, now=NOON, db_path=over) is True
    assert cap_reached(env, now=NOON, db_path=under) is False


def test_unpriced_model_counts(tmp_path):
    p = _db(tmp_path)
    _run(p, model="claude-unknown-9", cost=0.0, input_tokens=100_000, output_tokens=20_000)
    top_in = max(r["input"] for r in settings.prices.values())
    top_out = max(r["output"] for r in settings.prices.values())
    spent = spent_today_usd(p, now=NOON)
    assert spent > 0
    assert spent == pytest.approx((100_000 * top_in + 20_000 * top_out) / 1_000_000)


def test_mixed_models_with_one_unpriced_reprice_the_whole_run(tmp_path):
    p = _db(tmp_path)
    _run(p, model="claude-haiku-5-5,claude-unknown-9", cost=0.001, input_tokens=1_000_000)
    assert spent_today_usd(p, now=NOON) == pytest.approx(max(r["input"] for r in settings.prices.values()))


def test_offline_rows_cost_nothing(tmp_path):
    p = _db(tmp_path)
    _run(p, cost=0.25)
    _run(p, model="offline-rules", cost=0.0)
    _run(p, model=None, cost=0.0)  # a run that failed before any call
    assert spent_today_usd(p, now=NOON) == pytest.approx(0.25)


def test_missing_db_or_table_counts_as_zero(tmp_path):
    assert spent_today_usd(tmp_path / "nope.db", now=NOON) == 0.0
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    assert spent_today_usd(empty, now=NOON) == 0.0


def test_reads_the_app_db_without_writing_to_it(tmp_path):
    """The store opens in WAL mode; the cap reads that file read-only and never creates one."""
    p = tmp_path / "app.db"
    con = connect(p)
    repo.update_run(con, repo.insert_run(con, "user"), cost_usd=0.40, model="claude-opus-5-5", status="ok")
    con.close()
    assert spent_today_usd(p) == pytest.approx(0.40)
    assert not (tmp_path / "other.db").exists()
    spent_today_usd(tmp_path / "other.db")
    assert not (tmp_path / "other.db").exists()


def test_db_path_defaults_to_tda_state_db(tmp_path, monkeypatch):
    p = _db(tmp_path)
    _run(p, cost=0.90)
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    assert spent_today_usd(now=NOON) == pytest.approx(0.90)
    assert cap_reached(KEYED | {"TDA_DAILY_CAP_USD": "1.00"}, now=NOON) is True


@pytest.mark.parametrize(("raw", "cap"), [(None, None), ("", None), ("  ", None), ("2.5", 2.5), ("0", 0.0)])
def test_cap_usd_reads_the_mapping(raw, cap):
    env = {} if raw is None else {"TDA_DAILY_CAP_USD": raw}
    assert cap_usd(env) == cap


def test_unreadable_cap_value_fails_closed(tmp_path):
    """A typo in the cap must not lift it on a public deployment."""
    p = _db(tmp_path)
    assert cap_usd({"TDA_DAILY_CAP_USD": "ten dollars"}) == 0.0
    assert cap_reached(KEYED | {"TDA_DAILY_CAP_USD": "ten dollars"}, now=NOON, db_path=p) is True


def test_use_offline_reports_cap(tmp_path, monkeypatch):
    p = _db(tmp_path)
    _run(p, cost=0.90, at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"))
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    env = KEYED | {"TDA_DAILY_CAP_USD": "1.00"}
    assert offline_parse.use_offline(env) is True
    assert offline_parse.reason(env) == "cap"
    assert offline_parse.default_parse(env) is offline_parse.parse_offline
    assert offline_parse.default_explain(env) is offline_parse.explain_offline
    assert offline_parse.reason({"TDA_DAILY_CAP_USD": "1.00"}) == "no_key"
    assert offline_parse.reason(env | {"TDA_PARSER": "offline"}) == "forced"
    assert offline_parse.use_offline(KEYED | {"TDA_DAILY_CAP_USD": "5.00"}) is False


# ---------------------------------------------------------------- the follow-up route after the cap

AS_OF = date(2022, 7, 1)
QUERY = "We need a left back under 3M EUR who fits LaLiga"
MODEL = "claude-opus-5-5"
HX = {"HX-Request": "true"}
ORIGIN = "http://localhost"
REPORT = Path(__file__).resolve().parents[1] / "api" / "fixtures" / "backtest.json"


def _fake_parse(text, as_of, mem):
    spec = Spec(problem_type="sign_one", as_of=as_of, source_text=QUERY,
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")],
                                        target_league="ES1"))  # fmt: skip
    return spec, Usage(MODEL, input_tokens=10, output_tokens=5)


def _fake_explain(spec, payload):
    return "Explained.", Usage(MODEL, input_tokens=10, output_tokens=5)


@pytest.fixture(scope="module")
def answered(tmp_path_factory):
    """One app on a temporary store, clock at 2022-07-01, with one question answered (parse and explain faked)."""
    from backend.api import progress

    tmp = tmp_path_factory.mktemp("cap-api")
    db_path = tmp / "app.db"
    app = create_app(db_path, parse=_fake_parse, explain=_fake_explain, outbox_dir=tmp / "outbox",
                     backtest_path=REPORT, warm=False, scheduler=False)  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        mp.delenv("TDA_DAILY_CAP_USD", raising=False)
        mp.setenv("TDA_NO_SCHEDULER", "1")
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            client.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX)
            progress.jobs_for(app).mode = "inline"
            r = client.post("/ask", data={"query": QUERY}, headers=HX)
            m = re.search(r'hx-get="(/ask/job/[^"]+)"', r.text)
            client.get(m.group(1), headers=HX)
            con = connect(db_path)
            run = repo.list_runs(con)[0]
            yield {"client": client, "con": con, "run": run, "db_path": db_path}
            con.close()


def test_followup_after_cap_uses_offline_router(answered, monkeypatch):
    """`followup.make_client` stays None, the production default: an injected `make_client` is always called and
    always takes the Claude path (`answer_followup`, and `chat._followup_page` reads it as online), so it cannot
    witness the cap. `llm._client`, the factory `answer_followup` uses for a real client, fails the test instead."""
    client, con, run, db_path = answered["client"], answered["con"], answered["run"], answered["db_path"]
    spent = spent_today_usd(db_path)
    repo.update_run(con, repo.insert_run(con, "user"), cost_usd=max(0.0, 1.00 - spent), model=MODEL, status="ok")
    assert spent_today_usd(db_path) == pytest.approx(1.00)

    def no_client(*a, **k):
        pytest.fail("a Claude client was requested after the daily cap was reached")

    monkeypatch.setattr(fu, "make_client", None)  # the production default: the route decides, nothing injected
    monkeypatch.setattr(llm, "_client", no_client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder-not-a-key")  # so the cap, not a missing key, decides
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "1.00")
    monkeypatch.setenv("TDA_STATE_DB", str(db_path))
    monkeypatch.delenv("TDA_PARSER", raising=False)
    assert offline_parse.reason() == "cap"

    r = client.post(f"/runs/{run.id}/followup", data={"question": "why not the runner-up?"}, headers=HX)
    assert r.status_code == 200
    assert repo.list_followups(con, run.id)[-1].reader == "offline"
    assert CAP_COPY in r.text
    assert "No Claude key is set" not in r.text and "Set ANTHROPIC_API_KEY" not in r.text
    assert "Billed" not in r.text


def _cap_env(monkeypatch, db_path, con) -> None:
    """Today's spend at the 1.00 USD cap, a placeholder key, and no client can be built."""
    spent = spent_today_usd(db_path)
    if spent < 1.00:
        repo.update_run(con, repo.insert_run(con, "user"), cost_usd=1.00 - spent, model=MODEL, status="ok")
    monkeypatch.setattr(fu, "make_client", None)
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a Claude client was requested after the cap"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder-not-a-key")
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "1.00")
    monkeypatch.setenv("TDA_STATE_DB", str(db_path))
    monkeypatch.delenv("TDA_PARSER", raising=False)


def test_unhandled_followup_after_cap_says_when_claude_returns(answered, monkeypatch):
    con, run = answered["con"], answered["run"]
    _cap_env(monkeypatch, answered["db_path"], con)
    res = fu.answer_followup(run.id, "tell me something interesting", db=con)
    assert res.reader == "offline" and res.answer == fu.OFFLINE_HANDLES_CAP
    assert res.answer.endswith("Ask again after midnight UTC for other questions.")
    assert "ANTHROPIC_API_KEY" not in res.answer


def test_unhandled_followup_without_a_key_keeps_its_wording(answered, monkeypatch):
    con, run = answered["con"], answered["run"]
    monkeypatch.setattr(fu, "make_client", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    res = fu.answer_followup(run.id, "tell me something interesting", db=con)
    assert res.reader == "offline" and res.answer == fu.OFFLINE_HANDLES
    assert fu.OFFLINE_HANDLES.endswith("(what kept a player out). Set ANTHROPIC_API_KEY for other questions.")


@pytest.mark.parametrize(("why", "shown", "hidden"), [
    ("cap", CAP_COPY, "ANTHROPIC_API_KEY"),
    ("no_key", "Read by the offline reader (pattern matching, no Claude key set). It understands fewer phrasings; "
               "set ANTHROPIC_API_KEY for the full reader.", CAP_COPY),
    ("forced", "TDA_PARSER=offline is set", CAP_COPY),
])
def test_reader_note_under_the_answer_names_the_cap(answered, why, shown, hidden):
    from backend.api import context as cx

    ctx = cx.ask_context(answered["con"], answered["run"].id) | {"reader": "offline", "reader_reason": why}
    html = answered["client"].app.state.templates.get_template("partials/result.html").render(**ctx)
    note = re.search(r'<p class="reader-note[^>]*>(.*?)</p>', html, re.S)
    assert note and shown in note.group(1) and hidden not in note.group(1)


def test_unreadable_cap_warns_once(monkeypatch, caplog):
    from backend.agent import spend_cap

    monkeypatch.setattr(spend_cap, "_warned", set())
    with caplog.at_level("WARNING", logger="backend.agent.spend_cap"):
        for _ in range(3):
            assert cap_usd({"TDA_DAILY_CAP_USD": "1,50"}) == 0.0
    assert len([r for r in caplog.records if "TDA_DAILY_CAP_USD" in r.getMessage()]) == 1


def test_chat_column_on_the_ask_page_names_the_cap(answered):
    """On the Ask answer result.html includes the chat column with only the explanation keys (no followup_*)."""
    tpl = answered["client"].app.state.templates.get_template("partials/followup.html")
    html = tpl.render(run_id=answered["run"].id, explain_offline_now=True, explain_offline_reason="cap")
    assert CAP_COPY in html
    assert "No Claude key is set" not in html and "ANTHROPIC_API_KEY" not in html


@pytest.mark.parametrize("ctx", [
    {"explanation": "Figures.", "explained_by": "offline", "explained_by_reason": "cap"},  # written
    {"explanation_check": "pending", "explain_offline_now": True, "explain_offline_reason": "cap"},  # pending
    {"explanation_check": "failed", "explanation_requested": False, "explain_offline_now": True,
     "explain_offline_reason": "cap"},  # offered on a re-solve
])
def test_explanation_card_names_the_cap(answered, ctx):
    tpl = answered["client"].app.state.templates.get_template("partials/explain.html")
    html = tpl.render(run_id=answered["run"].id, **ctx)
    assert CAP_COPY in html
    assert "no Claude key set" not in html and "No Claude key is set" not in html and "ANTHROPIC_API_KEY" not in html
