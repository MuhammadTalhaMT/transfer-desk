"""Stdio MCP server exposing the decision tools to an external agent (Claude Desktop, Claude Code).

Tools: query_players, player_history, estimate_value, style_similarity, squad_as_of, solve_spec,
budget_curve, backtest_spec, propose_action, list_watches. There is deliberately no approve, reject or send tool: `propose_action` only queues a
pending proposal built from a stored solution, and a human approves it in the control panel.

Every call goes through `ToolLog`, so it lands in `tool_calls` like an orchestrator call. Because
`tool_calls.run_id` is NOT NULL, the server opens one run per MCP session (trigger "user", on the
first tool call) and closes it with status "ok" on shutdown.

Inputs: dates are ISO strings (YYYY-MM-DD). A Spec is passed as a JSON object, parsed with
`backend.agent.spec.Spec` and checked by `backend.agent.validator`; a Spec that needs clarification
or is unsupported is refused with the question or reason. Failures come back as a plain message
(`is_error` set), never a traceback. No Anthropic API call is made anywhere in this module.

Run: `uv run python -c "from backend.mcp_server.server import main; main()"` (`tda mcp` wraps `main`).
"""

from __future__ import annotations

import functools
import json
import math
import sqlite3
import threading
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ValidationError

from backend.agent import memory
from backend.agent.spec import Spec
from backend.agent.validator import validate
from backend.approvals.payload import shortlist_payload
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry
from backend.tools.registry import ToolLog, ToolResult

SERVER_NAME = "transfer-decision-agent"
TOOL_NAMES = (
    "query_players", "player_history", "estimate_value", "style_similarity", "squad_as_of", "solve_spec",
    "budget_curve", "backtest_spec", "propose_action", "list_watches",
)  # fmt: skip
ALLOWED_PROPOSAL_KINDS = ("shortlist_to_club",)  # the only action a client can queue; the server builds the payload
MAX_NOTE_CHARS = 500
MAX_PLAYER_IDS = 500
MIN_MODEL_DATE = date(2017, 7, 1)  # earliest decision date the value model can be trained for (two cohorts)
MAX_ROWS = 50  # rows of a table returned to the caller; row_count always reports the full size
MAX_HISTORY_ROWS = 100


# ---------------------------------------------------------------- conversion


def _plain(v: Any, max_rows: int = MAX_ROWS) -> Any:
    """JSON-safe copy of a tool result: frames as capped record lists, models dumped, NaN as null."""
    if isinstance(v, pd.DataFrame):
        head = v.head(max_rows)
        return json.loads(head.to_json(orient="records", date_format="iso"))
    if isinstance(v, pd.Series):  # best first, so the cap keeps the most similar; NaN (no data) last
        name = v.name if isinstance(v.name, str) else "value"
        frame = v.rename(name).rename_axis(v.index.name or "player_id").sort_values(ascending=False, na_position="last")
        return _plain(frame.reset_index(), max_rows)
    if isinstance(v, BaseModel):
        return _plain(v.model_dump(mode="json"), max_rows)
    if isinstance(v, dict):
        return {str(k): _plain(x, max_rows) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x, max_rows) for x in v]
    if isinstance(v, date):
        return v.isoformat()
    if hasattr(v, "item"):
        return _plain(v.item(), max_rows)
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _envelope(res: ToolResult, max_rows: int = MAX_ROWS) -> dict:
    data = res.data
    truncated = isinstance(data, (pd.DataFrame, pd.Series)) and len(data) > max_rows
    return {
        "data": _plain(data, max_rows),
        "row_count": res.row_count,
        "truncated": truncated,
        "citations": [c.model_dump(mode="json") for c in res.citations],
    }


def _parse_date(text: str, field: str = "as_of") -> date:
    try:
        return date.fromisoformat(str(text).strip())
    except ValueError as exc:
        raise ToolError(f"{field} must be an ISO date such as 2022-07-01, got {text!r}.") from exc


def _check_range(d: date, *, earliest: date | None = None) -> date:
    """Refuse a date outside the snapshot (validator range) or before `earliest`, before any work is done."""
    vocab = registry.vocab()  # the active snapshot, as the panel uses (review B-I2)
    lo = max(vocab.data_start, earliest) if earliest else vocab.data_start
    if not lo <= d <= vocab.data_end:
        raise ToolError(
            f"as_of {d.isoformat()} is outside the supported range {lo.isoformat()} to {vocab.data_end.isoformat()}"
            " (the span of the data snapshot" + (", and the earliest date the value model can be trained for)." if earliest else ").")
        )
    return d


def _parse_spec(raw: dict, club: dict | None = None) -> Spec:
    """Spec from a JSON object, validated by the contract and by the deterministic validator.

    `club` is the active club profile (`memory.club_profile`). The buying club comes from that profile only, as
    in the panel, where a parser-set club_id is stripped: a constraints.club_id that is not the profile's club is
    refused here."""
    try:
        spec = Spec.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'spec'}: {e['msg']}" for e in exc.errors()
        )
        raise ToolError(f"The Spec is not valid: {problems}") from exc
    cid = spec.constraints.club_id
    if cid is not None:
        own = (club or {}).get("club_id")
        if own is None:
            raise ToolError(
                f"constraints.club_id {cid} is not allowed: the buying club comes from the club profile, and the "
                "profile names no club. Leave club_id out, or set the club in the control panel."
            )
        if int(own) != int(cid):
            raise ToolError(
                f"constraints.club_id {cid} does not match the club profile ({club.get('club_name', 'club')}, club "
                f"{own}). The buying club comes from the club profile only; leave club_id out or use {own}."
            )
    checked = validate(spec, registry.vocab())
    if checked.status == "unsupported":
        raise ToolError(f"The Spec is not supported: {checked.unsupported_reason or 'no reason given'}")
    if checked.status == "needs_clarification":
        raise ToolError(f"The Spec needs clarification before it can be used: {checked.clarification_question}")
    return checked


# ---------------------------------------------------------------- server


class Session:
    """State of one MCP session: the SQLite handle, the run row and a lock serialising tool calls."""

    def __init__(self, db_path: Path | None = None):
        self._db_path = db_path
        self._db: sqlite3.Connection | None = None
        self._run_id: int | None = None
        self._errored = False
        self._lock = threading.Lock()

    def _ensure(self) -> tuple[sqlite3.Connection, int]:
        if self._db is None:
            self._db = connect(self._db_path)
        if self._run_id is None:
            self._run_id = repo.insert_run(self._db, "user")
            repo.update_run(self._db, self._run_id, model="MCP session")
        return self._db, self._run_id

    def call(self, name: str, fn: Any, *args: Any, needs_db: bool = False, needs_run: bool = False, **kwargs: Any) -> ToolResult:
        with self._lock:
            db, run_id = self._ensure()
            if needs_db:
                kwargs["db"] = db
            if needs_run:
                kwargs["run_id"] = run_id
            try:
                return ToolLog(db, run_id).call(name, fn, *args, **kwargs)
            except ToolError:
                self._errored = True
                raise
            except registry.ToolError as exc:
                self._errored = True
                raise ToolError(str(exc)) from exc
            except (ValueError, KeyError) as exc:
                self._errored = True
                raise ToolError(f"{name} could not answer: {exc}") from exc
            except Exception:
                self._errored = True
                raise

    def club_profile(self) -> dict | None:
        """The active club profile, read from the session's SQLite file (no run is opened for it)."""
        with self._lock:
            if self._db is None:
                self._db = connect(self._db_path)
            return memory.club_profile(db=self._db)

    def mark_error(self) -> None:
        self._errored = True

    @property
    def run_id(self) -> int | None:
        return self._run_id

    def close(self) -> None:
        """Mark the session's run ok (error if any tool call failed) and release the SQLite handle. Safe to call twice."""
        with self._lock:
            if self._db is not None:
                if self._run_id is not None:
                    repo.update_run(self._db, self._run_id, status="error" if self._errored else "ok")
                self._db.close()
                self._db = None


def _propose(kind: str, target_run_id: int, note: str | None, *, db: sqlite3.Connection) -> ToolResult:
    """Pending proposal built only from the stored ok solution of `target_run_id`; client text is the note alone."""
    run = repo.get_run(db, target_run_id)
    if run is None:
        raise ToolError(f"No run with id {target_run_id}.")
    sol = repo.latest_solution_for_spec(db, run.spec_id) if run.status == "ok" and run.spec_id else None
    if sol is None or sol.solution.status != "optimal" or not sol.solution.picks:
        raise ToolError(f"Run {target_run_id} has no solved result with picks (status {run.status!r}); nothing to propose.")
    if not run.data_version:
        raise ToolError(f"Run {target_run_id} does not record a data version, so a proposal cannot be checked for staleness.")
    payload = shortlist_payload(db, target_run_id, source="mcp")  # the builder the panel and the replay use
    if payload is None:
        raise ToolError(f"Run {target_run_id} has no stored question to build a proposal from.")
    payload["untrusted_note"] = note.strip() if note and note.strip() else None
    pid = repo.insert_proposal(db, target_run_id, kind, payload, run.data_version)
    return ToolResult({"proposal_id": pid, "status": "pending"}, [c for p in sol.solution.picks for c in p.citations], len(sol.solution.picks))


def _scored_pool(spec: Spec, cur: Any) -> pd.DataFrame:
    """The as-of pool for the Spec, scored (the orchestrator's first two steps)."""
    pool = registry.query_players(spec, con=cur).data
    return registry.estimate_value(
        pool["player_id"].tolist(), spec.as_of, target_league=spec.constraints.target_league, pool=pool, con=cur
    ).data  # fmt: skip


def _style_for(spec: Spec) -> ToolResult:
    """Style similarity of the Spec's pool to its `similar_to` reference. `registry.style_similarity` reads only the
    candidates' ids from `scored`, so the as-of pool from `query_players` is passed and no value model is trained."""
    cur = registry.duck()
    if spec.constraints.similar_to is None:  # refuse before any work
        raise registry.ToolError("style_similarity needs a style reference: similar_to is not set on the Spec.")
    return registry.style_similarity(spec, scored=registry.query_players(spec, con=cur).data, con=cur)


def _curve_for(spec: Spec) -> ToolResult:
    """The Spec solved, then re-solved at other budgets over the same pool (the orchestrator's steps)."""
    cur = registry.duck()
    c = spec.constraints
    scored = _scored_pool(spec, cur)
    if c.similar_to is not None:
        scored = registry.with_style(spec, scored, con=cur)
    squad = None
    if c.squad_places_free is not None:
        if c.club_id is None:
            raise registry.ToolError("The squad rule (squad_places_free) needs the buying club: set the club in the "
                                     "control panel, or leave squad_places_free unset.")  # fmt: skip
        squad = registry.squad_as_of(c.club_id, spec.as_of, target_league=c.target_league, con=cur).data
    sol = registry.solve_spec(spec, scored=scored, squad=squad, con=cur).data
    return registry.budget_curve(spec, scored=scored, solution=sol, squad=squad)


def build_server(db_path: Path | None = None) -> tuple[MCPServer, Session]:
    """The MCP server and its session. `db_path` overrides state/app.db (tests)."""
    session = Session(db_path)
    server = MCPServer(SERVER_NAME)

    def tool(fn: Any) -> Any:
        """Register `fn` and flag the session when it refuses, so the run closes as "error"."""

        @functools.wraps(fn)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            try:
                return fn(*args, **kwargs)
            except ToolError:
                session.mark_error()
                raise

        return server.tool()(wrapped)

    @tool
    def query_players(spec: dict) -> dict:
        """List the as-of candidate pool for a Spec (positions, budget, leagues). `spec` is the Spec JSON object; its as_of is an ISO date. Returns at most 50 rows plus the full row_count and citations."""
        s = _parse_spec(spec, session.club_profile())
        return _envelope(session.call("query_players", registry.query_players, s))

    @tool
    def player_history(player_id: int, as_of: str) -> dict:
        """Valuations, appearances and transfers of one player strictly before as_of (ISO date, YYYY-MM-DD)."""
        d = _check_range(_parse_date(as_of))
        res = session.call("player_history", registry.player_history, int(player_id), d)
        return _envelope(res, MAX_HISTORY_ROWS)

    @tool
    def estimate_value(player_ids: list[int], as_of: str, target_league: str | None = None) -> dict:
        """Growth quantiles, expected value, downside, P(fit) and P(beat pool) for players eligible on as_of (ISO date). target_league is a competition id such as ES1. Prices are for no particular buying club; query_players prices for the Spec's club. The first call for a new month trains a model and can take a minute or two."""
        d = _check_range(_parse_date(as_of), earliest=MIN_MODEL_DATE)
        if not player_ids:
            raise ToolError("player_ids is empty; give at least one player id.")
        if len(player_ids) > MAX_PLAYER_IDS:
            raise ToolError(f"Give at most {MAX_PLAYER_IDS} player ids per call, got {len(player_ids)}.")
        res = session.call(
            "estimate_value", registry.estimate_value, [int(i) for i in player_ids], d, target_league=target_league
        )
        return _envelope(res)

    @tool
    def style_similarity(spec: dict) -> dict:
        """Cosine similarity of each candidate's EA FC profile to the Spec's style reference (constraints.similar_to), as of the Spec's as_of. Returns player_id and style_similarity, most similar first, at most 50 rows plus the full row_count (candidates at or above the threshold) and citations. Needs similar_to on the Spec. Builds the as-of pool itself; no value model is trained."""
        s = _parse_spec(spec, session.club_profile())
        res = session.call("style_similarity", _style_for, s)
        out = _envelope(res)
        out["threshold"] = res.data.attrs.get("threshold")
        out["reference"] = {"player_id": res.data.attrs.get("reference_id"), "name": res.data.attrs.get("reference_name"),
                            "ea_update": res.data.attrs.get("reference_ea_update")}  # fmt: skip
        return out

    @tool
    def squad_as_of(club_id: int, as_of: str, target_league: str | None = None) -> dict:
        """A club's squad on as_of (ISO date), scored with the same models and as-of data as the candidates (EV, price proxy, downside, P(fit)), so an own player compares with a candidate. club_id is a club id from the data; target_league is a competition id such as ES1. At most 50 rows plus the full row_count and citations. The first call for a new month trains a model and can take a minute or two."""
        d = _check_range(_parse_date(as_of), earliest=MIN_MODEL_DATE)
        res = session.call("squad_as_of", registry.squad_as_of, int(club_id), d, target_league=target_league)
        return _envelope(res)

    @tool
    def solve_spec(spec: dict) -> dict:
        """Solve the Spec's optimisation (best pick, runner-up, binding constraints, sensitivity). Builds the pool and value estimates itself; the first call for a new month trains a model and can take a minute or two."""
        s = _parse_spec(spec, session.club_profile())
        return _envelope(session.call("solve_spec", registry.solve_spec, s))

    @tool
    def budget_curve(spec: dict) -> dict:
        """The Spec solved at about ten budgets from a third of the asked one to double it, over the same pool and models as solve_spec: budget_eur, objective_eur, picks and which point is the asked one. Builds the pool and solves the Spec itself; the first call for a new month trains a model and can take a minute or two."""
        s = _parse_spec(spec, session.club_profile())
        return _envelope(session.call("budget_curve", _curve_for, s))

    @tool
    def backtest_spec(spec: dict) -> dict:
        """Backtest evidence for the Spec's problem type and positions, from reports/backtest.json. Says so when the report has not been generated."""
        s = _parse_spec(spec, session.club_profile())
        return _envelope(session.call("backtest_spec", registry.backtest_spec, s))

    @tool
    def propose_action(kind: str, run_id: int, note: str | None = None) -> dict:
        """Queue a PENDING shortlist proposal from the stored solution of an earlier run (kind "shortlist_to_club"). The server builds the payload (picks, figures, citations, data version) from that run; you supply only the run id and an optional note of at most 500 characters. Nothing is sent: a human approves or rejects it in the control panel. This server cannot approve."""
        if kind not in ALLOWED_PROPOSAL_KINDS:
            raise ToolError(f"Unknown kind {kind!r}. Allowed kinds: {', '.join(ALLOWED_PROPOSAL_KINDS)}.")
        if note is not None and len(note) > MAX_NOTE_CHARS:
            raise ToolError(f"note is {len(note)} characters; the limit is {MAX_NOTE_CHARS}.")
        res = session.call("propose_action", _propose, kind, int(run_id), note, needs_db=True)
        return _envelope(res)

    @tool
    def list_watches() -> dict:
        """List the active watches (saved Specs re-checked when upstream data changes)."""
        return _envelope(session.call("list_watches", registry.list_watches, needs_db=True))

    return server, session


def main() -> None:
    """Run the server on stdio until the client disconnects, then close the session's run."""
    server, session = build_server()
    try:
        server.run(transport="stdio")
    finally:
        session.close()


if __name__ == "__main__":
    main()
