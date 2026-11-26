"""Watches and the simulated-clock replay.

A watch is a saved problem (a Spec). Re-solving a watch runs the same Spec through `run_request` at a
new date, with memory applied and no parse call, and logs a run with trigger "event" (replay) or
"schedule" (upstream trigger). A proposal is queued only when the answer changes, with one exception:
after a data_version change, a watch whose latest draft was just marked stale gets a fresh proposal on
the new version even when its picks are the same, so the human re-confirms on fresh data.

"The answer changed" is `solution_hash`: the solver status plus the sorted ids of the picked players.
It leaves out everything else in the Solution: the objective value, prices and EV move with every
date, and pick citations carry the as-of date, so hashing them would report a change on every re-solve
even when the decision is the same. The run-level keys the orchestrator adds to `solutions.json`
(explanation, rigor, backtest) are never hashed.

Per-watch state lives in `meta` under `watch.<id>` (JSON), because `run_request` writes a new spec row
on every run and the `watches` row only holds the base spec id and the last hash:
{"base_spec_id", "base_spec", "spec_id", "run_id", "as_of", "solution_hash", "pick_ids", "pick_names",
"status", "last_error", "last_run_id", "last_check"}. `last_check` records the latest re-solve (its date, trigger,
interval, how many dated rows started it, and whether the answer changed), so the Queue can say "checked, no change". `base_spec` is the Spec as parsed, before memory, so each
re-solve applies the memory active at that moment: removing a preference reaches the watch.

A re-solve never calls the model. When the pick set is unchanged (the re-confirm proposal after a
data_version change included) nothing is explained (`run_request(explain_when=...)` returns False). When
the picks changed, both a replay step (trigger "event", the panel's "+30 d") and the background job
(trigger "schedule") store the explanation as pending (`DEFER`), made once, when someone opens the run
(`orchestrator.explain_run`), as on the Ask page. So neither the six-hour job nor a clock advance spends
the API key on its own (review B-I6), and "+30 d" answers at once.

Setting the clock back does not touch watch state. Before a watch is compared at a date earlier than the
answer it holds, `_baseline` reseeds it with a solve as of that date (no proposal, no model call), so a
replay after a rewind starts from "before" as of the new start, never from an answer made with later
data, and the demo can be repeated.

A new proposal for a watch marks that watch's older pending proposals `stale`, so two contradictory answers can never both be approved.

`advance(days)` moves the clock from `start` to `end` (capped at the snapshot's last valuation date)
and reads only real dated rows with start <= date < end: `player_valuations` and `transfers` rows of
players in each watch's current picks or its candidate pool at `start`. A watch with no such row is
not re-solved. A watch with rows is re-solved as of `end`. The interval matches what the data layer
can see (`date < as_of`): a row dated exactly `start` was invisible to the solve at `start` and is
counted now, and a row dated exactly `end` is left to the next advance, whose re-solve can see it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Collection, Iterator, Literal

from backend.agent import memory as agent_memory
from backend.agent.orchestrator import DEFER, SOLVED, ExplainFn, run_request
from backend.agent.spec import Spec
from backend.approvals.payload import positions as _positions
from backend.approvals.payload import shortlist_payload
from backend.scheduler import clock
from backend.solver.solution import Solution
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry
from backend.tools.registry import ToolLog

EVENTS_KEPT = 25  # events stored in a proposal payload; `events_total` counts all of them
KIND_CHANGED = "shortlist_to_club"
KIND_INFEASIBLE = "watch_alert"


@contextmanager
def _conn(db: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
    if db is not None:
        yield db
        return
    con = connect()
    try:
        yield con
    finally:
        con.close()


def solution_hash(sol: Solution | None) -> str | None:
    if sol is None:
        return None
    key = {"status": sol.status, "picks": sorted(int(p.player_id) for p in sol.picks)}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def _state_key(watch_id: int) -> str:
    return f"watch.{watch_id}"


def watch_state(watch_id: int, *, db: sqlite3.Connection | None = None) -> dict:
    with _conn(db) as con:
        v = repo.get_meta(con, _state_key(watch_id))
    return json.loads(v) if v else {}


def _save_state(con: sqlite3.Connection, watch_id: int, state: dict) -> None:
    repo.set_meta(con, _state_key(watch_id), json.dumps(state, sort_keys=True))


def _state_from(base_spec_id: int, base_spec: dict, spec_id: int, run_id: int | None, as_of: date,
                sol: Solution | None, reader: dict | None = None) -> dict:  # fmt: skip
    """`reader` is the label of the reader that read the watched question ({"reader": "offline", ...}), kept so
    every re-solve of the same Spec carries it."""
    return {
        "reader": reader if reader and reader.get("reader") else None,
        "base_spec_id": base_spec_id,
        "base_spec": base_spec,
        "spec_id": spec_id,
        "run_id": run_id,
        "as_of": as_of.isoformat(),
        "solution_hash": solution_hash(sol),
        "status": sol.status if sol else None,
        "pick_ids": [int(p.player_id) for p in sol.picks] if sol else [],
        "pick_names": [p.name for p in sol.picks] if sol else [],
    }


def _why_not_solved(res) -> str:
    """The watch's last_error: the error, or the question a re-solve now asks (say the club profile default it
    relied on was removed since), so the Queue says why it stopped."""
    q = res.spec.clarification_question if res.spec is not None else None
    if res.status == "needs_clarification" and q:
        return f"the problem now needs an answer: {q}"
    return res.error or res.status


def add_watch(spec_id: int, *, db: sqlite3.Connection | None = None) -> int:
    """Save a solved problem as a watch, seeded with its latest stored solution."""
    with _conn(db) as con:
        spec = repo.get_spec(con, spec_id)
        if spec is None:
            raise KeyError(f"no spec {spec_id}")
        row = repo.latest_solution_for_spec(con, spec_id)
        sol = row.solution if row else None
        parsed = (row.payload.get("parsed_spec") if row else None) or spec.model_dump(mode="json")
        run = repo.latest_run_for_spec(con, spec_id)
        reader = ({"reader": row.payload["reader"], "reader_reason": row.payload.get("reader_reason")}
                  if row and row.payload.get("reader") else None)  # fmt: skip
        wid = repo.insert_watch(con, spec_id, solution_hash(sol))
        _save_state(con, wid, _state_from(spec_id, parsed, spec_id, run.id if run else None, spec.as_of, sol, reader))
        return wid


def watch_run(run_id: int, *, db: sqlite3.Connection | None = None) -> int:
    """Save the problem of a finished run as a watch (the UI's "watch this")."""
    with _conn(db) as con:
        run = repo.get_run(con, run_id)
        if run is None or run.spec_id is None:
            raise KeyError(f"run {run_id} has no spec to watch")
        return add_watch(run.spec_id, db=con)


# ---------------------------------------------------------------- events

_EVENTS_SQL = """
select 'player_valuations' as tbl, v.player_id, p.name, cast(v.date as date) as d,
       cast(v.market_value_in_eur as double) as amount_eur, null as from_club, null as to_club
from player_valuations v join players p using (player_id)
where cast(v.date as date) >= $start and cast(v.date as date) < $end and list_contains($ids, v.player_id)
union all
select 'transfers' as tbl, t.player_id, p.name, cast(t.transfer_date as date) as d,
       cast(t.transfer_fee as double) as amount_eur, t.from_club_name, t.to_club_name
from transfers t join players p using (player_id)
where cast(t.transfer_date as date) >= $start and cast(t.transfer_date as date) < $end
  and list_contains($ids, t.player_id)
order by d, player_id, tbl
"""


def find_events(cur, player_ids: list[int], start: date, end: date) -> list[dict]:
    """Real dated rows for these players with start <= date < end, oldest first (what a solve as of `end`
    can see that a solve as of `start` could not)."""
    ids = sorted({int(i) for i in player_ids})
    if not ids or end <= start:
        return []
    rows = cur.execute(_EVENTS_SQL, {"start": start, "end": end, "ids": ids}).fetchall()
    out = []
    for tbl, pid, name, d, amount, frm, to in rows:
        ev = {"table": tbl, "player_id": int(pid), "player_name": name, "date": d.isoformat()}
        if tbl == "player_valuations":
            ev["market_value_eur"] = None if amount is None else int(amount)
        else:
            ev |= {"fee_eur": None if amount is None else int(amount), "from_club": frm, "to_club": to}
        out.append(ev)
    return out


def _watch_players(cur, spec: Spec, state: dict, at: date) -> list[int]:
    pool = registry.query_players(spec.model_copy(update={"as_of": at}), con=cur).data
    return sorted(set(state.get("pick_ids") or []) | {int(i) for i in pool["player_id"]})


# ---------------------------------------------------------------- re-solving


def _event_summary(events: list[dict]) -> str:
    vals = sum(e["table"] == "player_valuations" for e in events)
    moves = len(events) - vals
    return f"{len(events)} dated rows ({vals} valuation updates, {moves} transfers)"


def _baseline(w: repo.WatchRow, at: date, *, db: sqlite3.Connection) -> tuple[repo.WatchRow | None, dict]:
    """The watch ready to be compared at `at`: when its stored answer is dated after `at` (the clock was set
    back), it is reseeded with a baseline solve as of `at` first. The baseline files no proposal and calls no
    model (its explanation waits, as on the Ask page), so a later answer never stands in for "before".
    Returns (None, state) when the baseline solve failed; that watch is skipped until a solve succeeds."""
    state = watch_state(w.id, db=db)
    held = state.get("as_of")
    if not held or date.fromisoformat(held) <= at:
        return w, state
    base_json = state.get("base_spec")
    base = Spec.model_validate(base_json) if base_json else repo.get_spec(db, w.spec_id)
    base_json = base_json or base.model_dump(mode="json")

    def same_spec(text: str, a: date, mem: list[str]):
        return base.model_copy(update={"as_of": a}, deep=True), None

    res = run_request(base.source_text, at, "event", parse=same_spec, explain=_no_call, db=db,
                      explain_when=lambda sol: DEFER, reader=state.get("reader"))  # fmt: skip
    if res.status not in SOLVED or res.solution is None:  # an infeasible re-solve is an answer, not a failure
        state |= {"last_error": _why_not_solved(res), "last_run_id": res.run_id}
        _save_state(db, w.id, state)
        return None, state
    spec_id = repo.get_run(db, res.run_id).spec_id
    state = _state_from(w.spec_id, base_json, spec_id, res.run_id, at, res.solution, state.get("reader"))
    _save_state(db, w.id, state)
    new_hash = solution_hash(res.solution)
    repo.set_watch_hash(db, w.id, new_hash)
    return dataclasses.replace(w, last_solution_hash=new_hash), state


def _no_call(spec, payload):  # the baseline defers its explanation, so this is never reached
    raise RuntimeError("a reseed never calls the model")


def resolve_watch(
    w: repo.WatchRow,
    as_of: date,
    trigger: Literal["event", "schedule"],
    *,
    db: sqlite3.Connection,
    explain: ExplainFn | None = None,
    events: list[dict] | None = None,
    interval: tuple[date, date] | None = None,
    why: str | None = None,
    refresh: Collection[int] = (),
) -> int | None:
    """Re-solve one watch as of `as_of`. Returns a new proposal id when the answer changed, else None.

    `refresh` holds proposal ids just marked stale by a data_version change (the upstream switch). When
    this watch's latest proposal is one of them, a re-solve with the same picks still creates a proposal,
    stamped with the new data_version, so the human re-confirms on fresh data and the queue does not lose
    the draft. Within one data_version a proposal is created only when the answer changed.
    """
    w, state = _baseline(w, interval[0] if interval else as_of, db=db)
    if w is None:
        return None
    mine = [p for p in repo.list_proposals(db) if isinstance(p.payload, dict) and p.payload.get("watch_id") == w.id]
    latest = max(mine, key=lambda p: p.id) if mine else None
    renew = latest is not None and latest.id in set(refresh) and latest.status == "stale"
    base_json = state.get("base_spec")
    base = Spec.model_validate(base_json) if base_json else repo.get_spec(db, w.spec_id)
    base_json = base_json or base.model_dump(mode="json")

    def same_spec(text: str, a: date, mem: list[str]):
        return base.model_copy(update={"as_of": a}, deep=True), None  # memory is applied by run_request

    def changed(sol: Solution) -> bool:  # decides whether a proposal is queued
        return renew or solution_hash(sol) != w.last_solution_hash

    def explain_when(sol: Solution):
        if solution_hash(sol) == w.last_solution_hash:
            return False  # same picks (a re-confirm included): no model call
        # Stored as pending and written when someone opens the run (orchestrator.explain_run), as on the Ask
        # page: the six-hour job never spends the key, and a clock advance answers at once, under ADVANCE_LOCK.
        return DEFER

    res = run_request(base.source_text, as_of, trigger, parse=same_spec, explain=explain, db=db,
                      explain_when=explain_when, reader=state.get("reader"))  # fmt: skip
    if res.status not in SOLVED or res.solution is None:  # an infeasible re-solve is an answer, not a failure
        state |= {"last_error": _why_not_solved(res), "last_run_id": res.run_id}
        _save_state(db, w.id, state)
        return None
    sol = res.solution
    new_hash = solution_hash(sol)
    run = repo.get_run(db, res.run_id)
    spec_id = run.spec_id
    new_state = _state_from(w.spec_id, base_json, spec_id, res.run_id, as_of, sol, state.get("reader"))
    # What this re-solve looked at, for the Queue's "checked, no change" line (backend/api/proactive.py).
    new_state["last_check"] = {
        "as_of": as_of.isoformat(), "trigger": trigger, "changed": False,
        "events_total": len(events) if events is not None else None,
        "interval": [interval[0].isoformat(), interval[1].isoformat()] if interval else None,
        "run_id": res.run_id, "data_version": run.data_version,
    }  # fmt: skip
    if not changed(sol):
        _save_state(db, w.id, new_state)
        return None

    before = ", ".join(state.get("pick_names") or []) or "no pick"
    after = ", ".join(p.name for p in sol.picks) or "no pick"
    cause = why or (f"after {_event_summary(events)} between {interval[0].isoformat()} and {interval[1].isoformat()}"
                    if events and interval else "")  # fmt: skip
    # The Spec this re-solve solved, memory applied: a budget or positions from the club profile are in it (the
    # stored base is the Spec as parsed, which may hold budget 0 and no position), as they were at this re-solve.
    solved = res.spec or base
    head = f"Watch W-{w.id} ({_positions(solved)}, budget EUR {solved.constraints.budget_eur:,}) re-solved as of {as_of.isoformat()} {cause}."
    profile = [n.removesuffix(agent_memory.PROFILE_NOTE_TAIL) for n in solved.applied_from_memory
               if n.endswith(agent_memory.PROFILE_NOTE_TAIL)]  # fmt: skip
    if profile:
        head += f" From your club profile: {'; '.join(profile)}."
    reason = f"{head} The answer changed from {before} to {after}."
    renewed = latest if renew and new_hash == w.last_solution_hash else None
    if renewed is not None:
        reason = (f"{head} The answer is unchanged ({after}), but the earlier draft P-{renewed.id} was made on data "
                  f"{renewed.data_version} and is stale. Re-confirm it on the new data.")  # fmt: skip
    reason = reason.replace("  ", " ")
    if sol.picks:
        kind = KIND_CHANGED
        title = (f"Re-confirm the {_positions(solved)} pick on new data: {after}" if renewed is not None
                 else f"Send the updated {_positions(solved)} pick to the club: {after}")  # fmt: skip
        # The shared builder (also used by the ask and the MCP server): each pick with its own price, and for
        # a squad the total, never the top pick's price standing in for the squad.
        payload: dict = shortlist_payload(db, res.run_id, source="watch", title=title, reason=reason) or {}
        if not payload.get("picks"):
            raise RuntimeError(f"run {res.run_id} solved with picks but its stored solution has none")
    else:
        kind = KIND_INFEASIBLE
        payload = {
            "title": f"Watch W-{w.id}: no candidate fits the {_positions(solved)} problem any more",
            "reason": reason,
            "note": sol.deciding_constraint or "",
        }
    payload |= {
        "watch_id": w.id,
        "spec_id": spec_id,
        "as_of": as_of.isoformat(),
        "trigger": trigger,
        "solution_hash": new_hash,
        "previous_solution_hash": w.last_solution_hash,
        "previous_pick": before,
        # The answer the watch held before this re-solve, so the Queue can show before and after from the stored
        # runs (backend/api/proactive.py). Proposals made before these keys existed fall back to `previous_pick`.
        "previous_run_id": state.get("run_id"),
        "previous_pick_ids": [int(i) for i in state.get("pick_ids") or []],
    }
    if renewed is not None:
        payload["renews"] = renewed.id
    if interval:
        payload["interval"] = [interval[0].isoformat(), interval[1].isoformat()]
    if events is not None:
        payload["events_total"] = len(events)
        picked = {p.player_id for p in sol.picks} | set(state.get("pick_ids") or [])
        first = [e for e in events if e["player_id"] in picked] + [e for e in events if e["player_id"] not in picked]
        payload["events"] = first[:EVENTS_KEPT]
    for old in mine:  # the newer answer replaces this watch's older drafts (only those still pending)
        if old.status == "pending":
            repo.mark_proposal_stale(db, old.id)
    pid = ToolLog(db, res.run_id).call("propose_action", registry.propose_action, res.run_id, kind, payload, db=db).data["proposal_id"]
    repo.set_watch_hash(db, w.id, new_hash)
    new_state["last_check"] |= {"changed": True, "proposal_id": int(pid)}
    _save_state(db, w.id, new_state)
    return int(pid)


def _live_date() -> date:
    return min(date.today(), registry.vocab().data_end)


def advance(days: int, *, db: sqlite3.Connection | None = None, explain: ExplainFn | None = None) -> list[int]:
    """Move the simulated clock forward `days`, re-solve watches touched by real rows in between.

    Returns the ids of the proposals created (only where the answer changed). `explain` defaults to
    the live LLM explainer, as in `run_request`; tests inject a fake.
    """
    if days < 0:
        raise ValueError("the replay only moves forward; set the clock to go back")
    with _conn(db) as con:
        start = clock.get(db=con) if clock.is_simulated(db=con) else _live_date()
        end = min(start + timedelta(days=days), registry.vocab().data_end)
        if end <= start:
            return []
        clock.set(end, db=con)
        created: list[int] = []
        for w in repo.list_watches(con):
            spec = repo.get_spec(con, w.spec_id)
            w, state = _baseline(w, start, db=con)  # set back before the watch's answer: reseed it at `start`
            if w is None:
                continue
            cur = registry.duck()
            try:
                events = find_events(cur, _watch_players(cur, spec, state, start), start, end)
            finally:
                cur.close()
            if not events:
                continue
            pid = resolve_watch(w, end, "event", db=con, explain=explain, events=events, interval=(start, end))
            if pid is not None:
                created.append(pid)
        return created


def resolve_all(
    trigger: Literal["event", "schedule"] = "schedule",
    *,
    db: sqlite3.Connection | None = None,
    explain: ExplainFn | None = None,
    why: str | None = None,
    refresh: Collection[int] = (),
) -> list[int]:
    """Re-solve every active watch at the current clock (the upstream trigger's path). Returns new proposal ids.

    `refresh`: proposal ids just staled by a data_version change; see `resolve_watch`.
    """
    with _conn(db) as con:
        as_of = clock.get(db=con) if clock.is_simulated(db=con) else _live_date()
        out = []
        for w in repo.list_watches(con):
            pid = resolve_watch(w, as_of, trigger, db=con, explain=explain, why=why, refresh=refresh)
            if pid is not None:
                out.append(pid)
        return out
