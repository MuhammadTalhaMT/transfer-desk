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
import logging
import math
import re
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


from backend.agent import memory, offline_parse, prose
from backend.agent.spec import Constraints, Spec
from backend.api import flags
from backend.approvals.payload import shortlist_payload, stored_answer
from backend.approvals.payload import positions as _positions
from backend.data.citation import Citation
from backend.data.eu import ACP_STATES
from backend.models.cohorts import growth_window
from backend.models.style import STYLE_THRESHOLD
from backend.solver.solution import Solution
from backend.store import repo
from backend.tools import registry
from backend.tools.registry import ToolLog

ASK_KIND = "shortlist_to_club"
MAX_NON_EU = repo.MAX_NON_EU  # the largest non-EU cap POST /runs/{id}/resolve accepts; the Ask cap control offers 0 to this,
# so any profile default (memory.NON_EU_MAX, the same constant) is on the card
MAX_OVER_29 = 25  # the largest "at most N over 29" POST /runs/{id}/resolve accepts (a whole squad list)
SQUAD_CHOICES = 3  # the free squad places switch offers Off and 0 to this (plus the run's own value if larger)
AGE_PRESETS = ((None, 21), (None, 23), (None, 25), (None, 27))  # "Oldest age" after "Any"; the asked range is added when different
from backend.agent.validator import AGE_CEIL, AGE_FLOOR  # noqa: E402,F401  (the playing range routes.py reads as cx.AGE_*)

# The Ask page's "Try one" chips (partials/result.html, registered as the template global `example_questions`):
# (question, kind line, pitch zones). A zone is (x, y, width, height) on the 76 x 48 pitch sketch, attacking right,
# the left flank at the top. Each chip states its own budget in euros and is read cleanly by the offline reader for
# the demo club, Brighton (Premier League), so the cap fallback never makes a chip look broken:
# tests/agent/test_example_chips.py pins every chip's reading.
EXAMPLE_QUESTIONS: list[tuple[str, str, list[tuple[int, int, int, int]]]] = [
    ("We need a left-back aged 23 or younger. Budget is 15 million euros. Who should we sign?",
     "One player, one position", [(12, 3, 18, 12)]),
    ("Fill a centre-back and a striker with 20M EUR total, both 27 or younger",
     "Two players, one shared budget", [(11, 17, 14, 14), (54, 17, 14, 14)]),
    ("A left-footed right winger under 10M EUR",
     "One player, with a preferred foot", [(50, 33, 18, 12)]),
    ("A central midfielder aged 24 or younger. Budget is 12 million euros.",
     "One player, in the middle of the pitch", [(31, 17, 14, 14)]),
]  # fmt: skip


class RevealRefused(Exception):
    """Reveal is not allowed or has nothing to show; the message is written for the user."""


def add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


# ---------------------------------------------------------------- stored display data


def solution_view(sol: Solution, players: dict | None) -> dict:
    """The Solution as a dict, each listed player carrying every display key stored with the run (club_name,
    age, foot, and on newer runs league_id, league_name, citizenship, is_eu, prev_minutes, adaptation_rate,
    adaptation_n, and from view version 4 citizenship_source and citizenship_citation), plus derived display
    keys: `value_lo` and `value_hi` (the 80% range of the value in two years, `ev / exp(q50) * exp(q10 or q90)`), `surname` (the shirt lettering) and `league_flag` (the flag code
    of his league's country, backend/api/flags.py; None on runs that stored no league_id). A player whose shown
    citizenship came from Wikidata gets its stored citation appended to `citations`, so the source popover
    names it."""
    out = sol.model_dump(mode="python")
    players = players or {}

    def enrich(p: dict | None) -> None:
        if not p:
            return
        d = players.get(str(p["player_id"]))
        if d:
            p.update({k: v for k, v in d.items() if k not in p})
            cz_cite = d.get("citizenship_citation")
            if cz_cite and cz_cite not in (p.get("citations") or []):
                p["citations"] = [*(p.get("citations") or []), cz_cite]
        try:
            base = float(p["ev_eur"]) / math.exp(float(p["growth_q50"]))
            p["value_lo"] = base * math.exp(float(p["growth_q10"]))
            p["value_hi"] = base * math.exp(float(p["growth_q90"]))
        except (KeyError, TypeError, ValueError, OverflowError):
            p["value_lo"] = p["value_hi"] = None
        p["surname"] = surname(p.get("name") or "")
        p["league_flag"] = flags.league_flag(p.get("league_id"))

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
    `explanation_check`; they read as "passed" when they hold text and "skipped" otherwise. The blocks go
    through `prose.plain` first: no "(S3)" tags, probabilities as percentages, "chance of regular minutes".
    `explanation` stays the text as stored (and checked).
    """
    text = payload.get("explanation")
    check = payload.get("explanation_check") or ("passed" if text else "skipped")
    return {
        "explanation": text,
        "explanation_blocks": prose.blocks(prose.plain(text, prose.probabilities(payload))) if text else None,
        "explanation_check": check,
        "explanation_issue": payload.get("explanation_issue"),
        # False only on a re-solve (orchestrator.resolve_run): no explanation was asked for, so the card offers
        # "Write the explanation" (one billed call, on request) instead of a failure.
        "explanation_requested": payload.get("explanation_requested") is not False,
        # "offline" when the figure-only summary (backend/agent/offline_parse.py) wrote the text, not Claude.
        "explained_by": payload.get("explained_by"),
        "explained_by_reason": payload.get("explained_by_reason"),
    }


def explain_offline_now(explain: Any) -> bool:
    """`explain_offline_now`: True when a pending or offered explanation will be the offline figure-only summary,
    i.e. the app uses the default explainer (`Config.explain` is None) and no key is set or TDA_PARSER=offline.
    The routes set it, since only they know whether an explainer was injected."""
    return explain is None and offline_parse.use_offline()


def explain_offline_keys(explain: Any) -> dict:
    """`explain_offline_now` and `explain_offline_reason` for the explanation partial, so a pending or offered offline
    summary names why it is offline: `offline_parse.reason()`, which is "no_key" (no Claude key set), "forced"
    (TDA_PARSER=offline with a key set) or "cap" (today's settled spend leaves no room for a call,
    backend/agent/spend_cap.py), and None when the summary is not offline. Never "busy": that one is not known up
    front and is stored on a run only (`explained_by_reason`), when Claude calls in flight refused its explain call."""
    now = explain_offline_now(explain)
    return {"explain_offline_now": now, "explain_offline_reason": offline_parse.reason() if now else None}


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


def reader_view(con, run_id: int, payload: dict | None) -> dict:
    """`reader` ("offline" or None) and `reader_reason`: which reader read the question, and why it was offline.
    `reader_reason` is "no_key" (no Claude key set), "forced" (TDA_PARSER=offline with a key set), "cap" (the daily
    spend cap refused the parse, backend/agent/spend_cap.py), "busy" (Claude calls in flight held the rest of the cap
    for longer than spend_cap.BUSY_WAIT_S) or None (Claude read it).

    From the stored solution when there is one; a run that asked a question or was unsupported stores no solution,
    so the run's `parse_request` row (its args carry the same keys) is read instead."""
    if isinstance(payload, dict) and payload.get("reader"):
        return {"reader": payload["reader"], "reader_reason": payload.get("reader_reason")}
    try:
        for c in repo.list_tool_calls(con, run_id):
            if c.tool == "parse_request":
                args = c.args if isinstance(c.args, dict) else {}
                if args.get("reader"):
                    return {"reader": args["reader"], "reader_reason": args.get("reader_reason")}
    except Exception:  # noqa: BLE001 - the label is optional; the page still renders without it
        logging.getLogger(__name__).exception("reader_view: could not read the tool calls of run %s", run_id)
    return {"reader": None, "reader_reason": None}


def ask_context(con, run_id: int, *, reveal: Any = None, issues_from: Any = None, report_path: Path | None = None) -> dict:
    """Ask keys for a stored run (frontend/CONTEXT.md, Ask). `report_path` is reports/backtest.json, read for
    the record line under the why band."""
    run, spec, srow = _stored(con, run_id)
    ctx: dict[str, Any] = {
        "spec": spec, "solution": None, "explanation": None, "rigor": None, "reveal": reveal,
        "error": run.error if run.status == "error" else None, "run_id": run.id,
        "cap_choices": list(range(MAX_NON_EU + 1)),
    }  # fmt: skip
    ctx |= run_meta(run)
    if spec is None:
        f = repo.followup_for_run(con, run.id)
        if f is not None:  # a follow-up run stores no problem of its own; its answer is under the run it asked about
            ctx["error"] = (f"Run R-{run.id:04d} is a follow-up question on R-{f.parent_run_id:04d}; its answer is "
                            f"listed under that run's answer, at /?run_id={f.parent_run_id}.")  # fmt: skip
        elif not ctx["error"]:
            ctx["error"] = f"Run R-{run.id:04d} stored no problem ({run.status})."
        return ctx
    ctx |= reader_view(con, run.id, srow.payload if srow is not None else None)
    if srow is not None:
        ctx |= explanation_view(srow.payload)
        ctx["rigor"] = rigor_view(srow.payload.get("rigor"))
    elif spec.status != "ok":
        ctx["rigor"] = None
    if spec.constraints.target_league:
        name = league_display(spec.constraints.target_league)
        if name:
            ctx["target_league_name"] = name
    if spec.status == "needs_clarification":
        get = getattr(repo, "get_clarify", None)  # the stored quick answers; runs before it have none
        ctx["clarify"] = clarify_view(get(con, run.id) if get else None, spec)
    if srow is None or spec.status != "ok":
        return ctx
    # Everything below comes from the stored run: a later page view never rescores the pool, so the
    # scatter, the bundle line and the pick cards always come from the same model and snapshot.
    view = srow.payload.get("view") or {}
    if run.data_version:
        ctx["data_version"] = run.data_version
    if view.get("model_bundle"):
        ctx["model_bundle"] = view["model_bundle"]
    if view.get("pool_points") is not None:  # an empty stored pool is a count (0), not a missing one
        ctx["pool_points"] = view["pool_points"]
    ctx["solution"] = solution_view(srow.solution, view.get("players"))
    ctx["steps"] = steps_view(repo.list_tool_calls(con, run.id))
    ctx |= ask_display(spec, ctx["solution"], ctx.get("pool_points"), srow.payload, report_path,
                       target_league_name=ctx.get("target_league_name"), run_created_at=run.created_at,
                       data_version=run.data_version)  # fmt: skip
    ctx["queued_proposal_id"] = ask_proposal_id(con, run.id) if ctx.get("source_run_id") else None
    ctx["rules"] = rules_view(con, run.id, spec, ctx["solution"], srow.payload)
    ctx["reveal_ready"] = reveal_last_day(spec.as_of) <= registry.vocab().data_end
    return ctx


def reveal_last_day(as_of: date) -> date:
    """The last day of the outcome window a reveal reads (as_of + 640 to as_of + 820 days, `growth_window`), the
    label p_beat_pool was calibrated on. A reveal needs the data to reach it (check_reveal, `reveal_ready`)."""
    return growth_window(as_of, None)[1] - timedelta(days=1)


def run_meta(run: repo.RunRow) -> dict:
    """The run line on the pick card ("Run R-0001 · answered in 16.5 s · $0.07 AI cost"), from the runs row.
    `run_latency_ms` is runs.latency_ms: the agent's working time for the run, which grows by the explanation's
    time once that lands (repo.add_run_usage); None when not recorded. `run_cost_usd` is runs.cost_usd, the
    model cost of the run (the parse, plus the explanation once written); 0 for a re-solve, which makes no
    model call. The `_text` keys are the same figures in words: "16.5 s"; "$0.07", "under $0.01" or "no AI cost"."""
    ms, usd = run.latency_ms, run.cost_usd
    return {
        "run_latency_ms": ms,
        "run_cost_usd": usd,
        "run_latency_text": latency_text(ms),
        "run_cost_text": cost_text(usd),
    }


def latency_text(ms: Any) -> str | None:
    """Milliseconds as the run line says them: "850 ms", "16.5 s", "2 min 05 s". None for a missing value."""
    v = _num(ms)
    if v is None or v < 0:
        return None
    if v < 1000:
        return f"{v:.0f} ms"
    if v < 60_000:
        return f"{v / 1000:.1f} s"
    sec = round(v / 1000)
    return f"{sec // 60} min {sec % 60:02d} s"


def cost_text(usd: Any) -> str | None:
    """A model cost in USD as words: "no AI cost" for 0, "under $0.01" below a cent, else "$0.07". None when
    missing."""
    v = _num(usd)
    if v is None or v < 0:
        return None
    if v == 0:
        return "no AI cost"
    if v < 0.01:
        return "under $0.01"
    return f"${v:.2f}"


# ---------------------------------------------------------------- Club rules: the re-solve switches


def _asked_constraints(con, payload: dict) -> Any:
    """The constraints of the question as first solved: a re-solve chain is walked back through `source_run_id`
    to its root run, so the asked age range and foot stay on offer after any number of re-solves. None when the
    run is not a re-solve or a link is missing."""
    seen: set[int] = set()
    src, spec = payload.get("source_run_id") if isinstance(payload, dict) else None, None
    while isinstance(src, int) and src not in seen and len(seen) < 50:
        seen.add(src)
        run = repo.get_run(con, src)
        if run is None or not run.spec_id:
            break
        spec = repo.get_spec(con, run.spec_id) or spec
        row = repo.latest_solution_for_spec(con, run.spec_id)
        src = row.payload.get("source_run_id") if row is not None and isinstance(row.payload, dict) else None
    return spec.constraints if spec is not None else None


def _age_label(lo: int | None, hi: int | None) -> str:
    """The age switch's words: "Any", "Up to 23", "23 to 29", "18 or older", "Age 21"."""
    if lo is None and hi is None:
        return "Any"
    if lo is None:
        return f"Up to {hi}"
    if hi is None:
        return f"{lo} or older"
    return f"Age {lo}" if lo == hi else f"{lo} to {hi}"


def _seg(choices: list[tuple[str, dict, bool]]) -> list[dict]:
    """One switch: [{label, vals (the form fields it posts), on}]."""
    return [{"label": lbl, "vals": vals, "on": on} for lbl, vals, on in choices]


FOOT_WORDS = {"left": "left-footed", "right": "right-footed", "both": "two-footed"}


def resolve_change(overrides: Any, constraints: Constraints | None = None) -> str | None:
    """"foot: left-footed; non-EU cap: 0": what a re-solve changed, for the "Re-solved from" line. None when the
    run stored no overrides (runs before the field, or a plain ask) or none this function knows; the template then
    says "with changed rules", never a rule it cannot name. Keys: the Re-solve form's (max_non_eu, age_min,
    age_max, foot, max_over_29, squad_places_free) and the follow-up's resolve_with extras (budget_eur,
    target_league, and the weights lam, kappa, theta). The age text reads the run's merged `constraints` when
    given: a post of age_max alone keeps the run's age_min, so it says "20 to 23", not "up to 23"."""
    if not isinstance(overrides, dict) or not overrides:
        return None
    parts = []
    if "max_non_eu" in overrides:
        v = overrides["max_non_eu"]
        parts.append("no non-EU cap" if v is None else f"non-EU cap: {v}")
    if "age_min" in overrides or "age_max" in overrides:
        lo, hi = ((constraints.age_min, constraints.age_max) if constraints is not None
                  else (overrides.get("age_min"), overrides.get("age_max")))  # fmt: skip
        parts.append(f"age: {_age_label(lo, hi).lower()}")
    if "foot" in overrides:
        parts.append(f"foot: {FOOT_WORDS.get(overrides['foot'] or '', 'any')}")
    if "max_over_29" in overrides:
        v = overrides["max_over_29"]
        parts.append("no limit over 29" if v is None else f"over 29: {'none' if v == 0 else f'at most {v}'}")
    if "squad_places_free" in overrides:
        v = overrides["squad_places_free"]
        parts.append("squad rule off" if v is None else f"free squad places: {v}")
    if "budget_eur" in overrides:
        parts.append(f"budget: {millions(overrides['budget_eur'])}")
    if "target_league" in overrides:
        lg = overrides["target_league"]
        parts.append(f"target league: {league_short(lg) or lg}")
    ws = [f"{k} {overrides[k]:g}" for k in ("lam", "kappa", "theta")
          if isinstance(overrides.get(k), (int, float)) and not isinstance(overrides.get(k), bool)]  # fmt: skip
    if ws:
        parts.append("weights: " + ", ".join(ws))
    return "; ".join(parts) or None


def eu_badges(picks: list[dict], cap: int | None) -> dict[str, dict]:
    """The pick card's citizenship badge, keyed by player_id (str): {text, kind ("eu", "non", "unknown"), flag}.
    `flag` is the citizenship's flag code (backend/api/flags.py), None when no citizenship is recorded or the
    name has no flag.
    A pick whose stored view has no `is_eu` key (runs before citizenship was kept) gets no badge.
    `citizenship` is the one that decides the status (an Argentine with an Italian passport shows Italy); a
    Cotonou (ACP) national counting as EU in LaLiga reads "ACP national", not "EU citizen".
    Unknown citizenship counts as non-EU, as the solver counts it. With one pick under a cap the badge reads
    "uses 1 of 3"; with several it names the places all picks use together."""
    known = [p for p in picks if isinstance(p, dict) and "is_eu" in p]
    using = sum(1 for p in known if p.get("is_eu") is not True)
    out: dict[str, dict] = {}
    for p in known:
        cz = (p.get("citizenship") or "").strip() or None
        if p.get("is_eu") is True:  # cz is the citizenship that counts (asof.candidate_pool), EU or ACP
            status = "Cotonou (ACP) national" if cz in ACP_STATES else "EU citizen"
            text, kind = f"{cz + ', ' if cz else ''}{status}, no non-EU place used", "eu"
        else:
            if p.get("is_eu") is False and cz:
                head, kind = cz, "non"
                if cap is None:
                    text = f"{head}, takes a non-EU place (no cap set)"
                elif len(picks) == 1:
                    text = f"{head}, uses 1 of {cap} non-EU place{'' if cap == 1 else 's'}"
                else:
                    text = f"{head}, uses a non-EU place ({using} of {cap} used)"
            else:
                kind = "unknown"
                text = "Citizenship not recorded, counted as non-EU"
                if cap is not None and len(picks) > 1:
                    text += f" ({using} of {cap} used)"
        out[str(p["player_id"])] = {"text": text, "kind": kind, "flag": flags.country_flag(cz) if kind != "unknown" else None}
    return out


def rules_view(con, run_id: int, spec: Spec, sol: dict | None, payload: dict) -> dict:
    """The Club rules switches and notes (frontend/CONTEXT.md, Ask, `rules`). Each switch is a list of options
    {label, vals, on}; `vals` are the POST /runs/{id}/resolve fields that option sends. The options:

    - age: Any, the presets in AGE_PRESETS, the asked range (from the root of a re-solve chain) and the current
      range when neither is a preset. Every option sends both bounds ("none" for an open one).
    - foot: Any, Left, Right, plus Two-footed when the run or the asked question uses it.
    - over29: No limit, then 0 up to one less than the number of signings (a limit at or above it changes
      nothing), plus the current value if larger. 0 reads "0", like the non-EU switch, so "No limit" and zero cannot be confused.
    - squad: Off and 0 to SQUAD_CHOICES free places, plus the current value if larger. `locked` (with `reason`)
      when the run has no buying club: the rule reads the club's squad, so there is nothing to re-solve with.
    - eu_hint: LaLiga's commonly cited non-EU cap (rigor.LALIGA_NON_EU_CAP) when the target league is ES1.
    - budget: `budget_slider` of the run's budget and the asked one (the root of a re-solve chain).
    - leagues: the source leagues as [{id, name, flag}].
    - badges: `eu_badges` of the picks. `change`: `resolve_change` of this run's overrides."""
    from backend.agent.rigor import LALIGA_NON_EU_CAP

    c = spec.constraints
    asked = _asked_constraints(con, payload) or c
    sol = sol or {}
    picks = sol.get("picks") or []
    n_sign = sum(s.count for s in c.slots) or 1

    ranges: list[tuple[int | None, int | None]] = [(None, None), *AGE_PRESETS]
    for r in ((asked.age_min, asked.age_max), (c.age_min, c.age_max)):
        if r not in ranges:
            ranges.append(r)
    cur_age = (c.age_min, c.age_max)
    age = _seg([(_age_label(lo, hi), {"age_min": "none" if lo is None else str(lo), "age_max": "none" if hi is None else str(hi)},
                 (lo, hi) == cur_age) for lo, hi in ranges])  # fmt: skip

    feet = [None, "left", "right"] + (["both"] if "both" in (c.foot, asked.foot) else [])
    foot = _seg([({None: "Any", "left": "Left", "right": "Right", "both": "Two-footed"}[f], {"foot": f or "any"}, c.foot == f)
                 for f in feet])  # fmt: skip

    o29_vals: list[int | None] = [None, *range(n_sign)]
    if c.max_over_29 is not None and c.max_over_29 not in o29_vals:
        o29_vals.append(c.max_over_29)
    over29 = _seg([("No limit" if v is None else str(v), {"max_over_29": "off" if v is None else str(v)},
                    c.max_over_29 == v) for v in o29_vals])  # fmt: skip

    sq_vals: list[int | None] = [None, *range(SQUAD_CHOICES + 1)]
    if c.squad_places_free is not None and c.squad_places_free not in sq_vals:
        sq_vals.append(c.squad_places_free)
    squad = {
        "options": _seg([("Off" if v is None else str(v), {"squad_places_free": "off" if v is None else str(v)},
                          c.squad_places_free == v) for v in sq_vals]),  # fmt: skip
        "value": c.squad_places_free,
        "locked": c.club_id is None,
        "reason": ("Needs your club: this rule reads your squad. Set the club in the club profile on the Queue "
                   "page, then ask again.") if c.club_id is None else None,  # fmt: skip
    }
    hint = None
    if c.target_league == "ES1":
        hint = {"value": LALIGA_NON_EU_CAP, "league": "LaLiga"}
    return {
        "age": age, "foot": foot, "over29": over29, "squad": squad, "n_sign": n_sign,
        "budget": budget_slider(c.budget_eur, asked.budget_eur),
        "eu_hint": hint,
        "leagues": [{"id": lg, "name": league_short(lg) or lg, "flag": flags.league_flag(lg)} for lg in c.source_leagues],
        "badges": eu_badges(picks, c.max_non_eu),
        "change": resolve_change(payload.get("overrides") if isinstance(payload, dict) else None, c),
    }


def budget_step(asked: float) -> int:
    """The budget slider's step: 500k from an asked 2M up, 50k from 200k, else 10k (MIN_RESOLVE_BUDGET_EUR)."""
    return 500_000 if asked >= 2_000_000 else 50_000 if asked >= 200_000 else 10_000


def budget_slider(budget: Any, asked: Any) -> dict | None:
    """The Edit club rules budget slider: {value, asked, min, max, step, ticks}. The scale runs from a third of the
    asked budget to twice it (the range the budget curve re-solves, backend/solver/curve.py), on whole steps, and
    widens to hold the current budget after a re-solve outside it. `min` is never below MIN_RESOLVE_BUDGET_EUR and
    `max` never above MAX_RESOLVE_BUDGET_EUR, the bounds POST /runs/{id}/resolve accepts for budget_eur. `ticks` are
    the three labelled points (min, asked, max) as {eur, text, pct}. None without a budget (a question still
    asking for one)."""
    from backend.agent.orchestrator import MAX_RESOLVE_BUDGET_EUR, MIN_RESOLVE_BUDGET_EUR

    b, a = _num(budget), _num(asked) or _num(budget)
    if not b or b <= 0 or not a or a <= 0:
        return None
    step = budget_step(a)
    lo = max(MIN_RESOLVE_BUDGET_EUR, math.floor(min(a / 3, b) / step) * step) or step
    hi = min(MAX_RESOLVE_BUDGET_EUR, math.ceil(max(a * 2, b) / step) * step)
    lo = max(lo, MIN_RESOLVE_BUDGET_EUR)
    while (hi - lo) % step:  # whole steps from lo, so the browser can land on hi
        hi += 1
    span = hi - lo or 1

    def tick(v: float) -> dict:
        return {"eur": int(v), "text": money(v), "pct": round((v - lo) / span * 100, 2)}

    return {"value": int(b), "asked": int(a), "min": int(lo), "max": int(hi), "step": step,
            "ticks": [tick(lo), tick(a), tick(hi)]}  # fmt: skip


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
    """Rigor block for the Expert assumptions card in partials/result.html: top-level lists keep their items (the macro renders strings,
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


# ---------------------------------------------------------------- Ask display (Dressing Room)
#
# Shapes the stored run for the shirt rail, the verdict line, the why band and the Expert cards. Every
# figure below is read from the stored solution, its pool points, its rigor block or reports/backtest.json;
# nothing is rescored. Missing keys (runs stored before a field existed) give None, and the template
# hides the element.

POS_NOUN = {
    "Goalkeeper": "goalkeeper", "Centre-Back": "centre-back", "Left-Back": "left-back", "Right-Back": "right-back",
    "Defensive Midfield": "defensive midfielder", "Central Midfield": "central midfielder",
    "Attacking Midfield": "attacking midfielder", "Left Midfield": "left midfielder",
    "Right Midfield": "right midfielder", "Left Winger": "left winger", "Right Winger": "right winger",
    "Second Striker": "second striker", "Centre-Forward": "centre-forward",
}  # fmt: skip

# Pitch (420 x 260 viewBox, field x 14 to 406 and y 14 to 246, own goal on the left, left flank at the top,
# attacking right; the opposing box starts at x 354). The room is a 4-3-3 by share of the field's length: goalkeeper,
# back four at about 25 to 28%, midfield three at 40 to 49%, wingers at 70%, centre-forward at 76%, outside the box.
XI = [(36, 130),                            # 0 goalkeeper
      (112, 100), (112, 160),               # 1, 2 centre-backs (25%)
      (124, 46), (124, 214),                # 3, 4 full-backs (28%)
      (171, 130),                           # 5 holding midfielder (40%)
      (206, 86), (206, 174),                # 6, 7 central midfielders (49%)
      (288, 46), (288, 214),                # 8, 9 wingers (70%)
      (312, 130)]  # fmt: skip              # 10 centre-forward (76%)
# Position: zone rect, token centre, and the XI place the pick takes, so the room always shows eleven. A position
# outside the 4-3-3 takes the nearest place in role: a 10 or a second striker takes the holding midfielder's place,
# a wide midfielder the winger's on his side.
PITCH = {
    "Goalkeeper": ((16, 92, 50, 76), (36, 130), 0),
    "Centre-Back": ((88, 74, 48, 112), (112, 100), 1),
    "Left-Back": ((96, 18, 58, 56), (124, 46), 3),
    "Right-Back": ((96, 186, 58, 56), (124, 214), 4),
    "Defensive Midfield": ((146, 100, 50, 60), (171, 130), 5),
    "Central Midfield": ((180, 62, 54, 136), (206, 86), 6),
    "Attacking Midfield": ((222, 102, 48, 56), (246, 130), 5),
    "Second Striker": ((244, 102, 48, 56), (268, 130), 5),
    "Left Midfield": ((196, 18, 60, 56), (226, 46), 8),
    "Right Midfield": ((196, 186, 60, 56), (226, 214), 9),
    "Left Winger": ((258, 18, 60, 56), (288, 46), 8),
    "Right Winger": ((258, 186, 60, 56), (288, 214), 9),
    "Centre-Forward": ((286, 100, 52, 60), (312, 130), 10),
}  # fmt: skip


LEAGUE_SHORT = {"GB1": "Premier League", "ES1": "LaLiga", "IT1": "Serie A", "L1": "Bundesliga", "FR1": "Ligue 1",
                "NL1": "Eredivisie", "PO1": "Liga Portugal", "BE1": "Jupiler Pro League", "A1": "Austrian Bundesliga",
                "SC1": "Scottish Premiership", "TR1": "Super Lig", "MLS1": "MLS", "SA1": "Saudi Pro League"}  # fmt: skip


def league_short(league_id: str | None) -> str | None:
    """"Premier League" for GB1; other leagues from the vocab slug ("eliteserien" reads "Eliteserien")."""
    if not league_id:
        return None
    if league_id in LEAGUE_SHORT:
        return LEAGUE_SHORT[league_id]
    full = league_display(league_id)
    if not full:
        return league_id
    slug = full.split(",")[-1].strip()
    return " ".join(w.capitalize() if not w[:1].isdigit() else w for w in slug.split("-"))


def surname(name: str) -> str:
    parts = str(name or "").split()
    return parts[-1] if parts else ""


def pos_noun(position: str | None, plural: bool = False) -> str:
    noun = POS_NOUN.get(position or "", (position or "player").lower())
    return noun + "s" if plural else noun


def money(v: Any) -> str:
    """EUR 14.00M, EUR 850k: the panel's short money format."""
    f = _num(v)
    if f is None:
        return "n/a"
    a = abs(f)
    sign = "-" if f < 0 else ""
    if a >= 1e6:
        return f"{sign}EUR {a / 1e6:.2f}M"
    if a >= 1e3:
        return f"{sign}EUR {a / 1e3:.0f}k"
    return f"{sign}EUR {a:.0f}"


def short_m(v: Any) -> str:
    """14.00M, 850k: money without the currency, for bar labels."""
    return money(v).replace("EUR ", "")


def budget_from_profile(spec: Spec) -> bool:
    """True when the question named no budget and the club profile's default was used (memory._apply_defaults
    notes it as "Budget EUR 3.00M from your club profile.")."""
    return any(ln.startswith("Budget EUR ") and ln.endswith(memory.PROFILE_NOTE_TAIL) for ln in spec.applied_from_memory)


def pct(v: Any) -> str:
    f = _num(v)
    return "n/a" if f is None else f"{round(f * 100)}%"


def _shortlist(sol: dict) -> list[dict]:
    """sign_one: the pick, the runner-up, then the remaining alternatives, at most five, best first."""
    seen, out = set(), []
    for p in [*(sol.get("picks") or [])[:1], sol.get("runner_up"), *(sol.get("top_alternatives") or [])]:
        if p and p["player_id"] not in seen:
            seen.add(p["player_id"])
            out.append(p)
    return out[:5]


def rails_view(spec: Spec, sol: dict) -> list[dict]:
    """The peg rails. sign_one: one rail, the pick first. squad_fill: one rail per pick, labelled by its
    position, with that pick large and the alternatives at the same position after it."""
    picks = sol.get("picks") or []
    if not picks:
        return []
    def nouns(pos: str) -> dict:
        return {"position": pos, "noun": pos_noun(pos), "plural": pos_noun(pos, True)}

    if spec.problem_type == "sign_one":
        hs = _flagged(_shortlist(sol), spec.as_of)
        return [{"label": None, "hangers": hs} | nouns(picks[0]["sub_position"]) | rail_photos(hs, spec.as_of)]
    alts = sol.get("top_alternatives") or []
    picked = {p["player_id"] for p in picks}
    rails = []
    for i, p in enumerate(picks, 1):
        same = [a for a in alts if a["sub_position"] == p["sub_position"] and a["player_id"] not in picked]
        hs = _flagged([p, *same[:4]], spec.as_of)
        rails.append({"label": f"Slot {i}: {p['sub_position']}", "hangers": hs} | nouns(p["sub_position"]))
    return [rl | rail_photos(rl["hangers"], spec.as_of) for rl in rails]


def _flagged(hangers: list[dict], as_of: date) -> list[dict]:
    """Each card with `avail_flag`: rigor's availability flag (`rigor.availability_flag`, the same text and source)
    for a player whose stored league is RU1 or UKR1 on or after 24 February 2022, else None. rigor stores flags for
    the picks and the runner-up only; the rail also shows alternatives, which need it too.
    A run that stored no league_id on its players gets the stored flags only."""
    from backend.agent import rigor  # imported in the function, as rigor_horizon_months does

    out = []
    for h in hangers:
        lg = h.get("league_id")
        text = rigor.availability_flag(str(h.get("name") or f"Player {h['player_id']}"), lg, as_of)
        flag = ({"kind": "availability", "player_id": h["player_id"], "player": h.get("name"), "league_id": lg,
                 "label": rigor.availability_label(lg), "text": text, "source": rigor.AVAILABILITY_SOURCE}
                if text else None)  # fmt: skip
        out.append({**h, "avail_flag": flag})
    return out


# ---------------------------------------------------------------- player photos (Wikimedia Commons)

_PHOTO_NONE = {
    "none": "no image on Wikidata",
    "licence": "no openly licensed photo",
    "unusable": "no openly licensed photo with an author to credit",
}
_AUTHOR_MAX = 80  # longer credits are cut in the view; the full text is in the link title and on the Commons page


def initials(name: str) -> str:
    """'Jordi Alba' -> 'JA', 'Pedri' -> 'P'."""
    parts = [w for w in re.split(r"[\s-]+", str(name or "")) if w and w[0].isalpha()]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


def _short(text: str, n: int = _AUTHOR_MAX) -> str:
    if len(text) <= n:
        return text
    cut = text[: n - 1].rsplit(" ", 1)[0].rstrip(" ,;:-/(")
    return cut + "\u2026"


def photo_when(ph: Any, as_of: date) -> str:
    """The photo's date against `as_of`, as one credit clause: "Taken Nov 2017, 4 years before 1 Jul 2022",
    "Taken May 2025, after this date", "Date unknown". A year-only or month-only date says "at least N years
    before" (the photo may be older), and an upload time stands in as "Uploaded ..., date taken not recorded"."""
    d = day_label(as_of)
    when = ph.when(as_of)
    if when == "unknown":
        return "Date unknown"
    verb = "Uploaded" if ph.uploaded_only else "Taken"
    head = f"{verb} {ph.taken_label}"
    if when == "before":
        n = ph.years_before(as_of)
        if ph.precise:
            rel = "less than a year" if n == 0 else ("1 year" if n == 1 else f"{n} years")
            tail = f"{rel} before {d}"
        else:
            tail = f"before {d}" if n == 0 else f"at least {'1 year' if n == 1 else f'{n} years'} before {d}"
    elif when == "around":
        tail = "around this date"
    elif when == "on":
        tail = "on this date"
    else:
        tail = "after this date"
    return f"{head}, {tail}" + (" (date taken not recorded)" if ph.uploaded_only else "")


_WIKIMEDIA_KEYS = ("author", "author_full", "licence", "licence_url", "commons_url", "file", "when", "uploaded_only",
                   "when_text", "when_text_lc")  # fmt: skip


def photo_view(player_id: Any, name: str, as_of: date) -> dict:
    """A player's photo, or why there is none. Display only, so a date never hides it. Always carries the initials
    badge, drawn under the image so a failed load shows the initials, never a broken image.

    Order: the API-Football headshot when the pinned id map holds the player (backend/data/photos/api_football_ids),
    else the Wikimedia Commons photo (backend/data/photos) with its date stated against `as_of`, else initials.
    `source` says which ("api_football", "wikimedia", or None when none is shown) and `credit` is the plain credit
    line. An API-Football headshot is the provider's current image, with no date, author or licence: it sets
    `src`, `src_small`, `source` and `credit`, and the Wikimedia keys (`_WIKIMEDIA_KEYS`: `author`, `licence`,
    `commons_url`, `when` and the rest) are None. They keep their meaning for a Wikimedia photo; a template branches
    on `source` before reading them."""
    from backend.data import photos
    from backend.data.photos import api_football_ids

    out = {"initials": initials(name), "name": name, "as_of_label": day_label(as_of), "alt": f"Photo of {name}"}
    try:
        pid = int(player_id)
    except (TypeError, ValueError):
        return out | {"shown": False, "source": None, "reason": "none", "reason_text": _PHOTO_NONE["none"]}
    head = api_football_ids.headshot_for(pid)
    if head is not None:
        # the Wikimedia keys stay present as None, so a template that reads them unguarded does not fail
        return out | dict.fromkeys(_WIKIMEDIA_KEYS) | {
            "shown": True, "source": "api_football", "src": head.url, "src_small": head.url,
            "credit": api_football_ids.PHOTO_CREDIT,
        }
    ph = photos.photo_for(pid, as_of)
    if ph is None:
        why = photos.why_none(pid)
        return out | {"shown": False, "source": None, "reason": why,
                      "reason_text": _PHOTO_NONE.get(why, _PHOTO_NONE["none"])}  # fmt: skip
    when_text = photo_when(ph, as_of)
    return out | {
        "shown": True,
        "source": "wikimedia",
        "credit": f"Photo: {_short(ph.author)}, {ph.licence}, Wikimedia Commons",
        "src": ph.thumb_url,
        "src_small": ph.thumb_url_small,
        "author": _short(ph.author),
        "author_full": ph.author,
        "licence": ph.licence,
        # public-domain files carry no licence URL: the Commons page names the exact public-domain template
        "licence_url": ph.licence_url or ph.commons_page_url,
        "commons_url": ph.commons_page_url,
        "file": ph.file,
        "when": ph.when(as_of),
        "uploaded_only": ph.uploaded_only,  # the date is the upload time, not the date taken
        "when_text": when_text,
        "when_text_lc": when_text[0].lower() + when_text[1:],
    }


def rail_photos(hangers: list[dict], as_of: date) -> dict:
    """Photos for one rail, by player id, and the rail's credits: every shown Wikimedia photo's author, licence and
    date (`photo_credits`, Wikimedia only, as before), the players shown with an API-Football headshot
    (`photo_credits_api`, each credited "Photo: API-Football"), then the players without one and why."""
    by_id = {str(h["player_id"]): photo_view(h["player_id"], h.get("name") or "", as_of) for h in hangers}
    shown = [(h, by_id[str(h["player_id"])]) for h in hangers if by_id[str(h["player_id"])]["shown"]]
    missing = [(h, by_id[str(h["player_id"])]) for h in hangers if not by_id[str(h["player_id"])]["shown"]]

    def who(h: dict) -> str:
        return h.get("surname") or surname(h.get("name") or "")

    return {
        "photos": by_id,
        "photo_credits": [{"who": who(h), **ph} for h, ph in shown if ph["source"] == "wikimedia"],
        "photo_credits_api": [{"who": who(h), **ph} for h, ph in shown if ph["source"] == "api_football"],
        "photo_missing": [{"who": who(h), **ph} for h, ph in missing],
    }


def _cell_changed(c: dict, pick_id: Any) -> bool:
    """The solver's own flag (the selected set differs from the one at the Spec's weights); runs stored before
    the flag existed fall back to comparing the cell's top pick with the first pick."""
    ch = c.get("changed")
    return ch if isinstance(ch, bool) else c.get("top_pick_id") != pick_id


def verdict_view(spec: Spec, sol: dict) -> dict | None:
    """"Why X first": the reasons, each a difference between the pick and the runner-up as solved, and
    the close call read from the sensitivity grid (sign_one only)."""
    picks = sol.get("picks") or []
    if spec.problem_type != "sign_one" or not picks:
        return None
    a, b = picks[0], sol.get("runner_up")
    noun = pos_noun(a["sub_position"])
    out: dict[str, Any] = {"pick": a["surname"], "runner": None, "reasons": [], "extra": None, "close": None}
    if b:
        out["runner"] = b["surname"]
        B = b["surname"]
        if a["ev_eur"] > b["ev_eur"]:
            out["reasons"].append(f"worth {money(a['ev_eur'] - b['ev_eur'])} more in 2 years than {B}")
        if a["p_fit"] > b["p_fit"] + 0.005:
            out["reasons"].append(f"likelier to play regularly ({pct(a['p_fit'])} against {pct(b['p_fit'])})")
        if a["price_eur"] < b["price_eur"] - 1:
            out["reasons"].append(f"cheaper by {money(b['price_eur'] - a['price_eur'])}")
        if not out["reasons"]:
            out["reasons"].append(f"scores higher on the objective ({money(a['objective_contrib'])} against "
                                  f"{money(b['objective_contrib'])} for {B})")  # fmt: skip
        if b["p_beat_pool"] > a["p_beat_pool"] + 0.005:
            out["extra"] = (f"{B} is a little likelier to beat a typical {noun} "
                            f"({pct(b['p_beat_pool'])} against {pct(a['p_beat_pool'])}).")  # fmt: skip
    sens = sol.get("sensitivity") or []
    if sens:
        other = [c for c in sens if _cell_changed(c, a["player_id"])]
        out["sens_total"] = len(sens)
        out["sens_keep"] = len(sens) - len(other)
        if other:
            counts: dict[str, int] = {}
            ids: dict[str, Any] = {}
            for c in other:
                nm = c.get("top_pick_name") or "another player"
                counts[nm] = counts.get(nm, 0) + 1
                ids.setdefault(nm, c.get("top_pick_id"))
            top = max(counts.items(), key=lambda kv: kv[1])
            # one sentence for every place that states the count: the changed cells first (the figure the
            # explanation quotes), then how many of them go to the leading alternative
            lead = (f"The pick changes to {surname(top[0])} in {top[1]} of {len(sens)} tested weightings"
                    if top[1] == len(other) else
                    f"The pick changes in {len(other)} of {len(sens)} tested weightings, {top[1]} of them to {surname(top[0])}")  # fmt: skip
            out["close"] = {"n": top[1], "changed": len(other), "total": len(sens), "name": surname(top[0]), "full": top[0],
                            "pid": ids.get(top[0]), "lead": lead,
                            "split": ", ".join(f"{surname(k)} in {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))}  # fmt: skip
    return out


_BUDGET_RX = re.compile(
    r"^budget: (?P<name>.+?) scores EUR (?P<s1>[\d,]+) against EUR (?P<s2>[\d,]+) for (?P<pick>.+?) "
    r"but costs EUR (?P<cost>[\d,]+), EUR (?P<over>[\d,]+) over(?: the EUR (?P<avail>[\d,]+) available)?"
)


def budget_view(spec: Spec, sol: dict, pool_points: list[dict] | None) -> dict | None:
    """The budget rule: the picks' total price against the cap, and, when the budget decided the answer, the
    best player it kept out (named by the solver's deciding sentence and checked against the pool).

    The ghost's tick sits at the total the selection would cost with him in place of the pick he would replace:
    the budget plus the sentence's overspend. On sign_one that is his price; on squad_fill the solver measures
    the overspend against the money left for that pick's slot (the sentence's "available"), so the tick is
    placed on the same total scale as the bar. `replaces` names that pick, `noun` his position, and
    `sentence` is the solver's own wording, the figure's source."""
    picks = sol.get("picks") or []
    if not picks:
        return None
    budget = float(spec.constraints.budget_eur)
    used = sum(float(p["price_eur"]) for p in picks)
    ghost = None
    sentence = sol.get("deciding_constraint") or ""
    m = _BUDGET_RX.match(sentence)
    if m:
        name = m.group("name")
        row = next((pt for pt in pool_points or [] if pt.get("name") == name), None)
        if row is not None:
            over = float(m.group("over").replace(",", ""))
            pos = row.get("sub_position") or next((p["sub_position"] for p in picks if p["name"] == m.group("pick")), None)
            ghost = {"name": name, "surname": surname(name), "price": float(row["price_eur"]),
                     "score": float(m.group("s1").replace(",", "")), "pick_score": float(m.group("s2").replace(",", "")),
                     "over": over, "total_with": budget + over, "replaces": m.group("pick"),
                     "replaces_surname": surname(m.group("pick")), "noun": pos_noun(pos),
                     "available": float(m.group("avail").replace(",", "")) if m.group("avail") else None,
                     "sentence": sentence.split(". Higher-scoring", 1)[0] + "."}  # fmt: skip
    top = max([budget, used] + ([ghost["total_with"]] if ghost else [])) * 1.12
    return {
        "budget": budget, "used": used, "total": spec.problem_type == "squad_fill",
        "used_pct": min(100.0, used / top * 100), "cap_pct": budget / top * 100,
        "ghost": ghost, "ghost_pct": (ghost["total_with"] / top * 100) if ghost else None,
    }


def score_view(spec: Spec, sol: dict) -> dict | None:
    """The pick's objective term, split as backend/solver/milp.py `_coef` computes it:
    ev - price + lam * p_fit * price - kappa * downside, with downside = ev - value_lo (score.py). Shown as
    value minus fee at risk (price * (1 - lam * p_fit)) minus kappa * downside, only when the parts add up
    to the stored objective contribution (older runs and squad terms may not).

    With `spec.weights.price_left` on, `_coef` counts the value only for the chance he stays: `ev` here is
    (1 - p_left) * ev and `leaving` is p_left * ev, the value the chance of leaving takes off (downside still
    uses the full ev, as `_coef` does). That needs `p_left` on the stored pick; without it the split cannot be
    checked, so None. Off, `leaving` is None and the figures are as before."""
    picks = sol.get("picks") or []
    if not picks or picks[0].get("value_lo") is None:
        return None
    p = picks[0]
    lam, kappa = float(spec.weights.lam), float(spec.weights.kappa)
    full_ev, price, fit, lo = float(p["ev_eur"]), float(p["price_eur"]), float(p["p_fit"]), float(p["value_lo"])
    ev, leaving = full_ev, None
    if getattr(spec.weights, "price_left", False):
        p_left = _num(p.get("p_left"))
        if p_left is None:
            return None
        ev, leaving = (1.0 - p_left) * full_ev, p_left * full_ev
    fee_risk = price * (1 - lam * fit)
    down = kappa * (full_ev - lo)
    total = ev - fee_risk - down
    stored = float(p["objective_contrib"])
    ok = abs(total - stored) <= max(1000.0, abs(stored) * 0.005)
    # the same sum in plain parts: the gain the headline quotes (full value minus fee), the minutes bonus, and
    # what the risk charge and the chance of leaving take off; gain + minutes - downside - leaving == total
    return {"ok": ok, "total": stored, "ev": ev, "price": price, "fit": fit, "lo": lo, "lam": lam, "kappa": kappa,
            "fee_risk": fee_risk, "downside": down, "leaving": leaving, "full_ev": full_ev,
            "gain": full_ev - price, "minutes": lam * fit * price}  # fmt: skip


def pitch_view(position: str | None, name: str) -> dict | None:
    if position not in PITCH:
        return None
    (x, y, w, h), (tx, ty), takes = PITCH[position]
    others = [o for i, o in enumerate(XI) if i != takes]  # ten team-mates plus the pick: eleven
    ini = "".join(w[0] for w in str(name).split()[:2]).upper()
    return {"zone": (x, y, w, h), "tok": (tx, ty), "others": others, "initials": ini}


MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")  # fmt: skip
FULL_MATCH = 90
REF_MATCHES = 4  # the reference line: four full 90-minute matches, about a month of weekly league games


def minutes_view(pick: dict | None, *, as_of: date | None = None, data_version: str | None = None) -> dict | None:
    """"His last 12 months": the pick's minutes per calendar month over the window behind his `prev_minutes`
    (backend/api/minutes.py), laid out in a 340 x 156 viewBox. None, so the strip is hidden, unless the run has an
    as_of and a data version, the active snapshot is that version, the months add up exactly to the stored
    prev_minutes and he played at all. The page never shows a strip that disagrees with the sentence above it.
    The reference line (REF_MATCHES full matches) is drawn under the bars and named in a key, not on the plot."""
    from backend.api import minutes

    pid = _count((pick or {}).get("player_id"))
    stored = _count((pick or {}).get("prev_minutes"))
    if pid is None or stored is None or not as_of or not data_version:
        return None
    try:
        h = minutes.monthly_minutes(pid, as_of)
    except Exception:  # a missing or unreadable snapshot hides the strip, never the section
        import logging

        logging.getLogger(__name__).exception("minutes by month for %s as of %s", pid, as_of)
        return None
    if h.get("version") != data_version or h["total"] != stored or h["total"] <= 0:
        return None
    ms = h["months"]
    W, TOP, BASE = 340.0, 6.0, 126.0
    ref = REF_MATCHES * FULL_MATCH
    top_v = max(ref, max(mo["minutes"] for mo in ms))
    ph = BASE - TOP
    slot = W / len(ms)
    bw = round(slot * 0.6, 2)

    def label(mo: dict) -> str:
        return f"{_MONTHS[mo['month'] - 1]} {mo['year']}"

    def days(mo: dict) -> str:
        return f"{mo['first'].day} to {mo['last'].day} {_MONTHS[mo['month'] - 1]} {mo['year']}"

    def year_label(i: int, mo: dict) -> str | None:  # the first slot and every January; a December first slot
        if mo["month"] == 1 or (i == 0 and not (len(ms) > 1 and ms[1]["month"] == 1)):  # leaves it to the January
            return str(mo["year"])
        return None

    bars = []
    for i, mo in enumerate(ms):
        x = round(i * slot + (slot - bw) / 2, 2)
        bh = round(mo["minutes"] / top_v * ph, 2)
        games = f"{mo['apps']} appearance{'' if mo['apps'] == 1 else 's'}"
        title = (f"{label(mo)}{' (' + days(mo) + ')' if mo['part'] else ''}: "
                 f"{mo['minutes']:,} min{', ' + games if mo['apps'] else ', no recorded minutes'}")  # fmt: skip
        bars.append({"x": x, "w": bw, "cx": round(x + bw / 2, 2), "y": round(BASE - bh, 2), "h": bh,
                     "slot_y": TOP, "slot_h": ph, "minutes": mo["minutes"], "apps": mo["apps"], "part": mo["part"],
                     "ini": _MONTHS[mo["month"] - 1][0], "label": label(mo), "title": title,
                     "year_label": year_label(i, mo)})  # fmt: skip
    ref_y = round(BASE - ref / top_v * ph, 2)
    played = [mo for mo in ms if mo["minutes"] > 0]
    busy = max(ms, key=lambda mo: (mo["minutes"], mo["year"], mo["month"]))
    parts = [mo for mo in ms if mo["part"]]
    whole = [mo for mo in ms if not mo["part"]]
    # only the window's ends can be part months; say which, from the slots themselves
    ends = [w for w, mo in (("first", ms[0]), ("last", ms[-1])) if mo["part"]] if len(ms) > 1 else []
    span = f"The window runs {day_label(h['start'])} to {day_label(h['end'])}, {minutes.PREV_WINDOW_DAYS} days, so it touches {len(ms)} calendar months"
    if ends == ["first", "last"]:
        part_cap = "the dashed first and last months are part months"
        part_help = f"{span}; the first and last are part months, dashed ({days(ms[0])} and {days(ms[-1])})."
    elif ends:
        mo = ms[0] if ends == ["first"] else ms[-1]
        part_cap = f"the dashed {ends[0]} month is a part month"
        part_help = f"{span}; the {ends[0]} is a part month, dashed ({days(mo)})."
    else:
        part_cap = None
        part_help = f"{span}, all whole."
    aria = (f"Minutes per month, {day_label(h['start'])} to {day_label(h['end'])}: "
            + ", ".join(f"{label(mo)}{' (part month)' if mo['part'] else ''} {mo['minutes']:,}" for mo in ms)
            + f". Dashed line at {ref} minutes, {REF_MATCHES} full matches.")  # fmt: skip
    return {
        "w": W, "h": BASE + 34, "top": TOP, "base": BASE, "bars": bars, "total": h["total"],
        "part_ends": ends, "part_cap": part_cap, "part_help": part_help,
        "ref": {"minutes": ref, "y": ref_y, "matches": REF_MATCHES},
        "start": h["start"], "end": h["end"], "n": len(ms), "played": len(played),
        "played_whole": sum(1 for mo in whole if mo["minutes"] > 0), "n_whole": len(whole),
        "busiest": {"label": f"{MONTH_NAMES[busy['month'] - 1]} {busy['year']}", "minutes": busy["minutes"]},
        "parts": [days(mo) for mo in parts], "aria": aria, "player_id": pid, "version": h["version"],
    }  # fmt: skip


def settle_view(pick: dict, target_name: str | None, target_id: str | None, *, as_of: date | None = None,
                data_version: str | None = None) -> dict:
    """The league move and how past movers did. `rate` is the stored shrunk estimate over `n` movers
    (adaptation_rate, adaptation_n) with its 80% range. Given the run's as_of and data_version, and only when the
    active snapshot is that version, it adds the raw count `k` of n who became regulars (the dots light exactly
    those), the same estimate from every other source league and the latest movers on this route
    (backend/api/settle.py). Every extra part is None whenever it cannot be backed; the section then shows the
    estimate and its range alone."""
    from backend.api import settle

    rate, n = _num(pick.get("adaptation_rate")), pick.get("adaptation_n")
    league_id = pick.get("league_id")
    same = bool(target_id and league_id and target_id == league_id)
    out = {"from": pick.get("league_name") or league_short(league_id), "to": target_name or target_id, "same": same,
           "from_flag": flags.league_flag(league_id), "to_flag": flags.league_flag(target_id),
           "rate": rate, "n": int(n) if isinstance(n, (int, float)) and math.isfinite(n) else None, "dots": None, "each": 1,
           "lo": None, "hi": None, "k": None, "raw": None, "shifted": False, "compare": None, "examples": None}  # fmt: skip
    out["show"] = rate is not None and bool(out["n"])
    rng = settle.rate_range(rate, out["n"])
    if rng:
        out["lo"], out["hi"] = rng
    if out["show"] and as_of and target_id and data_version and not same:
        try:
            out |= _settle_history(settle, target_id, as_of, data_version, settle.source_key(league_id), rate, out["n"],
                                   out["from"] if league_id else None)  # fmt: skip
        except Exception:  # a missing or unreadable snapshot hides the extra parts, never the section
            import logging

            logging.getLogger(__name__).exception("settle history for %s as of %s", target_id, as_of)
    if out["k"] is not None:  # the dots are real players: one per mover, lit for the ones who became regulars
        n, k = out["n"], out["k"]
        out["raw"] = k / n
        out["shifted"] = round(out["raw"] * 100) != round(rate * 100)
        if n <= 150:
            out["dots"], out["on"] = [i < k for i in range(n)], k
        else:  # one dot per percent of the movers
            on = round(k / n * 100)
            out["dots"], out["on"], out["each"] = [i < on for i in range(100)], on, None
    return out


def _settle_history(settle, target_id: str, as_of: date, data_version: str, source: str, rate: float, n: int,
                    from_name: str | None = None) -> dict:
    """The raw count, comparison rows and named movers for `settle_view`. Empty unless the figures were read
    from the run's own data version and the recomputed estimate for his league matches the stored one, so the
    page never shows two different numbers, or two snapshots, for the same route."""
    h = settle.move_history(target_id, as_of)
    if h.get("version") != data_version:
        return {}
    mine = next((r for r in h["rows"] if r["source"] == source), None)
    if mine is None or mine["n"] != n or abs(mine["rate"] - rate) > 5e-4:
        return {}
    rows = [r for r in h["rows"] if r["n"] >= settle.COMPARE_MIN_N or r is mine]
    rows = sorted(rows, key=lambda r: (-r["rate"], -r["n"], r["source"]))
    shown = [{"source": r["source"], "n": r["n"], "k": r["k"], "rate": r["rate"], "pct": round(r["rate"] * 100, 1),
              "name": (from_name if r is mine and from_name else "Lower or uncovered leagues" if r["source"] == settle.NONE_LEAGUE
                       else league_short(r["source"]) or r["source"]),
              "flag": None if r["source"] == settle.NONE_LEAGUE else flags.league_flag(r["source"]),
              "his": r is mine, "few": r["n"] < settle.COMPARE_MIN_N} for r in rows]  # fmt: skip
    ranked = [r for r in shown if not r["few"]]
    rank = next((i + 1 for i, r in enumerate(ranked) if r["his"]), None)
    examples = [e | {"season_label": f"{e['season']}/{(e['season'] + 1) % 100:02d}"} for e in h["examples"].get(source, [])]
    suffix = "th" if rank and 10 <= rank % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get((rank or 0) % 10, "th")
    return {"k": mine["k"], "p0": h["p0"],
            "compare": {"rows": shown, "rank": rank, "rank_label": f"{rank}{suffix}" if rank else None, "of": len(ranked),
                        "p0": h["p0"], "n_all": h["n"], "min_n": settle.COMPARE_MIN_N},
            "examples": examples or None, "examples_n": n}  # fmt: skip


def scatter_view(points: list[dict] | None, budget: float) -> dict | None:
    """Price against value in 2 years, both on log scales, laid out in a 560 x 330 viewBox."""
    pts = [p for p in points or [] if (_num(p.get("price_eur")) or 0) > 0 and (_num(p.get("ev_eur")) or 0) > 0]
    if len(pts) < 2:
        return None
    W, H, L, R, T, B = 560, 330, 56, 18, 14, 42
    lx = math.log10
    xs, ys = [lx(p["price_eur"]) for p in pts], [lx(p["ev_eur"]) for p in pts]
    x0, x1 = math.floor(min(xs + [lx(budget)]) * 2) / 2, math.ceil(max(xs + [lx(budget)]) * 2) / 2
    y0, y1 = math.floor(min(ys) * 2) / 2, math.ceil(max(ys) * 2) / 2
    if x1 == x0:
        x1 += 0.5
    if y1 == y0:
        y1 += 0.5

    def X(v: float) -> float:
        return round(L + (lx(v) - x0) / (x1 - x0) * (W - L - R), 1)

    def Y(v: float) -> float:
        return round(H - B - (lx(v) - y0) / (y1 - y0) * (H - B - T), 1)

    def fmt(t: float) -> str:
        return f"{t / 1e6:g}M" if t >= 1e6 else f"{t / 1e3:g}k"

    steps = [m * 10**e for e in range(3, 10) for m in (1, 3)]
    xt = [{"x": X(t), "t": fmt(t)} for t in steps if x0 <= lx(t) <= x1]
    yt = [{"y": Y(t), "t": fmt(t)} for t in steps if y0 <= lx(t) <= y1]
    lo, hi = 10 ** max(x0, y0), 10 ** min(x1, y1)
    dots = []
    for p in pts:
        kind = "pk" if p.get("is_pick") else "ru" if p.get("is_runner_up") else ("over" if p["price_eur"] > budget else "pt")
        dots.append({"x": X(p["price_eur"]), "y": Y(p["ev_eur"]), "kind": kind, "name": p.get("name", ""),
                     "surname": surname(p.get("name", "")), "price": money(p["price_eur"]), "ev": money(p["ev_eur"])})  # fmt: skip
    # Labels for the pick and the runner-up: try the four sides of the dot (pick: right, left, below, above;
    # runner-up: left, right, above, below), then the two corners off the diagonal, and take the first whose box stays in the plot and covers no dot and
    # no label already placed. If every side collides, the side with the least overlap wins; if every side
    # leaves the plot, the side that pokes out least.
    rad = {"pk": 8.0, "ru": 7.0}
    placed: list[tuple[float, float, float, float]] = []

    def box(d: dict, side: str, w: float) -> tuple[dict, tuple[float, float, float, float]]:
        x, y, r = d["x"], d["y"], rad[d["kind"]]
        if side == "right":
            lab, bb = {"x": x + r + 4, "y": y + 4, "anchor": "start"}, (x + r + 4, y - 7, x + r + 4 + w, y + 7)
        elif side == "left":
            lab, bb = {"x": x - r - 4, "y": y + 4, "anchor": "end"}, (x - r - 4 - w, y - 7, x - r - 4, y + 7)
        elif side == "above":
            lab, bb = {"x": x, "y": y - r - 5, "anchor": "middle"}, (x - w / 2, y - r - 16, x + w / 2, y - r - 2)
        elif side == "below":
            lab, bb = {"x": x, "y": y + r + 14, "anchor": "middle"}, (x - w / 2, y + r + 2, x + w / 2, y + r + 16)
        elif side == "below-right":  # the pool runs up and to the right, so these two corners are usually empty
            lab, bb = {"x": x + r, "y": y + r + 12, "anchor": "start"}, (x + r, y + r, x + r + w, y + r + 14)
        else:  # above-left
            lab, bb = {"x": x - r, "y": y - r - 3, "anchor": "end"}, (x - r - w, y - r - 14, x - r, y - r)
        return lab, bb

    def overlap(bb: tuple[float, float, float, float], skip: dict) -> float:
        x0b, y0b, x1b, y1b = bb
        out = max(0, L - x0b) + max(0, x1b - (W - R)) + max(0, T - y0b) + max(0, y1b - (H - B))
        hit = 1e6 + 1e3 * out if out else 0.0  # any side inside the plot beats every side outside; then the least outside
        for o in dots:
            if o is skip:
                continue
            rr = rad.get(o["kind"], 4.5) + 1.5
            cx, cy = min(max(o["x"], x0b), x1b), min(max(o["y"], y0b), y1b)
            gap = math.hypot(o["x"] - cx, o["y"] - cy)
            if gap < rr:
                hit += rr - gap + 1
        for px0, py0, px1, py1 in placed:
            ix, iy = min(x1b, px1) - max(x0b, px0), min(y1b, py1) - max(y0b, py0)
            if ix > 0 and iy > 0:
                hit += ix * iy
        return hit

    order = {"pk": ("right", "left", "below", "above", "below-right", "above-left"),
             "ru": ("left", "right", "above", "below", "above-left", "below-right")}
    for d in sorted((d for d in dots if d["kind"] in rad), key=lambda d: d["kind"] != "pk"):
        w = 7.4 * len(d["surname"]) + 2  # 12 px bold, about 7.4 px a character
        best = None
        for side in order[d["kind"]]:
            lab, bb = box(d, side, w)
            cost = overlap(bb, d)
            if best is None or cost < best[0]:
                best = (cost, lab, bb)
            if cost == 0:
                break
        _, lab, bb = best
        placed.append(bb)
        d["label"] = {"x": round(lab["x"], 1), "y": round(lab["y"], 1), "anchor": lab["anchor"], "w": round(w, 1),
                      "box": tuple(round(v, 1) for v in bb)}  # fmt: skip
    dots.sort(key=lambda d: {"over": 0, "pt": 1, "ru": 2, "pk": 3}[d["kind"]])
    return {"w": W, "h": H, "l": L, "r": R, "t": T, "b": B, "xt": xt, "yt": yt, "dots": dots, "n": len(pts),
            "bud_x": X(budget), "par": (X(lo), Y(lo), X(hi), Y(hi)) if hi > lo else None,
            "affordable": sum(1 for p in pts if p["price_eur"] <= budget)}  # fmt: skip


def sens_view(sol: dict, lam: float, kappa: float, squad: bool = False) -> dict | None:
    """The weight grid. A cell is kept ("k") when the solver's `changed` flag says the selected set is the same
    as at the Spec's weights; on sign_one a changed cell is "r" when the runner-up wins it, else "m". On
    squad_fill every changed cell is "m" (a different set; the cell names that set's top contributor).
    `changed` counts the solver's own flags, not a recount of top picks."""
    sens = sol.get("sensitivity") or []
    picks = sol.get("picks") or []
    if not sens or not picks:
        return None
    lams = sorted({float(c["lam"]) for c in sens})
    kaps = sorted({float(c["kappa"]) for c in sens})
    pick_id = picks[0]["player_id"]
    ru = sol.get("runner_up")
    ru_id = ru["player_id"] if ru else None
    cells = {(float(c["lam"]), float(c["kappa"])): c for c in sens}
    rows = []
    for lv in lams:
        row = []
        for kv in kaps:
            c = cells.get((lv, kv))
            if c is None:
                row.append(None)
                continue
            tid = c.get("top_pick_id")
            changed = _cell_changed(c, pick_id)
            cls = "k" if not changed else ("r" if tid == ru_id and not squad else "m")
            row.append({"lam": lv, "kappa": kv, "name": c.get("top_pick_name") or "", "surname": surname(c.get("top_pick_name") or ""),
                        "cls": cls, "changed": changed, "cur": abs(lv - lam) < 1e-9 and abs(kv - kappa) < 1e-9})  # fmt: skip
        rows.append({"lam": lv, "cells": row})
    return {"kappas": kaps, "rows": rows, "changed": sum(1 for c in sens if _cell_changed(c, pick_id)), "total": len(sens),
            "squad": squad}  # fmt: skip


# ---------------------------------------------------------------- Ask charts (on the face of the answer)
#
# "Best deals within your budget", "What more money buys" and "Our squad at this position". The geometry is
# laid out here in fixed viewBoxes, one wide (desktop) and one narrow (phone) per chart, swapped by CSS at
# 760 px like the working strip, so a label that fits the viewBox fits the screen. js/ask.js only reads the
# drawn positions and the tooltip strings below; it never computes a position or formats a figure.
# Every key comes from the run's stored view (build contract section 1); a run stored before a key existed
# gets None and the chart is not drawn.

def signed(v: Any) -> str:
    """+EUR 0.40M, −EUR 0.30M: a term of a sum, with a real minus sign."""
    f = _num(v)
    if f is None:
        return "n/a"
    return ("−" if f < 0 else "+") + money(abs(f))


def tick(v: float) -> str:
    """Axis label: 0, 500k, 2.5M, −1M."""
    if abs(v) < 1:
        return "0"
    a = abs(v)
    t = f"{a / 1e6:g}M" if a >= 1e6 else f"{a / 1e3:g}k"
    return ("−" if v < 0 else "") + t


def _tick1(v: float) -> str:
    """One decimal at most, for a label beside a dot: 1.2M, 850k, −0.3M."""
    a = abs(v)
    t = f"{round(a / 1e6, 1):g}M" if a >= 95e4 else f"{round(a / 1e3):g}k"
    return ("−" if v < 0 else "") + t


_STEPS = [m * 10**e for e in range(4, 10) for m in (1, 2, 2.5, 5)]


def _nice(span: float, n: int) -> float:
    return next((t for t in _STEPS if span / t <= n), _STEPS[-1])


def _segments(*parts: Any) -> list[dict]:
    """A lede as segments: plain strings, and ("b", text) for the one or two names set in bold."""
    out = []
    for p in parts:
        if isinstance(p, tuple):
            out.append({"t": p[1], "b": True})
        elif p:
            out.append({"t": p, "b": False})
    return out


DEAL_SIZES = {"w": (1120, 400, 76), "m": (680, 340, 64), "n": (340, 300, 48)}  # viewBox width, height, over-budget strip width
POS_ABBR = {
    "Goalkeeper": "GK", "Centre-Back": "CB", "Left-Back": "LB", "Right-Back": "RB", "Defensive Midfield": "DM",
    "Central Midfield": "CM", "Attacking Midfield": "AM", "Left Midfield": "LM", "Right Midfield": "RM",
    "Left Winger": "LW", "Right Winger": "RW", "Second Striker": "SS", "Centre-Forward": "CF",
}  # fmt: skip


def _label_place(lab: list[dict], dots: list[dict], box: tuple[float, float, float, float], cw: float = 6.9) -> list[dict]:
    """Place a "Surname 1.2M" label beside each of `lab` (the pick first). Hard rules: inside the plot, clear of
    the marked dots and of labels already placed. Among the offsets that pass, the one covering the fewest plain
    dots wins (the text has a halo, so a dot under it stays readable); if none passes, the label is pinned to the
    top edge with a leader line."""
    x0, y0, x1, y1 = box
    placed, out = [], []
    keyd = [d for d in dots if d["c"] in ("pk", "ru")]
    for d in lab:
        w, h = len(d["text"]) * cw + 6, 15.0
        best, best_cost = None, None
        for n, (ox, oy) in enumerate(((10, -8), (-w - 10, -8), (-w / 2, -16), (10, -18), (-w - 10, -18), (-w / 2, 22), (12, 14),
                                      (-w - 12, 14), (-w / 2, -32), (14, -34), (-w - 14, -34))):  # fmt: skip
            bx, by = d["x"] + ox, d["y"] + oy - h + 4
            bb = (bx, by, bx + w, by + h)
            if bb[0] < x0 or bb[2] > x1 or bb[1] < y0 - 2 or bb[3] > y1:
                continue
            def covers(o: dict, pad: float) -> bool:
                return o["x"] + pad > bb[0] and o["x"] - pad < bb[2] and o["y"] + pad > bb[1] and o["y"] - pad < bb[3]
            # its own dot needs only clearance; the other marked dot needs room, or the label reads as his
            if any(covers(o, o["r"] + (1 if o is d else 14)) for o in keyd) or any(p[0] < bb[2] and p[2] > bb[0] and p[1] < bb[3] and p[3] > bb[1] for p in placed):
                continue
            cost = sum(1 for o in dots if o["c"] not in ("pk", "ru") and covers(o, 2)) + n * 0.3
            if best_cost is None or cost < best_cost:
                best, best_cost = bb, cost
        if best is None:
            fx = min(max(x0, d["x"] - w / 2), x1 - w)
            best = (fx, y0, fx + w, y0 + h)
        placed.append(best)
        ex, ey = min(max(d["x"], best[0]), best[2]), (best[1] if d["y"] < best[1] else best[3])
        lead = (round(d["x"], 1), round(d["y"], 1), round(ex, 1), round(ey, 1)) if math.hypot(ex - d["x"], ey - d["y"]) > 14 else None
        out.append({"x": round(best[0] + 3, 1), "y": round(best[1] + h - 4, 1), "text": d["text"], "cls": d["c"], "lead": lead,
                    "box": tuple(round(v, 1) for v in best)})  # fmt: skip
    return out


def _deal_svg(pts: list[dict], budget: float, cap: float, size: str, show_all: bool, yr: tuple[float, float]) -> dict:
    """One layout of one deals panel: price (log) across, score up. `show_all` False cuts the axis just past
    the budget and stacks the over-budget players in a strip on the right; True widens the axis to them and
    shades the part past the budget."""
    W, H, strip_w = DEAL_SIZES[size]
    narrow = size == "n"
    over = sorted((p for p in pts if p["price"] > budget), key=lambda p: (p["price"], p["i"]))
    plot = pts if show_all else [p for p in pts if p["price"] <= budget]
    ml, mt, mb = 52, 26, 42
    mr = strip_w if (over and not show_all) else 16
    pw, ph = W - ml - mr, H - mt - mb
    prices = [p["price"] for p in plot] or [budget]
    lx0 = math.log10(min(prices) * 0.8)
    lx1 = math.log10(max(max(prices), budget) * 1.06 if show_all else budget * 1.06)
    y0, y1 = yr

    def X(v: float) -> float:
        return ml + (math.log10(v) - lx0) / (lx1 - lx0) * pw

    def Y(v: float) -> float:
        return mt + (1 - (min(max(v, y0), y1) - y0) / (y1 - y0)) * ph

    dots: list[dict] = []
    groups: dict[float, list[dict]] = {}
    for p in plot:
        groups.setdefault(p["price"], []).append(p)
    for g in groups.values():
        g = sorted(g, key=lambda p: p["score"])
        sp = min(3.4, 20 / len(g))
        for k, p in enumerate(g):
            off = 0 if p["kind"] in ("pk", "ru") or len(g) == 1 else (1 if k % 2 else -1) * math.ceil(k / 2) * sp
            far = cap < budget and cap < p["price"] <= budget
            cls = p["kind"] if p["kind"] in ("pk", "ru") else "pt" + (" off" if p["price"] > budget else "") + (" far" if far else "")
            dots.append({"i": p["i"], "pid": p["pid"], "x": X(p["price"]) + off, "y": Y(p["score"]), "c": cls,
                         "g": bool(p.get("gain")),
                         "r": 6.5 if p["kind"] == "pk" else 5.5 if p["kind"] == "ru" else 3.0, "text": p["label"]})  # fmt: skip
    strip = None
    if over and not show_all:
        sx, sw = ml + pw + 12, mr - 16
        strip = {"x": round(sx, 1), "w": round(sw, 1), "n": len(over), "cx": round(sx + sw / 2, 1)}
        for k, p in enumerate(over):
            dots.append({"i": p["i"], "pid": p["pid"], "x": sx + 6 + (k * 7.3) % max(sw - 12, 1), "y": Y(p["score"]),
                         "c": "pt off strip", "g": bool(p.get("gain")), "r": 2.2, "text": p["label"]})  # fmt: skip
    yt = []
    step = _nice(y1 - y0, 4 if narrow else 6)
    t = math.ceil(y0 / step) * step
    while t <= y1:
        yt.append({"y": round(Y(t), 1), "t": tick(t)})
        t += step
    xt, last = [], -1e9
    for v in (1e5, 2e5, 5e5, 1e6, 2e6, 5e6, 1e7, 2e7, 5e7, 1e8, 2e8):
        lv = math.log10(v)
        if lv < lx0 or lv > lx1 or (narrow and str(int(v))[0] == "2"):
            continue
        xx = X(v)
        if xx - last < 40:
            continue
        last = xx
        xt.append({"x": round(xx, 1), "t": tick(v)})
    bx = X(budget)
    band = None
    if cap < budget:
        cx = X(max(cap, 10**lx0))
        band = {"x": round(cx, 1), "w": round(bx - cx, 1)}
    key = sorted((d for d in dots if d["c"] in ("pk", "ru")), key=lambda d: d["c"] != "pk")
    labels = _label_place(key, dots, (ml, mt, ml + pw, mt + ph))
    order = {"pt off strip": 0}
    dots.sort(key=lambda d: (order.get(d["c"], 1), {"ru": 2, "pk": 3}.get(d["c"], 1)))
    for d in dots:
        d["x"], d["y"] = round(d["x"], 1), round(d["y"], 1)
        d.pop("text", None)
    return {"w": W, "h": H, "ml": ml, "mt": mt, "pw": round(pw, 1), "ph": ph, "yt": yt, "xt": xt,
            "zero": round(Y(0), 1) if y0 < 0 < y1 else None, "bud_x": round(bx, 1), "band": band,
            "beyond": {"x": round(bx, 1), "w": round(ml + pw - bx, 1)} if show_all and ml + pw - bx > 1 else None,
            "strip": strip, "dots": dots, "labels": labels, "bud_t": f"Budget {tick(budget)}", "cap_t": f"{tick(cap)} left"}  # fmt: skip


def deals_view(spec: Spec, sol: dict, pool_points: list[dict] | None) -> dict | None:
    """"Best deals within your budget": every pool player's score (the solver's own coefficient, stored as
    `score_eur`) against his price. sign_one: one panel. squad_fill: one panel per picked position, where the
    money a pick can spend is the budget minus the other picks' prices; the band between that and the budget
    is shaded. None when a point lacks score_eur (runs stored before the key) or nothing was picked."""
    picks = sol.get("picks") or []
    pts_all = [p for p in pool_points or [] if (_num(p.get("price_eur")) or 0) > 0]
    if not picks or len(pts_all) < 2 or any(_num(p.get("score_eur")) is None for p in pts_all):
        return None
    budget = float(spec.constraints.budget_eur)
    as_of = spec.as_of.isoformat() if hasattr(spec.as_of, "isoformat") else str(spec.as_of)
    squad = spec.problem_type == "squad_fill"
    ru_sol = sol.get("runner_up")
    pick_ids = {p["player_id"] for p in picks}
    panels = []
    seen_pos: list[str] = []
    for pick in picks if squad else picks[:1]:
        pos = pick["sub_position"]
        if pos in seen_pos:
            continue
        seen_pos.append(pos)
        others = [p for p in picks if p["player_id"] != pick["player_id"]]
        cap = budget - sum(float(p["price_eur"]) for p in others) if squad else budget
        rows = [p for p in pts_all if p.get("sub_position") == pos] if squad else pts_all
        if len(rows) < 2:
            continue
        here = [p for p in rows if p["player_id"] == pick["player_id"]]
        if not here:
            continue
        if squad:
            nxt = sorted((p for p in rows if p["player_id"] not in pick_ids and float(p["price_eur"]) <= cap),
                         key=lambda p: -float(p["score_eur"]))  # fmt: skip
            ru_id = nxt[0]["player_id"] if nxt else None
        else:
            ru_id = ru_sol["player_id"] if ru_sol else None
        afford = sorted((p for p in rows if float(p["price_eur"]) <= cap), key=lambda p: (-float(p["score_eur"]), p["player_id"]))
        rank = {p["player_id"]: k + 1 for k, p in enumerate(afford)}
        pts, tips = [], []
        for i, p in enumerate(rows):
            price, score = float(p["price_eur"]), float(p["score_eur"])
            kind = "pk" if p["player_id"] == pick["player_id"] else "ru" if p["player_id"] == ru_id else "pt"
            ev = _num(p.get("ev_eur"))
            pts.append({"i": i, "pid": p["player_id"], "price": price, "score": score, "kind": kind,
                        "gain": ev is not None and ev > price,
                        "label": f"{surname(p.get('name', ''))} {_tick1(score)}"})  # fmt: skip
            if price > budget:
                note = f"Over the budget by {money(price - budget)}."
            elif price > cap:
                note = f"Within the budget, but more than the {money(cap)} left after {_and([surname(o['name']) for o in others])}."
            else:
                note = f"Rank {rank[p['player_id']]} of {len(afford)} you can afford" + (" here." if squad else ".")
            if kind == "pk":
                note = "The pick. " + note
            elif kind == "ru":
                note = ("The runner-up. " if not squad else "Next best within the money left. ") + note
            tips.append({"pid": p["player_id"], "name": p.get("name", ""), "head": f"{money(score)} score",
                         "sub": f"{pos}, price {money(price)}",
                         "rows": [["Value in 2 years", signed(p.get("ev_eur"))], ["Fee", signed(-price)],
                                  ["Minutes bonus", signed(p.get("fit_bonus_eur"))], ["Risk", signed(-(_num(p.get("risk_eur")) or 0))],
                                  ["Plays regularly", pct(p.get("p_fit"))]],
                         "note": note,
                         "src": f"score_eur stored with this run: the solver's own coefficient; models and data as of {as_of}"})  # fmt: skip
        def yrange(sel: list[dict]) -> tuple[float, float]:
            sc = [p["score"] for p in sel] or [0.0]
            smin, smax = min(0.0, min(sc)), max(0.0, max(sc))
            pad = (smax - smin) * 0.14 or 1e5
            return smin - pad * 0.6, smax + pad

        # The y range follows the drawn players; in the budget view an over-budget score outside it sits on the
        # strip's edge (its tooltip keeps the real figure).
        yr = {"in": yrange([p for p in pts if p["price"] <= budget]), "all": yrange(pts)}
        lay = {k: {s: _deal_svg(pts, budget, cap, s, k == "all", yr[k]) for s in DEAL_SIZES} for k in ("in", "all")}
        pk_pt = next(p for p in pts if p["kind"] == "pk")
        ru_pt = next((p for p in pts if p["kind"] == "ru"), None)
        plural = pos_noun(pos, True)
        top = afford[0] if afford else None
        above = sum(1 for p in afford if float(p["score_eur"]) > pk_pt["score"])
        ru_name = surname(next(p for p in rows if p["player_id"] == ru_id)["name"]) if ru_pt else None
        tail = [f" ({money(pk_pt['score'])}); next is ", ("b", ru_name), f" ({money(ru_pt['score'])})."] if ru_pt else [f" ({money(pk_pt['score'])})."]
        if squad:
            head = (f"With {_and([surname(o['name']) for o in others])} at {money(sum(float(o['price_eur']) for o in others))}, "
                    f"{money(cap)} is left for a {pos_noun(pos)}: ") if others else f"{money(cap)} for a {pos_noun(pos)}: "
            lede = _segments(head, ("b", pick["name"]),
                             " scores highest within it" if top and top["player_id"] == pick["player_id"] else " is the best that meets every rule",
                             *tail)  # fmt: skip
        else:
            lede = _segments(("b", pick["name"]),
                             f" has the highest score of the {len(afford):,} {plural} within {money(budget)}" if above == 0
                             else f" is the best score that meets every rule ({above} {'player' if above == 1 else 'players'} in budget "
                                  f"{'scores' if above == 1 else 'score'} higher but {'is' if above == 1 else 'are'} ruled out by another rule of the question)",
                             *tail)  # fmt: skip
        n_over = sum(1 for p in pts if p["price"] > budget)
        panels.append({"key": f"deals{len(panels)}", "position": pos, "plural": plural, "cap": cap,
                       "capped": cap < budget, "n": len(rows), "n_afford": len(afford), "n_over": n_over,
                       "layouts": lay, "tips": tips, "lede": lede,
                       "aria": f"{len(rows)} {plural}, price against score; {pick['name']} is the pick",
                       "top": [{"rank": k + 1, "pid": p["player_id"], "name": p.get("name", ""), "price": money(p["price_eur"]),
                                "score": money(p["score_eur"]), "kind": "pk" if p["player_id"] == pick["player_id"] else "ru" if p["player_id"] == ru_id else ""}
                               for k, p in enumerate(afford[:10])]})  # fmt: skip
    if not panels:
        return None
    return {"panels": panels, "squad": squad, "budget": budget, "n_over": sum(p["n_over"] for p in panels),
            "lam": float(spec.weights.lam), "kappa": float(spec.weights.kappa),
            "ru_label": "Next best" if squad else "Runner-up"}  # fmt: skip


CURVE_SIZES = {"w": (1120, 320), "m": (680, 280), "n": (340, 250)}


def curve_view(budget_curve: list[dict] | None, pool_points: list[dict] | None, as_of: str) -> dict | None:
    """"What more money buys": the stored re-solves of the same question at other budgets (only the budget
    changed), as a step line of the best total score. None when the run stored no curve."""
    pts = sorted((p for p in budget_curve or [] if _num(p.get("budget_eur")) and _num(p.get("objective_eur")) is not None),
                 key=lambda p: float(p["budget_eur"]))  # fmt: skip
    if len(pts) < 2:
        return None
    price = {pt.get("player_id"): _num(pt.get("price_eur")) for pt in pool_points or []}
    steps = []
    for i, p in enumerate(pts):
        picks = p.get("picks") or []
        key = tuple(sorted(str(q.get("player_id")) for q in picks))
        cost = [price.get(q.get("player_id")) for q in picks]
        steps.append({"budget": float(p["budget_eur"]), "obj": float(p["objective_eur"]), "asked": bool(p.get("asked")),
                      "names": _and([q.get("name", "") for q in picks]) if picks else "nobody",
                      "short": " + ".join(surname(q.get("name", "")) for q in picks) or "nobody",
                      "pid": picks[0].get("player_id") if picks else None,
                      "cost": sum(cost) if picks and all(c is not None for c in cost) else None,
                      "changed": i == 0 or key != steps[-1]["key"], "key": key})  # fmt: skip
    a = next((i for i, s in enumerate(steps) if s["asked"]), None)
    b0, b1 = steps[0]["budget"], steps[-1]["budget"]
    if b1 <= b0:
        return None
    objs = [s["obj"] for s in steps]
    y0, y1 = min(0.0, min(objs)), max(objs)
    y1 = y1 + (y1 - y0) * 0.12 if y1 > y0 else y0 + 1e5
    sizes = {}
    for sz, (W, H) in CURVE_SIZES.items():
        narrow = sz == "n"
        ml, mr, mt, mb = 58, 22, 30, 40
        pw, ph = W - ml - mr, H - mt - mb

        def X(v: float) -> float:
            return ml + (v - b0) / (b1 - b0) * pw

        def Y(v: float) -> float:
            return mt + (1 - (v - y0) / (y1 - y0)) * ph

        d = ""
        for i, s in enumerate(steps):
            nx = X(steps[i + 1]["budget"]) if i < len(steps) - 1 else X(s["budget"])
            d += f"{'L' if i else 'M'}{X(s['budget']):.1f} {Y(s['obj']):.1f} L{nx:.1f} {Y(s['obj']):.1f} "
        xt, last = [], -1e9
        for s in steps:
            xx = X(s["budget"])
            if xx - last < (46 if narrow else 40):
                continue
            last = xx
            xt.append({"x": round(xx, 1), "t": tick(s["budget"])})
        yt, step = [], _nice(y1 - y0, 4)
        t = math.ceil(y0 / step) * step
        while t <= y1:
            yt.append({"y": round(Y(t), 1), "t": tick(t)})
            t += step
        dots = [{"i": i, "pid": s["pid"], "x": round(X(s["budget"]), 1), "y": round(Y(s["obj"]), 1),
                 "c": "pk" if s["asked"] else "sp", "r": 6 if s["asked"] else 4} for i, s in enumerate(steps)]  # fmt: skip
        # Labels beside the points: the asked budget's pick first, then (wide and mid) each point where the pick
        # changes. A label must clear the step line, the budget line, the other points and the labels already
        # placed; it tries above, above to the right, above to the left, then below. A change label with no
        # clear spot is dropped (its point still has a tooltip); the asked one takes its first spot regardless.
        segs = []  # (x0, y0, x1, y1) pieces of the drawn step line, plus the budget line
        for i, s in enumerate(steps):
            nx = X(steps[i + 1]["budget"]) if i < len(steps) - 1 else X(s["budget"])
            segs.append((X(s["budget"]), Y(s["obj"]), nx, Y(s["obj"])))
            if i < len(steps) - 1:
                segs.append((nx, Y(s["obj"]), nx, Y(steps[i + 1]["obj"])))
        if a is not None:
            segs.append((X(steps[a]["budget"]), mt, X(steps[a]["budget"]), mt + ph))

        def hits(bb: tuple[float, float, float, float], skip: int) -> bool:
            for x0, sy0, x1, sy1 in segs:
                if min(x0, x1) - 1 <= bb[2] and max(x0, x1) + 1 >= bb[0] and min(sy0, sy1) - 1 <= bb[3] and max(sy0, sy1) + 1 >= bb[1]:
                    return True
            if any(o[0] < bb[2] and o[2] > bb[0] and o[1] < bb[3] and o[3] > bb[1] for o in boxes):
                return True
            return any(k != skip and dd["x"] + dd["r"] + 2 > bb[0] and dd["x"] - dd["r"] - 2 < bb[2] and dd["y"] + dd["r"] + 2 > bb[1]
                       and dd["y"] - dd["r"] - 2 < bb[3] for k, dd in enumerate(dots))  # fmt: skip

        want = ([a] if a is not None else []) + ([] if narrow else [i for i, s in enumerate(steps) if s["changed"] and i != a])
        labels, boxes = [], []
        for i in want:
            s = steps[i]
            txt = s["short"] + (f" {_tick1(s['obj'])}" if i == a else "")
            if narrow and len(s["key"]) > 1:  # two surnames do not fit beside a point on a phone; the cards below name them
                txt = _tick1(s["obj"])
            w = len(txt) * (7.4 if i == a else 7.0) + 4
            x, py = X(s["budget"]), Y(s["obj"])
            spots = []
            for dy, mode in ((-12, "mid"), (-12, "right"), (-12, "left"), (22, "mid"), (22, "right"), (-28, "right")):
                lx = x - w / 2 if mode == "mid" else x + 8 if mode == "right" else x - 8 - w
                lx = min(max(lx, ml), W - mr - w)
                bb = (lx, py + dy - 12, lx + w, py + dy + 3)
                if bb[1] < 2:
                    continue
                spots.append(bb)
            pick = next((bb for bb in spots if not hits(bb, i)), None)
            if pick is None:
                if i != a or not spots:
                    continue
                pick = spots[0]
            boxes.append(pick)
            labels.append({"x": round(pick[0] + 2, 1), "y": round(pick[3] - 3, 1), "anchor": "start", "text": txt, "cur": i == a})
        sizes[sz] = {"w": W, "h": H, "ml": ml, "mt": mt, "pw": pw, "ph": ph, "path": d.strip(), "xt": xt, "yt": yt,
                     "dots": dots, "labels": labels, "bud_x": round(X(steps[a]["budget"]), 1) if a is not None else None,
                     "zero": round(Y(0), 1) if y0 < 0 < y1 else None}  # fmt: skip
    tips = []
    for i, s in enumerate(steps):
        rows = []
        if s["cost"] is not None:
            rows += [["Price" if len(s["key"]) == 1 else "Total price", money(s["cost"])], ["Money left", money(s["budget"] - s["cost"])]]
        if i:
            rows.append([f"Change from {money(steps[i - 1]['budget'])}", signed(s["obj"] - steps[i - 1]["obj"])])
        tips.append({"pid": s["pid"], "name": s["names"], "head": f"{money(s['obj'])} best score",
                     "sub": f"At {money(s['budget'])}: {s['names']}", "rows": rows,
                     "note": "Your budget: this is the answer above." if s["asked"] else ("Same pick as the step before." if not s["changed"] else ""),
                     "src": f"Re-solve of this question at {money(s['budget'])}, only the budget changed (tool call budget_curve; as of {as_of})"})  # fmt: skip
    lede = []
    if a is not None:
        sa = steps[a]
        j = next((k for k in range(a + 1, len(steps)) if steps[k]["changed"]), None)
        if j is not None:
            sj = steps[j]
            lede = _segments(f"Another {money(sj['budget'] - sa['budget'])} ({money(sj['budget'])} in all) buys ", ("b", sj["names"]),
                             f", scored {money(sj['obj'] - sa['obj'])} higher.",
                             f" Past that, {money(b1 - sj['budget'])} more adds {money(steps[-1]['obj'] - sj['obj'])}." if j < len(steps) - 1 else "")  # fmt: skip
        else:
            more = steps[-1]["obj"] - sa["obj"]
            lede = _segments(f"Up to {money(b1)}, more money buys the same answer, ", ("b", sa["names"]),
                             f", and adds {money(more)} to the score." if more > 1 else ".")  # fmt: skip
        k = next((k for k in range(a - 1, -1, -1) if steps[k + 1]["changed"]), None)
        if k is not None:
            lede += _segments(f" At {money(steps[k]['budget'])} the best is ", ("b", steps[k]["names"]), f", {money(sa['obj'] - steps[k]['obj'])} lower.")
    # Budgets at which nothing can be signed come back with objective_eur null and no picks: they are not drawn,
    # but the page says where the line starts.
    empty = [float(p["budget_eur"]) for p in budget_curve or [] if _num(p.get("budget_eur")) and _num(p.get("objective_eur")) is None]
    nobody = money(max(e for e in empty if e < b0)) if any(e < b0 for e in empty) else None
    return {"sizes": sizes, "tips": tips, "n": len(steps), "lede": lede, "asked": a, "lo": b0, "hi": b1, "nobody": nobody,
            "steps": [{"budget": money(s["budget"]), "names": s["short"] if s["changed"] else "same " + ("pick" if len(s["key"]) < 2 else "picks"), "full": s["names"],
                       "changed": s["changed"], "score": money(s["obj"]), "asked": s["asked"], "pid": s["pid"], "i": i,
                       "eur": s["budget"]} for i, s in enumerate(steps)]}  # fmt: skip


def squad_view(squad_fit: dict | None, sol: dict) -> dict | None:
    """"Our squad at this position": the signing and the club's own players at his position with their share
    of league minutes, the registration list with the solver's departure, and that departure's figures.
    Only when the make-room rule fired (the run stored squad_fit)."""
    if not isinstance(squad_fit, dict) or not squad_fit.get("rows"):
        return None
    sf = squad_fit
    pos = sf.get("position")
    picks = {p["player_id"]: p for p in sol.get("picks") or []}
    rows = []
    for r in sf["rows"]:
        share = _num(r.get("minutes_share"))
        rows.append({"pid": r.get("player_id"), "name": r.get("name", ""), "age": int(math.floor(r["age"])) if _num(r.get("age")) is not None else None,
                     "share": share, "w": round((share or 0) * 100, 1), "status": r.get("status")})  # fmt: skip
    rows.sort(key=lambda r: (r["status"] != "signing", -(r["share"] or 0)))
    cells = []
    for c in sf.get("cells") or []:
        cells.append({"pid": c.get("player_id"), "name": c.get("name") or "", "sur": surname(c.get("name") or ""),
                      "pos": POS_ABBR.get(c.get("pos") or "", (c.get("pos") or "")[:2].upper()),
                      "age": int(math.floor(c["age"])) if _num(c.get("age")) is not None else None,
                      "status": c.get("status") or ("empty" if not c.get("name") and c.get("player_id") is None else "holding"),
                      "mode": "loaned" if c.get("mode") == "loan" else "sold"})  # fmt: skip
    def norm(raw: dict) -> dict:  # A's stored names first, the contract's names as a fallback
        def pick(*keys: str) -> Any:
            return next((raw[k] for k in keys if raw.get(k) is not None), None)

        age = _num(pick("age", "age_years"))
        return {"name": raw.get("name") or "", "sur": surname(raw.get("name") or ""), "player_id": raw.get("player_id"),
                "mode": "loaned" if raw.get("mode") == "loan" else "sold", "age": int(math.floor(age)) if age is not None else None,
                "position": pick("sub_position", "position"), "price": _num(pick("price_eur")),
                "ev": _num(pick("ev_eur", "expected_value_24m_eur")), "share": _num(pick("minutes_share", "league_minutes_share")),
                "obj": _num(pick("objective_contrib", "objective_contribution_eur"))}  # fmt: skip

    raws = [d for d in sf.get("departures") or [] if isinstance(d, dict)] or ([sf["departure"]] if isinstance(sf.get("departure"), dict) else [])
    deps = [norm(d) for d in raws]
    dep = deps[0] if deps else {}
    sig = next((r for r in rows if r["status"] == "signing"), None)
    pk = picks.get(sig["pid"]) if sig else None
    mode = dep.get("mode", "sold")
    lede = []
    if sig and dep:
        lede = _segments(("b", sig["name"]),
                         " (" + ", ".join(x for x in [str(sig["age"]) if sig["age"] is not None else "", (pk or {}).get("club_name") or "",
                                                       money(pk["price_eur"]) if pk else ""] if x) + f") joins at {pos_noun(pos)}. ",
                         ("b", _and([d["name"] for d in deps])),
                         (" (" + ", ".join(x for x in [str(dep["age"]) if dep["age"] is not None else "", pos_noun(dep["position"]) if dep["position"] else "",
                                                        f"{pct(dep['share'])} of league minutes" if dep["share"] is not None else ""] if x) +
                          f") is {mode} to make room: no place on the list was free, and the solver chose him as the departure that keeps the best total score."
                          if len(deps) == 1 else " leave to make room: no place on the list was free, and the solver chose them as the departures that keep the best total score."))  # fmt: skip
    return {"position": pos, "plural": pos_noun(pos, True), "as_of": sf.get("as_of"), "rows": rows, "cells": cells,
            "places": sf.get("places"), "held": sf.get("held"), "mode": mode, "lede": lede,
            "filial": [r for r in rows if r["status"] == "filial"],
            "dep": dep or None, "deps": deps,
            "minutes_source": sf.get("minutes_source") or f"appearances in the 365 days before {sf.get('as_of')}"}  # fmt: skip


CLARIFY_SLOT = {"league": "Your league", "budget": "Budget", "position": "Position", "squad_places": "Squad places free",
                "non_eu_places": "Non-EU places free", "club": "Your club", "style_reference": "Plays like"}  # fmt: skip
CLARIFY_WHY = {
    "league": "Each player is scored for a move into your league, so the agent needs it before it can compare anyone.",
    "budget": "The budget decides who is affordable, so the agent needs it before it can solve.",
    "position": "The pool is built one position at a time, so the agent needs the position first.",
    "squad_places": "The squad rule needs to know how many registration places are free.",
    "non_eu_places": "The non-EU rule needs to know how many non-EU places are free.",
    "club": "The squad rule reads your current squad, so the agent needs to know your club.",
    "style_reference": "Style is compared with one player's EA FC ratings, so the agent needs to know which player.",
}  # fmt: skip


def _trailing_id(value: Any) -> str | None:
    """"ES1" from the league quick answer "LaLiga (ES1)", else None."""
    m = re.search(r"\(([^()]+)\)\s*$", str(value))
    return m.group(1).strip() if m else None


def clarify_view(clarify: dict | None, spec: Spec) -> dict | None:
    """The clarification exchange: what was understood, the one missing slot, the question, and the quick
    answers the run stored (`repo.get_clarify`). None when the run stored none; the page then shows the plain
    question and a free-text answer."""
    if not isinstance(clarify, dict) or not clarify.get("question"):
        return None
    opts = [o for o in clarify.get("options") or [] if isinstance(o, dict) and o.get("value")]
    slot = clarify.get("slot") or ""
    if slot == "league":  # "LaLiga (ES1)": the flag of the league in the trailing brackets; the posted value is unchanged
        opts = [o | {"flag": flags.league_flag(_trailing_id(o["value"]))} for o in opts]
    first, answers = question_parts(spec.source_text or "")
    return {"slot": slot, "missing": CLARIFY_SLOT.get(slot, slot.replace("_", " ").capitalize() or "One detail"),
            "question": clarify["question"], "why": CLARIFY_WHY.get(slot), "options": opts[:8], "more": opts[8:],
            "understood": [u for u in clarify.get("understood") or [] if isinstance(u, dict) and u.get("label")],
            "answers": answers, "first": first,
            # every other gap the run found (`missing`, in the order they are asked); each gets its own question next
            "later": [CLARIFY_SLOT.get(g, str(g).replace("_", " ").capitalize()) for g in clarify.get("missing") or [] if g and g != slot]}  # fmt: skip


STEP_DETAIL = {"query_players": "{n} in the pool", "estimate_value": "{n} scored", "squad_as_of": "{n} players in the squad",
               "style_similarity": "{n} at or above " + str(STYLE_THRESHOLD),
               "budget_curve": "{n} budgets"}  # fmt: skip


def steps_view(calls: list[Any]) -> dict | None:
    """The finished run's steps, for the "Show the steps" panel under the summary line: the same stages the
    progress view ticked through (backend/api/progress.STAGES), rebuilt from the stored tool_calls rows, so a
    run opened later shows them too. Each: {key, label, state "done", ms, detail, source}. None without rows."""
    from backend.api.progress import STAGES

    by: dict[str, list[Any]] = {}
    for c in calls:
        by.setdefault(c.tool, []).append(c)
    out = []
    for key, label in STAGES:
        rows = by.get(key) or []
        if not rows:
            continue
        ids = [r.id for r in rows]
        n = rows[-1].row_count
        detail = (f"{len(rows)} {'player' if len(rows) == 1 else 'players'}" if key == "player_history"
                  else STEP_DETAIL[key].format(n=f"{n:,}") if key in STEP_DETAIL and n is not None else None)  # fmt: skip
        out.append({"key": key, "label": label, "state": "done", "ms": int(sum(r.duration_ms or 0 for r in rows)), "detail": detail,
                    "source": f"tool_calls row {ids[0]}" if len(ids) == 1 else f"tool_calls rows {min(ids)} to {max(ids)}"})  # fmt: skip
    if not out:
        return None
    return {"stages": out, "n": len(out), "total_ms": sum(s["ms"] for s in out)}


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def day_label(v: Any) -> str | None:
    """"25 Nov 2026" from an ISO date or datetime string, else None."""
    try:
        d = date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def _read_report(report_path: Path | None) -> dict | None:
    """reports/backtest.json as a dict, or None when absent, unreadable or not an object."""
    if report_path is None:
        return None
    try:
        raw = json.loads(Path(report_path).read_text())
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def record_view(report: dict | None, payload: dict, position: str | None, as_of: date | None = None,
                data_version: str | None = None) -> dict | None:  # fmt: skip
    """One record line for a position: the windows of reports/backtest.json whose outcomes were known on the
    run's `as_of` (`registry.known_windows`, the same filter and pooling the agent's backtest_spec used, so the
    line and the explanation quote one figure), with its denominators; else the run's own stored backtest_spec
    result. Never the report's headline: its years can resolve after a replayed decision date.

    The report is read only when it is on the run's `data_version` (backtest_spec refuses another snapshot).
    From the report: `n` questions, `valued` picks still in the data at +24 months (the beat rate's
    denominator), `left` = n - valued, `agent` and `actual` beat rates, `actual_valued`, `years` of the
    windows, `generated` and its `label` ("25 Nov 2026"), `data_version`, `source`, `from_report` True. From the
    stored run: `n`, `agent`, `actual`, `generated`, `label`, `data_version`, `source`, `from_report` False, and
    no denominators (runs before the tool stored them)."""
    if not position:
        return None
    base = {"position": position, "noun": pos_noun(position), "plural": pos_noun(position, True)}
    dv = (report.get("data_version") or _get(report, "report", "data_version")) if report is not None else None
    if report is not None and as_of is not None and (data_version is None or dv == data_version):
        try:
            row = registry.position_record(registry.known_windows(report, as_of), position)
        except (KeyError, TypeError, ValueError):  # the report's shape is the backtest's; never fail a page on it
            row = None
        agent, actual = _num(_get(row, "agent_beat_rate")), _num(_get(row, "actual_beat_rate"))
        n, valued = _count(_get(row, "questions")), _count(_get(row, "agent_valued"))
        if agent is not None and actual is not None and n and valued is not None and 0 < valued <= n:
            gen = _get(report, "report", "generated") or report.get("generated")
            return base | {
                "n": n, "valued": valued, "left": n - valued, "agent": agent, "actual": actual,
                "actual_valued": _count(_get(row, "actual_valued")) or None, "years": row["years"],
                "generated": gen, "label": day_label(gen), "from_report": True, "data_version": dv,
                "source": f"reports/backtest.json, sign_one {position} questions in the {row['years']} windows, "
                          f"outcomes known by {as_of.isoformat()}",
            }  # fmt: skip
    bt = payload.get("backtest") if isinstance(payload.get("backtest"), dict) else {}
    row = _get(bt, "positions", position)
    agent, actual, n = _num(_get(row, "agent_beat_rate")), _num(_get(row, "actual_beat_rate")), _count(_get(row, "questions"))
    if agent is None or actual is None or not n:
        return None
    return base | {"n": n, "valued": None, "left": None, "agent": agent, "actual": actual, "actual_valued": None,
                   "years": None, "generated": bt.get("generated"), "label": day_label(bt.get("generated")),
                   "from_report": False, "data_version": bt.get("data_version"),
                   "source": "backtest_spec tool, stored with this run"}  # fmt: skip


def _utc(s: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace(" ", "T"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def report_is_newer(report: dict | None, report_path: Path | None, payload: dict, run_created_at: Any) -> bool:
    """True when reports/backtest.json was written after this run's explanation, so the explanation's figures
    may differ from the record line. In order:
    1. the run stored a backtest (backtest_spec) on another data snapshot, or generated on an earlier date;
    2. the run was created on an earlier date than the report's `generated` date;
    3. same day: the report file was modified after the run was created (file mtime against `runs.created_at`,
       both UTC). `generated` is a date only, so this is the only way to see a same-day rewrite; it also fires
       when the file is copied or touched without a new backtest."""
    if report is None:
        return False
    gen = str(_get(report, "report", "generated") or report.get("generated") or "")[:10]
    dv = report.get("data_version") or _get(report, "report", "data_version")
    bt = payload.get("backtest") if isinstance(payload.get("backtest"), dict) else {}
    if bt.get("data_version") and dv and bt["data_version"] != dv:
        return True
    if bt.get("generated") and gen and str(bt["generated"])[:10] < gen:
        return True
    created = _utc(run_created_at)
    if created is None:
        return False
    if gen and created.date().isoformat() < gen:
        return True
    try:
        mtime = datetime.fromtimestamp(Path(report_path).stat().st_mtime, tz=timezone.utc) if report_path else None
    except OSError:
        mtime = None
    return bool(mtime and created < mtime)


def _cite_dict(c: Any) -> dict | None:
    if hasattr(c, "model_dump"):
        c = c.model_dump(mode="json")
    if isinstance(c, dict) and "table" in c and "key" in c:
        return {"table": c["table"], "key": c["key"], "as_of": str(c.get("as_of", ""))[:10], "data_version": c.get("data_version")}
    return None


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def fit_minutes(payload: dict) -> int | None:
    """The minutes behind "plays regularly": the run's stored fit threshold, else the orchestrator's constant."""
    stored = _count(_get(payload, "solution_json", "fit_threshold_minutes"))
    if stored is not None:
        return stored
    try:
        from backend.agent.orchestrator import FIT_THRESHOLD_MINUTES
    except Exception:
        return None
    return int(FIT_THRESHOLD_MINUTES)


def candidates_view(form: dict | None, spec: Spec, pool_n: int | None, in_reach: int | None, pool_label: str) -> str | None:
    """The Candidates row of "The problem, written down", in the chips' terms. The MILP has one x_i for every
    candidate at the requested positions (formulation.variables, the count before the solver's own filters);
    the chips count `pool_points`, the rows left after the age range and excluded players (orchestrator
    `_eligible`). Both counts are said, so 482 and 37 never read as a contradiction. None without a count."""
    m = re.search(r"each of (\d+) candidates", str((form or {}).get("variables") or ""))
    if not m:
        return None
    n_all = int(m.group(1))
    if n_all == 0 and pool_n:
        return None  # the formulation and the stored pool disagree; the plain variables line is safer
    c = spec.constraints
    rules = []
    if c.age_min is not None or c.age_max is not None:
        rules.append("the age rule")
    if c.exclude_player_ids:
        rules.append("the excluded players")
    head = f"{n_all:,} {pool_label} in the pool"
    if pool_n is None:
        return f"{head}; one binary x_i each"
    tail = f", {in_reach:,} of them affordable" if in_reach is not None and pool_n else ""
    if pool_n == n_all:
        return f"{head}{tail}; one binary x_i each"
    if not rules:  # the stored pool drops only rows without a price or a value, so say that, not a rule
        return (f"{head}; {pool_n:,} have a price and a value{tail}. One binary x_i for each of the {n_all:,}")
    verb = "leaves" if len(rules) == 1 else "leave"
    return (f"{head}; {_and(rules)} {verb} {pool_n:,}{tail}. One binary x_i for each of the {n_all:,}: "
            "the rules are constraint rows, not a smaller pool")


def ask_display(spec: Spec, sol: dict, pool_points: list[dict] | None, payload: dict, report_path: Path | None,
                *, target_league_name: str | None = None, run_created_at: Any = None,
                data_version: str | None = None) -> dict:  # fmt: skip
    """Display keys for the Dressing Room Ask page (frontend/CONTEXT.md, Ask display keys). Every position word
    follows the pick it describes: each rail carries its own noun, the pool is counted per position, and the
    record line is one line per picked position."""
    picks = sol.get("picks") or []
    pick = picks[0] if picks else None
    rigor = payload.get("rigor") if isinstance(payload.get("rigor"), dict) else {}
    srcs, seen = [], set()
    for c in [*(rigor.get("sources") or []), *[c for p in picks for c in p.get("citations") or []]]:
        d = _cite_dict(c)
        if d and (d["table"], d["key"]) not in seen:
            seen.add((d["table"], d["key"]))
            srcs.append(d)
    form = rigor.get("formulation") if isinstance(rigor.get("formulation"), dict) else None
    budget = float(spec.constraints.budget_eur)
    squad = spec.problem_type == "squad_fill"
    positions: list[str] = []
    for p in [*(x["sub_position"] for x in picks), *(s.position for s in spec.constraints.slots)]:
        if p and p not in positions:
            positions.append(p)
    pool_by_pos = []
    for p in [*positions, *sorted({pt.get("sub_position") for pt in pool_points or [] if pt.get("sub_position")} - set(positions))]:
        pts = [pt for pt in pool_points or [] if pt.get("sub_position") == p]
        if pts:
            pool_by_pos.append({"position": p, "noun": pos_noun(p), "plural": pos_noun(p, True), "n": len(pts),
                                "in_reach": sum(1 for pt in pts if (_num(pt.get("price_eur")) or 0) <= budget)})  # fmt: skip
    pool_label = _and([pos_noun(p, True) for p in positions]) if positions else "players"
    view = payload.get("view") if isinstance(payload.get("view"), dict) else {}
    report = _read_report(report_path)
    records = [r for r in (record_view(report, payload, p, spec.as_of, data_version) for p in (positions if squad else positions[:1])) if r]
    return {
        "rails": rails_view(spec, sol),
        "verdict": verdict_view(spec, sol),
        "budget_rule": budget_view(spec, sol, pool_points),
        "score": score_view(spec, sol),
        "pitch": pitch_view(pick["sub_position"], pick["name"]) if pick else None,
        "minutes_strip": minutes_view(pick, as_of=spec.as_of, data_version=data_version) if pick else None,
        "settle": settle_view(pick, league_short(spec.constraints.target_league), spec.constraints.target_league,
                              as_of=spec.as_of, data_version=data_version) if pick else None,
        "target_short": league_short(spec.constraints.target_league),
        "budget_from_profile": budget_from_profile(spec),
        "scatter": scatter_view(pool_points, budget),
        "deals": deals_view(spec, sol, pool_points),
        "money_curve": curve_view(view.get("budget_curve"), pool_points, spec.as_of.isoformat()),
        "squad_fit": squad_view(view.get("squad_fit"), sol),
        "sens": sens_view(sol, float(spec.weights.lam), float(spec.weights.kappa), squad=squad),
        "records": records,
        "record": records[0] if records else None,
        "record_stale": any(r["from_report"] for r in records) and report_is_newer(report, report_path, payload, run_created_at),
        "sources": srcs,
        "formulation": {k: v for k, v in (form or {}).items() if k != "lp_text"} or None,
        "candidates_text": candidates_view(form, spec, len(pool_points) if pool_points is not None else None,
                                           sum(1 for p in pool_points if (_num(p.get("price_eur")) or 0) <= budget) if pool_points is not None else None,
                                           pool_label),  # fmt: skip
        "pos_noun": "player" if squad or not positions else pos_noun(positions[0]),
        "pos_plural": pool_label,
        "pool_label": pool_label,
        "pool_noun": " or ".join(pos_noun(p) for p in positions) if positions else "player",
        "pool_by_position": pool_by_pos,
        "pool_n": len(pool_points) if pool_points else None,
        "pool_in_reach": sum(1 for p in pool_points or [] if (_num(p.get("price_eur")) or 0) <= budget) if pool_points else None,
        "fit_minutes": fit_minutes(payload),
        "source_run_id": payload.get("source_run_id"),
        "style": (payload.get("solution_json") or {}).get("style") if isinstance(payload.get("solution_json"), dict) else None,
    }


# ---------------------------------------------------------------- reveal


def check_reveal(con, run_id: int, sim_clock: date, today: date, *, simulated: bool) -> tuple[Spec, Solution]:
    """Raise RevealRefused unless the clock is in the past, the run has picks and the data covers the whole
    outcome window (to as_of + 820 days)."""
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
    # The whole outcome window must be in the data, not only as_of + 2 years (reveal_last_day).
    last_day = reveal_last_day(spec.as_of)
    data_end = registry.vocab().data_end
    if data_end < last_day:
        raise RevealRefused(
            f"The outcome window ends on {last_day.isoformat()}, after the snapshot's last valuation "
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


# POST /ask joins a clarification to the question with this marker before parsing; the queue reason splits on it.
CLARIFY_MARKER = "\n\nAnswer to your question:"


def millions(v: Any) -> str:
    """EUR 15.0M, EUR 850k: the money format of a proposal's reason."""
    f = _num(v)
    if f is None:
        return "n/a"
    return f"EUR {f / 1e6:.1f}M" if abs(f) >= 1e6 else f"EUR {f / 1e3:.0f}k"


def question_parts(text: str) -> tuple[str, list[str]]:
    """The original question and each clarification answer joined to it by POST /ask, whitespace collapsed."""
    first, *answers = (text or "").split(CLARIFY_MARKER)
    return " ".join(first.split()), [" ".join(a.split()) for a in answers if a.strip()]


def ask_lead(spec: Spec, query: str, source_run_id: int | None = None, overrides: Any = None) -> str:
    """The proposal reason's opening sentence: the original question, any clarification, the decision date, the
    budget, and for a re-solve the run it came from, its non-EU cap and any other rule the re-solve changed."""
    q, answers = question_parts(query)
    clar = "".join(f" (clarified: {a})" for a in answers)
    lead = f"Answer to \"{q}\"{clar} as of {spec.as_of.isoformat()}, budget {millions(spec.constraints.budget_eur)}."
    if source_run_id:
        cap = spec.constraints.max_non_eu
        rule = "no non-EU cap" if cap is None else f"at most {cap} non-EU player{'' if cap == 1 else 's'}"
        other = (resolve_change({k: v for k, v in overrides.items() if k != "max_non_eu"}, spec.constraints)
                 if isinstance(overrides, dict) else None)  # fmt: skip
        lead += f" Re-solved from R-{int(source_run_id):04d} with {rule}{f' (changed: {other})' if other else ''}."
    return lead


def ask_proposal_id(con, run_id: int) -> int | None:
    """The id of the draft an ask filed for this run (kind shortlist_to_club, source "ask"), if any."""
    for p in repo.list_proposals(con):
        if p.run_id == run_id and p.kind == ASK_KIND and isinstance(p.payload, dict) and p.payload.get("source") == "ask":
            return p.id
    return None


def queue_shortlist(con, run_id: int, query: str) -> int | None:
    """Queue the stored answer of `run_id` as a pending `shortlist_to_club` draft through the registry's
    `propose_action`, logged as the run's tool call. The payload comes from the shared builder
    (`backend/approvals/payload.py`), the same one the MCP server and the watch replay use.

    One ask draft per run: when this run already filed one, its id is returned and nothing new is written.
    Drafts from a watch or the MCP server do not count. None when the run has no optimal answer with picks."""
    found = stored_answer(con, run_id)
    if found is None:
        return None
    existing = ask_proposal_id(con, run_id)
    if existing is not None:
        return existing
    spec, srow = found[1], found[2]
    lead = ask_lead(spec, query or spec.source_text or "", srow.payload.get("source_run_id"), srow.payload.get("overrides"))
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
    picks = payload.get("picks") if isinstance(payload.get("picks"), list) else []
    names = [k.get("name") for k in picks if isinstance(k, dict) and k.get("name")]
    if not names and payload.get("player_name"):
        names = [payload["player_name"]]
    d["shirts"] = [surname(n) for n in names][:5]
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
        league = f"{v.get('league_name') or v.get('league_id')} ({v.get('league_id')})"
        if v.get("own_club_name"):
            return f"Club: {v['own_club_name']} (typed), {league}"
        return f"Club: {v['club_name']}, {league}" if v.get("club_name") else f"Club plays in {league}"
    if p.kind == repo.PROFILE_BUDGET and isinstance(v, int):
        return f"Default budget EUR {v / 1e6:.2f}M"
    if p.kind == repo.PROFILE_POSITIONS and isinstance(v, list):
        return f"Positions needed: {', '.join(map(str, v))}"
    if p.kind == repo.PROFILE_NON_EU:
        return f"Non-EU places left: {v}"
    if p.kind == repo.PROFILE_SQUAD_PLACES:
        return f"Free squad places: {v}"
    return f"{p.kind}: {json.dumps(v, default=str)}"


def budget_millions(eur: int | None) -> str:
    """A budget in euros as the millions the profile form takes: 3000000 -> "3", 2550000 -> "2.55"."""
    if not eur:
        return ""
    from decimal import Decimal

    return format((Decimal(eur) / 1_000_000).normalize(), "f")


def season_label(season: int) -> str:
    """Transfermarkt season number as people write it: 2023 -> "2023/24"."""
    return f"{season}/{str(season + 1)[-2:]}"


def club_groups(as_of: date) -> tuple[list[dict], int | None]:
    """Clubs for the "Your club" select, one group per covered league sorted by league name, and the season
    number they were read for (None when the snapshot could not be read)."""
    from backend.agent.memory import league_name
    from backend.api import clubs

    try:
        got = clubs.clubs_by_league(as_of)
    except Exception:
        return [], None
    groups = []
    for lid, v in got["leagues"].items():
        name = league_name(lid) or lid
        groups.append({"league_id": lid, "label": f"{name} ({lid})", "name": name, "season": v["season"],
                       "season_label": season_label(v["season"]), "clubs": v["clubs"]})  # fmt: skip
    groups.sort(key=lambda g: g["name"].casefold())
    return groups, got["season"]


_CREST_SKIP = {"FC", "CF", "AC", "SC", "BC", "AFC", "CD", "SD", "UD", "RC", "SV", "VFB", "VFL", "TSG", "FK", "SK", "AS",
               "OGC", "RCD", "CA", "DE", "DEL", "LA", "THE", "AND", "OF"}  # fmt: skip


def club_initials(name: str | None) -> str:
    """Two capital letters for a club's crest stand-in: "Real Betis Balompié" -> "RB", "1.FC Union Berlin" -> "UB",
    "AC Milan" -> "MI". Club form words (FC, CF, AC...) and numbers are skipped, unless the name has nothing else
    ("FC" -> "FC"). Two words or more give their first letters; a single word gives its first two letters. No crest
    images: the snapshot has no club-to-crest key (DESIGN.md, Country flag)."""
    words = [w for w in re.split(r"[^\w]+", name or "") if w and not w.isdigit()]
    use = [w for w in words if w.upper() not in _CREST_SKIP and not w[0].isdigit()] or words
    letters = "".join(w[0] for w in use[:2]) if len(use) > 1 else (use[0][:2] if use else "")
    return letters.upper() or (name or "?")[:2].upper()


def club_card(con) -> dict:
    """The sidebar's club card (base.html, every page), read from the stored preferences only (one SQLite query,
    no DuckDB): `set` (a profile exists), `name` (the club, a typed club's name, or None for a league alone),
    `typed`, `club_id`, `league_id`, `league_name`, `initials`, the defaults as stored: `non_eu`,
    `squad_places` (None when not set), `budget_eur` and `budget_m` ("" when not set); and `crest`, the club's
    API-Football crest `{"url", "credit"}` from the pinned id map (an in-memory read, no DuckDB), or None (no club
    chosen, a typed club, or a club the map does not hold)."""
    from backend.data.photos import api_football_ids

    prefs = repo.list_preferences(con)
    vals = {p.kind: p.value for p in prefs if p.kind in repo.PROFILE_DEFAULTS}
    profile = next((p.value for p in reversed(prefs) if p.kind == repo.CLUB_PROFILE and isinstance(p.value, dict)), None)
    prof = profile or {}
    name = prof.get("club_name") or prof.get("own_club_name")
    budget = vals.get(repo.PROFILE_BUDGET)
    crest = api_football_ids.crest_for(prof.get("club_id")) if prof.get("club_id") is not None else None
    return {
        "crest": {"url": crest.url, "credit": api_football_ids.CREST_CREDIT} if crest else None,
        "set": profile is not None,
        "name": name,
        "typed": bool(prof.get("own_club_name")) and prof.get("club_id") is None,
        "club_id": prof.get("club_id"),
        "league_id": prof.get("league_id"),
        "league_name": prof.get("league_name") or prof.get("league_id"),
        "initials": club_initials(name or prof.get("league_name")),
        "non_eu": vals.get(repo.PROFILE_NON_EU),
        "squad_places": vals.get(repo.PROFILE_SQUAD_PLACES),
        "budget_eur": budget if isinstance(budget, int) else None,
        "budget_m": budget_millions(budget if isinstance(budget, int) else None),
    }


def club_view(con, as_of: date | None = None, errors: dict | None = None, draft: dict | None = None) -> dict:
    """Club profile panel. With `as_of` (the decision date), also the clubs to choose from: `club_groups`,
    `club_season` (e.g. "2023/24"), and `club_listed` (the saved club is one of the options).
    The editable profile (frontend/CONTEXT.md, Queue, `club`): `own_club_name` (a typed club, display text),
    `budget_eur` and `budget_m` (the millions the form shows), `positions`, `position_options` (every
    sub-position), `non_eu`, `squad_places` (None when not set), `errors` (form kind -> plain-words message from a
    refused save) and `draft` (form kind -> the refused input, shown again so nothing typed is lost)."""
    from typing import get_args

    from backend.agent.spec import SubPosition

    prefs = repo.list_preferences(con)
    vals = {p.kind: p.value for p in prefs if p.kind in repo.PROFILE_DEFAULTS}
    profile = next((p.value for p in reversed(prefs) if p.kind == repo.CLUB_PROFILE and isinstance(p.value, dict)), None)
    try:
        labels = sorted(registry.vocab().league_labels.items())
    except Exception:
        labels = []
    groups, season = club_groups(as_of) if as_of is not None else ([], None)
    club_id = profile.get("club_id") if profile else None
    return {
        "line": repo.club_profile_line(con),
        "league_id": profile.get("league_id") if profile else None,
        "leagues": labels,
        "club_id": club_id,
        "club_name": profile.get("club_name") if profile else None,
        "club_groups": groups,
        "club_season": season_label(season) if season is not None else None,
        "club_listed": club_id is not None and any(cid == club_id for g in groups for cid, _ in g["clubs"]),
        "own_club_name": profile.get("own_club_name") if profile else None,
        "budget_eur": vals.get(repo.PROFILE_BUDGET),
        "budget_m": budget_millions(vals.get(repo.PROFILE_BUDGET)),
        "positions": list(vals.get(repo.PROFILE_POSITIONS) or []),
        "position_options": list(get_args(SubPosition)),
        "non_eu": vals.get(repo.PROFILE_NON_EU),
        "squad_places": vals.get(repo.PROFILE_SQUAD_PLACES),
        "errors": dict(errors or {}),
        "draft": dict(draft or {}),
        "preferences": [{"id": p.id, "kind": p.kind, "text": preference_text(p) + (
            " (not used: set a club from the list)" if p.kind == repo.PROFILE_SQUAD_PLACES and club_id is None else "")}
            for p in prefs],
    }


def match_memory_note(con, note: str) -> list[int]:
    """Active preference ids behind one `applied_from_memory` line (formats from backend/agent/memory.py)."""
    import re

    prefs = repo.list_preferences(con)
    # The profile defaults' lines end "from your club profile."; each matches only the default with the value the
    # line names, so the x on an older answer never clears a default changed since (the route then says 404).
    profile_lines = (
        (r"Budget EUR (\S+)M from", repo.PROFILE_BUDGET, lambda v: f"{v / 1e6:.2f}" if isinstance(v, int) else None),
        (r"Positions? (.+) from", repo.PROFILE_POSITIONS, lambda v: ", ".join(v) if isinstance(v, list) else None),
        (r"Non-EU places (\d+) from", repo.PROFILE_NON_EU, str),
        (r"Free squad places (\d+) from", repo.PROFILE_SQUAD_PLACES, str),
    )
    if note.endswith("from your club profile."):
        for head, kind, shown in profile_lines:
            if m := re.match(head, note):
                return [p.id for p in prefs if p.kind == kind and shown(p.value) == m.group(1)]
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


_MEM_LEAGUE = re.compile(r"^Our club plays in (.+?)(?: \((\S+)\))?\.?$")
_MEM_CLUB = re.compile(r"^Club (.+) \(club \d+\) from the club profile\.$")
_MEM_TARGET = re.compile(r"^Target league (\S+) \((.+)\) from the club profile\.$")
_MEM_EXCLUDED = re.compile(r'^Excluded (.+) \(player \d+\), (?:rejected in proposal (P-\d+)|excluded by a stated preference)(?:: "(.*)")?\.$')
_MEM_AGE = re.compile(r"^Maximum age (\d+) from a stated preference\.$")
_MEM_PROFILE = re.compile(r"^(Budget|Positions?|Non-EU places|Free squad places) (.+) from your club profile\.$")


def memory_items(notes: list[str] | None) -> list[dict]:
    """The "Remembered" list under an answer (partials/result.html): each `applied_from_memory` line in plain words.

    Each item: `label` (what the list shows), `note` (the verbatim line, which POST /preferences/remove matches;
    None when that route cannot remove it, so the list links to the club profile instead), `why` (a hover title or
    None). The club and its league lines become one "Your club" item; club items come first, then the profile
    defaults, then the rest in their stored order. Line formats: backend/agent/memory.py and repo.club_profile_line."""
    club = league = None
    first: list[dict] = []
    rest: list[dict] = []
    for note in notes or []:
        if m := _MEM_CLUB.match(note):
            club = m.group(1)
        elif m := _MEM_LEAGUE.match(note):
            league = league or m.group(1)
        elif m := _MEM_TARGET.match(note):
            league = m.group(2)
        elif m := _MEM_PROFILE.match(note):
            first.append({"label": f"{m.group(1)}: {m.group(2)}, from your club profile", "note": note, "why": None})
        elif m := _MEM_EXCLUDED.match(note):
            how = f"you rejected {m.group(2)}" if m.group(2) else "you asked"
            rest.append({"label": f"Leaving out {m.group(1)}: {how}", "note": note,
                         "why": f'Your reason: "{m.group(3)}"' if m.group(3) else None})
        elif m := _MEM_AGE.match(note):
            rest.append({"label": f"Age {m.group(1)} or younger: you asked", "note": note, "why": None})
        else:
            rest.append({"label": note.rstrip("."), "note": note, "why": None})
    head: list[dict] = []
    if club or league:
        label = f"Your club: {club} ({league})" if club and league else f"Your club: {club}" if club else f"Your league: {league}"
        head.append({"label": label, "note": None, "why": "From your club profile. Change it there."})
    return head + first + rest


# ---------------------------------------------------------------- Runs


_UNREAD = object()


def run_view(r: repo.RunRow, con=None, srow: Any = _UNREAD) -> dict:
    """One run row; with `con`, also `question`: the stored Spec's source text, the clarification answer
    shown after a colon, and `source_run_id` when the run re-solved another one. A follow-up run (no Spec, a
    `followups` row) reads "Follow-up on R-0007: <question>", with source_run_id the run it asked about.
    `srow`: the run's stored solution row when the caller has already read it (None for none), so it is not
    read twice."""
    d = asdict(r)
    d["question"] = None
    d["source_run_id"] = None
    if con is not None and not r.spec_id:
        try:
            f = repo.followup_for_run(con, r.id)
        except Exception:
            f = None
        if f is not None:
            d["question"] = f"Follow-up on R-{f.parent_run_id:04d}: {f.question}"
            d["source_run_id"] = f.parent_run_id
    if con is not None and r.spec_id:
        try:
            spec = repo.get_spec(con, r.spec_id)
        except Exception:
            spec = None
        if spec is not None and spec.source_text:
            text, _, answer = spec.source_text.partition("\n\nAnswer to your question:")
            q = " ".join(text.split())
            d["question"] = f"{q} (answered: {answer.strip()})" if answer.strip() else q
        try:
            if srow is _UNREAD:
                srow = repo.latest_solution_for_spec(con, r.spec_id)
            if srow is not None and isinstance(srow.payload, dict):
                d["source_run_id"] = srow.payload.get("source_run_id")
        except Exception:
            pass
    return d


TOOL_LABEL = {"parse_request": "Read the question", "query_players": "Find candidates", "estimate_value": "Estimate values",
              "solve_spec": "Solve", "player_history": "Player history", "backtest_spec": "Look up backtest",
              "propose_action": "File proposal", "explain": "Write explanation", "realised_outcome": "Reveal outcome", "resolve_run": "Re-solve",
              "followup": "Follow-up question", "followup_model": "Follow-up model call", "resolve_with": "Re-solve with changes",
              "compare_players": "Compare players", "why_not": "Why not", "budget_curve": "Budget curve",
              "backtest_evidence": "Backtest evidence", "style_similarity": "Style match", "squad_as_of": "Read the squad"}  # fmt: skip
LLM_TOOLS = ("parse_request", "explain", "followup_model")
_COST_BUCKET = {"parse_request": "parse", "explain": "explain", "followup_model": "followup"}


def trace_view(calls: list[dict]) -> dict:
    """The run trace: each tool call as a bar laid end to end by duration_ms, and the model cost split."""
    total = sum(int(c.get("duration_ms") or 0) for c in calls) or 1
    acc, bars = 0, []
    cost = {"parse": 0.0, "explain": 0.0, "followup": 0.0, "other": 0.0}
    for c in calls:
        ms = int(c.get("duration_ms") or 0)
        args = c.get("args") if isinstance(c.get("args"), dict) else {}
        bars.append({"tool": c["tool"], "label": TOOL_LABEL.get(c["tool"], c["tool"].replace("_", " ")), "ms": ms,
                     "start": acc / total * 100, "width": max(0.4, ms / total * 100), "llm": c["tool"] in LLM_TOOLS,
                     "rows": c.get("row_count"), "summary": c.get("result_summary")})  # fmt: skip
        acc += ms
        usd = _num(args.get("cost_usd"))
        if usd is not None:
            cost[_COST_BUCKET.get(c["tool"], "other")] += usd
    return {"bars": bars, "total_ms": acc, "cost": cost}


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


SWEEP_NAME = "sweep.json"


class _Malformed(ValueError):
    """A report file that exists but does not have the documented shape."""


def _count(v: Any) -> int | None:
    """A whole count, else None (a missing count reads as no figure)."""
    f = _num(v)
    return int(f) if f is not None else None


def _text(v: Any) -> str | None:
    return v if isinstance(v, str) else None


def _years(v: Any) -> list[int]:
    if v is None:
        return []
    if not isinstance(v, list) or any(_count(y) is None for y in v):
        raise _Malformed("years must be a list of years")
    return [_count(y) for y in v]


def _lam_kappa(v: Any, *, required: bool) -> dict:
    if not isinstance(v, dict) or _num(v.get("lam")) is None or _num(v.get("kappa")) is None:
        if required or v is not None:
            raise _Malformed("a weight setting must be {lam, kappa}")
        return {}
    return {"lam": _num(v["lam"]), "kappa": _num(v["kappa"])}


def _value_block(b: Any, keys: tuple[str, ...]) -> dict | None:
    """min_minutes or horizon_months: {chosen or default, rule or role, grid: [{value, ...}]}, or None when absent."""
    if b is None:
        return None
    if not isinstance(b, dict) or not isinstance(b.get("grid"), list) or not b["grid"]:
        raise _Malformed("a value block needs a non-empty grid")
    grid = []
    for g in b["grid"]:
        if not isinstance(g, dict) or _num(g.get("value")) is None:
            raise _Malformed("each grid row needs a numeric value")
        v = _num(g["value"])
        grid.append({"value": int(v) if v.is_integer() else v} | {k: _num(g.get(k)) for k in keys})
    out = {"grid": grid, "rule": _text(b.get("rule")) or "", "role": _text(b.get("role")) or ""}
    for k in ("chosen", "default"):
        if b.get(k) is not None:
            if _num(b[k]) is None:
                raise _Malformed(f"{k} must be a number")
            out[k] = _num(b[k])
    return out


def sweep_read(path: Path | None) -> tuple[dict | None, bool]:
    """reports/sweep.json (contract: build-contract Shared interface 2) coerced to the exact shape backtest.html
    reads, and whether the file exists but could not be used. Returns (None, False) when the file is absent and
    (None, True) when it is unreadable, malformed or partial (no weights grid, or a weight setting that is not
    {lam, kappa}); the page then shows the "Sweep next" state with a short note."""
    if path is None or not Path(path).exists():
        return None, False
    try:
        return _sweep(json.loads(Path(path).read_text())), False
    except (OSError, ValueError, TypeError, AttributeError, KeyError):  # _Malformed is a ValueError
        return None, True


def sweep_context(path: Path | None) -> dict | None:
    """The sweep keys, or None when the file is absent or unreadable (`sweep_read` says which)."""
    return sweep_read(path)[0]


def _sweep(raw: Any) -> dict:
    if not isinstance(raw, dict) or not isinstance(raw.get("weights"), dict):
        raise _Malformed("no weights block")
    w = raw["weights"]
    if not isinstance(w.get("grid"), list) or not w["grid"]:
        raise _Malformed("no weights grid")
    grid = []
    for g in w["grid"]:
        lk = _lam_kappa(g, required=True)
        grid.append(lk | {"tune_beat": _num(g.get("tune_beat")), "tune_n": _count(g.get("tune_n")),
                          "holdout_beat": _num(g.get("holdout_beat")), "holdout_n": _count(g.get("holdout_n")),
                          "tune_left": _count(g.get("tune_left")), "holdout_left": _count(g.get("holdout_left"))})  # fmt: skip
    chosen = _lam_kappa(w.get("chosen"), required=True)
    default = _lam_kappa(w.get("default"), required=False)
    adopted = _lam_kappa(w.get("adopted"), required=False)  # the setting in use; older files lack it, so chosen stands in
    lams = sorted({g["lam"] for g in grid})
    kaps = sorted({g["kappa"] for g in grid})
    cells = {(g["lam"], g["kappa"]): g for g in grid}
    vals = [g["tune_beat"] for g in grid if g["tune_beat"] is not None]
    lo, hi = (min(vals), max(vals)) if vals else (0.0, 1.0)

    def cell(lv: float, kv: float) -> dict | None:
        g = cells.get((lv, kv))
        if g is None:
            return None
        tb = g["tune_beat"]
        return g | {"shade": ((tb - lo) / (hi - lo)) if (tb is not None and hi > lo) else 0.5,
                    "chosen": chosen.get("lam") == lv and chosen.get("kappa") == kv,
                    "default": default.get("lam") == lv and default.get("kappa") == kv}  # fmt: skip

    gen = raw.get("generated")
    return {
        "generated": str(gen) if isinstance(gen, (str, int, float)) else None,
        "data_version": _text(raw.get("data_version")),
        "tune_years": _years(raw.get("tune_years")), "holdout_years": _years(raw.get("holdout_years")),
        "weights": {"default": default, "chosen": chosen, "in_use": adopted or chosen, "adopted_differs": bool(adopted) and adopted != chosen,
                    "rule": _text(w.get("rule")) or "",
                    "kappas": kaps, "rows": [{"lam": lv, "cells": [cell(lv, kv) for kv in kaps]} for lv in lams]},
        "min_minutes": _value_block(raw.get("min_minutes"), ("tune_beat", "tune_n", "pool_size_mean")),
        "horizon_months": _value_block(raw.get("horizon_months"), ("agent_beat", "actual_beat", "n")),
    }  # fmt: skip


def method_constants() -> dict:
    """The fixed numbers on the Backtest page when no sweep backs them, each read from the code that uses it
    and named by file and constant, so the page cites the code rather than repeating a figure."""
    from backend.agent.spec import Constraints, Weights

    return {
        "min_minutes": {"value": Constraints.model_fields["min_prev_minutes"].default,
                        "source": "backend/agent/spec.py, Constraints.min_prev_minutes default"},
        "horizon_months": {"value": rigor_horizon_months(),
                           "source": "backend/agent/rigor.py, GROWTH_HORIZON_MONTHS"},
        "weights": {"lam": Weights.model_fields["lam"].default, "kappa": Weights.model_fields["kappa"].default,
                    **({"theta": theta} if (theta := Weights.model_fields["theta"].default) > 0 else {}),
                    "source": "backend/agent/spec.py, Weights defaults"},
    }  # fmt: skip


def rigor_horizon_months() -> int:
    from backend.agent import rigor

    return int(rigor.GROWTH_HORIZON_MONTHS)


def _headline_extras(raw: dict) -> dict:
    """The Backtest page's bars and honest read: pooled headline beat rates per strategy, the question count,
    the verdict words against the real signings and Youngest, minutes shares, and the bootstrap settings."""
    h = _get(raw, "headline", "sign_one") or {}
    strategies = {k: _num(_get(h, k, "beat_rate")) for k in ("agent", "youngest", "actual", "random", "most_minutes", "max_mv")}
    comp = _get(raw, "panel", "comparison") or {}

    def vs(b: str) -> dict | None:
        cell = _get(comp, f"agent_vs_{b}", "beat_rate")
        if not isinstance(cell, dict) or not isinstance(cell.get("verdict"), str):
            return None
        return {"verdict": cell["verdict"].strip().lower(), "difference": _num(cell.get("difference")),
                "lo": _num(cell.get("lo")), "hi": _num(cell.get("hi"))}  # fmt: skip

    method = _get(raw, "report", "intervals_method") or {}
    return {
        "strategies": strategies if strategies.get("agent") is not None else None,
        "headline_n": _num(_get(h, "agent", "n")),
        "versus": {"actual": vs("actual"), "youngest": vs("youngest")},
        "minutes": {"agent": _num(_get(h, "agent", "minutes_share")), "youngest": _num(_get(h, "youngest", "minutes_share"))},
        "resamples": method.get("resamples"), "seed": method.get("seed"),
    }  # fmt: skip


def backtest_empty(sweep: dict | None = None, sweep_bad: bool = False, *, unreadable: bool) -> dict:
    """The Backtest keys with no report figures: the empty state, or with `unreadable` the "could not be read"
    note. Also the route's last resort when rendering a report's figures fails."""
    return {"available": False, "windows": [], "calibration": [], "coverage_80": None,
            "headline_years": HEADLINE_YEARS, "caveat": "", "generated": None,
            "verdicts": None, "beat_rates": None, "coverage": None, "sweep": sweep, "sweep_unreadable": sweep_bad,
            "report_unreadable": unreadable, "constants": method_constants(),
            "strategies": None, "headline_n": None, "versus": {"actual": None, "youngest": None},
            "minutes": {"agent": None, "youngest": None}, "resamples": None, "seed": None}  # fmt: skip


def backtest_context(path: Path, current_dv: str | None, sweep_path: Path | None = None) -> dict:
    """Adapt reports/backtest.json ("panel" plus report.generated and data_version) to backtest.html's keys.
    `sweep_path` defaults to reports/sweep.json next to the report.

    Never raises on a report's content: a missing report gives the empty state, and a report that exists but
    cannot be read or has the wrong shape gives the empty state with `report_unreadable` True. A malformed or
    partial sweep.json gives `sweep` None with `sweep_unreadable` True."""
    sweep, sweep_bad = sweep_read(sweep_path if sweep_path is not None else Path(path).parent / SWEEP_NAME)
    empty = backtest_empty(sweep, sweep_bad, unreadable=Path(path).exists())
    try:
        raw = json.loads(Path(path).read_text())
        panel = raw["panel"]
        if not panel.get("available", True):
            return empty | {"report_unreadable": False}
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
            "sweep": sweep,
            "sweep_unreadable": sweep_bad,
            "report_unreadable": False,
            "constants": empty["constants"],
        } | _headline_extras(raw)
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
