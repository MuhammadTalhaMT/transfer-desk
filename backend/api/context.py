"""Template contexts for the control panel (frontend/CONTEXT.md), built from stored rows and tool functions.

Read-only helpers. Nothing here writes app state except `queue_shortlist`, which goes through the
tool registry's `propose_action` and is logged as a tool call of the run it belongs to.

- `ask_context(con, run_id)`: the Ask keys for a stored run. `/ask`, `/reveal` and `GET /?run_id=`
  all render through it, so a re-render never drifts from the first one.
- The scored pool behind a run is recomputed from the stored Spec with the registry's own tools
  (`query_players`, `estimate_value`): the same price and EV columns the solver used. It feeds
  `pool_points`, the pick details (club, age, foot) and the reveal, and is cached per run.
- `reveal_for(...)`: realised outcomes at +24 months. Value: the latest `player_valuations` row in the
  model's own outcome window (`cohorts.growth_window`), against the as-of value in the scored pool.
  `beat_pool` is the label `p_beat_pool` predicts (`models.beat.beat_label`): realised log growth
  strictly above the median of the valued players at the same sub_position in the run's pool.
  Minutes: domestic-league appearances in the 365 days from the as-of date.
"""

from __future__ import annotations

import json
import math
import threading
from collections import OrderedDict
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from backend.agent.spec import Spec
from backend.data import asof as asof_data
from backend.data.citation import Citation
from backend.models.cohorts import growth_window
from backend.solver.solution import Solution
from backend.store import repo
from backend.tools import registry
from backend.tools.registry import ToolLog

ASK_KIND = "shortlist_to_club"


class RevealRefused(Exception):
    """Reveal is not allowed or has nothing to show; the message is written for the user."""


def add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


# ---------------------------------------------------------------- scored pool, cached per run

_pool_lock = threading.Lock()
_pools: OrderedDict[tuple, tuple[pd.DataFrame, str | None]] = OrderedDict()
_POOLS_KEPT = 8


def scored_pool(spec: Spec, key: Any = None) -> tuple[pd.DataFrame, str | None]:
    """(scored pool, model bundle label) for the Spec, recomputed with the registry's tools."""
    k = (key, spec.model_dump_json())
    with _pool_lock:
        if k in _pools:
            _pools.move_to_end(k)
            return _pools[k]
    cur = registry.duck()
    try:
        pool = registry.query_players(spec, con=cur).data
        scored = registry.estimate_value(
            pool["player_id"].tolist(), spec.as_of, target_league=spec.constraints.target_league, pool=pool, con=cur
        ).data  # fmt: skip
        try:
            b = registry.bundle_for(cur, spec.as_of)
            train = list(b.train_as_ofs)
            label = f"test_as_of={b.test_as_of.isoformat()}, trained on cohorts {train[0].isoformat()} to {train[-1].isoformat()}"
        except Exception:
            label = None
    finally:
        cur.close()
    with _pool_lock:
        _pools[k] = (scored, label)
        while len(_pools) > _POOLS_KEPT:
            _pools.popitem(last=False)
    return scored, label


def _eligible(spec: Spec, scored: pd.DataFrame) -> pd.DataFrame:
    """Pool rows at the Spec's positions and age range (the solver's own filters for age and exclusions)."""
    c = spec.constraints
    df = scored[scored["sub_position"].isin({s.position for s in c.slots})]
    age = pd.to_numeric(df["age"], errors="coerce").apply(lambda a: math.floor(a) if pd.notna(a) else math.nan)
    keep = pd.Series(True, index=df.index)
    if c.age_min is not None:
        keep &= age >= c.age_min
    if c.age_max is not None:
        keep &= age <= c.age_max
    if c.exclude_player_ids:
        keep &= ~df["player_id"].isin(c.exclude_player_ids)
    return df[keep]


def pool_points(spec: Spec, sol: Solution, scored: pd.DataFrame) -> list[dict]:
    picks = {p.player_id for p in sol.picks}
    ru = sol.runner_up.player_id if sol.runner_up else None
    return [
        {
            "player_id": int(r.player_id), "name": str(r.name), "sub_position": str(r.sub_position),
            "price_eur": float(r.price_eur), "ev_eur": float(r.ev_eur), "p_beat_pool": float(r.p_beat_pool),
            "is_pick": int(r.player_id) in picks, "is_runner_up": int(r.player_id) == ru,
        }
        for r in _eligible(spec, scored).itertuples()
        if pd.notna(r.price_eur) and pd.notna(r.ev_eur) and r.price_eur > 0 and r.ev_eur > 0
    ]  # fmt: skip


def solution_view(sol: Solution, scored: pd.DataFrame | None) -> dict:
    """The Solution as a dict, each pick carrying club, age and foot from the as-of pool (display only)."""
    out = sol.model_dump(mode="python")
    if scored is None or not len(scored):
        return out
    by_id = scored.drop_duplicates("player_id").set_index("player_id")

    def enrich(p: dict | None) -> None:
        if not p or p["player_id"] not in by_id.index:
            return
        r = by_id.loc[p["player_id"]]
        p["club_name"] = None if pd.isna(r["club_name"]) else str(r["club_name"])
        p["age"] = None if pd.isna(r["age"]) else int(math.floor(float(r["age"])))
        p["foot"] = None if pd.isna(r["foot"]) else str(r["foot"])

    for key in ("picks", "top_alternatives"):
        for p in out.get(key) or []:
            enrich(p)
    enrich(out.get("runner_up"))
    return out


def league_display(league_id: str | None) -> str | None:
    """"Spain, laliga" from the vocab label "ES1 (Spain, laliga)"."""
    if not league_id:
        return None
    try:
        label = registry.vocab().league_labels.get(league_id)
    except Exception:
        return None
    if not label:
        return None
    return label[len(league_id):].strip().strip("()") or None


# ---------------------------------------------------------------- Ask context


def _stored(con, run_id: int) -> tuple[repo.RunRow, Spec | None, repo.SolutionRow | None]:
    run = repo.get_run(con, run_id)
    if run is None:
        raise KeyError(run_id)
    spec = repo.get_spec(con, run.spec_id) if run.spec_id else None
    sol = repo.latest_solution_for_spec(con, run.spec_id) if run.spec_id else None
    return run, spec, sol


def ask_context(con, run_id: int, *, reveal: Any = None, issues_from: Any = None) -> dict:
    """Ask keys for a stored run (frontend/CONTEXT.md, Ask)."""
    run, spec, srow = _stored(con, run_id)
    ctx: dict[str, Any] = {
        "spec": spec, "solution": None, "explanation": None, "rigor": None, "reveal": reveal,
        "error": run.error if run.status == "error" else None, "run_id": run.id,
    }  # fmt: skip
    if spec is None:
        if not ctx["error"]:
            ctx["error"] = f"Run R-{run.id:04d} stored no problem ({run.status})."
        return ctx
    if srow is not None:
        ctx["explanation"] = srow.payload.get("explanation")
        ctx["rigor"] = rigor_view(srow.payload.get("rigor"))
    elif spec.status != "ok":
        ctx["rigor"] = None
    if spec.constraints.target_league:
        name = league_display(spec.constraints.target_league)
        if name:
            ctx["target_league_name"] = name
    if srow is None or spec.status != "ok":
        return ctx
    sol = srow.solution
    scored = None
    try:
        scored, bundle = scored_pool(spec, key=("run", run.id))
        if bundle:
            ctx["model_bundle"] = bundle
        pts = pool_points(spec, sol, scored)
        if pts:
            ctx["pool_points"] = pts
    except Exception:  # the answer still renders without the scatter and pick details
        scored = None
    ctx["solution"] = solution_view(sol, scored)
    return ctx


def _plain(v: Any) -> Any:
    """One nested rigor value as text. The rigor macro prints nested values with `{{ x }}`, so a Pick,
    a Citation or a list would otherwise show as a Python repr."""
    if hasattr(v, "model_dump"):
        v = v.model_dump(mode="json")
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, dict):
        if "table" in v and "key" in v:
            return f"{v['table']}: {v['key']} (as of {str(v.get('as_of', ''))[:10]})"
        if "player_id" in v and "name" in v and "price_eur" in v:
            beat = v.get("p_beat_pool")
            beat_txt = f", {round(float(beat) * 100)}% chance to beat the pool" if beat is not None else ""
            return (f"{v['name']} (player {v['player_id']}), {v.get('sub_position', '')}, "
                    f"price EUR {float(v['price_eur']):,.0f}{beat_txt}")  # fmt: skip
        return "; ".join(f"{str(k).replace('_', ' ')}: {_plain(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return ", ".join(str(_plain(x)) for x in v) if v else "none"
    return str(v)


def rigor_view(rigor: Any) -> dict | None:
    """Rigor block for partials/rigor.html: top-level lists keep their items (the macro renders strings,
    Citations and flat mappings), but every value nested inside a mapping becomes plain text. Empty
    sections become None so the page says "None recorded." instead of showing an empty list."""
    if not isinstance(rigor, dict):
        return None
    out: dict[str, Any] = {}
    for k, v in rigor.items():
        if k == "formulation" and isinstance(v, dict) and v.get("lp_text"):
            # The full LP file is already in the Formal problem panel, collapsed; inline it would print
            # every candidate's term as one paragraph.
            n = len(str(v["lp_text"]).splitlines())
            v = {**v, "lp_text": f"{n:,} lines, under \"LP file as sent to the solver\" in the Formal problem panel"}
        if isinstance(v, dict):
            out[k] = {kk: (x if isinstance(x, (int, float)) and not isinstance(x, bool) else _plain(x)) for kk, x in v.items()}
        elif isinstance(v, (list, tuple)):
            items = []
            for x in v:
                if hasattr(x, "model_dump") and not isinstance(x, Citation):
                    x = x.model_dump(mode="json")
                if isinstance(x, dict) and not ("table" in x and "key" in x):
                    if "text" in x:  # the store keeps keys sorted; the statement reads first
                        x = {"text": x["text"], **{kk: y for kk, y in x.items() if kk != "text"}}
                    x = {kk:(y if isinstance(y, (int, float)) and not isinstance(y, bool) else _plain(y)) for kk, y in x.items()}
                items.append(x)
            out[k] = items or None
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------- reveal


def check_reveal(con, run_id: int, sim_clock: date, today: date, *, simulated: bool) -> tuple[Spec, Solution]:
    """Raise RevealRefused unless the clock is in the past, the run has picks and the data covers +24 months."""
    if not simulated or sim_clock >= today:
        raise RevealRefused(
            f"Reveal needs the clock in the past; it is {sim_clock.isoformat()}. Set the clock to a past "
            "decision date and ask again."
        )
    try:
        run, spec, srow = _stored(con, run_id)
    except KeyError:
        raise RevealRefused(f"There is no run R-{run_id:04d} to reveal.") from None
    if spec is None or srow is None or run.status != "ok" or not srow.solution.picks:
        raise RevealRefused(f"Run R-{run_id:04d} has no pick to reveal (status {run.status}).")
    outcome = add_years(spec.as_of, 2)
    data_end = registry.vocab().data_end
    if data_end < outcome:
        raise RevealRefused(
            f"The outcome date {outcome.isoformat()} is after the snapshot's last valuation "
            f"({data_end.isoformat()}), so there is nothing to reveal yet."
        )
    return spec, srow.solution


def reveal_for(spec: Spec, sol: Solution, scored: pd.DataFrame) -> dict:
    """Reveal dict(s) per frontend/CONTEXT.md: one dict for sign_one, {"picks": [...]} for squad_fill."""
    as_of = spec.as_of
    lo, hi_excl, _ = growth_window(as_of, None)
    last_day = hi_excl - timedelta(days=1)
    pool = scored[["player_id", "sub_position", "mv_eur"]].drop_duplicates("player_id")
    cur = registry.duck()
    try:
        dv = registry.data_version()
        latest = asof_data.mv_as_of(cur, pool["player_id"].tolist(), hi_excl)[["player_id", "valuation_date", "mv_eur"]]
        pick_ids = [int(p.player_id) for p in sol.picks]
        mins = cur.execute(
            """
            select a.player_id, sum(a.minutes_played) as minutes
            from appearances a join games g on g.game_id = a.game_id
            where g.competition_type = 'domestic_league' and a.date >= $lo and a.date < $hi
              and list_contains($ids, a.player_id)
            group by a.player_id
            """,
            {"lo": as_of, "hi": add_years(as_of, 1), "ids": pick_ids},
        ).df()
    finally:
        cur.close()
    t = pool.merge(latest.rename(columns={"mv_eur": "mv_24m"}), on="player_id", how="left")
    vdate = pd.to_datetime(t["valuation_date"])
    valued = (t["mv_24m"].astype(float) > 0) & (vdate >= pd.Timestamp(lo)) & (t["mv_eur"].astype(float) > 0)
    t["growth"] = (t["mv_24m"].astype(float) / t["mv_eur"].astype(float)).where(valued).apply(
        lambda x: math.log(x) if pd.notna(x) else math.nan
    )
    medians = t[valued].groupby("sub_position")["growth"].median()
    by_id = t.set_index("player_id")
    minutes = dict(zip(mins["player_id"].astype(int), mins["minutes"].fillna(0).astype(int)))

    out, missing = [], []
    for p in sol.picks:
        r = by_id.loc[p.player_id] if p.player_id in by_id.index else None
        if r is None or pd.isna(r["growth"]):
            missing.append(p.name)
            continue
        med = medians.get(p.sub_position)
        vd = pd.Timestamp(r["valuation_date"]).date()
        out.append({
            "player_id": int(p.player_id),
            "actual_mv_eur": float(r["mv_24m"]),
            "realised_growth": float(r["growth"]),
            "beat_pool": bool(med is not None and r["growth"] > med),
            "minutes_next_season": int(minutes.get(int(p.player_id), 0)),
            "as_of_outcome_date": vd,
            "pool_median_growth": None if med is None or pd.isna(med) else float(med),
            "citations": [
                Citation(table="player_valuations", key=f"player_id={p.player_id};latest date<{hi_excl.isoformat()}, "
                         f"in window {lo.isoformat()} to {last_day.isoformat()}", as_of=vd, data_version=dv),
                Citation(table="appearances", key=f"player_id={p.player_id};domestic_league;date in "
                         f"[{as_of.isoformat()}, {add_years(as_of, 1).isoformat()})", as_of=add_years(as_of, 1), data_version=dv),
            ],
        })  # fmt: skip
    if not out:
        who = ", ".join(missing)
        raise RevealRefused(
            f"{who} has no market value between {lo.isoformat()} and {last_day.isoformat()} (left the covered "
            "leagues or stopped being valued), so there is no 24-month outcome to show."
        )
    if spec.problem_type == "sign_one":
        return out[0]
    return {"picks": out}


# ---------------------------------------------------------------- proposals from an ask


def _positions(spec: Spec) -> str:
    return ", ".join(f"{s.count} x {s.position}" if s.count > 1 else s.position for s in spec.constraints.slots)


def queue_shortlist(con, run_id: int, spec: Spec, sol: Solution, query: str) -> int | None:
    """Queue the answer as a pending `shortlist_to_club` draft (logged as the run's propose_action call)."""
    if sol.status != "optimal" or not sol.picks:
        return None
    names = ", ".join(p.name for p in sol.picks)
    top = sol.picks[0]
    payload: dict[str, Any] = {
        "source": "ask",
        "spec_id": repo.get_run(con, run_id).spec_id,
        "as_of": spec.as_of.isoformat(),
        "title": f"Send the {_positions(spec)} shortlist to the club: {names}",
        "reason": f"Answer to \"{query.strip()}\" as of {spec.as_of.isoformat()}, budget EUR {spec.constraints.budget_eur:,}.",
        "player_id": int(top.player_id),
        "player_ids": [int(p.player_id) for p in sol.picks],
        "picks": [{"player_id": int(p.player_id), "name": p.name, "price_eur": round(p.price_eur),
                   "p_beat_pool": round(p.p_beat_pool, 3)} for p in sol.picks],  # fmt: skip
    }
    if len(sol.picks) == 1:
        payload |= {"player_name": top.name, "price_eur": round(top.price_eur), "p_beat_pool": round(top.p_beat_pool, 3)}
    else:
        payload |= {"player_name": names, "price_eur": round(sum(p.price_eur for p in sol.picks))}
    res = ToolLog(con, run_id).call("propose_action", registry.propose_action, run_id, ASK_KIND, payload, db=con)
    return int(res.data["proposal_id"])


# ---------------------------------------------------------------- Queue


def proposal_view(con, p: repo.ProposalRow) -> dict:
    from backend.approvals import approvals

    try:
        payload = approvals.effective_payload(con, p)
    except Exception:
        payload = p.payload if isinstance(p.payload, dict) else {}
    decisions = repo.list_decisions(con, p.id)
    reason = next((d.reason for d in reversed(decisions) if d.reason), None)
    d = {
        "id": p.id, "run_id": p.run_id, "kind": p.kind, "payload": payload, "data_version": p.data_version,
        "status": p.status, "created_at": p.created_at, "decided_at": p.decided_at,
    }  # fmt: skip
    if reason:
        d["reason"] = reason
    return d


def watch_views(con) -> list[dict]:
    from backend.scheduler import replay

    out = []
    for w in repo.list_watches(con, active_only=False):
        spec = repo.get_spec(con, w.spec_id)
        state = replay.watch_state(w.id, db=con)
        d: dict[str, Any] = {"id": w.id, "spec_id": w.spec_id, "active": w.active, "created_at": w.created_at}
        if spec is not None:
            d |= {"position": _positions(spec), "budget_eur": spec.constraints.budget_eur, "query": spec.source_text or None}
        if state.get("pick_names"):
            d["current_pick"] = ", ".join(state["pick_names"])
        elif state.get("status") == "infeasible":
            d["current_pick"] = "no candidate fits"
        if state.get("as_of"):
            d["last_solved_at"] = state["as_of"]
        if state.get("last_error"):
            d["current_pick"] = f"{d.get('current_pick', 'not solved')} (last re-solve failed: {state['last_error']})"
        out.append(d)
    return out


def preference_text(p: repo.PreferenceRow) -> str:
    v = p.value
    if p.kind == "exclude_player" and isinstance(v, dict):
        why = f": \"{v['reason']}\"" if v.get("reason") else ""
        return f"Exclude {v.get('name') or 'player'} (player {v.get('player_id')}){why}"
    if p.kind == "age_max":
        return f"Maximum age {v}"
    if p.kind == repo.CLUB_PROFILE and isinstance(v, dict):
        return f"Club plays in {v.get('league_name') or v.get('league_id')} ({v.get('league_id')})"
    return f"{p.kind}: {json.dumps(v, default=str)}"


def club_view(con) -> dict:
    prefs = repo.list_preferences(con)
    profile = next((p.value for p in reversed(prefs) if p.kind == repo.CLUB_PROFILE and isinstance(p.value, dict)), None)
    try:
        labels = sorted(registry.vocab().league_labels.items())
    except Exception:
        labels = []
    return {
        "line": repo.club_profile_line(con),
        "league_id": profile.get("league_id") if profile else None,
        "leagues": labels,
        "preferences": [{"id": p.id, "kind": p.kind, "text": preference_text(p)} for p in prefs],
    }


def match_memory_note(con, note: str) -> list[int]:
    """Active preference ids behind one `applied_from_memory` line (formats from backend/agent/memory.py)."""
    import re

    prefs = repo.list_preferences(con)
    if m := re.search(r"\(player (\d+)\)", note):
        pid = int(m.group(1))
        return [p.id for p in prefs if p.kind == "exclude_player" and isinstance(p.value, dict) and int(p.value.get("player_id", -1)) == pid]
    if m := re.search(r"Maximum age (\d+)", note):
        cap = int(m.group(1))
        return [p.id for p in prefs if p.kind == "age_max" and int(p.value) == cap]
    if m := re.search(r"Target league (\S+)", note):
        lid = m.group(1)
        return [p.id for p in prefs if p.kind == repo.CLUB_PROFILE and isinstance(p.value, dict) and p.value.get("league_id") == lid]
    return []


# ---------------------------------------------------------------- Runs


def run_view(r: repo.RunRow) -> dict:
    return asdict(r)


def _cite_line(c: Citation) -> str:
    return f"{c.table}: {c.key} (as of {c.as_of.isoformat()}, data {c.data_version})"


def tool_call_view(t: repo.ToolCallRow) -> dict:
    args = t.args if isinstance(t.args, dict) else {"args": t.args}
    # The page prints `name = value`; nested values go out as JSON, not as Python reprs.
    args = {k: (json.dumps(v, default=str, ensure_ascii=False) if isinstance(v, (dict, list, tuple)) or v is None else v)
            for k, v in args.items()}  # fmt: skip
    d: dict[str, Any] = {
        "id": t.id, "tool": t.tool, "args": args, "args_json": json.dumps(t.args, default=str),
        "row_count": t.row_count, "result_hash": t.result_hash, "duration_ms": t.duration_ms, "citation_json": None,
    }  # fmt: skip
    if len(t.citations) == 1:
        d["citation"] = t.citations[0]
    elif t.citations:
        d["citation_json"] = "\n".join(_cite_line(c) for c in t.citations)
    if isinstance(t.args, dict) and t.args.get("error"):
        d["result_summary"] = f"Failed: {t.args['error']}"
    elif t.row_count is not None:
        n = len(t.citations)
        d["result_summary"] = f"{t.row_count:,} {'row' if t.row_count == 1 else 'rows'}, {n} {'citation' if n == 1 else 'citations'}"
    return d


# ---------------------------------------------------------------- Backtest


HEADLINE_YEARS = (2020, 2023)


def backtest_context(path: Path, current_dv: str | None) -> dict:
    """Adapt reports/backtest.json ("panel" plus report.generated and data_version) to backtest.html's keys."""
    empty = {"available": False, "windows": [], "calibration": [], "coverage_80": None,
             "headline_years": HEADLINE_YEARS, "caveat": "", "generated": None}  # fmt: skip
    try:
        raw = json.loads(Path(path).read_text())
        panel = raw["panel"]
        if not panel.get("available", True):
            return empty
        windows = []
        for w in panel.get("windows") or []:
            metrics = {"agent": {"growth": w.get("agent_growth"), "beat_rate": w.get("agent_beat_rate")}}
            for name, m in (w.get("baselines") or {}).items():
                metrics["actual" if name == "actual_signing" else name] = m
            windows.append({"as_of": str(w["as_of"])[:10], "metrics": metrics})
        report = raw.get("report") or {}
        dv = raw.get("data_version") or report.get("data_version")
        caveat = panel.get("caveat") or ""
        if dv and current_dv and dv != current_dv:
            caveat = f"{caveat} This report was built on snapshot {dv}; the app now reads {current_dv}.".strip()
        return {
            "available": bool(windows),
            "windows": windows,
            "calibration": panel.get("calibration") or [],
            "coverage_80": panel.get("coverage_80"),
            "headline_years": panel.get("headline_years") or report.get("headline_years") or HEADLINE_YEARS,
            "caveat": caveat,
            "generated": report.get("generated"),
            "backtest_data_version": dv,
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return empty
