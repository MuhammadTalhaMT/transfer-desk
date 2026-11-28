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
key makes concurrent first requests wait for one training instead of each training. A test date before 2018-07-01
leaves fewer than two training cohorts and raises `ToolError` with a plain message.

Active snapshot: `duck()` and `data_version()` use the active data_version (`propose_action` stamps its
run's data_version, and the active one only for a proposal with no run), which is
`meta.current_data_version` in the app's state database (`TDA_STATE_DB`, else `state/app.db`; written by the upstream trigger,
`backend/scheduler/upstream.py`), falling back to the manifest's pinned version. A version the tracked
`data/manifest.json` does not know is described in `state/upstream.json` (raw files and DuckDB path under
`state/snapshots/`). When the active version changes, the cached connection, the vocab caches and the
in-memory bundles are reset. `set_active_data_version(v)` switches this process at once (the upstream
trigger calls it after writing meta); other processes see the meta value on their next `duck()` call.
The backtest opens the pinned snapshot itself and is not affected.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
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
from backend.agent.validator import Vocab, load_vocab
from backend.config import settings
from backend.data import asof, citizenship
from backend.data import squad as squad_data
from backend.data.citation import Citation
from backend.data.duck import build_tables, data_version_of, open_duck, pinned_version
from backend.data.fetch import load_manifest, pins_digest
from backend.models.cohorts import growth_window
from backend.data.ea import MATCHED, ea_citations
from backend.models import style as style_model
from backend.models.score import ModelBundle, cohort_dates, train_models
from backend.solver.milp import solve
from backend.solver.solution import Solution
from backend.store import repo

log = logging.getLogger(__name__)

BUNDLE_DIR = settings.state_dir / "models"
UPSTREAM_STATE = settings.state_dir / "upstream.json"
SNAPSHOT_DIR = settings.state_dir / "snapshots"
ACTIVE_KEY = "current_data_version"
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
_duck_version: str | None = None
_active_override: str | None = None
_failed_versions: set[str] = set()
_bundles: dict[tuple[str, str, date], ModelBundle] = {}
_bundle_locks: dict[tuple[str, str, date], threading.Lock] = {}
_vocabs: dict[str, Vocab] = {}


def upstream_state(path: Path | None = None) -> dict:
    """`state/upstream.json`: {"active", "files": {name: {etag, last_modified}}, "versions": {v: {...}}}."""
    p = Path(path or UPSTREAM_STATE)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def save_upstream_state(state: dict, path: Path | None = None) -> None:
    p = Path(path or UPSTREAM_STATE)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, p)


def _pinned() -> str:
    return pinned_version()


def state_db_path() -> Path:
    """The app's state database: `TDA_STATE_DB` when set (read at call time), else `settings.state_db`.
    Same resolution as `backend/api/app.py` `create_app`, so a scratch server never reads state/app.db."""
    return Path(os.environ.get("TDA_STATE_DB") or settings.state_db)


def _meta_active() -> str | None:
    """meta.current_data_version from the app's state database, read only; None when absent or unreadable."""
    path = state_db_path()
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
        try:
            row = con.execute("select value from meta where key = ?", (ACTIVE_KEY,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return row[0] if row and row[0] else None


def active_data_version() -> str:
    return _active_override or _meta_active() or _pinned()


def _reset_caches() -> None:
    """Drop everything tied to the previous snapshot. Call with `_lock` held."""
    _bundles.clear()
    _bundle_locks.clear()
    _vocabs.clear()
    load_vocab.cache_clear()


def set_active_data_version(version: str | None) -> None:
    """Make this process read `version` (None: back to meta or the pinned version) from the next `duck()`."""
    global _active_override, _duck, _duck_version
    with _lock:
        _active_override = version
        _failed_versions.discard(version or "")
        _duck, _duck_version = None, None
        _reset_caches()


def materialise_version(version: str, raw_dir: Path, path: Path) -> Path:
    """Build a read-only DuckDB for a version outside the tracked manifest (same tables as `duck.py`, external ones included)."""
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        build_tables(con, version, Path(raw_dir))
    except BaseException:
        con.close()
        tmp.with_name(tmp.name + ".wal").unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)  # a failed build leaves no partial file behind
        raise
    con.close()
    os.replace(tmp, path)
    return path


def _connect_version(version: str) -> duckdb.DuckDBPyConnection:
    if version == _pinned() or version in load_manifest().get("versions", {}):
        return open_duck(version)
    entry = upstream_state().get("versions", {}).get(version)
    if not entry:
        raise KeyError(f"data_version {version} is in neither data/manifest.json nor {UPSTREAM_STATE.name}")
    path = materialise_version(version, Path(entry["raw_dir"]), Path(entry["duckdb"]))
    return duckdb.connect(str(path), read_only=True)


def duck() -> duckdb.DuckDBPyConnection:
    """A cursor on the shared read-only connection to the active snapshot (one cursor per call is thread safe).

    A version that cannot be opened is logged once and the pinned snapshot is used instead.
    """
    global _duck, _duck_version
    want = active_data_version()
    with _lock:
        if want in _failed_versions:
            want = _pinned()
        if _duck is None or _duck_version != want:
            try:
                con, got = _connect_version(want), want
            except Exception:
                log.exception("cannot open data_version %s; using the pinned snapshot", want)
                _failed_versions.add(want)
                con, got = open_duck(), _pinned()
            if _duck_version is not None and got != _duck_version:
                _reset_caches()
            _duck, _duck_version = con, got  # the old connection is left to its open cursors and the GC
        return _duck.cursor()


def data_version() -> str:
    cur = duck()
    try:
        return data_version_of(cur)
    finally:
        cur.close()


def vocab() -> Vocab:
    """`load_vocab()` with `data_end` taken from the active snapshot (the last valuation date in it)."""
    base = load_vocab()
    dv = data_version()
    if dv == _pinned():
        return base
    if dv not in _vocabs:
        cur = duck()
        try:
            (end,) = cur.execute("select max(cast(date as date)) from player_valuations").fetchone()
        finally:
            cur.close()
        _vocabs[dv] = dataclasses.replace(base, data_end=end)
    return _vocabs[dv]


def bundle_test_date(as_of: date) -> date:
    return as_of.replace(day=1)


def model_code_hash() -> str:
    """Hash of the code, settings and data pins a bundle depends on (data layer, models, config, the manifest's
    content pins via `fetch.pins_digest`), so a code change or a re-pin retrains instead of reusing a stale pickle."""
    h = hashlib.sha256()
    root = settings.root / "backend"
    for p in sorted((root / "data").glob("*.py")) + sorted((root / "models").glob("*.py")) + [root / "config.py"]:
        h.update(p.name.encode())
        h.update(p.read_bytes())
    h.update(pins_digest(settings.data_dir / "manifest.json").encode())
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
            "seasons of outcomes before the date, so the earliest supported decision date is 2018-07-01."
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
        citizenship.cite(as_of, dv),
    ]
    if target_league:
        out.append(asof.cite("appearances", f"summer movers into {target_league} before {d}: appearance moves and transfers rows, origin in a covered league (adaptation rate)", as_of, dv))
    return out


def _model_citation(bundle: ModelBundle, as_of: date, dv: str) -> Citation:
    """Cites the snapshot the pool was scored on (`dv`); the bundle's own training snapshot is in the key."""
    train = bundle.train_as_ofs
    key = (
        f"value/fit/beat models trained on cohorts {train[0].isoformat()} to {train[-1].isoformat()}, "
        f"calibrated on {bundle.calibration_as_of.isoformat()}, outcomes before {bundle.test_as_of.isoformat()}"
    )
    if bundle.data_version != dv:
        key += f"; trained on data {bundle.data_version}"
    return Citation(table="model", key=key, as_of=as_of, data_version=dv)


# ---------------------------------------------------------------- tools


def query_players(spec: Spec, *, con: duckdb.DuckDBPyConnection | None = None) -> ToolResult:
    """As-of candidate pool for the Spec's positions, filtered to `source_leagues` when that list is non-empty.

    When the Spec names the buying club (`club_id`, from the club profile), players whose as-of club is that
    club are left out: a club cannot sign its own player. A style reference (`similar_to`) is left out too."""
    c = spec.constraints
    cur = con or duck()
    dv = data_version_of(cur)
    positions = sorted({s.position for s in c.slots})
    pool = asof.candidate_pool(cur, spec.as_of, positions, c.target_league, c.min_prev_minutes, buyer_club_id=c.club_id)
    if c.source_leagues:
        pool = pool[pool["league_id"].isin(c.source_leagues)].reset_index(drop=True)
    if c.club_id is not None:
        pool = pool[pool["club_id"] != c.club_id].reset_index(drop=True)
    if c.similar_to is not None:  # "plays like X" asks for someone else: the reference is never a candidate
        pool = pool[pool["player_id"] != c.similar_to].reset_index(drop=True)
    recent = _recent_paid_moves(cur, spec.as_of, pool["player_id"].tolist()) if len(pool) else []
    if recent:
        gone = {r["player_id"] for r in recent}
        pool = pool[~pool["player_id"].isin(gone)].reset_index(drop=True)
    pool.attrs["data_version"] = dv
    pool.attrs["recent_moves"] = recent
    cites = _pool_citations(spec.as_of, dv, positions, c.target_league)
    cites.append(asof.cite("transfers", f"recent paid move: transfer_fee>0 with transfer_date in [{spec.as_of.isoformat()} - "
                                        f"{RECENT_MOVE_DAYS} days, {spec.as_of.isoformat()}) leaves the player out", spec.as_of, dv))  # fmt: skip
    return ToolResult(pool, cites, len(pool))


# A club that paid a fee for a player in the last 90 days does not sell him on: the live pool leaves him out.
# Backing: on the backtest (reports/backtest_cases.parquet, 4,874 picks, 1 July windows 2018 to 2023) a
# 90-day rule removes none of the method's picks, so the published backtest figures hold with it; 180 days
# would remove 32 and 365 days 99. The backtest itself builds pools with asof.candidate_pool and does not
# apply it. Free moves and unrecorded fees (transfer_fee 0 or null, mostly loan returns) are not caught.
RECENT_MOVE_DAYS = 90


def _recent_paid_moves(cur: duckdb.DuckDBPyConnection, as_of: date, player_ids: list[int]) -> list[dict]:
    """Players in `player_ids` with a fee-paid transfer in [as_of - RECENT_MOVE_DAYS, as_of): the latest such
    move per player, as {player_id, transfer_date, from_club_name, to_club_name, transfer_fee}."""
    rows = cur.execute(
        """
        select player_id, transfer_date, from_club_name, to_club_name, transfer_fee
        from transfers
        where transfer_fee > 0 and transfer_date < ? and transfer_date >= ? - (? * interval 1 day)
          and player_id in (select unnest(?::bigint[]))
        qualify row_number() over (partition by player_id order by transfer_date desc) = 1
        """,
        [as_of, as_of, RECENT_MOVE_DAYS, [int(p) for p in player_ids]],
    ).fetchall()
    return [{"player_id": int(p), "transfer_date": d.isoformat(), "from_club_name": f, "to_club_name": t, "transfer_fee": float(fee)}
            for p, d, f, t, fee in rows]  # fmt: skip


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

    The pool built here has no buying club, so price_eur is the no-buyer price. Under the flat ratio
    that is every club's price; under the fee model (`price.PRICE_MODEL`) a club's own price can
    differ, and `query_players` prices for the Spec's club, so pass its pool to get that price.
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
    cites = [_model_citation(bundle, as_of, dv)] + _pool_citations(as_of, dv, [], target_league)[1:2]
    return ToolResult(scored, cites, len(scored))


def style_similarity(spec: Spec, *, scored: pd.DataFrame, con: duckdb.DuckDBPyConnection | None = None) -> ToolResult:
    """Cosine similarity of each scored candidate's EA FC profile to the Spec's style reference (`similar_to`),
    as of `spec.as_of` (`backend/models/style.py`).

    Data: a Series indexed by player_id (NaN for a candidate with no EA row, who cannot pass the style filter);
    `attrs` carry the threshold, the reference, the edition read for him and, per candidate with a matched EA
    row, the date of the row read (`candidate_ea_update`). row_count: candidates at or above
    `STYLE_THRESHOLD`. Citations: the reference's EA row, and one for the candidates' rows."""
    c = spec.constraints
    if c.similar_to is None:
        raise ToolError("style_similarity needs a style reference: similar_to is not set on the Spec.")
    cur = con or duck()
    dv = data_version_of(cur)
    ids = [int(i) for i in scored["player_id"]] if len(scored) else []
    sims, ea = style_model.similarity_to(cur, c.similar_to, ids, spec.as_of)
    ref = ea[ea["player_id"] == c.similar_to]
    sims.attrs.update(threshold=style_model.STYLE_THRESHOLD, reference_id=int(c.similar_to),
                      reference_name=c.similar_to_name,
                      reference_ea_update=None if ref.empty or pd.isna(ref["ea_update_date"].iloc[0])
                      else pd.Timestamp(ref["ea_update_date"].iloc[0]).date().isoformat())  # fmt: skip
    rated = ea[(ea["ea_match"] == MATCHED) & ea["ea_update_date"].notna()]
    sims.attrs["candidate_ea_update"] = {int(i): pd.Timestamp(d).date().isoformat()
                                         for i, d in zip(rated["player_id"], rated["ea_update_date"])}  # fmt: skip
    d = spec.as_of.isoformat()
    cites = ea_citations(ref, spec.as_of, dv)
    cites.append(Citation(
        table="ea_players",
        key=(f"candidates: latest row per player with fifa_update_date<{d}; attributes standardised within position "
             f"group over the as-of pool with {style_model.POPULATION_MIN_MINUTES}+ minutes, level removed; kept at "
             f"cosine similarity >= {style_model.STYLE_THRESHOLD}"),
        as_of=spec.as_of, data_version=dv,
    ))  # fmt: skip
    return ToolResult(sims, cites, int((sims >= style_model.STYLE_THRESHOLD).sum()))


def with_style(spec: Spec, scored: pd.DataFrame, con: duckdb.DuckDBPyConnection | None = None,
               sims: pd.Series | None = None) -> pd.DataFrame:  # fmt: skip
    """`scored` with `style_similarity` and `style_ea_update` (ISO date of the candidate's EA row, None without
    one) columns when the Spec has a style reference (computed here unless `sims` is given); unchanged otherwise.
    attrs are kept, plus `style_reference_ea_update`."""
    if spec.constraints.similar_to is None:
        return scored
    if sims is None:
        sims = style_similarity(spec, scored=scored, con=con).data
    out = scored.copy()
    ids = out["player_id"].astype("int64")
    out["style_similarity"] = ids.map(sims).astype(float)
    dated = sims.attrs.get("candidate_ea_update") or {}
    out["style_ea_update"] = [dated.get(int(i)) for i in ids]
    out.attrs.update(scored.attrs)
    out.attrs["style_reference_ea_update"] = sims.attrs.get("reference_ea_update")
    return out


def squad_as_of(club_id: int, as_of: date, *, target_league: str | None = None,
                con: duckdb.DuckDBPyConnection | None = None) -> ToolResult:  # fmt: skip
    """The buying club's squad on as_of, scored with the same bundle and as-of data as the candidates.

    Data: `backend.data.squad.SQUAD_COLUMNS` plus the score columns (ev_eur, price_eur, downside_eur, p_fit,
    ...), one row per squad player, so an own player's figures compare with a candidate's."""
    cur = con or duck()
    dv = data_version_of(cur)
    frame = squad_data.squad_as_of(cur, club_id, as_of, league_hint=target_league)
    frame.attrs["data_version"] = dv
    cites = squad_data.squad_citations(club_id, as_of, dv)
    if len(frame):
        bundle = bundle_for(cur, as_of)
        scored = bundle.score(frame, as_of)
        share = dict(zip(frame["player_id"].astype(int), frame["minutes_share"].astype(float)))
        scored["minutes_share"] = [share.get(int(p), 0.0) for p in scored["player_id"]]
        cites = [_model_citation(bundle, as_of, dv), *cites]
    else:
        scored = frame
    scored.attrs["data_version"] = dv
    return ToolResult(scored, cites, len(scored))


def _solution_citations(sol: Solution) -> list[Citation]:
    """Citations of the picks, the runner-up and the outgoing players, without repeats."""
    cites: list[Citation] = []
    for p in [*sol.picks, *([sol.runner_up] if sol.runner_up else []), *sol.outgoing]:
        cites += [c for c in p.citations if c not in cites]
    return cites


def solve_spec(spec: Spec, *, scored: pd.DataFrame | None = None, squad: pd.DataFrame | None = None,
               con: duckdb.DuckDBPyConnection | None = None) -> ToolResult:  # fmt: skip
    """Solve the Spec's MILP over the scored pool (built here when not given).

    With `squad_places_free` and `club_id` set, the club's scored squad (`squad_as_of`) is built here when
    not given, so the solver can choose who leaves to make room."""
    c = spec.constraints
    if squad is None and c.squad_places_free is not None and c.club_id is None:
        raise ToolError("The squad rule (squad_places_free) needs the buying club: set club_id so the squad can be "
                        "read, or leave squad_places_free unset.")  # fmt: skip
    if scored is None or (squad is None and c.squad_places_free is not None):
        cur = con or duck()
        if scored is None:
            pool = query_players(spec, con=cur).data
            scored = estimate_value(pool["player_id"].tolist(), spec.as_of, target_league=c.target_league,
                                    pool=pool, con=cur).data  # fmt: skip
        if squad is None and c.squad_places_free is not None:
            squad = squad_as_of(c.club_id, spec.as_of, target_league=c.target_league, con=cur).data
    if "data_version" not in scored.attrs:
        scored.attrs["data_version"] = data_version_of(con) if con is not None else data_version()
    if c.similar_to is not None and "style_similarity" not in scored.columns:
        scored = with_style(spec, scored, con=con)
    sol = solve(spec, scored, squad) if squad is not None else solve(spec, scored)
    return ToolResult(sol, _solution_citations(sol), len(sol.picks))


def budget_curve(spec: Spec, *, scored: pd.DataFrame, solution: Solution, squad: pd.DataFrame | None = None) -> ToolResult:
    """The Spec re-solved at other budgets over the same scored pool (`backend/solver/curve.py`): about ten budgets
    from a third of the asked one to double it, the asked one taken from `solution`. No new data is read, so it
    carries no citations; the pool's are on query_players and estimate_value."""
    from backend.solver.curve import budget_curve as _curve

    use_squad = squad if spec.constraints.squad_places_free is not None else None
    points = _curve(spec, scored, use_squad, solution=solution)
    return ToolResult(points, _solution_citations(solution), len(points))


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


def _rate(aggs: list[dict], strategy: str) -> float | None:
    """Pooled beat rate from per-window position aggregates: beats over labelled questions (beat_n)."""
    n = sum((a.get(strategy) or {}).get("beat_n") or 0 for a in aggs)
    k = sum((a.get(strategy) or {}).get("beats") or 0 for a in aggs)
    return float(k / n) if n else None


def known_windows(report: dict, as_of: date) -> list[dict]:
    """The backtest windows of `reports/backtest.json` whose whole outcome window closed on or before `as_of`
    (as_of + 821 days, `growth_window`), oldest first. The one as-of filter for every reader of the report: the
    agent's `backtest_spec` and the answer card's record line, so the two never quote different windows."""
    body = report.get("report") or {}
    out = []
    for w in body.get("windows") or []:
        w_as_of = date.fromisoformat(str(w["as_of"])[:10])
        if growth_window(w_as_of, None)[1] <= as_of:
            out.append(w)
    return sorted(out, key=lambda w: str(w["as_of"])[:10])


def position_record(windows: list[dict], position: str) -> dict | None:
    """Pooled sign_one record for one position over `windows` (from `known_windows`): questions asked, the
    agent's and the actual signings' beat rates (beats over labelled questions), and the picks still valued
    (`agent_valued`, `actual_valued`). None when no window has the position. Per-question rows live in
    reports/backtest_cases.parquet."""
    aggs = [a for w in windows if (a := ((w.get("positions") or {}).get("sign_one") or {}).get(position))]
    if not aggs:
        return None
    first, last = str(windows[0]["as_of"])[:4], str(windows[-1]["as_of"])[:4]
    return {
        "questions": sum(int(a.get("questions") or 0) for a in aggs),
        "agent_beat_rate": _rate(aggs, "agent"),
        "actual_beat_rate": _rate(aggs, "actual"),
        "agent_valued": sum(int((a.get("agent") or {}).get("valued") or 0) for a in aggs),
        "actual_valued": sum(int((a.get("actual") or {}).get("valued") or 0) for a in aggs),
        "years": first if first == last else f"{first} to {last}",
    }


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

    Only windows whose whole outcome window has closed by spec.as_of count. A window's outcome is the
    latest valuation in [as_of + 640, as_of + 821) days (`growth_window`), so the window qualifies when
    its as_of + 821 days <= spec.as_of, and a replayed decision never cites outcomes from its own future. The report's pooled
    headline is not used for that reason: it mixes windows. For each qualifying window the agent's and the
    actual signings' metrics for the problem type are returned; for sign_one, the per-position beat rates
    over the qualifying windows' questions at the requested positions (pooled from each window's
    "positions"."sign_one" aggregates).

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
    for w in known_windows(report, spec.as_of):
        w_as_of = date.fromisoformat(str(w["as_of"])[:10])
        known.append((w_as_of, growth_window(w_as_of, None)[1], w))  # first day every outcome valuation is in the past
    if not known:
        first = min((date.fromisoformat(str(w["as_of"])[:10]) for w in windows), default=None)
        when = f" The earliest window, {first.isoformat()}, resolves on {growth_window(first, None)[1].isoformat()}." if first else ""
        return _unavailable(f"No backtest window has its outcome window closed on or before {spec.as_of.isoformat()}.{when}")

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
            if (row := position_record([w for _, _, w in known], pos)) is not None:
                by_pos[pos] = row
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
    """Queue a draft action for human approval. Nothing leaves the system until it is approved in the UI.

    The proposal is stamped with its run's data_version, the snapshot its figures were computed on (as the MCP
    server's `propose_action` does), so a run answered before an upstream switch is stale in the Queue and
    cannot be approved. A run that records no data_version raises ToolError. Only a proposal with no run
    (`run_id` None) takes the active snapshot."""
    if run_id is None:
        dv = data_version()
    else:
        run = repo.get_run(db, run_id)
        if run is None:
            raise ToolError(f"No run with id {run_id}.")
        if not run.data_version:
            raise ToolError(f"Run {run_id} does not record a data version, so a proposal cannot be checked for staleness.")
        dv = run.data_version
    pid = repo.insert_proposal(db, run_id, kind, payload, dv)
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
    elif isinstance(data, pd.Series):  # str(series) is truncated by pandas, so hash the values and the index
        try:
            h.update(pd.util.hash_pandas_object(data, index=True).values.tobytes())
        except TypeError:  # unhashable values (lists, dicts): hash their text
            h.update(pd.util.hash_pandas_object(data.astype(str), index=True).values.tobytes())
        h.update(str(data.name).encode())
    elif isinstance(data, BaseModel):
        h.update(data.model_dump_json().encode())
    else:
        h.update(json.dumps(data, sort_keys=True, default=str).encode())
    return h.hexdigest()


ToolObserver = Callable[[str, "ToolResult | None", int, int, "str | None"], None]


class ToolLog:
    """Runs tools for one run and records each call in `tool_calls`. A failing tool is logged, then re-raised.

    `observer(name, result, row_id, duration_ms, error)`, when given, is told about every logged call (result None
    and error set when the tool failed). It feeds live progress; an observer that raises is logged and ignored."""

    def __init__(self, db: sqlite3.Connection, run_id: int, observer: ToolObserver | None = None):
        self.db, self.run_id, self.observer = db, run_id, observer

    def _tell(self, name: str, res: "ToolResult | None", row_id: int, ms: int, error: str | None) -> None:
        if self.observer is None:
            return
        try:
            self.observer(name, res, row_id, ms, error)
        except Exception:
            log.exception("run %s: the progress observer failed on %s", self.run_id, name)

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
            row_id = repo.insert_tool_call(self.db, self.run_id, name, logged_args, None, None, [], ms)
            self._tell(name, None, row_id, ms, logged_args["error"])
            raise
        ms = round((time.perf_counter() - t0) * 1000)
        row_id = repo.insert_tool_call(self.db, self.run_id, name, logged_args, result_hash(res.data), res.row_count,
                                       res.citations, ms)  # fmt: skip
        self._tell(name, res, row_id, ms, None)
        return res
