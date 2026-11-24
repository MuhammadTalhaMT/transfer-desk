"""Template contexts for the control panel (frontend/CONTEXT.md), built from stored rows and tool results.

Adapters only: the numbers come from the stored run or from registered tools, each logged as a tool call.
Writes go through the registry (`propose_action`), never straight to the store.

- `ask_context(con, run_id)`: the Ask keys for a stored run. `/ask`, `/reveal` and `GET /?run_id=`
  all render through it. The pool scatter, the model bundle line and the pick details (club, age, foot)
  come from the `view` the orchestrator stored with the solution, so a re-render never rescores the
  pool with another bundle or snapshot.
- `explain_context(con, run_id)`: the "Why this pick" keys alone, for POST /explain/{run_id} and its retry;
  `explain_failed_context(run_id, exc)` when that request itself fails.
- `reveal_for(...)`: maps the `realised_outcome` tool (backend/tools/reveal.py) to the reveal contract.
- `queue_shortlist(...)`: the ask's draft, built from the stored solution row and queued through
  `registry.propose_action`.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any


from backend.agent import prose
from backend.agent.spec import Spec
from backend.approvals.payload import eur, shortlist_payload, stored_answer
from backend.approvals.payload import positions as _positions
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


# ---------------------------------------------------------------- stored display data


def solution_view(sol: Solution, players: dict | None) -> dict:
    """The Solution as a dict, each listed player carrying club, age and foot as stored with the run."""
    out = sol.model_dump(mode="python")
    players = players or {}

    def enrich(p: dict | None) -> None:
        d = players.get(str(p["player_id"])) if p else None
        if d:
            p.update({k: d.get(k) for k in ("club_name", "age", "foot")})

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


def explanation_view(payload: dict) -> dict:
    """The "Why this pick" keys (frontend/CONTEXT.md, Ask) from a stored solution payload.

    `explanation_blocks` is the explanation parsed into a safe markdown subset (backend/agent/prose.py),
    printed by partials/explain.html through autoescaping. Runs stored before the check existed have no
    `explanation_check`; they read as "passed" when they hold text and "skipped" otherwise.
    """
    text = payload.get("explanation")
    check = payload.get("explanation_check") or ("passed" if text else "skipped")
    return {
        "explanation": text,
        "explanation_blocks": prose.blocks(text) if text else None,
        "explanation_check": check,
        "explanation_issue": payload.get("explanation_issue"),
    }


def explain_context(con, run_id: int) -> dict:
    """Context for partials/explain.html on its own (POST /explain/{run_id}). KeyError for an unknown run."""
    run, _spec, srow = _stored(con, run_id)
    ctx: dict[str, Any] = {"run_id": run.id}
    if srow is None:
        return ctx | {"explanation": None, "explanation_blocks": None, "explanation_check": "skipped",
                      "explanation_issue": None}  # fmt: skip
    return ctx | explanation_view(srow.payload)


def explain_failed_context(run_id: int, exc: Exception) -> dict:
    """The failure card for POST /explain/{run_id} when the request itself failed (the run keeps its stored state)."""
    issue = (f"No explanation: the explanation request failed on the server ({type(exc).__name__}). "
             "The decision above stands; Retry the explanation to try once more.")  # fmt: skip
    return {"run_id": run_id, "explanation": None, "explanation_blocks": None, "explanation_check": "unavailable",
            "explanation_issue": issue}  # fmt: skip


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
        ctx |= explanation_view(srow.payload)
        ctx["rigor"] = rigor_view(srow.payload.get("rigor"))
    elif spec.status != "ok":
        ctx["rigor"] = None
    if spec.constraints.target_league:
        name = league_display(spec.constraints.target_league)
        if name:
            ctx["target_league_name"] = name
    if srow is None or spec.status != "ok":
        return ctx
    # Everything below comes from the stored run: a later page view never rescores the pool, so the
    # scatter, the bundle line and the pick cards always come from the same model and snapshot.
    view = srow.payload.get("view") or {}
    if run.data_version:
        ctx["data_version"] = run.data_version
    if view.get("model_bundle"):
        ctx["model_bundle"] = view["model_bundle"]
    if view.get("pool_points"):
        ctx["pool_points"] = view["pool_points"]
    ctx["solution"] = solution_view(srow.solution, view.get("players"))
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


def _reveal_cites(cites: list[Citation]) -> dict:
    """Assign one pick's `realised_outcome` rows to the figures they produce (backend/tools/reveal.py):
    the pick's own outcome valuation, the cohort median of its position pool, its next-season minutes.
    Both valuation rows sit in `player_valuations`, so they are told apart by key, not by table.
    `outcome_data_version` names the snapshot the outcome was read from: the active one, which can be
    newer than the run's."""
    pool = [c for c in cites if c.table == "player_valuations" and c.key.startswith("cohort ")]
    value = [c for c in cites if c.table == "player_valuations" and c not in pool]
    minutes = [c for c in cites if c.table == "appearances"]
    return {
        "value_citations": value, "pool_citations": pool, "minutes_citations": minutes,
        "outcome_data_version": cites[0].data_version if cites else None,
    }  # fmt: skip


def reveal_for(con, run_id: int, spec: Spec, sol: Solution) -> dict:
    """Reveal dict(s) per frontend/CONTEXT.md from the `realised_outcome` tool, logged on the run it reveals.
    One dict for sign_one, {"picks": [...]} for squad_fill. A pick that left the covered leagues has no
    beat-pool label (the event p_beat_pool conditions on), so it gets no outcome block."""
    from backend.tools.reveal import realised_outcome

    picks = [{"player_id": int(p.player_id), "sub_position": p.sub_position} for p in sol.picks]
    cur = registry.duck()
    try:
        res = ToolLog(con, run_id).call("realised_outcome", realised_outcome, spec.as_of, picks, con=cur)
    finally:
        cur.close()
    per = len(res.citations) // max(len(res.data), 1)
    out, left = [], []
    for i, (p, r) in enumerate(zip(sol.picks, res.data)):
        if r["left"] or r["beat_pool"] is None:
            left.append(p.name)
            continue
        cites = res.citations[i * per:(i + 1) * per]
        out.append({
            "player_id": r["player_id"], "actual_mv_eur": r["mv_24m_eur"], "realised_growth": r["realised_growth"],
            "beat_pool": r["beat_pool"], "minutes_next_season": r["minutes_next_season"],
            "as_of_outcome_date": r["mv_24m_date"], "pool_median_growth": r["pool_median_growth"],
            "mv_then_eur": r["mv_then_eur"], "pool_valued_n": r["pool_valued_n"],
            "citations": cites, **_reveal_cites(cites),
        })  # fmt: skip
    if not out:
        lo, hi_excl, _ = growth_window(spec.as_of, None)
        raise RevealRefused(
            f"{', '.join(left)} has no market value between {lo.isoformat()} and "
            f"{(hi_excl - timedelta(days=1)).isoformat()} (left the covered leagues or stopped being valued). "
            "The beat-pool chance is conditional on still being valued, so there is no outcome to show."
        )
    if spec.problem_type == "sign_one":
        return out[0]
    return {"picks": out}


# ---------------------------------------------------------------- proposals from an ask


def queue_shortlist(con, run_id: int, query: str) -> int | None:
    """Queue the stored answer of `run_id` as a pending `shortlist_to_club` draft through the registry's
    `propose_action`, logged as the run's tool call. The payload comes from the shared builder
    (`backend/approvals/payload.py`), the same one the MCP server and the watch replay use."""
    found = stored_answer(con, run_id)
    if found is None:
        return None
    spec = found[1]
    lead = f"Answer to \"{' '.join(query.split())}\" as of {spec.as_of.isoformat()}, budget {eur(spec.constraints.budget_eur)}."
    payload = shortlist_payload(con, run_id, source="ask", reason=lead)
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
    if p.status == "rejected":  # what the rejection put in memory, so the row never promises more
        made = [r for r in repo.list_preferences(con, "exclude_player", active_only=False)
                if isinstance(r.value, dict) and r.value.get("proposal_id") == p.id]  # fmt: skip
        d["excluded"] = [{"name": r.value.get("name") or f"Player {r.value.get('player_id')}", "active": r.active}
                         for r in made]  # fmt: skip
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
             "headline_years": HEADLINE_YEARS, "caveat": "", "generated": None,
             "verdicts": None, "beat_rates": None, "coverage": None}  # fmt: skip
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
            "verdicts": _verdicts(raw),
            "beat_rates": _beat_rates(raw),
            "coverage": _coverage(raw),
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return empty


# Verdict band. Every figure and every verdict word is read from reports/backtest.json; nothing here
# decides ahead, tie or behind. `panel.comparison` carries sign_one; squad_fill is read from
# `headline.intervals.squad_fill` (same {value, lo, hi, verdict} shape, keyed by baseline).

_VIEW_TEXT = {"valued": "still valued", "leavers_lost": "leavers counted as losses"}
_METRIC_TEXT = {
    "growth": "Median 24-month value growth",
    "beat_rate": "Beat their position median",
    "hit_rate": "Grew more than the real signing",
    "left_share": "Left the covered leagues",
}
# (metric, view, panel.comparison key or None)
_SIGN_ONE_ROWS = {
    "actual": [("growth", "valued", "growth"), ("growth", "leavers_lost", "growth_leavers_lost"),
               ("beat_rate", "valued", "beat_rate"), ("beat_rate", "leavers_lost", None),
               ("hit_rate", "valued", "hit_rate"), ("hit_rate", "leavers_lost", "hit_rate_leavers_lost"),
               ("left_share", "valued", "left_share")],
    "youngest": [("growth", "valued", "growth"), ("growth", "leavers_lost", "growth_leavers_lost"),
                 ("beat_rate", "valued", "beat_rate"), ("beat_rate", "leavers_lost", "beat_rate_leavers_lost"),
                 ("left_share", "valued", "left_share")],
}  # fmt: skip
_SQUAD_ROWS = [("growth", "valued"), ("growth", "leavers_lost"), ("beat_rate", "valued"),
               ("beat_rate", "leavers_lost"), ("left_share", "valued")]  # fmt: skip


def _num(v: Any) -> float | None:
    """A finite float, else None (NaN and missing both read as no figure)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _get(d: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def _baseline_key(d: Any, baseline: str) -> str:
    """The report names the real signing "actual" in some blocks and "actual_signing" in others."""
    if isinstance(d, dict) and baseline not in d and baseline == "actual" and "actual_signing" in d:
        return "actual_signing"
    return baseline


def _row(metric: str, view: str, src: str, cell: Any, agent: Any, base: Any, unit: str) -> dict | None:
    """One comparison row, or None when the report lacks its difference, interval or verdict."""
    if not isinstance(cell, dict):
        return None
    diff = _num(cell.get("difference", cell.get("value")))
    lo, hi = _num(cell.get("lo")), _num(cell.get("hi"))
    verdict = cell.get("verdict")
    if diff is None or lo is None or hi is None or not isinstance(verdict, str) or not verdict:
        return None
    return {
        "metric": metric, "view": view, "family": "growth" if metric == "growth" else "rate",
        "label": _METRIC_TEXT[metric], "view_text": f"{unit} {_VIEW_TEXT[view]}" if view == "valued" else _VIEW_TEXT[view],
        "agent": _num(agent), "baseline": _num(base), "difference": diff, "lo": lo, "hi": hi,
        "verdict": verdict.strip().lower(), "source": src,
        "baseline_is_coin": metric == "hit_rate",
        # A plain fact about the printed interval, so the reading line never restates the verdict rule.
        "interval_note": "includes zero" if lo <= 0 <= hi else "excludes zero",
    }  # fmt: skip


def _sign_one_rows(raw: dict, baseline: str) -> list[dict]:
    comp = _get(raw, "panel", "comparison") or {}
    pair = comp.get(f"agent_vs_{baseline}") or {}
    iv = _get(raw, "headline", "intervals", "sign_one") or {}
    rows = []
    for metric, view, ckey in _SIGN_ONE_ROWS[baseline]:
        cell = pair.get(ckey) if ckey else None
        if isinstance(cell, dict):
            src = f"panel.comparison.agent_vs_{baseline}.{ckey}"
            agent, base = cell.get("agent"), cell.get("baseline")
        else:
            v = iv.get(view) or {}
            bk = _baseline_key(v.get("diff"), baseline)
            cell = _get(v, "diff", bk, metric)
            src = f"headline.intervals.sign_one.{view}.diff.{bk}.{metric}"
            agent = _get(v, "strategies", "agent", metric, "value")
            base = 0.5 if metric == "hit_rate" else _get(v, "strategies", _baseline_key(v.get("strategies"), baseline), metric, "value")
        r = _row(metric, view, src, cell, agent, base, "picks")
        if r:
            rows.append(r)
    return rows


def _squad_rows(raw: dict, baseline: str) -> list[dict]:
    iv = _get(raw, "headline", "intervals", "squad_fill") or {}
    rows = []
    for metric, view in _SQUAD_ROWS:
        v = iv.get(view) or {}
        bk = _baseline_key(v.get("diff"), baseline)
        r = _row(metric, view, f"headline.intervals.squad_fill.{view}.diff.{bk}.{metric}", _get(v, "diff", bk, metric),
                 _get(v, "strategies", "agent", metric, "value"),
                 _get(v, "strategies", _baseline_key(v.get("strategies"), baseline), metric, "value"), "members")  # fmt: skip
        if r:
            rows.append(r)
    return rows


def _scale(rows: list[dict], steps: tuple[float, ...]) -> dict | None:
    """A shared axis for one family of rows: the data extent plus zero, padded 6%, with ticks at whole
    multiples of a step (zero is always a tick)."""
    if not rows:
        return None
    lo = min([0.0] + [r["lo"] for r in rows] + [r["difference"] for r in rows])
    hi = max([0.0] + [r["hi"] for r in rows] + [r["difference"] for r in rows])
    pad = (hi - lo) * 0.06 or 0.05
    lo, hi = lo - pad, hi + pad
    step = next((s for s in steps if (hi - lo) / s <= 6), steps[-1])
    ticks = [round(k * step, 6) for k in range(math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9) + 1)]
    return {"lo": lo, "hi": hi, "ticks": ticks}


def _method_text(cluster: Any, method: dict) -> str | None:
    """One group's interval method, from report.intervals_method."""
    if not isinstance(cluster, str) or not cluster:
        return None
    extra = [f"{method['resamples']:,} resamples" if _num(method.get("resamples")) is not None else None,
             f"seed {method['seed']}" if method.get("seed") is not None else None]  # fmt: skip
    return f"95% bootstrap over {cluster}" + "".join(f"; {e}" for e in extra if e)


def _verdicts(raw: dict) -> dict | None:
    """The verdict band: sign_one and squad_fill against the actual signing and Youngest, 95% intervals.

    Each group carries its own interval method, so every figure cites the bootstrap that produced it.
    """
    try:
        comp = _get(raw, "panel", "comparison") or {}
        iv = _get(raw, "headline", "intervals") or {}
        method = _get(raw, "report", "intervals_method") or {}
        groups = []
        so_n_src = "panel.comparison.questions" if comp.get("questions") is not None else "headline.intervals.sign_one.valued.n"
        so_n = comp.get("questions") if comp.get("questions") is not None else _get(iv, "sign_one", "valued", "n")
        tiles = []
        for b, title, base_name in (("actual", "the club's actual signing", "actual signing"),
                                    ("youngest", "the youngest affordable player", "Youngest")):  # fmt: skip
            rows = _sign_one_rows(raw, b)
            if rows and rows[0]["metric"] == "growth" and rows[0]["view"] == "valued":
                tiles.append({"id": f"sign_one-{b}", "baseline": b, "base_name": base_name, "title": f"Agent pick vs {title}",
                              "hero": rows[0], "rows": rows[1:]})  # fmt: skip
        if tiles:
            groups.append({"problem": "sign_one", "title": "One signing per question", "n": _num(so_n), "n_source": so_n_src,
                           "unit": "questions", "tiles": tiles,
                           "method": comp.get("method") or _method_text(method.get("cluster_sign_one"), method)})  # fmt: skip
        sq_n = _get(iv, "squad_fill", "valued", "n")
        tiles = []
        for b, title, base_name in (("actual", "the club's actual squad", "actual squads"),
                                    ("youngest", "the youngest affordable players", "Youngest")):  # fmt: skip
            rows = _squad_rows(raw, b)
            if rows and rows[0]["metric"] == "growth" and rows[0]["view"] == "valued":
                tiles.append({"id": f"squad_fill-{b}", "baseline": b, "base_name": base_name, "title": f"Agent squad vs {title}",
                              "hero": rows[0], "rows": rows[1:]})  # fmt: skip
        if tiles:
            groups.append({"problem": "squad_fill", "title": "Several signings on one shared budget", "n": _num(sq_n),
                           "n_source": "headline.intervals.squad_fill.valued.n", "unit": "club-windows", "tiles": tiles,
                           "method": _method_text(method.get("cluster_squad_fill"), method)})  # fmt: skip
        if not groups:
            return None
        every = [r for g in groups for t in g["tiles"] for r in [t["hero"], *t["rows"]]]
        return {
            "groups": groups,
            "scales": {"growth": _scale([r for r in every if r["family"] == "growth"], (0.1, 0.2, 0.25, 0.5, 1.0)),
                       "rate": _scale([r for r in every if r["family"] == "rate"], (0.02, 0.05, 0.1, 0.2, 0.25))},
            "resamples": method.get("resamples"), "seed": method.get("seed"),
            "method": comp.get("method"), "source": comp.get("source"),
        }  # fmt: skip
    except (TypeError, ValueError, AttributeError, KeyError):
        return None


def _beat_rates(raw: dict) -> dict | None:
    """Pooled 2020 to 2023 beat rates, picks still valued and with leavers counted as losses."""
    try:
        h = _get(raw, "headline", "sign_one") or {}
        ll = _get(raw, "panel", "comparison", "leavers_lost") or {}
        out = {"agent": _num(_get(h, "agent", "beat_rate")), "actual": _num(_get(h, "actual", "beat_rate")),
               "agent_ll": _num(_get(ll, "agent", "beat_rate")), "actual_ll": _num(_get(ll, "actual", "beat_rate"))}  # fmt: skip
        return out if out["agent"] is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def _coverage(raw: dict) -> dict | None:
    """80% interval coverage: whole pool and agent picks over the headline windows, agent picks over all windows."""
    try:
        h = raw.get("headline") or {}
        out = {"pool": _num(h.get("coverage_pool")), "picks": _num(h.get("coverage_picks")),
               "all_windows_picks": _num(_get(raw, "panel", "coverage_80"))}  # fmt: skip
        return out if out["pool"] is not None or out["picks"] is not None else None
    except (TypeError, ValueError, AttributeError):
        return None
