"""Typed CRUD over the SQLite app state (`schema.sql`). Every write commits before returning.

Functions take an open `sqlite3.Connection` from `backend.store.db.connect`, so tests can point them
at a temporary file. Rows come back as frozen dataclasses with JSON columns already decoded.

Shapes stored in JSON columns:
- `specs.json`: `Spec.model_dump(mode="json")`.
- `solutions.json`: `Solution.model_dump(mode="json")` plus run-level keys written by the orchestrator:
  `explanation` (str or null), `explanation_check` ("pending", "running", "passed", "failed",
  "unavailable", "skipped"), `explanation_issue`, `explanation_claim` and `explanation_claimed_at` (set
  by `claim_explanation`, removed when the claim ends), `solution_json` (what the explainer saw),
  `backtest`, `rigor` (the rigor block, JSON-safe) and `issues` (steps after the solver that degraded, as plain sentences).
  The solution is stored as soon as the solver returns and updated once the later steps finish.
  `Solution.model_validate` ignores the extra keys; hash the Solution fields, not the whole payload.
- `preferences.value_json` for kind `club_profile`: {"league_id": "ES1", "league_name": "LaLiga"}, with a real
  club also "club_id" and "club_name", or with a club the user typed "own_club_name" (display text only).
  The profile defaults are one active row per kind: `profile_budget` (int euros), `profile_positions` (list of
  SubPosition names), `profile_non_eu` (int), `profile_squad_places` (int).
  Other kinds (`exclude_player`, `age_max`) are documented in `backend/agent/memory.py`.
- `solutions.json` also carries `parsed_spec`: the Spec as parsed, before memory was applied, so a
  watch can re-apply the memory that is active at each re-solve.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from backend.agent.spec import Spec
from backend.data.citation import Citation
from backend.solver.solution import Solution

Trigger = Literal["user", "schedule", "event"]
ProposalStatus = Literal["pending", "approved", "rejected", "stale", "sent"]
DecisionAction = Literal["approve", "edit", "reject"]

CLUB_PROFILE = "club_profile"
PROFILE_BUDGET = "profile_budget"
PROFILE_POSITIONS = "profile_positions"
PROFILE_NON_EU = "profile_non_eu"
MAX_NON_EU = 10  # the one non-EU cap range, 0 to this: the profile default (memory), the re-solve route and the Ask cap control
PROFILE_SQUAD_PLACES = "profile_squad_places"
PROFILE_DEFAULTS = (PROFILE_BUDGET, PROFILE_POSITIONS, PROFILE_NON_EU, PROFILE_SQUAD_PLACES)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, default=str)


def _loads(text: str | None) -> Any:
    return None if text is None else json.loads(text)


def _now(con: sqlite3.Connection) -> str:
    return con.execute("select datetime('now')").fetchone()[0]


# ---------------------------------------------------------------- runs

RUN_UPDATABLE = {
    "spec_id", "model", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "cost_usd", "latency_ms", "status", "data_version", "error",
}  # fmt: skip


@dataclass(frozen=True)
class RunRow:
    id: int
    trigger: str
    spec_id: int | None
    model: str | None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: float
    latency_ms: int | None
    status: str
    data_version: str | None
    error: str | None
    created_at: str


def insert_run(con: sqlite3.Connection, trigger: Trigger, data_version: str | None = None) -> int:
    cur = con.execute("insert into runs(trigger, data_version) values (?, ?)", (trigger, data_version))
    con.commit()
    return int(cur.lastrowid)


def update_run(con: sqlite3.Connection, run_id: int, **fields: Any) -> None:
    bad = set(fields) - RUN_UPDATABLE
    if bad:
        raise ValueError(f"runs has no updatable column(s) {sorted(bad)}")
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    con.execute(f"update runs set {cols} where id = ?", (*fields.values(), run_id))
    con.commit()


def add_run_usage(
    con: sqlite3.Connection,
    run_id: int,
    *,
    models: list[str],
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    cost_usd: float = 0.0,
    latency_ms: int = 0,
) -> None:
    """Add a later billed call (the deferred explanation) to a finished run: tokens, cost and latency are
    incremented in one statement, and its model joins the run's comma-separated model list."""
    with con:
        r = con.execute("select model from runs where id = ?", (run_id,)).fetchone()
        if r is None:
            raise KeyError(run_id)
        have = [m for m in (r["model"] or "").split(",") if m]
        merged = sorted(set(have) | {m for m in models if m})
        con.execute(
            "update runs set model = ?, input_tokens = coalesce(input_tokens, 0) + ?, "
            "output_tokens = coalesce(output_tokens, 0) + ?, cache_read_tokens = coalesce(cache_read_tokens, 0) + ?, "
            "cache_write_tokens = coalesce(cache_write_tokens, 0) + ?, cost_usd = coalesce(cost_usd, 0) + ?, "
            "latency_ms = coalesce(latency_ms, 0) + ? where id = ?",
            (",".join(merged) or None, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
             cost_usd, int(latency_ms), run_id),
        )  # fmt: skip


def spend_between(con: sqlite3.Connection, lo: str, hi: str) -> float:
    """USD in the spend ledger dated in [lo, hi): settled rows at their actual cost, in-flight rows at their
    reservation. Raises sqlite3.OperationalError when the table is missing (a read-only connection to an old DB)."""
    r = con.execute("select coalesce(sum(coalesce(actual_usd, reserved_usd)), 0) from spend_ledger "
                    "where at >= ? and at < ?", (lo, hi)).fetchone()  # fmt: skip
    return float(r[0])


def settled_between(con: sqlite3.Connection, lo: str, hi: str, stale_before: str) -> float:
    """USD in the spend ledger dated in [lo, hi) that is spent for good: settled rows at their actual cost, plus
    in-flight rows dated before `stale_before` at their reservation (a request that old is not coming back: its
    process died or its settle failed). Raises sqlite3.OperationalError when the table is missing."""
    r = con.execute("select coalesce(sum(case when actual_usd is not null then actual_usd "
                    "when at < ? then reserved_usd else 0 end), 0) from spend_ledger where at >= ? and at < ?",
                    (stale_before, lo, hi)).fetchone()  # fmt: skip
    return float(r[0])


def reserve_spend(con: sqlite3.Connection, *, kind: str, model: str | None, reserved_usd: float, cap_usd: float,
                  lo: str, hi: str, stale_before: str) -> int | str:  # fmt: skip
    """Atomically check and reserve: when the ledger total in [lo, hi) (in-flight rows included) plus
    `reserved_usd` stays within `cap_usd`, insert an in-flight row and return its id. Otherwise nothing is written
    and the refusal is named: "cap" when even the spent-for-good total (`settled_between`) plus `reserved_usd`
    passes the cap, else "busy" (only requests still in flight are in the way). `BEGIN IMMEDIATE` takes the write
    lock before the sums, so two processes cannot both pass the check on the same total."""
    con.execute("begin immediate")
    try:
        if spend_between(con, lo, hi) + reserved_usd > cap_usd:
            spent = settled_between(con, lo, hi, stale_before)
            con.rollback()
            return "cap" if spent + reserved_usd > cap_usd else "busy"
        cur = con.execute("insert into spend_ledger(kind, model, reserved_usd) values (?, ?, ?)",
                          (kind, model, reserved_usd))  # fmt: skip
        con.commit()
        return int(cur.lastrowid)
    except BaseException:
        con.rollback()
        raise


def settle_spend(con: sqlite3.Connection, ledger_id: int, actual_usd: float) -> None:
    """Record what a reserved request actually cost."""
    con.execute("update spend_ledger set actual_usd = ? where id = ?", (actual_usd, ledger_id))
    con.commit()


_RUN_FIELDS = tuple(RunRow.__dataclass_fields__)


def _run(r: sqlite3.Row) -> RunRow:
    d = dict(r)
    return RunRow(**{k: d.get(k) for k in _RUN_FIELDS})  # tolerant of columns added later


def get_run(con: sqlite3.Connection, run_id: int) -> RunRow | None:
    r = con.execute("select * from runs where id = ?", (run_id,)).fetchone()
    return _run(r) if r else None


def list_runs(con: sqlite3.Connection, limit: int = 50) -> list[RunRow]:
    rows = con.execute("select * from runs order by id desc limit ?", (limit,)).fetchall()
    return [_run(r) for r in rows]


INTERRUPTED = "Interrupted: the app stopped before this run finished. Ask again."


def sweep_running(con: sqlite3.Connection) -> int:
    """Mark runs left "running" by a stopped process as errors. Call once at app or scheduler startup,
    before any request runs. Returns the number of rows changed."""
    cur = con.execute("update runs set status = 'error', error = ? where status = 'running'", (INTERRUPTED,))
    con.execute("update followups set status = 'error', error = ? where status = 'running'", (INTERRUPTED,))
    con.commit()
    return cur.rowcount


# ---------------------------------------------------------------- tool calls


@dataclass(frozen=True)
class ToolCallRow:
    id: int
    run_id: int
    tool: str
    args: Any
    result_hash: str | None
    row_count: int | None
    citations: list[Citation]
    duration_ms: int | None
    created_at: str


def insert_tool_call(
    con: sqlite3.Connection,
    run_id: int,
    tool: str,
    args: Any,
    result_hash: str | None,
    row_count: int | None,
    citations: list[Citation],
    duration_ms: int,
) -> int:
    cur = con.execute(
        "insert into tool_calls(run_id, tool, args_json, result_hash, row_count, citation_json, duration_ms) "
        "values (?, ?, ?, ?, ?, ?, ?)",
        (
            run_id, tool, _dumps(args), result_hash, row_count,
            _dumps([c.model_dump(mode="json") for c in citations]), int(duration_ms),
        ),
    )  # fmt: skip
    con.commit()
    return int(cur.lastrowid)


def list_tool_calls(con: sqlite3.Connection, run_id: int) -> list[ToolCallRow]:
    rows = con.execute("select * from tool_calls where run_id = ? order by id", (run_id,)).fetchall()
    return [
        ToolCallRow(
            id=r["id"], run_id=r["run_id"], tool=r["tool"], args=_loads(r["args_json"]),
            result_hash=r["result_hash"], row_count=r["row_count"],
            citations=[Citation(**c) for c in (_loads(r["citation_json"]) or [])],
            duration_ms=r["duration_ms"], created_at=r["created_at"],
        )  # fmt: skip
        for r in rows
    ]


# ---------------------------------------------------------------- follow-ups

FollowupStatus = Literal["running", "ok", "refused", "step_limit", "error"]


@dataclass(frozen=True)
class FollowupRow:
    """A follow-up question on an Ask answer (`backend/agent/followup.py`). `run_id` is the follow-up's own run
    (its tool calls and cost); `parent_run_id` the run whose answer it follows. `steps` is the ordered tool calls
    as the page lists them: [{"name", "input", "summary", "duration_ms", "ok", "run_id"}]."""

    id: int
    run_id: int
    parent_run_id: int
    question: str
    answer: str | None
    status: str
    error: str | None
    reader: str | None
    steps: list
    created_at: str


def insert_followup(con: sqlite3.Connection, run_id: int, parent_run_id: int, question: str, reader: str) -> int:
    cur = con.execute(
        "insert into followups(run_id, parent_run_id, question, reader) values (?, ?, ?, ?)",
        (run_id, parent_run_id, question, reader),
    )
    con.commit()
    return int(cur.lastrowid)


def finish_followup(
    con: sqlite3.Connection, followup_id: int, *, status: FollowupStatus, answer: str | None, error: str | None,
    steps: list, reader: str | None = None,
) -> None:  # fmt: skip
    """Store a follow-up's outcome. `reader`, when given, replaces the reader recorded at the start (a follow-up the
    daily cap handed to the offline router before its first request)."""
    con.execute(
        "update followups set status = ?, answer = ?, error = ?, steps_json = ?, reader = coalesce(?, reader) "
        "where id = ?",
        (status, answer, error, _dumps(steps), reader, followup_id),
    )
    con.commit()


def _followup(r: sqlite3.Row) -> FollowupRow:
    return FollowupRow(
        id=r["id"], run_id=r["run_id"], parent_run_id=r["parent_run_id"], question=r["question"], answer=r["answer"],
        status=r["status"], error=r["error"], reader=r["reader"], steps=_loads(r["steps_json"]) or [],
        created_at=r["created_at"],
    )  # fmt: skip


def get_followup(con: sqlite3.Connection, followup_id: int) -> FollowupRow | None:
    r = con.execute("select * from followups where id = ?", (followup_id,)).fetchone()
    return _followup(r) if r else None


def followup_for_run(con: sqlite3.Connection, run_id: int) -> FollowupRow | None:
    """The follow-up whose own run is `run_id`, or None when that run is not a follow-up."""
    r = con.execute("select * from followups where run_id = ?", (run_id,)).fetchone()
    return _followup(r) if r else None


def list_followups(con: sqlite3.Connection, parent_run_id: int) -> list[FollowupRow]:
    rows = con.execute("select * from followups where parent_run_id = ? order by id", (parent_run_id,)).fetchall()
    return [_followup(r) for r in rows]


# ---------------------------------------------------------------- specs and solutions


def get_clarify(con: sqlite3.Connection, run_id: int) -> dict | None:
    """The quick answers stored for a run that asked a question (`orchestrator.clarify_for`, logged as the run's
    `clarify` tool call): {"slot", "missing", "question", "options", "understood"}. None for any other run."""
    row = con.execute("select args_json from tool_calls where run_id = ? and tool = 'clarify' order by id desc limit 1",
                      (run_id,)).fetchone()  # fmt: skip
    return _loads(row["args_json"]) if row else None


def insert_spec(con: sqlite3.Connection, spec: Spec, version: int = 1) -> int:
    cur = con.execute("insert into specs(version, json) values (?, ?)", (version, spec.model_dump_json()))
    con.commit()
    return int(cur.lastrowid)


def get_spec(con: sqlite3.Connection, spec_id: int) -> Spec | None:
    r = con.execute("select json from specs where id = ?", (spec_id,)).fetchone()
    return Spec.model_validate_json(r["json"]) if r else None


@dataclass(frozen=True)
class SolutionRow:
    id: int
    spec_id: int
    solution: Solution
    payload: dict  # the stored JSON, including explanation, explanation_check and rigor
    created_at: str


def insert_solution(con: sqlite3.Connection, spec_id: int, solution: Solution, extra: dict | None = None) -> int:
    payload = solution.model_dump(mode="json") | (extra or {})
    cur = con.execute("insert into solutions(spec_id, json) values (?, ?)", (spec_id, _dumps(payload)))
    con.commit()
    return int(cur.lastrowid)


def update_solution(con: sqlite3.Connection, solution_id: int, solution: Solution, extra: dict | None = None) -> None:
    payload = solution.model_dump(mode="json") | (extra or {})
    con.execute("update solutions set json = ? where id = ?", (_dumps(payload), solution_id))
    con.commit()


def claim_explanation(con: sqlite3.Connection, solution_id: int) -> str | None:
    """Atomically move a solution's explanation from "pending" to "running". Returns this claim's token, or None.

    The token is stored with the claim, and `finish_explanation` writes only while it is still there, so a
    slow holder can never overwrite a later result. Only "pending" can be claimed: a "running"
    claim is never taken over (that would bill the model again); once stale it is ended by
    `expire_explanation_claim`, and the user can reopen it with `reopen_explanation`."""
    token = uuid.uuid4().hex
    cur = con.execute(
        "update solutions set json = json_set(json, '$.explanation_check', 'running', "
        "'$.explanation_claim', ?, '$.explanation_claimed_at', datetime('now')) "
        "where id = ? and json_extract(json, '$.explanation_check') = 'pending'",
        (token, solution_id),
    )
    con.commit()
    return token if cur.rowcount == 1 else None


def finish_explanation(con: sqlite3.Connection, solution_id: int, token: str, fields: dict) -> bool:
    """Store an explanation's result if `token` still holds the claim (compare-and-set); True when written.

    `fields` are top-level keys of the solution JSON (explanation, explanation_check, explanation_issue);
    the claim keys are removed in the same statement."""
    expr, params = "json_remove(json, '$.explanation_claim', '$.explanation_claimed_at')", []
    for k, v in fields.items():
        expr = f"json_set({expr}, ?, json(?))"
        params += [f"$.{k}", _dumps(v)]
    cur = con.execute(
        f"update solutions set json = {expr} where id = ? "
        "and json_extract(json, '$.explanation_check') = 'running' and json_extract(json, '$.explanation_claim') = ?",
        (*params, solution_id, token),
    )
    con.commit()
    return cur.rowcount == 1


def expire_explanation_claim(con: sqlite3.Connection, solution_id: int, stale_after_s: int, issue: str) -> bool:
    """End a "running" claim older than `stale_after_s` as "unavailable" with `issue`, without a model call."""
    cur = con.execute(
        "update solutions set json = json_set(json_remove(json, '$.explanation_claim', '$.explanation_claimed_at'), "
        "'$.explanation_check', 'unavailable', '$.explanation_issue', ?) "
        "where id = ? and json_extract(json, '$.explanation_check') = 'running' "
        "and coalesce(json_extract(json, '$.explanation_claimed_at'), '') < datetime('now', ?)",
        (issue, solution_id, f"-{int(stale_after_s)} seconds"),
    )
    con.commit()
    return cur.rowcount == 1


def reopen_explanation(con: sqlite3.Connection, solution_id: int) -> bool:
    """Move a "failed" or "unavailable" explanation back to "pending" (the user's Retry); True when reopened.

    "passed", "running", "pending" and "skipped" are left alone, so a retry never bills an explanation that
    exists or is being written."""
    cur = con.execute(
        "update solutions set json = json_set(json, '$.explanation_check', 'pending', "
        "'$.explanation', json('null'), '$.explanation_issue', json('null')) "
        "where id = ? and json_extract(json, '$.explanation_check') in ('failed', 'unavailable')",
        (solution_id,),
    )
    con.commit()
    return cur.rowcount == 1


def _solution_row(r: sqlite3.Row) -> SolutionRow:
    payload = json.loads(r["json"])
    return SolutionRow(r["id"], r["spec_id"], Solution.model_validate(payload), payload, r["created_at"])


def get_solution(con: sqlite3.Connection, solution_id: int) -> SolutionRow | None:
    r = con.execute("select * from solutions where id = ?", (solution_id,)).fetchone()
    return _solution_row(r) if r else None


def latest_run_for_spec(con: sqlite3.Connection, spec_id: int) -> RunRow | None:
    r = con.execute("select * from runs where spec_id = ? order by id desc limit 1", (spec_id,)).fetchone()
    return _run(r) if r else None


def latest_solution_for_spec(con: sqlite3.Connection, spec_id: int) -> SolutionRow | None:
    r = con.execute("select * from solutions where spec_id = ? order by id desc limit 1", (spec_id,)).fetchone()
    return _solution_row(r) if r else None


# ---------------------------------------------------------------- proposals and decisions


@dataclass(frozen=True)
class ProposalRow:
    id: int
    run_id: int | None
    kind: str
    payload: Any
    data_version: str | None
    status: str
    created_at: str
    decided_at: str | None


def _proposal(r: sqlite3.Row) -> ProposalRow:
    return ProposalRow(
        r["id"], r["run_id"], r["kind"], _loads(r["payload_json"]), r["data_version"], r["status"],
        r["created_at"], r["decided_at"],
    )  # fmt: skip


def insert_proposal(
    con: sqlite3.Connection, run_id: int | None, kind: str, payload: Any, data_version: str | None
) -> int:
    cur = con.execute(
        "insert into proposals(run_id, kind, payload_json, data_version) values (?, ?, ?, ?)",
        (run_id, kind, _dumps(payload), data_version),
    )
    con.commit()
    return int(cur.lastrowid)


def get_proposal(con: sqlite3.Connection, proposal_id: int) -> ProposalRow | None:
    r = con.execute("select * from proposals where id = ?", (proposal_id,)).fetchone()
    return _proposal(r) if r else None


def list_proposals(con: sqlite3.Connection, status: ProposalStatus | None = None) -> list[ProposalRow]:
    if status is None:
        rows = con.execute("select * from proposals order by id desc").fetchall()
    else:
        rows = con.execute("select * from proposals where status = ? order by id desc", (status,)).fetchall()
    return [_proposal(r) for r in rows]


def set_proposal_status(con: sqlite3.Connection, proposal_id: int, status: ProposalStatus) -> None:
    decided = None if status == "pending" else _now(con)
    con.execute("update proposals set status = ?, decided_at = ? where id = ?", (status, decided, proposal_id))
    con.commit()


def mark_proposal_stale(
    con: sqlite3.Connection, proposal_id: int, from_statuses: tuple[ProposalStatus, ...] = ("pending",)
) -> bool:
    """Set a proposal to `stale` only while its status is one of `from_statuses`, in one conditional UPDATE.

    True when this call changed the row. A proposal decided in the meantime (approved, sent, rejected by
    another tab or thread) is left as it is, so stale marking never overwrites a decision.
    """
    marks = ",".join("?" * len(from_statuses))
    cur = con.execute(
        f"update proposals set status = 'stale', decided_at = ? where id = ? and status in ({marks})",
        (_now(con), proposal_id, *from_statuses),
    )
    con.commit()
    return cur.rowcount == 1


@dataclass(frozen=True)
class DecisionRow:
    id: int
    proposal_id: int
    action: str
    edit: Any
    reason: str | None
    created_at: str


def insert_decision(
    con: sqlite3.Connection, proposal_id: int, action: DecisionAction, edit: Any = None, reason: str | None = None
) -> int:
    cur = con.execute(
        "insert into decisions(proposal_id, action, edit_json, reason) values (?, ?, ?, ?)",
        (proposal_id, action, None if edit is None else _dumps(edit), reason),
    )
    con.commit()
    return int(cur.lastrowid)


def claim_proposal(
    con: sqlite3.Connection,
    proposal_id: int,
    action: DecisionAction,
    to_status: ProposalStatus,
    from_statuses: tuple[str, ...] = ("pending",),
    edit: Any = None,
    reason: str | None = None,
) -> int | None:
    """Atomically move a proposal from one of `from_statuses` to `to_status` and record the decision.

    One write transaction (`BEGIN IMMEDIATE`): a conditional `UPDATE ... WHERE id = ? AND status IN (...)`
    and, only when it changed exactly one row, the decision insert. Returns the decision id, or None when
    another caller moved the proposal first (the caller re-reads and reports the existing decision).
    """
    if con.in_transaction:
        con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        marks = ",".join("?" for _ in from_statuses)
        cur = con.execute(
            f"update proposals set status = ?, decided_at = datetime('now') where id = ? and status in ({marks})",
            (to_status, proposal_id, *from_statuses),
        )
        if cur.rowcount != 1:
            con.rollback()
            return None
        cur = con.execute(
            "insert into decisions(proposal_id, action, edit_json, reason) values (?, ?, ?, ?)",
            (proposal_id, action, None if edit is None else _dumps(edit), reason),
        )
        con.commit()
        return int(cur.lastrowid)
    except BaseException:
        con.rollback()
        raise


def list_decisions(con: sqlite3.Connection, proposal_id: int) -> list[DecisionRow]:
    rows = con.execute("select * from decisions where proposal_id = ? order by id", (proposal_id,)).fetchall()
    return [DecisionRow(r["id"], r["proposal_id"], r["action"], _loads(r["edit_json"]), r["reason"], r["created_at"]) for r in rows]


# ---------------------------------------------------------------- preferences (memory)


@dataclass(frozen=True)
class PreferenceRow:
    id: int
    kind: str
    value: Any
    active: bool
    created_at: str


def add_preference(con: sqlite3.Connection, kind: str, value: Any) -> int:
    cur = con.execute("insert into preferences(kind, value_json) values (?, ?)", (kind, _dumps(value)))
    con.commit()
    return int(cur.lastrowid)


def list_preferences(con: sqlite3.Connection, kind: str | None = None, active_only: bool = True) -> list[PreferenceRow]:
    sql, params = "select * from preferences where 1 = 1", []
    if kind is not None:
        sql += " and kind = ?"
        params.append(kind)
    if active_only:
        sql += " and active = 1"
    rows = con.execute(sql + " order by id", params).fetchall()
    return [PreferenceRow(r["id"], r["kind"], _loads(r["value_json"]), bool(r["active"]), r["created_at"]) for r in rows]


def deactivate_preference(con: sqlite3.Connection, preference_id: int) -> None:
    con.execute("update preferences set active = 0 where id = ?", (preference_id,))
    con.commit()


def set_club_profile(con: sqlite3.Connection, league_id: str, league_name: str) -> int:
    """Replace the active club profile (one at a time). league_name is the display name, e.g. "LaLiga"."""
    con.execute("update preferences set active = 0 where kind = ? and active = 1", (CLUB_PROFILE,))
    return add_preference(con, CLUB_PROFILE, {"league_id": league_id, "league_name": league_name})


def set_own_club(con: sqlite3.Connection, name: str, league_id: str, league_name: str) -> int:
    """Replace the active club profile with a club the user typed: display text, no club_id. The caller cleans
    `name` (backend/agent/memory.py); it is stored as JSON through a bound parameter, never built into SQL."""
    con.execute("update preferences set active = 0 where kind = ? and active = 1", (CLUB_PROFILE,))
    return add_preference(con, CLUB_PROFILE, {"league_id": league_id, "league_name": league_name, "own_club_name": name})


def replace_preference(con: sqlite3.Connection, kind: str, value: Any) -> int:
    """Store `value` as the one active preference of `kind` (a profile default), replacing any earlier one."""
    con.execute("update preferences set active = 0 where kind = ? and active = 1", (kind,))
    return add_preference(con, kind, value)


def clear_preferences(con: sqlite3.Connection, kind: str) -> None:
    """Deactivate every active preference of `kind`."""
    con.execute("update preferences set active = 0 where kind = ? and active = 1", (kind,))
    con.commit()


def club_profile_line(con: sqlite3.Connection) -> str | None:
    """The parse memory line for the active club profile, "Our club plays in LaLiga (ES1)", or None. A club the
    user typed is named: "Our club, Atletico Barrio, plays in LaLiga (ES1)"."""
    prefs = list_preferences(con, CLUB_PROFILE)
    if not prefs:
        return None
    v = prefs[-1].value
    league_id = v.get("league_id") if isinstance(v, dict) else None
    if not league_id:  # malformed preference: no memory line rather than a failed run
        return None
    league = f"{v.get('league_name') or league_id} ({league_id})"
    if v.get("own_club_name"):
        return f"Our club, {v['own_club_name']}, plays in {league}"
    return f"Our club plays in {league}"


# ---------------------------------------------------------------- watches


@dataclass(frozen=True)
class WatchRow:
    id: int
    spec_id: int
    last_solution_hash: str | None
    active: bool
    created_at: str


def insert_watch(con: sqlite3.Connection, spec_id: int, last_solution_hash: str | None = None) -> int:
    cur = con.execute("insert into watches(spec_id, last_solution_hash) values (?, ?)", (spec_id, last_solution_hash))
    con.commit()
    return int(cur.lastrowid)


def list_watches(con: sqlite3.Connection, active_only: bool = True) -> list[WatchRow]:
    sql = "select * from watches" + (" where active = 1" if active_only else "") + " order by id"
    return [WatchRow(r["id"], r["spec_id"], r["last_solution_hash"], bool(r["active"]), r["created_at"]) for r in con.execute(sql)]


def set_watch_hash(con: sqlite3.Connection, watch_id: int, solution_hash: str) -> None:
    con.execute("update watches set last_solution_hash = ? where id = ?", (solution_hash, watch_id))
    con.commit()


def deactivate_watch(con: sqlite3.Connection, watch_id: int) -> None:
    con.execute("update watches set active = 0 where id = ?", (watch_id,))
    con.commit()


# ---------------------------------------------------------------- meta


def delete_meta(con: sqlite3.Connection, key: str) -> None:
    con.execute("delete from meta where key = ?", (key,))
    con.commit()


def get_meta(con: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    r = con.execute("select value from meta where key = ?", (key,)).fetchone()
    return r["value"] if r else default


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("insert into meta(key, value) values (?, ?) on conflict(key) do update set value = excluded.value", (key, value))
    con.commit()
