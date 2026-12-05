"""The daily Claude spend cap (backend/agent/spend_cap.py).

Every Claude request reserves its worst case in `spend_ledger` before it is sent and is settled after; today's spend
is the ledger total dated today (UTC), in-flight rows at their reservation. Up front, the offline reader takes over
every call site once today's spend is within the call margin of the cap; a reservation refused after that check
falls back (parse, explain) or ends the follow-up with the cap line.

Each test runs on a temporary SQLite database created from backend/store/schema.sql. No test calls the Anthropic
API: the clients are fakes wrapped by `spend_cap.capped`, and tests that need "a key is set" use a placeholder key
with `llm._client` patched, so no real client can be built.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.agent import followup as fu
from backend.agent import llm, offline_parse, orchestrator, spend_cap
from backend.agent.cost import Usage, cost_usd
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.agent.spend_cap import CapReached, cap_reached, cap_usd, spent_today_usd
from backend.api.app import create_app
from backend.config import settings
from backend.store import repo
from backend.store.db import connect
from tests.agent.test_llm import _rate_limited, _timeout

SCHEMA = Path(__file__).resolve().parents[2] / "backend" / "store" / "schema.sql"
CAP_COPY = "Today's AI budget is used up, so answers use the built-in reader until midnight UTC."
NOON = datetime(2026, 12, 6, 12, tzinfo=UTC)
KEYED = {"ANTHROPIC_API_KEY": "placeholder"}
MODEL = "claude-opus-5-5"


@pytest.fixture(autouse=True)
def _fresh_cap_state(monkeypatch):
    """No cap unless a test sets one."""
    monkeypatch.delenv("TDA_DAILY_CAP_USD", raising=False)


def _db(tmp_path: Path, name: str = "state.db") -> Path:
    p = tmp_path / name
    con = sqlite3.connect(p)
    con.executescript(SCHEMA.read_text())
    con.close()
    return p


def _now_text() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _ledger(p: Path, *, reserved: float, actual: float | None = None, at: str = "2026-12-06 09:00:00",
            kind: str = "parse") -> None:  # fmt: skip
    con = sqlite3.connect(p)
    con.execute("INSERT INTO spend_ledger (at, kind, model, reserved_usd, actual_usd) VALUES (?, ?, ?, ?, ?)",
                (at, kind, MODEL, reserved, actual))  # fmt: skip
    con.commit()
    con.close()


def _ledger_rows(p: Path) -> list[tuple]:
    con = sqlite3.connect(p)
    try:
        return con.execute("SELECT at, kind, model, reserved_usd, actual_usd FROM spend_ledger ORDER BY id").fetchall()
    finally:
        con.close()


def _usage(i: int = 100, o: int = 20) -> SimpleNamespace:
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=0, cache_creation_input_tokens=0)


class _Fake:
    """A stand-in Anthropic client: `messages.create` runs `fn(**kw)`; `with_options` hands back itself."""

    def __init__(self, fn):
        self.fn, self.calls = fn, 0
        self.messages = self

    def create(self, **kw):
        self.calls += 1
        return self.fn(**kw)

    def with_options(self, **kw):
        return self


def _reply(text: str = "Done.", i: int = 100, o: int = 20):
    return lambda **kw: SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn",
                                        usage=_usage(i, o), stop_details=None)  # fmt: skip


# ---------------------------------------------------------------- today's spend and the up-front check


def test_no_cap_env_never_reached(tmp_path):
    p = _db(tmp_path)
    for _ in range(5):
        _ledger(p, reserved=10.0, actual=10.0)
    assert spent_today_usd(p, now=NOON) == pytest.approx(50.0)
    assert cap_usd(KEYED) is None
    assert cap_reached(KEYED, now=NOON, db_path=p) is False


def test_sum_counts_only_today_utc(tmp_path):
    p = _db(tmp_path)
    _ledger(p, reserved=0.30, actual=0.30, at="2026-12-05 23:59:59")
    _ledger(p, reserved=0.10, actual=0.10, at="2026-12-06 00:00:01")
    _ledger(p, reserved=0.50, actual=0.50, at="2026-12-07 00:00:00")  # tomorrow, should the clock ever run behind
    assert spent_today_usd(p, now=NOON) == pytest.approx(0.10)


def test_in_flight_counts_its_reservation_and_settled_its_actual(tmp_path):
    p = _db(tmp_path)
    _ledger(p, reserved=0.40)  # in flight
    _ledger(p, reserved=0.40, actual=0.05)  # settled
    assert spent_today_usd(p, now=NOON) == pytest.approx(0.45)


def test_the_largest_call_trips_before_cap(tmp_path):
    """Was a fixed 0.20 margin, then the room a parse needs (0.18); now the room the largest request of any kind
    needs (largest_call_usd: an explanation, USD 0.22 at Opus prices), so every surface switches together."""
    env = KEYED | {"TDA_DAILY_CAP_USD": "1.00"}
    over, under = _db(tmp_path, "over.db"), _db(tmp_path, "under.db")
    _ledger(over, reserved=0.79, actual=0.79)
    _ledger(under, reserved=0.77, actual=0.77)
    assert cap_reached(env, now=NOON, db_path=over) is True
    assert cap_reached(env, now=NOON, db_path=under) is False


def test_missing_db_or_table_counts_as_zero(tmp_path):
    assert spent_today_usd(tmp_path / "nope.db", now=NOON) == 0.0
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    assert spent_today_usd(empty, now=NOON) == 0.0
    assert not (tmp_path / "nope.db").exists()  # read-only: a missing file is never created


def test_db_path_defaults_to_tda_state_db(tmp_path, monkeypatch):
    p = _db(tmp_path)
    _ledger(p, reserved=0.90, actual=0.90)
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


def test_unreadable_cap_warns_once(monkeypatch, caplog):
    monkeypatch.setattr(spend_cap, "_warned", set())
    with caplog.at_level("WARNING", logger="backend.agent.spend_cap"):
        for _ in range(3):
            assert cap_usd({"TDA_DAILY_CAP_USD": "1,50"}) == 0.0
    assert len([r for r in caplog.records if "TDA_DAILY_CAP_USD" in r.getMessage()]) == 1


def test_use_offline_reports_cap(tmp_path, monkeypatch):
    p = _db(tmp_path)
    _ledger(p, reserved=0.90, actual=0.90, at=_now_text())
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    env = KEYED | {"TDA_DAILY_CAP_USD": "1.00"}
    assert offline_parse.use_offline(env) is True
    assert offline_parse.reason(env) == "cap"
    assert offline_parse.default_parse(env) is offline_parse.parse_offline
    assert offline_parse.default_explain(env) is offline_parse.explain_offline
    assert offline_parse.reason({"TDA_DAILY_CAP_USD": "1.00"}) == "no_key"
    assert offline_parse.reason(env | {"TDA_PARSER": "offline"}) == "forced"
    assert offline_parse.use_offline(KEYED | {"TDA_DAILY_CAP_USD": "5.00"}) is False


# ---------------------------------------------------------------- reserve and settle around each request


def test_no_cap_env_writes_no_ledger_rows(tmp_path, monkeypatch):
    p = _db(tmp_path)
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    fake = _Fake(_reply())
    client = spend_cap.capped(fake, "parse")
    resp = client.with_options(max_retries=0).messages.create(model=MODEL, max_tokens=16000, messages=[])
    assert resp.stop_reason == "end_turn" and fake.calls == 1
    assert spend_cap.reserve(MODEL, 16000, kind="parse", db_path=p) is None
    assert _ledger_rows(p) == []


def test_a_request_is_reserved_then_settled_at_its_priced_usage(tmp_path, monkeypatch):
    p = _db(tmp_path)
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "5.00")
    seen: list[float] = []

    def during(**kw):
        seen.append(spent_today_usd(p))  # the reservation is on the ledger while the request is in flight
        return _reply(i=1000, o=200)(**kw)

    spend_cap.capped(_Fake(during), "explain").messages.create(model=MODEL, max_tokens=16000, messages=[])
    reserved = spend_cap.reservation_usd(MODEL, 16000)
    assert seen == [pytest.approx(reserved)]
    assert reserved == pytest.approx((16000 * settings.prices[MODEL]["output"]
                                      + spend_cap.INPUT_ALLOWANCE_TOKENS * settings.prices[MODEL]["cache_write"]) / 1e6)
    (row,) = _ledger_rows(p)
    assert row[1:4] == ("explain", MODEL, pytest.approx(reserved))
    assert row[4] == pytest.approx(cost_usd(Usage(MODEL, input_tokens=1000, output_tokens=200)))


def test_unpriced_model_counts(tmp_path, monkeypatch):
    """The orchestrator stores an unpriced model's run at cost 0; the ledger prices it at the dearest rates."""
    p = _db(tmp_path)
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "50.00")
    spend_cap.capped(_Fake(_reply(i=100_000, o=20_000))).messages.create(model="claude-unknown-9", max_tokens=100,
                                                                        messages=[])  # fmt: skip
    top_in = max(r["input"] for r in settings.prices.values())
    top_out = max(r["output"] for r in settings.prices.values())
    spent = spent_today_usd(p)
    assert spent > 0
    assert spent == pytest.approx((100_000 * top_in + 20_000 * top_out) / 1_000_000)


def test_a_refused_request_is_settled_at_zero_and_a_timeout_keeps_its_reservation(tmp_path, monkeypatch):
    p = _db(tmp_path)
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "5.00")
    for exc in (_rate_limited(), _timeout()):
        def boom(_exc=exc, **kw):
            raise _exc

        with pytest.raises(type(exc)):
            spend_cap.capped(_Fake(boom)).with_options(max_retries=0).messages.create(model=MODEL, max_tokens=1000,
                                                                                      messages=[])  # fmt: skip
    limited, timed_out = _ledger_rows(p)
    assert limited[4] == 0.0
    assert timed_out[4] == pytest.approx(timed_out[3])


class _FakeAnthropic:
    """Stands in for `anthropic.Anthropic`: records the `max_retries` of the client each request reached, and plays
    `script` (a response, or an exception to raise) in order. Never retries on its own, as with max_retries=0."""

    script: list = []
    reached: list[int] = []

    def __init__(self, api_key: str | None = None, max_retries: int = 2):
        self.max_retries = max_retries
        self.messages = self

    def with_options(self, **kw):
        return _FakeAnthropic(max_retries=kw.get("max_retries", self.max_retries))

    def create(self, **kw):
        _FakeAnthropic.reached.append(self.max_retries)
        item = _FakeAnthropic.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def test_parse_retries_are_the_wrappers_and_each_attempt_is_metered(tmp_path, monkeypatch):
    """The parse client used to keep the SDK's 2 internal retries, so a billed attempt that timed out and a
    successful retry shared one reservation and only the last was settled. Now the SDK never retries inside the
    wrapper (every request reaches a client with max_retries=0), and the wrapper's own retry reserves again: the
    timed-out attempt keeps its reservation and the retry is settled at its usage."""
    from tests.agent.test_llm import VOCAB, _json_resp

    p = _db(tmp_path)
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "5.00")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder-not-a-key")
    monkeypatch.setattr(llm, "Anthropic", _FakeAnthropic)
    monkeypatch.setattr(spend_cap, "_sleep", lambda s: None, raising=False)  # absent before the wrapper retried
    parsed = llm.ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                               target_league="ES1", status="ok")  # fmt: skip
    monkeypatch.setattr(_FakeAnthropic, "script", [_timeout(), _json_resp(parsed.model_dump_json())])
    monkeypatch.setattr(_FakeAnthropic, "reached", [])

    spec, usage = llm.parse_request("left back for ES1 under 3M", date(2022, 7, 1), [], vocab=VOCAB)
    assert spec.constraints.budget_eur == 3_000_000
    assert _FakeAnthropic.reached == [0, 0]
    timed_out, ok = _ledger_rows(p)
    assert timed_out[1] == ok[1] == "parse"
    assert timed_out[4] == pytest.approx(timed_out[3])  # may have been billed: the reservation stands
    assert ok[4] == pytest.approx(cost_usd(usage))


def test_retries_stop_at_the_limit_and_skip_non_transient_errors(tmp_path, monkeypatch):
    p = _db(tmp_path)
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "5.00")
    monkeypatch.setattr(spend_cap, "_sleep", lambda s: None)
    fake = _Fake(lambda **kw: (_ for _ in ()).throw(_timeout()))
    with pytest.raises(type(_timeout())):
        spend_cap.capped(fake).messages.create(model=MODEL, max_tokens=1000, messages=[])
    assert fake.calls == 1 + spend_cap.SDK_DEFAULT_RETRIES and len(_ledger_rows(p)) == 3

    def bad_request(**kw):
        import anthropic
        import httpx

        raise anthropic.BadRequestError("bad", response=httpx.Response(400, request=httpx.Request("POST", "https://x")),
                                        body=None)  # fmt: skip

    once = _Fake(bad_request)
    with pytest.raises(Exception, match="bad"):
        spend_cap.capped(once).messages.create(model=MODEL, max_tokens=1000, messages=[])
    assert once.calls == 1


def test_only_messages_create_is_reachable_through_the_wrapper():
    client = spend_cap.capped(_Fake(_reply()))
    with pytest.raises(AttributeError, match="not available on the spend-capped client"):
        client.models  # noqa: B018
    with pytest.raises(AttributeError, match="not available on the spend-capped client"):
        client.messages.count_tokens  # noqa: B018
    assert isinstance(client.with_options(timeout=5), spend_cap.CappedClient)


def _burst(p: Path, monkeypatch, *, wait: float) -> tuple[list[str], _Fake, float]:
    """Ten requests released together against a cap that fits four reservations; each sent request is in flight
    for 0.3 s and settles at a few tokens. Returns the outcomes, the fake and the highest ledger total seen."""
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    each = spend_cap.reservation_usd(MODEL, 1000)
    monkeypatch.setenv("TDA_DAILY_CAP_USD", f"{each * 4.5:.6f}")
    monkeypatch.setattr(spend_cap, "BUSY_WAIT_S", wait)
    monkeypatch.setattr(spend_cap, "BUSY_POLL_S", 0.05)
    gate = threading.Barrier(10)
    peak = [0.0]

    def call(**kw):
        peak[0] = max(peak[0], spent_today_usd(p))
        time.sleep(0.3)  # in flight while the others reserve
        return _reply(i=10, o=5)(**kw)

    fake = _Fake(call)
    outcomes: list[str] = []
    lock = threading.Lock()

    def ask():
        gate.wait()
        try:
            spend_cap.capped(fake, "parse").messages.create(model=MODEL, max_tokens=1000, messages=[])
            got = "sent"
        except spend_cap.CapBusy:
            got = "busy"
        except CapReached:
            got = "cap"
        with lock:
            outcomes.append(got)

    threads = [threading.Thread(target=ask) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return outcomes, fake, peak[0]


def test_simultaneous_requests_only_the_ones_that_fit_get_through(tmp_path, monkeypatch):
    """With no wait allowed: exactly four reach the API, the other six are busy (never the cap: nothing has been
    spent yet), and today's total never passes the cap."""
    p = _db(tmp_path)
    outcomes, fake, peak = _burst(p, monkeypatch, wait=0.0)
    cap = float(spend_cap.cap_usd())
    assert sorted(outcomes) == ["busy"] * 6 + ["sent"] * 4
    assert fake.calls == 4 and len(_ledger_rows(p)) == 4
    assert peak <= cap and spent_today_usd(p) <= cap


def test_simultaneous_requests_wait_their_turn(tmp_path, monkeypatch):
    """With the wait on, the six that did not fit wait for earlier requests to settle and then go through; the
    ledger total still never passes the cap."""
    p = _db(tmp_path)
    outcomes, fake, peak = _burst(p, monkeypatch, wait=15.0)
    cap = float(spend_cap.cap_usd())
    assert outcomes == ["sent"] * 10 and fake.calls == 10
    assert peak <= cap and spent_today_usd(p) <= cap


def test_a_cap_refusal_of_a_large_call_is_never_seen_while_the_up_front_check_is_off(tmp_path, monkeypatch):
    """Final spend 0.70 of 1.00: every request this app makes (parse 0.18, explain 0.22, follow-up step 0.18) still
    fits, so the up-front check stays off and none is refused. At 0.80 an explanation no longer fits, and the
    up-front check is already on. (It used to read the smallest call, so at 0.70 a follow-up step reserving 0.42 was
    refused as the cap while the page still said Claude.)"""
    p = _db(tmp_path)
    _ledger(p, reserved=0.70, actual=0.70, at=_now_text())
    monkeypatch.setenv("TDA_STATE_DB", str(p))
    env = KEYED | {"TDA_DAILY_CAP_USD": "1.00"}
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "1.00")
    assert offline_parse.use_offline(env) is False
    for max_tokens in (llm.PARSE_MAX_TOKENS, llm.EXPLAIN_MAX_TOKENS, fu.MAX_TOKENS):
        spend_cap.capped(_Fake(_reply(i=0, o=0))).messages.create(model=MODEL, max_tokens=max_tokens, messages=[])
    _ledger(p, reserved=0.10, actual=0.10, at=_now_text())  # 0.80 settled
    assert offline_parse.use_offline(env) is True
    with pytest.raises(CapReached, match="AI budget is used up"):
        spend_cap.capped(_Fake(_reply())).messages.create(model=MODEL, max_tokens=llm.EXPLAIN_MAX_TOKENS, messages=[])


# ---------------------------------------------------------------- busy (in-flight calls) is not the cap

BUSY_COPY = "Claude is answering other visitors right now, so the built-in reader answered this one."
CAP1 = {"TDA_DAILY_CAP_USD": "1.00"}


def _no_busy_wait(monkeypatch):
    monkeypatch.setattr(spend_cap, "BUSY_WAIT_S", 0.0)
    monkeypatch.setattr(spend_cap, "_sleep", lambda s: pytest.fail("waited although no wait was allowed"))


def test_two_calls_in_flight_make_a_third_busy_not_cap(tmp_path, monkeypatch):
    """The reviewer's reproduction: two open 16,000-token reservations (0.42 each) against a 1.00 cap. A third
    request is refused, but the day's budget is not used up: it is busy, never the cap copy, and the up-front
    check still says Claude is available. Once both settle low, a request fits again."""
    p = _db(tmp_path)
    _no_busy_wait(monkeypatch)
    a = spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    b = spend_cap.reserve(MODEL, 16000, kind="explain", env=CAP1, db_path=p)
    with pytest.raises(spend_cap.CapBusy) as ei:
        spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    assert not isinstance(ei.value, CapReached)
    assert str(ei.value) == BUSY_COPY and "budget" not in str(ei.value)
    assert cap_reached(KEYED | CAP1, db_path=p) is False
    assert len(_ledger_rows(p)) == 2  # the refused request wrote nothing
    spend_cap.settle(a, 0.03)
    spend_cap.settle(b, 0.02)
    assert cap_reached(KEYED | CAP1, db_path=p) is False
    assert spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p) is not None


def test_a_busy_request_waits_for_an_in_flight_call_to_settle(tmp_path, monkeypatch):
    """Contention waits (polling the ledger, with the process lock released) and goes through once a call settles."""
    p = _db(tmp_path)
    a = spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    b = spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    waits: list[float] = []

    def sleep(s):
        assert not spend_cap._LOCK.locked()  # never hold the process lock while waiting
        waits.append(s)
        if len(waits) == 2:
            spend_cap.settle(a, 0.04)

    monkeypatch.setattr(spend_cap, "_sleep", sleep)
    t = spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    assert t is not None and len(waits) == 2
    spend_cap.settle(b, 0.0)
    spend_cap.settle(t, 0.0)


def test_the_busy_wait_is_bounded(tmp_path, monkeypatch):
    p = _db(tmp_path)
    for _ in range(2):
        spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    clock = [1000.0]
    waits: list[float] = []

    def sleep(s):
        waits.append(s)
        clock[0] += s

    monkeypatch.setattr(spend_cap, "_sleep", sleep)
    monkeypatch.setattr(spend_cap, "_monotonic", lambda: clock[0])
    with pytest.raises(spend_cap.CapBusy):
        spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    assert spend_cap.BUSY_WAIT_S <= sum(waits) <= spend_cap.BUSY_WAIT_S + spend_cap.BUSY_POLL_S


def test_settled_spend_near_the_cap_is_the_cap_at_once(tmp_path, monkeypatch):
    """Real exhaustion: settled spend plus this reservation passes the cap. CapReached with the cap copy, no wait."""
    p = _db(tmp_path)
    _ledger(p, reserved=0.70, actual=0.70, at=_now_text())
    _no_busy_wait(monkeypatch)
    monkeypatch.setattr(spend_cap, "BUSY_WAIT_S", 15.0)  # a cap refusal must not wait even when waiting is allowed
    with pytest.raises(CapReached, match="AI budget is used up") as ei:
        spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    assert not isinstance(ei.value, spend_cap.CapBusy) and str(ei.value) == CAP_COPY


def test_a_stale_in_flight_row_counts_as_spent(tmp_path, monkeypatch):
    """A process killed mid-request leaves an unsettled row. Past the longest call it counts as spent, so the page
    says cap (true) instead of busy forever."""
    p = _db(tmp_path)
    old = (datetime.now(UTC) - timedelta(seconds=spend_cap.STALE_S + 60)).strftime("%Y-%m-%d %H:%M:%S")
    if old[:10] != _now_text()[:10]:
        pytest.skip("too close to midnight UTC for a same-day stale row")
    _ledger(p, reserved=0.84, at=old)  # in flight, never settled
    _no_busy_wait(monkeypatch)
    monkeypatch.setattr(spend_cap, "BUSY_WAIT_S", 15.0)
    with pytest.raises(CapReached):
        spend_cap.reserve(MODEL, 16000, kind="parse", env=CAP1, db_path=p)
    assert cap_reached(KEYED | CAP1, db_path=p) is True


def _request_kinds() -> dict[str, tuple[str, int]]:
    """Every kind of Claude request this app makes: (model, max_tokens)."""
    return {"parse": (settings.parse_model, llm.PARSE_MAX_TOKENS),
            "explain": (settings.explain_model, llm.EXPLAIN_MAX_TOKENS),
            "followup": (fu.followup_model(), fu.MAX_TOKENS)}  # fmt: skip


def test_the_up_front_check_reads_settled_spend_and_the_largest_call(tmp_path):
    """`cap_reached` is True once the largest request of any kind no longer fits next to settled spend; in-flight
    reservations never turn it on."""
    largest = spend_cap.largest_call_usd()
    assert largest == pytest.approx(max(spend_cap.reservation_usd(m, t) for m, t in _request_kinds().values()))
    over, under, busy = _db(tmp_path, "over.db"), _db(tmp_path, "under.db"), _db(tmp_path, "busy.db")
    _ledger(over, reserved=1.0, actual=1.0 - largest + 0.01, at=_now_text())
    _ledger(under, reserved=1.0, actual=1.0 - largest - 0.01, at=_now_text())
    _ledger(busy, reserved=0.95, at=_now_text())  # in flight
    env = KEYED | CAP1
    assert cap_reached(env, db_path=over) is True
    assert cap_reached(env, db_path=under) is False
    assert cap_reached(env, db_path=busy) is False


def test_the_largest_call_follows_each_kinds_budget_and_model(monkeypatch):
    """The figure comes from reservation_usd over every kind, not a constant: a larger follow-up budget, or a
    follow-up model priced above the explanation's, raises it."""
    assert spend_cap.largest_call_usd() == pytest.approx(spend_cap.reservation_usd(MODEL, llm.EXPLAIN_MAX_TOKENS))
    monkeypatch.setattr(fu, "MAX_TOKENS", 16000)
    assert spend_cap.largest_call_usd() == pytest.approx(0.42)
    monkeypatch.setattr(fu, "MAX_TOKENS", llm.EXPLAIN_MAX_TOKENS)
    monkeypatch.setitem(settings.prices, "pricier-test-model",
                        {"input": 8.0, "output": 40.0, "cache_read": 0.4, "cache_write": 10.0})  # fmt: skip
    monkeypatch.setenv("TDA_FOLLOWUP_MODEL", "pricier-test-model")
    assert spend_cap.largest_call_usd() == pytest.approx(0.44)


# Settled spend against a 1.00 cap. 0.65: a follow-up step (0.42 at 16,000 tokens) was refused as the cap while
# asks still went to Claude. 0.80: an explanation (0.22) was refused while the question on the page was read by
# Claude. 0.58 to 0.82: the chat column said Claude while every follow-up went to the built-in reader.
BANDS = [0.0, 0.50, 0.58, 0.65, 0.70, 0.77, 0.79, 0.80, 0.85, 0.90, 1.00]


@pytest.mark.parametrize("settled", BANDS)
def test_a_cap_refusal_of_any_request_means_the_up_front_check_says_cap(tmp_path, settled):
    """No request of any kind is refused as the cap while the up-front check says Claude, and the check says cap
    only once some request would be refused. Each kind reserves on its own, then is settled at 0 so the next kind
    sees the same ledger."""
    p = _db(tmp_path)
    if settled:
        _ledger(p, reserved=settled, actual=settled, at=_now_text())
    refused = []
    for kind, (model, max_tokens) in _request_kinds().items():
        try:
            t = spend_cap.reserve(model, max_tokens, kind=kind, env=CAP1, db_path=p)
        except CapReached:
            refused.append(kind)
        else:
            spend_cap.settle(t, 0.0)
    assert cap_reached(KEYED | CAP1, db_path=p) is bool(refused), refused


# ---------------------------------------------------------------- through the app

AS_OF = date(2022, 7, 1)
QUERY = "We need a left back under 3M EUR who fits LaLiga"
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


def _spend_to(db_path: Path, target: float) -> None:
    """Add one settled ledger row so today's spend is `target` (never lowers it)."""
    gap = target - spent_today_usd(db_path)
    if gap > 0:
        _ledger(db_path, reserved=gap, actual=gap, at=_now_text())


def _keyed_with_cap(monkeypatch, db_path: Path, client_factory) -> None:
    """A placeholder key, a 1.00 USD cap on this app's database, and `llm._client` replaced by `client_factory`."""
    monkeypatch.setattr(fu, "make_client", None)  # the production default: nothing injected
    monkeypatch.setattr(llm, "_client", client_factory)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder-not-a-key")  # so the cap, not a missing key, decides
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "1.00")
    monkeypatch.setenv("TDA_STATE_DB", str(db_path))
    monkeypatch.delenv("TDA_PARSER", raising=False)


def _no_client(*a, **k):
    pytest.fail("a Claude client was requested after the daily cap was reached")


def test_followup_after_cap_uses_offline_router(answered, monkeypatch):
    """`followup.make_client` stays None, the production default: an injected `make_client` is always called and
    always takes the Claude path (`answer_followup`, and `chat._followup_page` reads it as online), so it cannot
    witness the cap. `llm._client`, the factory `answer_followup` uses for a real client, fails the test instead."""
    client, con, run, db_path = answered["client"], answered["con"], answered["run"], answered["db_path"]
    _spend_to(db_path, 1.00)
    _keyed_with_cap(monkeypatch, db_path, _no_client)
    assert offline_parse.reason() == "cap"
    rows_before = len(_ledger_rows(db_path))

    r = client.post(f"/runs/{run.id}/followup", data={"question": "why not the runner-up?"}, headers=HX)
    assert r.status_code == 200
    assert repo.list_followups(con, run.id)[-1].reader == "offline"
    assert CAP_COPY in r.text
    assert "No Claude key is set" not in r.text and "Set ANTHROPIC_API_KEY" not in r.text
    assert "Billed" not in r.text
    assert len(_ledger_rows(db_path)) == rows_before  # the offline reader costs nothing and writes nothing


def test_unhandled_followup_after_cap_says_when_claude_returns(answered, monkeypatch):
    con, run = answered["con"], answered["run"]
    _spend_to(answered["db_path"], 1.00)
    _keyed_with_cap(monkeypatch, answered["db_path"], _no_client)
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


def test_a_cap_refusal_before_the_first_followup_request_hands_it_to_the_offline_router(tmp_path, answered,
                                                                                         monkeypatch):  # fmt: skip
    """The up-front check passed, then other visitors' spend settled before the loop's first request (a race,
    simulated by holding the check off with 0.90 settled): that request does not fit. Nothing was sent, so the
    offline router answers it, as it would once the cap is reached, and an unhandled question says when Claude is
    back. (It used to end with the cap line and no answer.)"""
    db_path = _db(tmp_path)  # a fresh ledger, so the answered app's earlier spend does not matter
    _ledger(db_path, reserved=0.90, actual=0.90, at=_now_text())
    fake = _Fake(_reply())
    _keyed_with_cap(monkeypatch, db_path, lambda: spend_cap.capped(fake))
    monkeypatch.setattr(spend_cap, "cap_reached", lambda env=None, **kw: False)  # checked before the spend settled
    monkeypatch.setattr(offline_parse, "reason", lambda env=None: "forced")  # the label must not come from here
    assert offline_parse.use_offline() is False
    res = fu.answer_followup(answered["run"].id, "is he better than the runner-up in the air?", db=answered["con"])
    assert fake.calls == 0 and res.reader == "offline" and res.model == offline_parse.OFFLINE_MODEL
    assert res.status == "ok" and res.answer == fu.OFFLINE_HANDLES_CAP
    f = repo.list_followups(answered["con"], answered["run"].id)[-1]
    assert f.status == "ok" and f.reader == "offline" and f.answer == fu.OFFLINE_HANDLES_CAP


def test_a_busy_refusal_before_the_first_followup_request_hands_it_to_the_offline_router(answered, monkeypatch):
    monkeypatch.setattr(offline_parse, "reason", lambda env=None: "forced")

    def busy(messages):
        raise spend_cap.CapBusy()

    from tests.agent.test_followup import FakeClient

    res = fu.answer_followup(answered["run"].id, "is he better than the runner-up in the air?", db=answered["con"],
                             client=FakeClient([busy]))  # fmt: skip
    assert res.reader == "offline" and res.status == "ok" and res.answer == fu.OFFLINE_HANDLES_BUSY
    assert CAP_COPY not in res.answer and "midnight" not in res.answer and "ANTHROPIC_API_KEY" not in res.answer
    handled = fu.answer_followup(answered["run"].id, "why not the runner-up?", db=answered["con"],
                                 client=FakeClient([busy]))  # fmt: skip
    assert handled.reader == "offline" and handled.status == "ok" and handled.steps and handled.steps[0].name == "why_not"
    assert repo.list_followups(answered["con"], answered["run"].id)[-1].reader == "offline"


@pytest.mark.parametrize(("exc_type", "line"), [(CapReached, CAP_COPY), (spend_cap.CapBusy, None)])
def test_a_refusal_after_the_first_followup_request_ends_with_its_own_line(answered, exc_type, line):
    """Mid-loop (a tool already ran on Claude's request) the follow-up cannot switch readers: it stops with a line
    that is true for its refusal. Busy never shows the cap copy."""
    from tests.agent.test_followup import FakeClient, block_tool, response

    def refused(messages):
        raise exc_type()

    client = FakeClient([response([block_tool("budget_curve", {})], stop="tool_use"), refused])
    res = fu.answer_followup(answered["run"].id, "how does the pick change with budget?", db=answered["con"],
                             client=client)  # fmt: skip
    assert res.reader == "claude" and res.status == "error" and res.steps
    assert res.error == (line or fu.FOLLOWUP_BUSY)
    if exc_type is spend_cap.CapBusy:
        assert CAP_COPY not in res.error and "budget" not in res.error.lower()
    assert res.usage is not None and res.usage.output_tokens == 20  # the first request stays billed


def test_explanation_after_midnight_counts_on_the_day_it_is_sent(answered, monkeypatch):
    """A run made yesterday whose explanation is asked for today: the explain request lands on today's ledger, even
    though its cost is added to yesterday's run row in Activity."""
    con, run, db_path = answered["con"], answered["run"], answered["db_path"]
    yesterday = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    con.execute("UPDATE runs SET created_at = ? WHERE id = ?", (yesterday, run.id))
    sid = repo.latest_solution_for_spec(con, run.spec_id).id
    con.execute("UPDATE solutions SET json = json_set(json, '$.explanation_check', 'pending') WHERE id = ?", (sid,))
    con.commit()
    fake = _Fake(_reply("The pick fits the brief.", i=3000, o=400))
    _keyed_with_cap(monkeypatch, db_path, lambda: spend_cap.capped(fake))
    monkeypatch.setenv("TDA_DAILY_CAP_USD", "100.00")
    before = spent_today_usd(db_path)

    out = orchestrator.explain_run(run.id, db=con)
    assert out.explanation_check == "passed" and fake.calls == 1, out
    assert repo.get_run(con, run.id).created_at == yesterday
    kind, actual = _ledger_rows(db_path)[-1][1], _ledger_rows(db_path)[-1][4]
    assert kind == "explain" and actual == pytest.approx(cost_usd(Usage(MODEL, input_tokens=3000, output_tokens=400)))
    assert spent_today_usd(db_path) == pytest.approx(before + actual)


def test_parse_and_explain_fall_back_to_the_offline_reader_when_refused(answered, monkeypatch):
    """A reservation refused after the up-front check (CapReached from the parser or explainer) is read and
    summarised by the offline reader: the run is answered and labelled "cap", with no error."""
    def refused(*a, **k):
        raise CapReached()

    monkeypatch.setattr(offline_parse, "reason", lambda env=None: "cap")
    res = orchestrator.run_request(QUERY, AS_OF, parse=refused, explain=refused, db=answered["con"])
    assert res.status == "ok" and res.error is None
    assert res.explanation_check == "passed" and res.explanation
    calls = {c.tool: c.args for c in repo.list_tool_calls(answered["con"], res.run_id)}
    assert calls["parse_request"]["model"] == offline_parse.OFFLINE_MODEL
    assert calls["parse_request"]["reader_reason"] == "cap"
    assert calls["explain"]["model"] == offline_parse.OFFLINE_MODEL
    assert calls["explain"]["explained_by_reason"] == "cap"


@pytest.mark.parametrize(("exc_type", "why"), [(CapReached, "cap"), (spend_cap.CapBusy, "busy")])
def test_a_refused_call_is_labelled_by_its_own_refusal(answered, monkeypatch, exc_type, why):
    """The label comes from the refusal itself. `offline_parse.reason()` read again afterwards would say "forced"
    once an in-flight call has settled, and tell a visitor to unset TDA_PARSER."""
    def refused(*a, **k):
        raise exc_type()

    monkeypatch.setattr(offline_parse, "reason", lambda env=None: "forced")
    res = orchestrator.run_request(QUERY, AS_OF, parse=refused, explain=refused, db=answered["con"])
    assert res.status == "ok" and res.error is None and res.explanation_check == "passed"
    calls = {c.tool: c.args for c in repo.list_tool_calls(answered["con"], res.run_id)}
    assert calls["parse_request"]["reader"] == "offline" and calls["parse_request"]["reader_reason"] == why
    assert calls["explain"]["explained_by"] == "offline" and calls["explain"]["explained_by_reason"] == why
    run = repo.get_run(answered["con"], res.run_id)
    sol = repo.latest_solution_for_spec(answered["con"], run.spec_id).payload
    assert sol["reader_reason"] == why and sol["explained_by_reason"] == why


@pytest.mark.parametrize(("settled", "claude"), [(0.65, True), (0.80, False)])
def test_every_surface_agrees_on_cap_or_claude(tmp_path, answered, monkeypatch, settled, claude):
    """The reviewer's two bands, 1.00 cap. The ask (the up-front check), the chat column's header, placeholder and
    footer, a follow-up and the explanation all say Claude, or all say the budget is used up. Was: at 0.65 the page
    said Claude and the follow-up went to the built-in reader as "cap"; at 0.80 the question was read by Claude and
    the explanation card said the budget was used up."""
    client, con, run = answered["client"], answered["con"], answered["run"]
    db_path = _db(tmp_path)  # a fresh ledger at `settled`
    _ledger(db_path, reserved=settled, actual=settled, at=_now_text())
    fake = _Fake(_reply("The pick fits the brief.", i=3000, o=400))
    _keyed_with_cap(monkeypatch, db_path, lambda: spend_cap.capped(fake))

    # the ask: parse and explain readers are picked by the up-front check
    assert offline_parse.use_offline() is (not claude)
    assert (offline_parse.default_parse() is llm.parse_request) is claude
    if not claude:
        assert offline_parse.reason() == "cap"

    # the chat column: header, placeholder and footer
    page = client.get(f"/runs/{run.id}/followup", headers=HX).text
    assert ("Billed and logged in Activity" in page) is claude
    assert ('placeholder="Ask about this pick"' in page) is claude
    assert (CAP_COPY in page) is (not claude)

    # a follow-up
    res = fu.answer_followup(run.id, "is he better than the runner-up in the air?", db=con)
    if claude:
        assert (res.reader, res.status, fake.calls) == ("claude", "ok", 1), res
        assert CAP_COPY not in (res.error or "")
        row = _ledger_rows(db_path)[-1]
        assert row[1] == "followup" and row[3] == pytest.approx(0.18)  # a 4,000-token step at the input floor
    else:
        assert (res.reader, fake.calls) == ("offline", 0) and res.answer == fu.OFFLINE_HANDLES_CAP

    # the explanation
    sid = repo.latest_solution_for_spec(con, run.spec_id).id
    con.execute("UPDATE solutions SET json = json_set(json, '$.explanation_check', 'pending') WHERE id = ?", (sid,))
    con.commit()
    calls = fake.calls
    out = orchestrator.explain_run(run.id, db=con)
    sol = repo.get_solution(con, sid).payload
    assert out.explanation_check == "passed", out
    if claude:
        assert fake.calls == calls + 1 and sol.get("explained_by") != "offline", sol.get("explained_by")
    else:
        assert fake.calls == calls and (sol["explained_by"], sol["explained_by_reason"]) == ("offline", "cap")
    html = client.app.state.templates.get_template("partials/explain.html").render(
        run_id=run.id, explanation=sol["explanation"], explained_by=sol.get("explained_by"),
        explained_by_reason=sol.get("explained_by_reason"))  # fmt: skip
    assert (CAP_COPY in html) is (not claude)


@pytest.mark.parametrize("exc_type", [CapReached, spend_cap.CapBusy])
def test_explain_keeps_a_billed_first_attempt_when_the_rewrite_is_refused(monkeypatch, exc_type):
    from tests.agent.test_llm import FakeClient, RaisingMessages, _spec, _text_resp

    fake = RaisingMessages([_text_resp("Value 9.9M."), exc_type()])  # ungrounded, so a rewrite is asked for
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(exc_type) as ei:
        llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert ei.value.usage == Usage(settings.explain_model, 100, 50, 900, 0)
    first = RaisingMessages([exc_type()])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(first))
    with pytest.raises(exc_type) as ei:
        llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert ei.value.usage is None  # nothing billed yet


@pytest.mark.parametrize("exc_type", [CapReached, spend_cap.CapBusy])
def test_a_billed_rewrite_before_a_refusal_is_added_to_the_run(answered, exc_type):
    billed = Usage(MODEL, input_tokens=3000, output_tokens=400)

    def explain(spec, payload):
        exc = exc_type()
        exc.usage = billed
        raise exc

    res = orchestrator.run_request(QUERY, AS_OF, parse=_fake_parse, explain=explain, db=answered["con"])
    assert res.status == "ok" and res.explanation_check == "passed"
    parse_cost = cost_usd(_fake_parse(QUERY, AS_OF, [])[1])
    run = repo.get_run(answered["con"], res.run_id)
    assert run.cost_usd == pytest.approx(parse_cost + cost_usd(billed))
    calls = {c.tool: c.args for c in repo.list_tool_calls(answered["con"], res.run_id)}
    assert calls["explain"]["billed_before_refusal_usd"] == pytest.approx(cost_usd(billed))


# ---------------------------------------------------------------- the cap copy on the page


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


# ---------------------------------------------------------------- per-call reservations sized from measured output

# Largest output_tokens (adaptive thinking included: thinking tokens are billed and counted as output) in the stored
# runs, read 2026-12-06 from tool_calls in state/app.db, state/demo.db and demo/demo_state.db: parse_request 507,
# explain 1,544 (a run's explain row sums a grounding rewrite with its first attempt), followup_model 521 per step.
MEASURED_MAX_OUT = {"parse": 507, "explain": 1544, "followup": 521}


def test_max_tokens_keep_three_times_the_largest_measured_output():
    assert llm.PARSE_MAX_TOKENS >= 3 * MEASURED_MAX_OUT["parse"]
    assert llm.EXPLAIN_MAX_TOKENS >= 3 * MEASURED_MAX_OUT["explain"]
    assert fu.MAX_TOKENS >= 3 * MEASURED_MAX_OUT["followup"]
    assert llm.PARSE_MAX_TOKENS < 16000 and llm.EXPLAIN_MAX_TOKENS < 16000 and fu.MAX_TOKENS < 16000


def test_per_call_reservations_at_opus_prices():
    """The figures the README quotes: USD 0.18 for a parse, 0.22 for an explain request and 0.18 for a follow-up
    step, at the input floor; Claude stops for every request once settled spend passes 1.00 - 0.22 = 0.78."""
    assert spend_cap.reservation_usd(MODEL, llm.PARSE_MAX_TOKENS) == pytest.approx(0.18)
    assert spend_cap.reservation_usd(MODEL, llm.EXPLAIN_MAX_TOKENS) == pytest.approx(0.22)
    assert spend_cap.reservation_usd(MODEL, fu.MAX_TOKENS) == pytest.approx(0.18)
    assert fu.followup_model() == MODEL and settings.parse_model == settings.explain_model == MODEL
    assert spend_cap.largest_call_usd() == pytest.approx(0.22)
    assert 1.00 - spend_cap.largest_call_usd() == pytest.approx(0.78)


def test_a_cut_off_followup_step_gives_no_half_answer(answered):
    """A follow-up step that stops at max_tokens (now 4,000) ends with an error and no answer, as parse and explain
    do (llm.ParseTruncated), and keeps what was billed."""
    from tests.agent.test_followup import FakeClient, block_text, block_tool, response

    for script in ([response([block_text("Half an ans")], stop="max_tokens")],
                   [response([block_tool("budget_curve", {})], stop="tool_use"),
                    response([block_text("Half an ans")], stop="max_tokens")]):  # fmt: skip
        res = fu.answer_followup(answered["run"].id, "how does the pick change with budget?", db=answered["con"],
                                 client=FakeClient(script))  # fmt: skip
        assert res.status == "error" and res.answer is None and "cut off" in res.error
        assert res.usage is not None and res.cost_usd > 0


def test_parse_and_explain_send_their_own_max_tokens(monkeypatch):
    from tests.agent.test_llm import VOCAB, FakeClient, FakeMessages, _json_resp, _spec, _text_resp

    parsed = llm.ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                               target_league="ES1", status="ok")  # fmt: skip
    fake = FakeMessages([_json_resp(parsed.model_dump_json()), _text_resp("Fee 2.75M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    llm.parse_request("left back for ES1 under 3M", date(2022, 7, 1), [], vocab=VOCAB)
    llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert [c["max_tokens"] for c in fake.calls] == [llm.PARSE_MAX_TOKENS, llm.EXPLAIN_MAX_TOKENS]


# ---------------------------------------------------------------- the busy copy on the page


def test_reader_note_under_the_answer_names_busy_not_the_cap(answered):
    from backend.api import context as cx

    ctx = cx.ask_context(answered["con"], answered["run"].id) | {"reader": "offline", "reader_reason": "busy"}
    html = answered["client"].app.state.templates.get_template("partials/result.html").render(**ctx)
    note = re.search(r'<p class="reader-note[^>]*>(.*?)</p>', html, re.S).group(1)
    assert BUSY_COPY in note
    for wrong in (CAP_COPY, "ANTHROPIC_API_KEY", "TDA_PARSER", "no Claude key"):
        assert wrong not in note


def test_explanation_card_names_busy_not_the_cap(answered):
    tpl = answered["client"].app.state.templates.get_template("partials/explain.html")
    html = tpl.render(run_id=answered["run"].id, explanation="Figures.", explained_by="offline",
                      explained_by_reason="busy")  # fmt: skip
    assert BUSY_COPY in html and "Claude busy" in html
    for wrong in (CAP_COPY, "ANTHROPIC_API_KEY", "TDA_PARSER", "No Claude key", "no Claude key", "budget"):
        assert wrong not in html, wrong
