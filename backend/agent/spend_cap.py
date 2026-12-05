"""A daily cap on Claude spend, so a public deployment cannot run up an open-ended bill.

`TDA_DAILY_CAP_USD` sets the cap in US dollars per UTC day. Unset (or blank) means no cap: nothing is read or
written and the API client is used as is.

With a cap, every Claude API request is metered in the state database's `spend_ledger` table
(`backend/store/schema.sql`):

1. Before the request is sent, `CappedClient` reserves its worst case under a process-wide lock and SQLite's write
   lock: `max_tokens` of output at the model's output rate, plus `max(INPUT_ALLOWANCE_TOKENS, request characters /
   CHARS_PER_TOKEN)` input tokens at the model's dearest input rate (cache writes). If today's ledger total plus
   that reservation would pass the cap, nothing is sent and `CapReached` is raised.
2. When the request returns, the row is settled at its priced usage (`cost.cost_usd`; a model with no price row is
   priced at the highest rate per token column across `settings.prices`). A request the API rejected with a status
   code is settled at 0; a timeout or a dropped connection keeps its reservation, since it may have been billed.
3. The SDK's own retries are always off inside the wrapper, so one reservation never covers several attempts.
   Transient failures are retried by the wrapper instead (the SDK's default of 2 unless `with_options(max_retries=)`
   says otherwise), each attempt reserving and settling on its own.

Today's spend (`spent_today_usd`) is the ledger total dated today, settled rows at their actual cost and in-flight
rows at their reservation, so simultaneous requests see each other, and a request is dated by when it was sent,
not by the run it belongs to (an explanation asked after midnight counts on the new day).

Up front, `cap_reached` tells `offline_parse.use_offline` to send the whole step to the offline reader once
today's spend is within `CALL_MARGIN_USD` of the cap, or within the last refused reservation's size (so after a
refusal the labels say "cap" until in-flight requests settle lower). A reservation refused between that check and
the request (a race) raises `CapReached`: the orchestrator falls back to the offline reader for parse and explain,
and a follow-up ends with `CAP_COPY`. A request already sent is never cut off.

Assumptions and what breaks them:
- One SQLite file per deployment. Two processes share the cap through `BEGIN IMMEDIATE`; the in-process lock only
  saves them from busy waits.
- A process killed mid-request leaves its reservation counted for the rest of the day (the safe direction).
- Replacing the state database mid-day forgets the day's spend.
- The input estimate assumes at least one token per three characters of the JSON-encoded request. A request with
  far denser tokens settles above its reservation; the overshoot is that one request's difference.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

import anthropic

from backend.agent.cost import NO_CALL_PRICES, Usage, cost_usd
from backend.config import settings
from backend.store import repo
from backend.store.db import connect, state_db_path

log = logging.getLogger(__name__)

CALL_MARGIN_USD = 0.20
CAP_ENV = "TDA_DAILY_CAP_USD"
CAP_COPY = "Today's AI budget is used up, so answers use the built-in reader until midnight UTC."
INPUT_ALLOWANCE_TOKENS = 20_000
CHARS_PER_TOKEN = 3
SDK_DEFAULT_RETRIES = 2  # anthropic.DEFAULT_MAX_RETRIES; made by the wrapper, one reservation per attempt
_sleep = time.sleep
_COLUMNS = ("input", "output", "cache_read", "cache_write")
_warned: set[str] = set()  # cap values already warned about
_LOCK = threading.Lock()
_refused: tuple[date, float] | None = None  # (UTC day, size) of the last reservation the cap refused


class CapReached(RuntimeError):
    """A Claude request was not sent: its reservation would take today's spend past the daily cap."""

    def __init__(self, message: str = CAP_COPY):
        super().__init__(message)


# ---------------------------------------------------------------- the cap and today's spend


def cap_usd(env: Mapping[str, str] | None = None) -> float | None:
    """The daily cap from `TDA_DAILY_CAP_USD`, or None when it is unset or blank. A value that is not a finite,
    non-negative number gives 0.0 (every call goes to the offline reader), with a warning logged once per value."""
    env = os.environ if env is None else env
    raw = (env.get(CAP_ENV) or "").strip()
    if not raw:
        return None
    try:
        cap = float(raw)
    except ValueError:
        cap = float("nan")
    if not (cap >= 0.0 and cap != float("inf")):
        if raw not in _warned:  # once per value: this runs before every model call
            _warned.add(raw)
            log.warning("%s=%r is not a non-negative number of US dollars; treating the cap as 0", CAP_ENV, raw)
        return 0.0
    return cap


def _utc(now: datetime | None) -> datetime:
    now = datetime.now(UTC) if now is None else now
    return now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)


def _day_bounds(now: datetime | None) -> tuple[str, str]:
    day = _utc(now).date()
    return f"{day.isoformat()} 00:00:00", f"{(day + timedelta(days=1)).isoformat()} 00:00:00"


def spent_today_usd(db_path: str | Path | None = None, *, now: datetime | None = None) -> float:
    """USD spent or reserved on Claude requests today (UTC), from `spend_ledger`. `db_path` None reads the state
    database the store uses (`TDA_STATE_DB` at call time, else `settings.state_db`), read-only. A missing database
    or ledger table counts as 0. `now` (default: the current time) is read in UTC; a naive value is taken as UTC."""
    path = Path(db_path) if db_path else state_db_path()
    if not path.is_file():
        return 0.0
    lo, hi = _day_bounds(now)
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return repo.spend_between(con, lo, hi)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0.0
        raise
    finally:
        con.close()


def _refused_today(now: datetime | None) -> float:
    r = _refused
    return r[1] if r is not None and r[0] == _utc(now).date() else 0.0


def cap_reached(env: Mapping[str, str] | None = None, *, now: datetime | None = None,
                db_path: str | Path | None = None) -> bool:  # fmt: skip
    """True when a cap is set and today's spend is within `CALL_MARGIN_USD` of it (or within the size of a
    reservation refused today, if larger). No cap: False, without reading the database. A database that cannot be
    read (other than missing) counts as reached."""
    cap = cap_usd(env)
    if cap is None:
        return False
    try:
        spent = spent_today_usd(db_path, now=now)
    except sqlite3.Error:
        log.exception("could not read today's spend; treating the daily cap as reached")
        return True
    return spent + max(CALL_MARGIN_USD, _refused_today(now)) >= cap


# ---------------------------------------------------------------- pricing


def _rates(model: str | None) -> dict[str, float]:
    p = settings.prices.get(model or "") or NO_CALL_PRICES.get(model or "")
    if p is not None:
        return p
    return {c: max(row[c] for row in settings.prices.values()) for c in _COLUMNS}


def usage_cost_usd(u: Usage) -> float:
    """List-price cost of `u`; a model with no price row is priced at the highest rate per token column."""
    try:
        return cost_usd(u)
    except KeyError:
        p = _rates(None)
        return (u.input_tokens * p["input"] + u.output_tokens * p["output"] + u.cache_read_tokens * p["cache_read"]
                + u.cache_write_tokens * p["cache_write"]) / 1_000_000  # fmt: skip


def reservation_usd(model: str | None, max_tokens: int, input_chars: int = 0) -> float:
    """The worst case of one request: `max_tokens` of output plus the input estimate at the dearest input rate."""
    p = _rates(model)
    in_tokens = max(INPUT_ALLOWANCE_TOKENS, math.ceil(max(0, input_chars) / CHARS_PER_TOKEN))
    return (max(0, int(max_tokens or 0)) * p["output"] + in_tokens * max(p["input"], p["cache_write"])) / 1_000_000


# ---------------------------------------------------------------- reserve and settle


@dataclass(frozen=True)
class Ticket:
    """One reserved request: its ledger row, database and reserved amount."""

    ledger_id: int
    db_path: Path
    reserved_usd: float


def reserve(model: str | None, max_tokens: int, *, kind: str, input_chars: int = 0,
            env: Mapping[str, str] | None = None, db_path: str | Path | None = None) -> Ticket | None:  # fmt: skip
    """Reserve one request's worst case against today's cap. None (and nothing written) when no cap is set.
    Raises CapReached, writing nothing, when the reservation does not fit."""
    global _refused
    cap = cap_usd(env)
    if cap is None:
        return None
    need = reservation_usd(model, max_tokens, input_chars)
    path = Path(db_path) if db_path else state_db_path()
    lo, hi = _day_bounds(None)
    with _LOCK:
        con = connect(path)
        try:
            ledger_id = repo.reserve_spend(con, kind=kind, model=model, reserved_usd=need, cap_usd=cap, lo=lo, hi=hi)
        finally:
            con.close()
        if ledger_id is None:
            _refused = (_utc(None).date(), need)
    if ledger_id is None:
        log.warning("daily cap: a %s request (%s, reserve USD %.4f) was refused; cap USD %.2f", kind, model, need, cap)
        raise CapReached()
    return Ticket(ledger_id, path, need)


def settle(ticket: Ticket | None, actual_usd: float) -> None:
    """Record what a reserved request cost. A failed write leaves the reservation counted (the safe direction)."""
    if ticket is None:
        return
    try:
        con = connect(ticket.db_path)
        try:
            repo.settle_spend(con, ticket.ledger_id, actual_usd)
        finally:
            con.close()
    except Exception:
        log.exception("daily cap: settling ledger row %s failed; its reservation stays counted", ticket.ledger_id)


def _request_chars(kwargs: dict) -> int:
    try:
        return len(json.dumps({k: kwargs.get(k) for k in ("system", "messages", "tools")}, default=str))
    except Exception:  # noqa: BLE001 - an estimate only; the fixed allowance still applies
        return 0


def _retryable(exc: BaseException) -> bool:
    """The failures the SDK itself retries: a dropped connection or timeout, and 408, 409, 429 and 5xx."""
    if isinstance(exc, anthropic.APIConnectionError):  # APITimeoutError included
        return True
    return isinstance(exc, anthropic.APIStatusError) and (exc.status_code in (408, 409, 429) or exc.status_code >= 500)


def _unmetered(name: str) -> AttributeError:
    return AttributeError(f"{name} is not available on the spend-capped client: only messages.create is metered "
                          "(backend/agent/spend_cap.py)")  # fmt: skip


class _CappedMessages:
    def __init__(self, inner: Any, kind: str, retries: int):
        self._inner, self._kind, self._retries = inner, kind, retries

    def _once(self, kwargs: dict) -> Any:
        model = kwargs.get("model")
        ticket = reserve(model, kwargs.get("max_tokens") or 0, kind=self._kind, input_chars=_request_chars(kwargs))
        try:
            resp = self._inner.create(**kwargs)
        except BaseException as exc:
            # A status error means the API refused the request: not billed. Anything else (a timeout, a dropped
            # connection, an interrupt) may have been billed, so the reservation stands.
            if ticket is not None:
                settle(ticket, 0.0 if isinstance(exc, anthropic.APIStatusError) else ticket.reserved_usd)
            raise
        if ticket is not None:
            u = getattr(resp, "usage", None)
            settle(ticket, usage_cost_usd(Usage.from_response(model or "", u)) if u is not None else ticket.reserved_usd)
        return resp

    def create(self, **kwargs: Any) -> Any:
        """One metered request. The SDK's own retries are off (`CappedClient`), so a retry of a transient failure
        happens here, up to `retries` times with 0.5 s, 1 s, ... backoff, and each attempt reserves and settles
        on its own: a billed attempt that timed out stays on the ledger. A refused reservation is never retried."""
        for attempt in range(self._retries + 1):
            try:
                return self._once(kwargs)
            except Exception as exc:
                if attempt >= self._retries or not _retryable(exc):
                    raise
                _sleep(0.5 * 2**attempt)
        raise AssertionError("unreachable")  # pragma: no cover

    def __getattr__(self, name: str) -> Any:
        raise _unmetered(f"messages.{name}")


class CappedClient:
    """An Anthropic client whose `messages.create` reserves before and settles after each request (see the module
    docstring). The inner client always runs with the SDK's retries off (`max_retries=0`), so no request is
    repeated inside one reservation; `retries` (2, the SDK's default, unless `with_options(max_retries=...)` says
    otherwise) are made by the wrapper instead, one reservation per attempt. Only `messages.create` and
    `with_options` (which keeps the wrapper) are exposed: anything else raises AttributeError rather than reach
    the API unmetered."""

    def __init__(self, inner: Any, kind: str = "call", retries: int = SDK_DEFAULT_RETRIES):
        self._inner = inner.with_options(max_retries=0) if hasattr(inner, "with_options") else inner
        self.kind, self.retries = kind, max(0, int(retries))

    @property
    def messages(self) -> _CappedMessages:
        return _CappedMessages(self._inner.messages, self.kind, self.retries)

    def with_options(self, **kwargs: Any) -> CappedClient:
        retries = kwargs.pop("max_retries", self.retries)
        inner = self._inner.with_options(**kwargs) if kwargs else self._inner
        return CappedClient(inner, self.kind, retries)

    def __getattr__(self, name: str) -> Any:
        raise _unmetered(name)


def capped(client: Any, kind: str = "call") -> CappedClient:
    """Wrap `client` so its requests are metered against the daily cap."""
    return CappedClient(client, kind)


def labelled(client: Any, kind: str) -> Any:
    """`client` with its ledger rows labelled `kind` ("parse", "explain", "followup"); a client that is not capped
    (a test's fake) is returned as is."""
    return CappedClient(client._inner, kind, client.retries) if isinstance(client, CappedClient) else client
