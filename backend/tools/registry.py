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
backend/data, backend/models and config.py, and an unreadable cache file counts as a miss. A lock per
key makes concurrent first requests wait for one training instead of each training. A test date before 2017-07-01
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
from backend.models.score import ModelBundle, cohort_dates, train_models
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
_bundle_locks: dict[tuple[str, str, date], threading.Lock] = {}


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
    try:
        cohort_dates(test)
    except ValueError as exc:  # fewer than two training cohorts before this date
        raise ToolError(
            f"The value model cannot be trained for a decision dated {as_of.isoformat()}: it needs two "
            "seasons of outcomes before the date, so the earliest supported decision date is 2017-07-01."
        ) from exc
    with _lock:
        key_lock = _bundle_locks.setdefault(key, threading.Lock())
    with key_lock:  # one training per key; concurrent first requests wait for it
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
            bundle = train_models(con, test)
            path.parent.mkdir(parents=True, exist_ok=True)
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


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


def _rate(rows: list[dict], col: str) -> float | None:
    vals = [r[col] for r in rows if r.get(col) is not None]
    return float(sum(bool(v) for v in vals) / len(vals)) if vals else None


def _unavailable(reason: str) -> ToolResult:
    return ToolResult({"available": False, "reason": reason}, [], 0)


def _strategy(metrics: dict, *names: str) -> dict | None:
    for n in names:
        m = metrics.get(n)
        if isinstance(m, dict):
            return {k: m.get(k) for k in ("n", "growth", "beat_rate", "hit_rate", "left_share") if k in m}
    return None


def backtest_spec(spec: Spec, *, path: Path | None = None, current_data_version: str | None = None) -> ToolResult:
    """Backtest evidence from `reports/backtest.json`, limited to what was knowable at `spec.as_of`.

    Only windows whose 24-month outcome date is on or before spec.as_of count (window as_of + 24 months
    <= spec.as_of), so a replayed decision never cites outcomes from its own future. The report's pooled
    headline is not used for that reason: it mixes windows. For each qualifying window the agent's and the
    actual signings' metrics for the problem type are returned; for sign_one, the per-position beat rates
    over the qualifying windows' questions at the requested positions.

    Unavailable (with a reason) when the file is missing, unreadable or of an unexpected shape, when it
    was built on another data snapshot, or when no window qualifies.
    """
    p = path or BACKTEST_JSON
    if not p.exists():
        return _unavailable(f"{p.name} not found; run `uv run tda backtest` to generate it")
    try:
        report = json.loads(p.read_text())
    except (OSError, ValueError) as exc:
        return _unavailable(f"{p.name} is unreadable ({type(exc).__name__}); it may be mid-write, ask again shortly")
    try:
        return _backtest_evidence(spec, report, current_data_version or data_version())
    except Exception as exc:  # the report's shape is owned by the backtest; never fail a run over it
        return _unavailable(f"{p.name} has an unexpected shape ({type(exc).__name__}: {exc})")


def _backtest_evidence(spec: Spec, report: dict, current_dv: str) -> ToolResult:
    body = report.get("report") or {}
    dv = report.get("data_version") or body.get("data_version")  # top level in the current layout, nested before
    if dv != current_dv:
        return _unavailable(f"backtest.json was built on snapshot {dv}, the app runs {current_dv}; re-run `uv run tda backtest`")
    windows = body.get("windows") or []
    known = []
    for w in windows:
        w_as_of = date.fromisoformat(str(w["as_of"])[:10])
        outcome = _add_years(w_as_of, 2)
        if outcome <= spec.as_of:
            known.append((w_as_of, outcome, w))
    if not known:
        first = min((date.fromisoformat(str(w["as_of"])[:10]) for w in windows), default=None)
        when = f" The earliest window, {first.isoformat()}, resolves on {_add_years(first, 2).isoformat()}." if first else ""
        return _unavailable(f"No backtest window has its 24-month outcome on or before {spec.as_of.isoformat()}.{when}")

    sign_one = spec.problem_type == "sign_one"
    out_windows = []
    for w_as_of, outcome, w in known:
        metrics = (w.get("metrics") if sign_one else w.get("squad_metrics")) or {}
        out_windows.append({
            "as_of": w_as_of.isoformat(),
            "outcome_date": outcome.isoformat(),
            "agent": _strategy(metrics, "agent"),
            "actual": _strategy(metrics, "actual"),  # the writer publishes actual_signing as `actual`
        })  # fmt: skip
    positions = sorted({s.position for s in spec.constraints.slots})
    by_pos = {}
    if sign_one:
        for pos in positions:
            rows = [r for _, _, w in known for r in (w.get("cases") or []) if r.get("sub_position") == pos]
            if rows:
                by_pos[pos] = {
                    "questions": len(rows),
                    "agent_beat_rate": _rate(rows, "agent_beat"),
                    "actual_beat_rate": _rate(rows, "actual_beat"),
                }
    evaluated_through = max(o for _, o, _ in known)
    out = {
        "available": True,
        "problem_type": spec.problem_type,
        "windows": out_windows,
        "positions": by_pos,
        "outcomes_through": evaluated_through.isoformat(),
        "generated": body.get("generated"),
        "data_version": dv,
    }
    key = (f"{spec.problem_type}; windows {known[0][0].isoformat()} to {known[-1][0].isoformat()} "
           f"with outcomes through {evaluated_through.isoformat()}")  # fmt: skip
    cites = [Citation(table="reports/backtest.json", key=key, as_of=spec.as_of, data_version=dv)]
    return ToolResult(out, cites, len(known))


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
