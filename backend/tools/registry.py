"""Decision tools: pure functions over the as-of data layer, plus a logger that writes each call to `tool_calls`.

Each tool takes `as_of` (directly or through the Spec) and returns a `ToolResult`: the data, the
`Citation`s behind it and a row count. Tools read football data only through `backend.data`,
`backend.models` and `backend.solver`; none writes SQL against the snapshot itself.
`propose_action` and `list_watches` read and write app state in SQLite.

`ToolLog(con, run_id).call(name, fn, *args, **kwargs)` runs a tool and records tool, arguments
(summarised: a Spec as JSON, a frame as its row count, a long id list as count plus head), a sha256
of the result, the row count, the citations and the duration. `tool_calls.run_id` is NOT NULL, so a
standalone caller (the MCP server) inserts a run first with `repo.insert_run` and logs against it.

Model bundles: `bundle_for(con, as_of)` trains on the first of as_of's month (the test date), so
every training and calibration outcome predates as_of, and caches the bundle in memory and on disk
under `state/models/agent-bundle-<data_version>-<code hash>-<test date>.joblib`; the code hash covers
backend/data, backend/models and config.py, and an unreadable cache file counts as a miss. A test date before 2017-07-01
leaves fewer than two training cohorts and raises `ToolError` with a plain message.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

import duckdb
import pandas as pd
from pydantic import BaseModel

from backend.agent.spec import Spec
from backend.config import settings
from backend.data import asof
from backend.data.citation import Citation
from backend.data.duck import data_version_of, open_duck
from backend.models.score import ModelBundle, train_models
from backend.solver.milp import solve
from backend.solver.solution import Solution
from backend.store import repo

BUNDLE_DIR = settings.state_dir / "models"
BACKTEST_JSON = settings.reports_dir / "backtest.json"


class ToolError(RuntimeError):
    """A tool could not answer; the message is written for the user."""


@dataclass
class ToolResult:
    data: Any
    citations: list[Citation] = field(default_factory=list)
    row_count: int | None = None


# ---------------------------------------------------------------- connections and bundles

_lock = threading.Lock()
_duck: duckdb.DuckDBPyConnection | None = None
_bundles: dict[tuple[str, str, date], ModelBundle] = {}


def duck() -> duckdb.DuckDBPyConnection:
    """A cursor on the shared read-only snapshot connection (one cursor per call is thread safe)."""
    global _duck
    with _lock:
        if _duck is None:
            _duck = open_duck()
        return _duck.cursor()


def data_version() -> str:
    cur = duck()
    try:
        return data_version_of(cur)
    finally:
        cur.close()


def bundle_test_date(as_of: date) -> date:
    return as_of.replace(day=1)


def model_code_hash() -> str:
    """Hash of the code and settings a bundle depends on (data layer, models, config), so a code change
    retrains instead of reusing a stale pickle."""
    h = hashlib.sha256()
    root = settings.root / "backend"
    for p in sorted((root / "data").glob("*.py")) + sorted((root / "models").glob("*.py")) + [root / "config.py"]:
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def bundle_for(con: duckdb.DuckDBPyConnection, as_of: date) -> ModelBundle:
    dv = data_version_of(con)
    test = bundle_test_date(as_of)
    code = model_code_hash()
    key = (dv, code, test)
    if key in _bundles:
        return _bundles[key]
    path = BUNDLE_DIR / f"agent-bundle-{dv}-{code}-{test.isoformat()}.joblib"
    bundle = None
    if path.exists():
        try:
            bundle = ModelBundle.load(path)
        except Exception:  # unreadable or from an incompatible library version: retrain
            bundle = None
    if bundle is None:
        try:
            bundle = train_models(con, test)
        except ValueError as exc:
            raise ToolError(
                f"The value model cannot be trained for a decision dated {as_of.isoformat()}: it needs two "
                "seasons of outcomes before the date, so the earliest supported decision date is 2017-07-01. "
                f"({exc})"
            ) from exc
        tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
        bundle.save(tmp)
        os.replace(tmp, path)
    _bundles[key] = bundle
    return bundle


# ---------------------------------------------------------------- citations


def _pool_citations(as_of: date, dv: str, positions: list[str], target_league: str | None) -> list[Citation]:
    d = as_of.isoformat()
    pos = ",".join(positions) if positions else "all"
    out = [
        asof.cite("players", f"sub_position in [{pos}]", as_of, dv),
        asof.cite("player_valuations", f"latest per player with date<{d}, within 365 days", as_of, dv),
        asof.cite("appearances", f"date in [{d} - 365 days, {d})", as_of, dv),
        asof.cite("transfers", f"to_club_id with transfer_date<{d} (as-of club); fee-paid before {d} (price ratio)", as_of, dv),
        asof.cite("games", f"competition_type=domestic_league, date<{d} (as-of league)", as_of, dv),
    ]
    if target_league:
        out.append(asof.cite("transfers", f"summer movers into {target_league} before {d} (adaptation rate)", as_of, dv))
    return out


def _model_citation(bundle: ModelBundle, as_of: date) -> Citation:
    train = bundle.train_as_ofs
    key = (
        f"value/fit/beat models trained on cohorts {train[0].isoformat()} to {train[-1].isoformat()}, "
        f"calibrated on {bundle.calibration_as_of.isoformat()}, outcomes before {bundle.test_as_of.isoformat()}"
    )
    return Citation(table="model", key=key, as_of=as_of, data_version=bundle.data_version)


# ---------------------------------------------------------------- tools


def query_players(spec: Spec, *, con: duckdb.DuckDBPyConnection | None = None) -> ToolResult:
    """As-of candidate pool for the Spec's positions, filtered to `source_leagues` when that list is non-empty."""
    c = spec.constraints
    cur = con or duck()
    dv = data_version_of(cur)
    positions = sorted({s.position for s in c.slots})
    pool = asof.candidate_pool(cur, spec.as_of, positions, c.target_league, c.min_prev_minutes)
    if c.source_leagues:
        pool = pool[pool["league_id"].isin(c.source_leagues)].reset_index(drop=True)
    pool.attrs["data_version"] = dv
    cites = _pool_citations(spec.as_of, dv, positions, c.target_league)
    return ToolResult(pool, cites, len(pool))


def player_history(player_id: int, as_of: date, *, con: duckdb.DuckDBPyConnection | None = None) -> ToolResult:
    """Valuations, appearances and transfers of one player strictly before as_of."""
    h = asof.player_history(con or duck(), player_id, as_of)
    return ToolResult(h, list(h["citations"]), len(h["valuations"]) + len(h["appearances"]) + len(h["transfers"]))


def estimate_value(
    player_ids: list[int],
    as_of: date,
    *,
    target_league: str | None = None,
    pool: pd.DataFrame | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> ToolResult:
    """Growth quantiles, expected value, downside, P(fit) and P(beat pool) for players eligible on as_of.

    Scores rows of `pool` when given (the orchestrator passes the pool it just queried), otherwise
    builds the all-position pool with no minutes floor. Players absent from the as-of pool (no
    valuation in the year before as_of) are not scored.
    """
    cur = con or duck()
    dv = data_version_of(cur)
    ids = {int(i) for i in player_ids}
    if pool is None:
        pool = asof.candidate_pool(cur, as_of, [], target_league, 0)
    pool = pool[pool["player_id"].isin(ids)].reset_index(drop=True)
    pool.attrs["data_version"] = dv
    bundle = bundle_for(cur, as_of)
    scored = bundle.score(pool, as_of)
    scored.attrs["data_version"] = dv
    cites = [_model_citation(bundle, as_of)] + _pool_citations(as_of, dv, [], target_league)[1:2]
    return ToolResult(scored, cites, len(scored))


def solve_spec(spec: Spec, *, scored: pd.DataFrame | None = None, con: duckdb.DuckDBPyConnection | None = None) -> ToolResult:
    """Solve the Spec's MILP over the scored pool (built here when not given)."""
    if scored is None:
        cur = con or duck()
        pool = query_players(spec, con=cur).data
        scored = estimate_value(pool["player_id"].tolist(), spec.as_of, target_league=spec.constraints.target_league,
                                pool=pool, con=cur).data  # fmt: skip
    if "data_version" not in scored.attrs:
        scored.attrs["data_version"] = data_version_of(con) if con is not None else data_version()
    sol = solve(spec, scored)
    cites: list[Citation] = []
    for p in [*sol.picks, *([sol.runner_up] if sol.runner_up else [])]:
        cites += [c for c in p.citations if c not in cites]
    return ToolResult(sol, cites, len(sol.picks))


def _norm(s: Any) -> str:
    return str(s).strip().lower().replace("-", "_").replace(" ", "_")


def _find(obj: Any, key_pred: Callable[[str], bool]) -> Any:
    """First value under a key matching `key_pred`, searched breadth first through dicts."""
    queue = [obj]
    while queue:
        cur = queue.pop(0)
        if isinstance(cur, dict):
            for k, v in cur.items():
                if key_pred(_norm(k)):
                    return v
            queue.extend(v for v in cur.values() if isinstance(v, (dict, list)))
        elif isinstance(cur, list):
            queue.extend(v for v in cur if isinstance(v, (dict, list)))
    return None


def backtest_spec(spec: Spec, *, path: Path | None = None) -> ToolResult:
    """Backtest evidence for the Spec's problem type and positions from `reports/backtest.json`.

    Returns {"available": False, "reason": ...} when the report has not been generated. The report's
    shape is owned by the backtest task, so the lookup is by key name: the section named after the
    problem type, inside it the entries named after each requested position, and the headline block.
    """
    p = path or BACKTEST_JSON
    positions = sorted({s.position for s in spec.constraints.slots})
    if not p.exists():
        out = {"available": False, "reason": f"{p.name} not found; run `uv run tda backtest` to generate it"}
        return ToolResult(out, [], 0)
    report = json.loads(p.read_text())
    section = _find(report, lambda k: k == spec.problem_type) or {}
    by_pos = {}
    for pos in positions:
        hit = _find(section, lambda k, pos=pos: k == _norm(pos))
        if hit is not None:
            by_pos[pos] = hit
    out = {
        "available": True,
        "problem_type": spec.problem_type,
        "positions": by_pos,
        "problem_type_summary": {k: v for k, v in section.items() if not isinstance(v, (dict, list))}
        if isinstance(section, dict) else None,
        "headline": _find(report, lambda k: k.startswith("headline")),
        "data_version": report.get("data_version") if isinstance(report, dict) else None,
    }
    dv = out["data_version"] or "unknown"
    cites = [Citation(table="reports/backtest.json", key=f"{spec.problem_type};{','.join(positions)}",
                      as_of=spec.as_of, data_version=dv)]  # fmt: skip
    return ToolResult(out, cites, len(by_pos))


def propose_action(run_id: int | None, kind: str, payload: dict, *, db: sqlite3.Connection) -> ToolResult:
    """Queue a draft action for human approval. Nothing leaves the system until it is approved in the UI."""
    pid = repo.insert_proposal(db, run_id, kind, payload, data_version())
    return ToolResult({"proposal_id": pid, "status": "pending"}, [], 1)


def list_watches(*, db: sqlite3.Connection) -> ToolResult:
    rows = repo.list_watches(db)
    data = [{"id": w.id, "spec_id": w.spec_id, "last_solution_hash": w.last_solution_hash} for w in rows]
    return ToolResult(data, [], len(data))


# ---------------------------------------------------------------- logging

_HEAD = 20


def summarise_arg(v: Any) -> Any:
    if isinstance(v, BaseModel):
        return v.model_dump(mode="json")
    if isinstance(v, pd.DataFrame):
        return {"frame_rows": len(v)}
    if isinstance(v, (list, tuple)) and len(v) > _HEAD:
        return {"count": len(v), "head": [summarise_arg(x) for x in list(v)[:_HEAD]]}
    if isinstance(v, (list, tuple)):
        return [summarise_arg(x) for x in v]
    if isinstance(v, dict):
        return {str(k): summarise_arg(x) for k, x in v.items()}
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (sqlite3.Connection, duckdb.DuckDBPyConnection)):
        return None
    if hasattr(v, "item"):  # numpy scalar
        return v.item()
    return v


def result_hash(data: Any) -> str:
    h = hashlib.sha256()
    if isinstance(data, pd.DataFrame):
        h.update(pd.util.hash_pandas_object(data, index=False).values.tobytes())
        h.update(",".join(map(str, data.columns)).encode())
    elif isinstance(data, BaseModel):
        h.update(data.model_dump_json().encode())
    else:
        h.update(json.dumps(data, sort_keys=True, default=str).encode())
    return h.hexdigest()


class ToolLog:
    """Runs tools for one run and records each call in `tool_calls`. A failing tool is logged, then re-raised."""

    def __init__(self, db: sqlite3.Connection, run_id: int):
        self.db, self.run_id = db, run_id

    def call(self, name: str, fn: Callable[..., ToolResult], *args: Any, **kwargs: Any) -> ToolResult:
        logged_args = {
            "args": [summarise_arg(a) for a in args],
            **{k: summarise_arg(v) for k, v in kwargs.items() if summarise_arg(v) is not None},
        }
        t0 = time.perf_counter()
        try:
            res = fn(*args, **kwargs)
        except Exception as exc:
            ms = round((time.perf_counter() - t0) * 1000)
            logged_args["error"] = f"{type(exc).__name__}: {exc}"
            repo.insert_tool_call(self.db, self.run_id, name, logged_args, None, None, [], ms)
            raise
        ms = round((time.perf_counter() - t0) * 1000)
        repo.insert_tool_call(self.db, self.run_id, name, logged_args, result_hash(res.data), res.row_count, res.citations, ms)
        return res
