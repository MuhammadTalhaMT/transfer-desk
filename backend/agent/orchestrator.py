"""One request end to end: parse, validate, pool, score, solve, explain, rigor, store. A plain state machine.

`run_request` never raises an `Exception`, and no run is left "running". Every outcome is a stored run:
- ok: solved with a pick. infeasible: solved, and no selection meets every constraint (the Solution's binding
  constraints and deciding constraint say which rule to relax). Both store the solution as soon as the solver
  returns. Later steps (player histories, backtest lookup, rigor, explanation) degrade on failure: the part is
  left out, the reason goes into `RunResult.issues` and the stored payload, and the status stays ok (or
  infeasible) so the solver table is still shown. `SOLVED` holds both statuses.
- needs_clarification / unsupported: the Spec says what is missing or out of scope;
- error: the parse call failed (rejected key, API error, refusal, invalid output) or a step up to
  and including the solver failed. The message is plain and written for the user. There is no
  retry with another model.
An interrupt (KeyboardInterrupt, SystemExit, asyncio cancellation) is recorded as an error and then
re-raised, so Ctrl-C and task cancellation keep working. If the final status write fails it is retried
once, then logged to stderr; the result is still returned. `repo.sweep_running` clears runs left
"running" by a killed process and should be called at startup.

Cost: tokens of every billed call, including calls that failed after billing (`LLMError.usage`), are
summed into the run row with an estimated USD cost from the price table in `backend/config.py`.

The explanation is checked: every number in it must be in the JSON the explainer was given
(`llm.ungrounded_numbers`). If it is not, the explanation is dropped, `explanation_check` is
"failed" and the caller shows the solver table only. The check runs here as well as inside
`llm.explain`, so an injected explainer cannot bypass it.

The app never reads a .env file: ANTHROPIC_API_KEY comes from the process environment only. Without it (or
with TDA_PARSER=offline) the default parse and explain are the offline reader (`backend/agent/offline_parse.py`):
pattern matching and a figure-only summary, no model call, logged as model "offline-rules" at zero cost, and
recorded as `reader: "offline"` / `explained_by: "offline"` in the stored solution so the page can say so. With a
key set a failed live call is an error as before; it never falls back to the offline reader.
"""

from __future__ import annotations

import logging
import math
import re
import sys
import time
from datetime import timedelta
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Literal, get_args

import anthropic
import pandas as pd

from backend.agent import llm, rigor
from backend.agent import memory as agent_memory
from backend.agent import offline_parse, spend_cap
from backend.agent.cost import Usage, cost_usd
from backend.agent.spec import Spec, SubPosition
from backend.agent.validator import Vocab, validate
from backend.data import citizenship as citizenship_data
from backend.data import squad as squad_data
from backend.models.style import STYLE_THRESHOLD
from backend.solver import milp
from backend.solver.solution import Departure, Pick, Solution
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry
from backend.tools.registry import ToolError, ToolLog

log = logging.getLogger(__name__)

ParseFn = Callable[[str, date, list[str]], tuple[Spec, Usage]]
# Run statuses with a stored solution: "ok" (a pick) and "infeasible" (no selection meets every constraint).
SOLVED = ("ok", "infeasible")
# Live progress (backend/api/progress.py): run_request calls it with plain dicts, never raising into the run:
#   {"event": "run", "run_id": int}                          the run row exists
#   {"event": "call", "tool", "row_id", "ms", "detail", "error"} a tool_calls row was written
#   {"event": "spec", "status": str, "squad_rule": bool, "style": bool}  the Spec after memory and validation
ProgressFn = Callable[[dict], None]
ExplainFn = Callable[[Spec, dict], tuple[str, Usage]]
ExplanationCheck = Literal["pending", "running", "passed", "failed", "unavailable", "skipped"]
DEFER: Literal["defer"] = "defer"
ExplainWhen = Callable[[Solution], "bool | Literal['defer', 'not_requested']"]
# A claimed explanation older than this (two full explain deadlines) ended without storing its result: its
# request died or its writes failed. It is marked "unavailable" without a model call, never retaken.
CLAIM_STALE_S = int(2 * llm.EXPLAIN_TIMEOUT_S)
STALE_ISSUE = ("No explanation: the explanation call was interrupted before its result was stored. "
               "The decision above stands; Retry the explanation to try once more.")  # fmt: skip
UNSAVED_ISSUE = ("No explanation: the explanation was written but could not be saved. "
                 "The decision above stands; Retry the explanation to try once more.")  # fmt: skip


NOT_REQUESTED: Literal["not_requested"] = "not_requested"
# A re-solve (`resolve_run`) stores its explanation as "unavailable" with this issue and
# `explanation_requested: False`, so the page never fires the explain call on load (a "pending" state would).
# The existing Retry (`reopen_explanation`, POST /explain/{id}/retry) moves it to pending: one call, on request.
NOT_REQUESTED_ISSUE = ("No explanation was requested for this re-solve, so no model call was made. "
                       "Ask for one to have it written from the solver output.")  # fmt: skip
RESOLVE_OVERRIDES = frozenset({"max_non_eu", "squad_places_free", "max_over_29", "age_min", "age_max", "foot",
                               "budget_eur", "target_league"})
RESOLVE_WEIGHTS = frozenset({"lam", "kappa", "theta"})  # Weights fields a re-solve may change (the follow-up loop)
# A re-solve budget below this is refused, not solved: a figure this small is almost always millions written short
# ("5" for 5M), and solving it would answer a question nobody asked. The ceiling only rejects absurd input.
MIN_RESOLVE_BUDGET_EUR = 10_000
MAX_RESOLVE_BUDGET_EUR = 2_000_000_000
MAX_RESOLVE_WEIGHT = 10.0  # lam and kappa; the sensitivity grid tests 0 to 2
RESOLVE_FEET = ("left", "right", "both")  # Constraints.foot; None means any foot
NEEDS_CLUB_QUESTION = "Which club is this for? Set it in the club profile so the agent can read your squad."


def _club_question(spec: Spec, db) -> str:
    """The no-club question; it names the profile's club when that club plays in another league than the ask."""
    prof = agent_memory.club_profile(db=db) or {}
    league = spec.constraints.target_league
    if prof.get("club_id") is not None and league and prof.get("league_id") != league:
        club = prof.get("club_name") or f"club {prof['club_id']}"
        theirs = prof.get("league_name") or prof.get("league_id")
        ask = agent_memory.league_name(league) or league
        return (f"Your club profile is {club} ({theirs}), but this ask is for {ask}. Which club is this for? "
                "Set it in the club profile so the agent can read your squad.")  # fmt: skip
    return NEEDS_CLUB_QUESTION


def defer_explain(sol: Solution) -> Literal["defer"]:
    """`explain_when` hook for the Ask page: store the answer now, explain later with `explain_run`."""
    return DEFER

FIT_THRESHOLD_MINUTES = 900
KEY_HELP = (
    "Set it in the shell that starts the app, for example `export ANTHROPIC_API_KEY=sk-ant-...`, then restart "
    "`uv run tda serve`. The app reads the key from the environment only; it does not load .env files."
)


@dataclass
class RunResult:
    run_id: int | None  # None only when the run row itself could not be written
    spec: Spec | None
    solution: Solution | None
    explanation: str | None
    rigor: dict | None
    error: str | None
    status: str = "ok"
    explanation_check: ExplanationCheck = "skipped"
    explanation_issue: str | None = None
    solution_json: dict | None = None  # what the explainer saw: the solver table the UI falls back to
    backtest: dict | None = None
    cost_usd: float = 0.0
    data_version: str | None = None
    issues: list[str] = field(default_factory=list)  # degraded steps after the solver
    parsed_spec: Spec | None = None  # the Spec as parsed, before memory was applied
    source_run_id: int | None = None  # set by resolve_run: the run whose Spec was re-solved


@dataclass
class _Meter:
    usages: list[Usage] = field(default_factory=list)

    def add(self, u: Usage | None) -> None:
        if u is not None:
            self.usages.append(u)

    def row(self) -> dict:
        cost, unpriced = 0.0, []
        for u in self.usages:
            try:
                cost += cost_usd(u)
            except KeyError:
                unpriced.append(u.model)
        if unpriced:
            log.warning("no price for model(s) %s; their tokens are counted but not costed", sorted(set(unpriced)))
        models = sorted({u.model for u in self.usages})
        return {
            "model": ",".join(models) if models else None,
            "input_tokens": sum(u.input_tokens for u in self.usages),
            "output_tokens": sum(u.output_tokens for u in self.usages),
            "cache_read_tokens": sum(u.cache_read_tokens for u in self.usages),
            "cache_write_tokens": sum(u.cache_write_tokens for u in self.usages),
            "cost_usd": cost,
        }


# ---------------------------------------------------------------- error messages


def _api_message(exc: anthropic.APIError) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return f"The Anthropic API rejected ANTHROPIC_API_KEY (authentication failed). {KEY_HELP}"
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "The Anthropic API key has no access to the configured model. Check the key's workspace and model access."
    if isinstance(exc, anthropic.RateLimitError):
        return "The Anthropic API is rate limiting this key. Wait a minute and ask again."
    if isinstance(exc, anthropic.APITimeoutError):
        return "The Anthropic API did not answer in time. Ask again in a moment."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Could not reach the Anthropic API. Check the network connection and ask again."
    if isinstance(exc, anthropic.APIStatusError):
        return f"The Anthropic API returned an error (HTTP {exc.status_code}). Ask again in a moment."
    return f"The Anthropic API call failed ({type(exc).__name__})."


def _api_reason(exc: anthropic.APIError) -> str:
    """What went wrong, without the advice to ask again (the explanation has its own Retry). A rejected key
    keeps its fix-the-key help, since retrying cannot help until the key changes."""
    msg = _api_message(exc)
    if isinstance(exc, anthropic.AuthenticationError):
        return msg
    return msg.split(". ")[0].rstrip(".") + "."


def _llm_message(exc: llm.LLMError) -> str:
    if isinstance(exc, llm.MissingAPIKey):
        return f"{exc} {KEY_HELP}"
    if isinstance(exc, llm.ParseRefused):
        return f"The model declined to parse this request ({exc}). Rephrase it as a recruitment problem."
    if isinstance(exc, llm.ParseTruncated):
        return f"The parse output was cut off ({exc}). Shorten the request and ask again."
    if isinstance(exc, llm.ParseInvalid):
        return f"The parse output did not fit the Spec ({exc}). Rephrase the request and ask again."
    return str(exc)


def _explain_message(exc: llm.LLMError) -> str:
    if isinstance(exc, llm.MissingAPIKey):
        return f"No explanation: {exc} {KEY_HELP}"
    if isinstance(exc, llm.ParseRefused):
        return f"The model declined to write the explanation ({exc}). The solver table below is the answer."
    if isinstance(exc, llm.ParseTruncated):
        return f"The explanation was cut off ({exc}) and was dropped. The solver table below is the answer."
    if isinstance(exc, llm.ExplanationAPIError):
        return f"The explanation call failed on its retry ({exc}). The solver table below is the answer."
    return f"The explanation is unavailable ({exc}). The solver table below is the answer."


# ---------------------------------------------------------------- explain payload


def _int(v: Any) -> int | None:
    return None if v is None or pd.isna(v) else int(round(float(v)))


def _r(v: Any, nd: int = 3) -> float | None:
    return None if v is None or pd.isna(v) else round(float(v), nd)


def _str(v: Any) -> str | None:
    """A display string, or None when missing or blank (a whitespace-only citizenship is unknown, as in is_eu)."""
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    return str(v).strip() or None


def _bool(v: Any) -> bool | None:
    return None if v is None or pd.isna(v) else bool(v)


def _pick_json(p: Pick, row: pd.Series | None) -> dict:
    d: dict[str, Any] = {
        "name": p.name,
        "position": p.sub_position,
        "price_eur": _int(p.price_eur),
        "expected_value_24m_eur": _int(p.ev_eur),
        "value_created_eur": _int(p.ev_eur - p.price_eur),
        "objective_contribution_eur": _int(p.objective_contrib),
        "growth_log_q10_q50_q90": [_r(p.growth_q10), _r(p.growth_q50), _r(p.growth_q90)],
        "p_fit": _r(p.p_fit),
        "p_beat_pool": _r(p.p_beat_pool),
    }
    if row is not None:
        mv = float(row["mv_eur"])
        d.update({
            "age_years": _int(math.floor(row["age"])) if pd.notna(row["age"]) else None,
            "foot": None if pd.isna(row["foot"]) else str(row["foot"]),
            "club": None if pd.isna(row["club_name"]) else str(row["club_name"]),
            "league_id": None if pd.isna(row["league_id"]) else str(row["league_id"]),
            "market_value_eur": _int(mv),
            "value_range_24m_eur_80pct": [_int(mv * math.exp(p.growth_q10)), _int(mv * math.exp(p.growth_q90))],
            "value_change_pct_q10_q50_q90": [_r(100 * (math.exp(q) - 1), 1) for q in (p.growth_q10, p.growth_q50, p.growth_q90)],
            "prev_season_minutes": _int(row["prev_minutes"]),
            "adaptation_rate": _r(row["adaptation_rate"]),
            "adaptation_sample_n": _int(row["adaptation_n"]),
            "days_since_valuation": _int(row["days_since_valuation"]),
            "citizenship": _str(row.get("citizenship")),
            "counts_as_eu_for_non_eu_cap": _bool(row.get("is_eu")),
        })  # fmt: skip
        if "style_similarity" in row.index:
            d["style_similarity"] = _r(row["style_similarity"])
    return d


def _season(y: int) -> str:
    return f"{y}/{str(y + 1)[-2:]}"


def _season_start(d: date) -> int:
    """Start year of the season containing d; seasons run from 1 July."""
    return d.year if d.month >= 7 else d.year - 1


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


def season_labels(as_of: date) -> dict:
    """Seasons the explainer may name, from the dates that define them (season starts 1 July).

    evidence: the season(s) covered by the 365-day window before as_of; fit: the season the minutes
    probability refers to (the one under way from July to December, the coming one from January to
    June); outcome: the season in which the 24-month outcome date falls (its last day before the date).
    """
    a, b = _season_start(as_of - timedelta(days=365)), _season_start(as_of - timedelta(days=1))
    return {
        "evidence": _season(a) if a == b else f"{_season(a)} and {_season(b)}",
        "fit": _season(as_of.year),
        "outcome": _season(_season_start(_add_years(as_of, 2) - timedelta(days=1))),
    }


def _departure_json(d: Departure) -> dict:
    return {
        "name": d.name,
        "position": d.sub_position,
        "age_years": None if d.age is None else _int(math.floor(d.age)),
        "mode": d.mode,
        "price_eur": _int(d.price_eur),
        "expected_value_24m_eur": _int(d.ev_eur),
        "league_minutes_share": _r(d.minutes_share),
        "objective_contribution_eur": _int(d.objective_contrib),
    }


def _holding_place(spec: Spec, squad: pd.DataFrame | None) -> int | None:
    if squad is None:
        return None
    return int(squad_data.places(squad, spec.constraints.target_league, spec.as_of, own=True).sum())


def solution_payload(spec: Spec, sol: Solution, scored: pd.DataFrame, backtest: dict | None, sources: list,
                     squad: pd.DataFrame | None = None) -> dict:  # fmt: skip
    """The JSON the explainer sees and the only source of numbers it may quote. No ids, no LP text.

    With the squad rule on (`squad_places_free` set) it also carries `squad`: squad_places_free, squad_players,
    squad_players_holding_a_place, registration_rule (str), sale_proceeds_added_to_budget (False) and outgoing
    (one dict per departure: name, position, age_years, mode, price_eur, expected_value_24m_eur,
    league_minutes_share, objective_contribution_eur). Without it the payload is unchanged."""
    c = spec.constraints
    by_id = scored.set_index("player_id") if len(scored) else None

    def pj(p: Pick) -> dict:
        row = by_id.loc[p.player_id] if by_id is not None and p.player_id in by_id.index else None
        return _pick_json(p, row)

    outcome = _add_years(spec.as_of, 2)
    changed = [s for s in sol.sensitivity if s.get("changed")]
    out: dict[str, Any] = {
        "decision_date": spec.as_of.isoformat(),
        "outcome_date": outcome.isoformat(),
        "horizon_months": rigor.GROWTH_HORIZON_MONTHS,
        "horizon_years": rigor.GROWTH_HORIZON_MONTHS // 12,  # so "two years" is grounded, not a conversion
        "interval_level_pct": int(100 * rigor.INTERVAL_LEVEL),
        "quantiles_pct": [10, 50, 90],
        "seasons": season_labels(spec.as_of),
        "problem_type": spec.problem_type,
        "budget_eur": c.budget_eur,
        "positions": [{"position": s.position, "count": s.count} for s in c.slots],
        "target_league": c.target_league,
        "source_leagues": list(c.source_leagues),
        "age_min": c.age_min,
        "age_max": c.age_max,
        "foot": c.foot,
        "max_over_29": c.max_over_29,
        "max_non_eu": c.max_non_eu,
        "min_prev_minutes": c.min_prev_minutes,
        "fit_threshold_minutes": FIT_THRESHOLD_MINUTES,
        "weights": weights_json(spec),
        "candidates_in_pool": int(len(scored)),
        "status": sol.status,
        "objective_value_eur": _int(sol.objective_value),
        "picks": [pj(p) for p in sol.picks],
        "runner_up": pj(sol.runner_up) if sol.runner_up else None,
        "alternatives": [pj(p) for p in sol.top_alternatives],
        "deciding_constraint": sol.deciding_constraint,
        "binding_constraints": list(sol.binding_constraints),
        "sensitivity": {
            "weight_settings_tested": len(sol.sensitivity),
            "settings_where_pick_changes": len(changed),
            "changes": [{"lam": s["lam"], "kappa": s["kappa"], "top_pick": s["top_pick_name"]} for s in changed],
        },
        "sources": [{"label": f"S{i + 1}", "table": s.table, "as_of": s.as_of.isoformat()} for i, s in enumerate(sources)],
    }
    if backtest and backtest.get("available"):
        out["backtest"] = {k: backtest.get(k) for k in ("windows", "positions", "outcomes_through")}
    if c.similar_to is not None:
        out["style"] = style_json(spec, scored)
    if c.squad_places_free is not None:
        out["squad"] = {
            "squad_places_free": c.squad_places_free,
            "squad_players": None if squad is None else int(len(squad)),
            "squad_players_holding_a_place": _holding_place(spec, squad),
            "registration_rule": squad_data.exemption_rule(c.target_league),
            "sale_proceeds_added_to_budget": False,
            "outgoing": [_departure_json(d) for d in sol.outgoing],
        }
    return out


def style_json(spec: Spec, scored: pd.DataFrame) -> dict:
    """The payload's `style` block. Counts are over the candidates at the Spec's positions and age range before
    the style filter. A candidate with no comparable EA FC profile (no EA row dated before as_of, an ambiguous EA
    match, or a row missing more than half his group's attributes) has NaN similarity, cannot be compared and is
    left out; `candidates_without_ea_profile` counts exactly those. `candidate_ea_ratings_dated` is the newest
    EA row read for a compared candidate (one edition per year, so at a decision date long after the last
    edition every rating is that old)."""
    base = _eligible(spec, scored, style=False)
    sim = pd.to_numeric(base["style_similarity"], errors="coerce") if "style_similarity" in base.columns else None
    dated = base["style_ea_update"] if "style_ea_update" in base.columns else None
    n = int(len(base))
    missing = None if sim is None else int(sim.isna().sum())
    used = dated[sim.notna() & dated.notna()] if sim is not None and dated is not None else None
    return {
        "plays_like": spec.constraints.similar_to_name,
        "similarity_threshold": STYLE_THRESHOLD,
        "measure": ("cosine similarity of EA FC attribute profiles, standardised within position group, each "
                    "player's own level removed"),
        "predicts_playing_time": False,
        "reference_ea_ratings_dated": scored.attrs.get("style_reference_ea_update"),
        "candidate_ea_ratings_dated": (max(used) if used is not None and len(used) else None),
        "candidates_at_positions_and_ages": n,
        "candidates_without_ea_profile": missing,
        "without_ea_profile_share": None if missing is None or n == 0 else round(missing / n, 2),
        "candidates_meeting_threshold": None if sim is None else int((sim >= STYLE_THRESHOLD - 1e-6).sum()),
    }  # fmt: skip


# ---------------------------------------------------------------- what the run page draws

VIEW_VERSION = 4  # 2: per-player league, citizenship, is_eu, minutes and adaptation keys; 3: scores, weights,
# budget_curve, squad_fit; 4: citizenship_source and citizenship_citation


def _eligible(spec: Spec, scored: pd.DataFrame, *, style: bool = True) -> pd.DataFrame:
    """Pool rows at the Spec's positions and age range, without excluded players and, with a style reference
    and `style`, only those at or above the style threshold (the solver's own filters)."""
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
    if style and c.similar_to is not None and "style_similarity" in df.columns:
        keep &= pd.to_numeric(df["style_similarity"], errors="coerce") >= STYLE_THRESHOLD - 1e-6
    return df[keep]


def weights_json(spec: Spec) -> dict:
    """The objective weights as stored and sent: lam and kappa, plus theta (the beat floor) only when it is on, so
    payloads of runs without a floor are unchanged."""
    out = {"lam": spec.weights.lam, "kappa": spec.weights.kappa}
    if spec.weights.theta > 0:
        out["theta"] = spec.weights.theta
    if spec.weights.price_left:
        out["price_left"] = True
    return out


def _f(v: Any) -> float | None:
    return None if v is None or pd.isna(v) else float(v)


def pool_points(spec: Spec, sol: Solution, scored: pd.DataFrame) -> list[dict]:
    """The eligible pool (`_eligible`) with a positive price and EV, one dict per player: player_id, name,
    sub_position, price_eur, ev_eur, p_beat_pool, is_pick, is_runner_up, and the solver's score terms:
    score_eur (c_i = ev - price + lam * p_fit * price - kappa * downside, with ev times (1 - p_left) when
    weights.price_left is on, computed by `milp._coef`, the function
    the MILP builds its objective with), p_fit, downside_eur, fit_bonus_eur (lam * p_fit * price), risk_eur
    (kappa * downside) and affordable (price <= budget_eur, the budget every position shares). EUR floats are
    unrounded, like price_eur and ev_eur. A missing p_fit or downside gives None for the terms it feeds."""
    picks = {p.player_id for p in sol.picks}
    ru = sol.runner_up.player_id if sol.runner_up else None
    lam, kappa = spec.weights.lam, spec.weights.kappa
    budget = spec.constraints.budget_eur
    el = _eligible(spec, scored)
    coef = milp._coef(el, lam, kappa, spec.weights.price_left) if len(el) else pd.Series(dtype=float)
    out = []
    for r, c in zip(el.itertuples(), coef):
        if not (pd.notna(r.price_eur) and pd.notna(r.ev_eur) and r.price_eur > 0 and r.ev_eur > 0):
            continue
        p_fit, down = _f(getattr(r, "p_fit", None)), _f(getattr(r, "downside_eur", None))
        out.append({
            "player_id": int(r.player_id), "name": str(r.name), "sub_position": str(r.sub_position),
            "price_eur": float(r.price_eur), "ev_eur": float(r.ev_eur), "p_beat_pool": float(r.p_beat_pool),
            "is_pick": int(r.player_id) in picks, "is_runner_up": int(r.player_id) == ru,
            "score_eur": _f(c), "p_fit": p_fit, "downside_eur": down,
            "fit_bonus_eur": None if p_fit is None else lam * p_fit * float(r.price_eur),
            "risk_eur": None if down is None else kappa * down,
            "affordable": bool(float(r.price_eur) <= budget),
        })  # fmt: skip
    return out


POSITION_ORDER = {p: i for i, p in enumerate(get_args(SubPosition))}


def squad_fit(spec: Spec, sol: Solution, scored: pd.DataFrame, squad: pd.DataFrame | None,
              outgoing: list[dict]) -> dict | None:  # fmt: skip
    """The "Our squad" picture, only when the make-room rule fired (the solution has departures); else None.

    - position: the first pick's sub_position; as_of: the decision date (ISO).
    - rows: every pick at that position (status "signing", minutes_share None) and every own player at it, read
      from the same squad frame and the same rule as the solver: minutes_share as `milp._prepare` reads it (NaN 0,
      clipped to 0..1), status "holding" when `squad.places(own=True)` says he holds a registration place, else
      "filial". Own players are ordered by minutes_share, highest first.
    - held: own players who hold a place; places: held + squad_places_free (the places the rule works with).
    - cells: one per held place (status "held", or "sold" with "mode" "sell" | "loan" for a departure), then one
      per pick that needs a place (status "signing"), then max(0, free - signings needing a place) "empty" cells
      (player_id None). So len(cells) = places + number of departures. Cells run in position order, then by
      minutes_share.
    - departure: the first entry of the view's squad.outgoing; departures: all of them.
    - minutes_source: the appearances citation minutes_share is read from."""
    if not sol.outgoing or squad is None or not sol.picks:
        return None
    c = spec.constraints
    league, as_of = c.target_league, spec.as_of
    own = squad.copy()
    own["minutes_share"] = pd.to_numeric(own["minutes_share"], errors="coerce").fillna(0.0).clip(0.0, 1.0)
    own["holds"] = squad_data.places(own, league, as_of, own=True).values
    gone = {d.player_id: d.mode for d in sol.outgoing}
    by_id = scored.drop_duplicates("player_id").set_index("player_id")

    def age_of(v: Any) -> int | None:
        return None if v is None or pd.isna(v) else int(math.floor(float(v)))

    position = sol.picks[0].sub_position
    signings = [p for p in sol.picks if p.sub_position == position]
    rows = [{"player_id": p.player_id, "name": p.name,
             "age": age_of(by_id.loc[p.player_id, "age"]) if p.player_id in by_id.index else None,
             "minutes_share": None, "status": "signing"} for p in signings]  # fmt: skip
    at_pos = own[own["sub_position"] == position].sort_values(["minutes_share", "player_id"], ascending=[False, True])
    rows += [{"player_id": int(r.player_id), "name": str(r.name), "age": age_of(r.age),
              "minutes_share": float(r.minutes_share), "status": "holding" if r.holds else "filial"}
             for r in at_pos.itertuples()]  # fmt: skip

    held = own[own["holds"]].copy()
    held["_order"] = held["sub_position"].map(POSITION_ORDER).fillna(len(POSITION_ORDER))
    held = held.sort_values(["_order", "minutes_share", "player_id"], ascending=[True, False, True])
    cells = []
    for r in held.itertuples():
        cell = {"player_id": int(r.player_id), "name": str(r.name), "pos": str(r.sub_position), "age": age_of(r.age),
                "status": "sold" if int(r.player_id) in gone else "held"}  # fmt: skip
        if int(r.player_id) in gone:
            cell["mode"] = gone[int(r.player_id)]
        cells.append(cell)
    pick_rows = pd.DataFrame([{"player_id": p.player_id, "age": by_id.loc[p.player_id, "age"] if p.player_id in by_id.index
                               else None} for p in sol.picks])  # fmt: skip
    needs = squad_data.places(pick_rows, league, as_of, own=False).tolist()
    for p, need in zip(sol.picks, needs):
        if need:
            cells.append({"player_id": p.player_id, "name": p.name, "pos": p.sub_position,
                          "age": age_of(by_id.loc[p.player_id, "age"]) if p.player_id in by_id.index else None,
                          "status": "signing"})  # fmt: skip
    free = int(c.squad_places_free or 0)
    cells += [{"player_id": None, "name": None, "pos": None, "age": None, "status": "empty"}
              for _ in range(max(0, free - sum(needs)))]  # fmt: skip
    dv = scored.attrs.get("data_version") or "unknown"
    cite = squad_data.squad_citations(c.club_id, as_of, dv)[0] if c.club_id is not None else None
    return {
        "position": position, "as_of": as_of.isoformat(), "rows": rows,
        "places": int(len(held)) + free, "held": int(len(held)), "cells": cells,
        "departure": outgoing[0] if outgoing else None, "departures": outgoing,
        "minutes_source": f"{cite.table}: {cite.key}" if cite is not None else None,
    }  # fmt: skip


def citizenship_citation(source: str | None, player_id: int, as_of: date, data_version: str | None) -> dict | None:
    """The stored citation for a shown citizenship that came from Wikidata (CC0, pinned export date); None for
    one from the player row, which the pick's `players` citation already covers."""
    if source != "Wikidata":
        return None
    return citizenship_data.cite(as_of, data_version or "unknown", player_id).model_dump(mode="json")


def view_extras(spec: Spec, sol: Solution, scored: pd.DataFrame, model_bundle: str | None,
                squad: pd.DataFrame | None = None, budget_curve: list | None = None) -> dict:  # fmt: skip
    """Everything the run page draws besides the Solution, frozen at run time so a later page view never
    rescores the pool with another bundle or snapshot: the pool scatter (`pool_points`, the same price and
    EV columns the solver used, with each player's score terms), `weights` ({"lam", "kappa"} the scores use),
    `budget_curve` (the `budget_curve` tool's points, or None when it failed), the model bundle line, and for
    every listed player (picks, alternatives, runner-up), keyed by str(player_id):
    - club_name (str | None), age (int | None, completed years), foot (str | None);
    - league_id (str | None, the as-of league, e.g. "FR1"), league_name (str | None, `memory.LEAGUE_NAMES`,
      else the id);
    - citizenship (str | None) and is_eu (bool | None), the pool's (`asof.candidate_pool`): is_eu is True when
      the player counts as EU for the non-EU cap on the decision date (an EU/EEA/Swiss citizenship among those
      on record, or a Cotonou (ACP) one for a LaLiga target), and citizenship names the one that decides it;
      both None when no citizenship is recorded;
    - citizenship_source (str | None): where that citizenship came from, "Transfermarkt" (the player row),
      "Wikidata" or "extra"; and, when it is "Wikidata", citizenship_citation (the `citizenship.cite` dict for
      the player, CC0, naming the pinned export date), which `api.context.solution_view` adds to the player's
      citations;
    - prev_minutes (int: minutes in all recorded competitions in the 365 days before the decision date);
    - adaptation_rate (float | None) and adaptation_n (int | None): shrunk share of past movers from the
      player's league into the target league who became regulars, and how many movers; None when the
      player already plays in the target league or no target league was given.
    Frames scored before these columns existed give None for the missing keys.
    With departures (the make-room rule fired) the view also has `squad_fit` (see `squad_fit`).

    With the squad rule on (`squad_places_free` set) the view also has `squad`: places_free (int), club_id (int |
    None), club_name (str | None), league_id (str | None), registration_rule (str), sources (list of URLs for
    that rule), players (int | None: squad size), holding_place (int | None: squad players who hold a
    registration place) and outgoing (list of {player_id, name, sub_position, age (int | None), mode ("sell" |
    "loan"), price_eur, ev_eur, minutes_share, objective_contrib}). Without it there is no `squad` key."""
    points = pool_points(spec, sol, scored)
    listed = {p.player_id for p in [*sol.picks, *sol.top_alternatives, *([sol.runner_up] if sol.runner_up else [])]}
    players = {}
    dv = scored.attrs.get("data_version")
    for _, r in scored.drop_duplicates("player_id").iterrows():
        if int(r["player_id"]) in listed:
            lid = _str(r.get("league_id"))
            rate = _r(r.get("adaptation_rate"), 4)
            src = _str(r.get("citizenship_source"))
            cz_cite = citizenship_citation(src, int(r["player_id"]), spec.as_of, dv)
            players[str(int(r["player_id"]))] = {
                "club_name": _str(r.get("club_name")),
                "age": None if pd.isna(r.get("age")) else int(math.floor(float(r["age"]))),
                "foot": _str(r.get("foot")),
                "league_id": lid,
                "league_name": (agent_memory.LEAGUE_NAMES.get(lid) or lid) if lid else None,
                "citizenship": _str(r.get("citizenship")),
                "is_eu": _bool(r.get("is_eu")),
                "citizenship_source": src,
                "citizenship_citation": cz_cite,
                "prev_minutes": _int(r.get("prev_minutes")),
                "adaptation_rate": rate,
                "adaptation_n": _int(r.get("adaptation_n")) if rate is not None else None,
            }
    out = {"version": VIEW_VERSION, "data_version": scored.attrs.get("data_version"), "model_bundle": model_bundle,
           "pool_points": points, "players": players,
           "weights": weights_json(spec), "budget_curve": budget_curve}  # fmt: skip
    c = spec.constraints
    if c.squad_places_free is not None:
        name = None
        if squad is not None and len(squad):
            name = _str(squad["club_name"].iloc[0])
        out["squad"] = {
            "places_free": c.squad_places_free,
            "club_id": c.club_id,
            "club_name": name,
            "league_id": c.target_league,
            "registration_rule": squad_data.exemption_rule(c.target_league),
            "sources": squad_data.exemption_sources(c.target_league),
            "players": None if squad is None else int(len(squad)),
            "holding_place": _holding_place(spec, squad),
            "outgoing": [
                {"player_id": d.player_id, "name": d.name, "sub_position": d.sub_position,
                 "age": None if d.age is None else int(math.floor(d.age)), "mode": d.mode, "price_eur": d.price_eur,
                 "ev_eur": d.ev_eur, "minutes_share": d.minutes_share, "objective_contrib": d.objective_contrib}
                for d in sol.outgoing
            ],
        }  # fmt: skip
        try:  # its own guard: a failure here must not cost the run its pool chart and budget curve
            fit = squad_fit(spec, sol, scored, squad, out["squad"]["outgoing"])
        except Exception:
            log.exception("squad_fit failed; the view is stored without it")
            fit = None
        if fit is not None:
            out["squad_fit"] = fit
    return out


def _bundle_label(citations: list) -> str | None:
    """The bundle line, read from the model Citation `estimate_value` returned (no second bundle lookup)."""
    for c in citations:
        if getattr(c, "table", None) != "model":
            continue
        m = re.search(r"trained on cohorts (\S+) to (\S+),.*outcomes before (\d{4}-\d{2}-\d{2})", c.key)
        if m:
            return f"test_as_of={m.group(3)}, trained on cohorts {m.group(1)} to {m.group(2)}"
    return None


# ---------------------------------------------------------------- live progress

PLURAL = {
    "Goalkeeper": "goalkeepers", "Centre-Back": "centre-backs", "Left-Back": "left-backs", "Right-Back": "right-backs",
    "Defensive Midfield": "defensive midfielders", "Central Midfield": "central midfielders",
    "Attacking Midfield": "attacking midfielders", "Left Midfield": "left midfielders",
    "Right Midfield": "right midfielders", "Left Winger": "left wingers", "Right Winger": "right wingers",
    "Second Striker": "second strikers", "Centre-Forward": "centre-forwards",
}  # fmt: skip


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k} {one if k == 1 else (many or one + 's')}"


class _Tap:
    """Turns logged calls into progress events. Every detail is a count read from the call's own result."""

    def __init__(self, fn: ProgressFn | None, run_id: int | None):
        self.fn, self.run_id = fn, run_id
        self.spec: Spec | None = None
        self.scored: pd.DataFrame | None = None

    def emit(self, event: dict) -> None:
        if self.fn is None:
            return
        try:
            self.fn(event)
        except Exception:
            log.exception("run %s: the progress callback failed", self.run_id)

    def call(self, tool: str, row_id: int | None, ms: int, data: Any, error: str | None) -> None:
        if self.fn is None:
            return
        detail = None
        if error is None:
            try:
                detail = self.detail(tool, data)
            except Exception:
                log.exception("run %s: progress detail for %s failed", self.run_id, tool)
        self.emit({"event": "call", "tool": tool, "row_id": row_id, "ms": ms, "detail": detail, "error": error})

    def observe(self, name: str, res: Any, row_id: int, ms: int, error: str | None) -> None:
        """`ToolLog` observer."""
        data = res.data if res is not None else None
        if name == "estimate_value" and isinstance(data, pd.DataFrame):
            self.scored = data
        self.call(name, row_id, ms, data, error)

    def detail(self, tool: str, data: Any) -> str | None:
        if tool == "parse_request" and isinstance(data, Spec):
            c = data.constraints
            pos = _n(sum(sl.count for sl in c.slots), "player")
            return f"{pos}, budget EUR {c.budget_eur:,}" if c.budget_eur > 0 else f"{pos}, no budget read"
        if tool == "query_players" and isinstance(data, pd.DataFrame):
            positions = sorted(set(data["sub_position"].dropna())) if "sub_position" in data else []
            leagues = int(data["league_id"].nunique()) if "league_id" in data else 0
            who = (_n(len(data), positions[0].lower(), PLURAL.get(positions[0])) if len(positions) == 1
                   else f"{_n(len(data), 'player')} at {_n(len(positions), 'position')}")  # fmt: skip
            out = f"{who} in {_n(leagues, 'league')}"
            recent = data.attrs.get("recent_moves") or []
            if recent:  # registry.RECENT_MOVE_DAYS: bought for a fee in the last 90 days, so not for sale
                out += f", {_n(len(recent), 'player')} bought in the last 90 days left out"
            return out
        if tool == "estimate_value" and isinstance(data, pd.DataFrame):
            return f"{_n(len(data), 'player')} scored"
        if tool == "squad_as_of" and isinstance(data, pd.DataFrame):
            return f"{_n(len(data), 'player')} in your squad"
        if tool == "style_similarity" and isinstance(data, pd.Series):
            return f"{int((data >= STYLE_THRESHOLD).sum()):,} at or above {STYLE_THRESHOLD}"
        if tool == "solve_spec" and isinstance(data, Solution):
            if data.status != "optimal":
                return "no selection fits every constraint"
            out = f"{_n(len(data.picks), 'pick')}"
            if self.spec is not None and self.scored is not None:
                aff = sum(p["affordable"] for p in pool_points(self.spec, data, self.scored))
                out = f"{aff} affordable, {out}"
            if data.outgoing:
                out += f", {_n(len(data.outgoing), 'player')} leaving"
            return out
        if tool == "budget_curve" and isinstance(data, list):
            return f"{_n(len(data), 'budget')} solved"
        if tool == "backtest_spec" and isinstance(data, dict):
            if data.get("available"):
                return f"{_n(len(data.get('windows') or []), 'past window')} with known outcomes"
            return "no past window with known outcomes"
        return None


# ---------------------------------------------------------------- clarification options

def _league_choices(vocab: Vocab) -> list[dict]:
    """Every domestic league in the snapshot: the display name (`memory.LEAGUE_NAMES`, else the snapshot's name in
    title case), named leagues first in that table's order, the rest by id."""
    def name(lid: str) -> str:
        if lid in agent_memory.LEAGUE_NAMES:
            return agent_memory.LEAGUE_NAMES[lid]
        label = vocab.league_labels.get(lid, lid)
        m = re.search(r",\s*([^)]+)\)$", label)
        return m.group(1).replace("-", " ").title() if m else lid

    order = list(agent_memory.LEAGUE_NAMES)
    ids = sorted(vocab.competitions, key=lambda i: (order.index(i) if i in order else len(order), i))
    return [{"value": f"{name(i)} ({i})", "label": name(i)} for i in ids]


FEE_BUDGET_QUESTION = "What is the fee budget in euros?"  # llm.check_parsed's fixed budget question
# Words that name each gap in a clarification question, to order the gaps the way the question asks them.
GAP_WORDS = {
    "budget": ("budget",), "league": ("league",), "position": ("position",), "non_eu_places": ("non-eu",),
    "squad_places": ("squad place", "registration place"), "club": ("which club",),
    "style_reference": ("play like", "matches several players"),
}  # fmt: skip


def clarify_for(spec: Spec, vocab: Vocab, db=None) -> dict:
    """The quick answers for a needs_clarification Spec, worked out from its fields and the validator's checks, never
    from the model's wording. The question is stored exactly as shown.

    The gaps come from the Spec's fields: "budget" (no positive budget, or the parse check's fee-budget question),
    "league" (no target league, or a league id not in the snapshot), "position" (no slots), "non_eu_places" (a
    negative cap), "squad_places" (more free places than a squad list), "club" (the squad rule without a club).
    `missing` lists them in the order the stored question asks about them (the first mention of the gap's word
    in the question; a gap the question never names goes last, in the validator's order above), so `slot`, the
    first of them, is always the question asked first and the buttons answer it. No gap: slot "other".
    options: league, every snapshot league as {"value": "LaLiga (ES1)", "label": "LaLiga"}; position, the 13
    sub_positions; anything else, none (free text). "style_reference" (a style reference the validator could not
    resolve to one player) is free text too.
    understood: [{"slot", "label", "value"}] for what the Spec already holds, the asked slot left out."""
    c = spec.constraints
    q = spec.clarification_question or ""
    gaps = []  # validator order (validator._issues): budget, league, position, non-EU, squad places; then club
    if c.budget_eur <= 0 or FEE_BUDGET_QUESTION in q:
        gaps.append("budget")
    if (c.target_league is None or c.target_league not in vocab.competitions
            or any(s not in vocab.competitions for s in c.source_leagues)):  # fmt: skip
        gaps.append("league")
    if not c.slots:
        gaps.append("position")
    if c.max_non_eu is not None and c.max_non_eu < 0:
        gaps.append("non_eu_places")
    if c.squad_places_free is not None and c.squad_places_free > 25:
        gaps.append("squad_places")
    if c.squad_places_free is not None and c.club_id is None:
        gaps.append("club")
    if c.similar_to is None and (c.similar_to_name or "").strip():
        gaps.append("style_reference")
    ql = q.lower()

    def asked_at(gap: str) -> float:
        hits = [i for w in GAP_WORDS[gap] if (i := ql.find(w)) >= 0]
        return min(hits) if hits else math.inf

    rank = {g: i for i, g in enumerate(gaps)}
    gaps = sorted(gaps, key=lambda g: (asked_at(g), rank[g]))
    slot = gaps[0] if gaps else "other"
    if slot == "league":
        options = _league_choices(vocab)
    elif slot == "position":
        options = [{"value": p, "label": p} for p in get_args(SubPosition)]
    else:
        options = []

    understood = []

    def add(key: str, label: str, value: str | None) -> None:
        if value and key not in gaps:
            understood.append({"slot": key, "label": label, "value": value})

    add("position", "Position", ", ".join(f"{s.count} x {s.position}" if s.count > 1 else s.position for s in c.slots))
    add("budget", "Budget", f"EUR {c.budget_eur:,}" if c.budget_eur > 0 else None)
    if c.target_league in vocab.competitions:
        add("league", "League", agent_memory.LEAGUE_NAMES.get(c.target_league) or c.target_league)
    if c.age_min is not None or c.age_max is not None:
        ages = (f"{c.age_min} to {c.age_max}" if c.age_min is not None and c.age_max is not None
                else f"up to {c.age_max}" if c.age_max is not None else f"{c.age_min} or older")  # fmt: skip
        add("ages", "Ages", ages)
    add("foot", "Foot", f"{c.foot}-footed" if c.foot in ("left", "right") else ("two-footed" if c.foot else None))
    if c.squad_places_free is not None:
        add("squad_places", "Free squad places", str(c.squad_places_free))
    if c.max_non_eu is not None:
        add("non_eu_places", "Non-EU places", str(c.max_non_eu))
    if c.similar_to is not None:
        add("style_reference", "Plays like", c.similar_to_name)
    add("date", "Decision date", spec.as_of.isoformat())
    return {"slot": slot, "missing": gaps, "question": spec.clarification_question, "options": options,
            "understood": understood}  # fmt: skip


# Words that mark one clarification question (text up to a "?") as asking for a gap the club profile can close,
# and words that mark it as asking about something else too. A question is dropped only when it names a closed
# gap and nothing else: "Which Superliga, and what budget?" or "free agents only, or what budget?" stay asked.
PROFILE_GAP_WORDS = {"budget": ("budget", "spend", "fee", "euro", "money"), "position": ("position", "role")}
PROFILE_GAP_OTHER = {
    "budget": ("league", "liga", "division", "free", "loan", "pound", "dollar", "sterling", "£", "$", "currency",
               "position", "role", "age", "foot", "club"),
    "position": ("league", "liga", "division", "budget", "fee", "euro", "spend", "money", "free", "loan", "age",
                 "foot", "club", " or ", " is a ", " mean"),
}  # fmt: skip


def _names_gap(text: str, words) -> bool:
    """True when `text` holds one of the gap words as a whole word (a plural or "-ing" form counts), so "euro"
    matches "euros" but not "European"."""
    alt = "|".join(re.escape(w) for w in words)
    return bool(alt) and re.search(rf"\b(?:{alt})(?:s|ing)?\b", text, re.IGNORECASE) is not None


def _solely_about(question: str, closed: list[str]) -> bool:
    """True when the question names a gap the profile closed and nothing else: no word of another subject, and
    every clause (split at full stops, "!", commas, ";", ":", "and", "or") names a closed gap as a whole word. A
    word that marks another subject for one closed gap is allowed when it names another closed gap, so "what
    budget, and which position?" goes when the profile filled both. A statement before the question is its own
    clause, so "The request names two different targets. What budget?" stays."""
    q = question.lower()
    allowed = {w for g in closed for w in PROFILE_GAP_WORDS[g]}
    other = {w for g in closed for w in PROFILE_GAP_OTHER[g]} - allowed
    if any(w in q for w in other):  # substring on purpose: a false match only ever keeps a question
        return False
    # Every clause must name a closed gap, so "Serie A or Serie B, and what budget?" stays whatever the league.
    # A bracketed list of examples, as in the validator's "(e.g. Left-Back, Centre-Back, ...)", is not a clause,
    # and a full stop splits only when a space or the end follows, so "EUR 3.00M" stays whole.
    bare = re.sub(r"\([^)]*\)", "", q)
    clauses = [c for c in re.split(r"[.!](?=\s|$)|,|;|:|\band\b|\bor\b", bare) if c.strip(" ?.!")]
    return bool(clauses) and all(_names_gap(c, allowed) for c in clauses)


def close_profile_gaps(parsed: Spec, applied: Spec) -> Spec:
    """When memory filled the budget or the positions a needs_clarification parse left empty, the parse's
    questions solely about that gap are answered and go; every other question stays, and the profile value is
    named after it as the suggested default ("Your club profile's default budget is EUR 3.00M."). The questions
    are the text up to each "?" (the live parse is already validated, so its question holds the model's
    sentences and the validator's). With nothing left the Spec is "ok" again, and `validate` runs next and asks
    anew for any field still missing. An unsupported Spec, or one where memory filled neither gap, is returned
    unchanged."""
    if applied.status != "needs_clarification":
        return applied
    p, a = parsed.constraints, applied.constraints
    closed = [g for g, done in (("budget", p.budget_eur <= 0 < a.budget_eur), ("position", not p.slots and bool(a.slots)))
              if done]  # fmt: skip
    if not closed:
        return applied
    parts = [x.strip() for x in re.findall(r"[^?]+\?|[^?]+$", applied.clarification_question or "") if x.strip()]
    keep = [x for x in parts if not _solely_about(x, closed)]
    if keep:
        hint = {"budget": f"Your club profile's default budget is EUR {a.budget_eur / 1e6:.2f}M.",
                "position": f"Your club profile's default position{'s are' if len(a.slots) > 1 else ' is'} "
                            f"{', '.join(s.position for s in a.slots)}."}  # fmt: skip
        keep += [hint[g] for g in closed if any(_names_gap(x, PROFILE_GAP_WORDS[g]) for x in keep)]
    question = " ".join(keep) or None
    return applied.model_copy(deep=True, update={"status": "needs_clarification" if question else "ok",
                                                 "clarification_question": question})  # fmt: skip


# ---------------------------------------------------------------- the run


def _default_as_of(vocab: Vocab) -> date:
    return min(date.today(), vocab.data_end)


def _log_llm(db, run_id: int | None, tool: str, usage: Usage | None, ms: int, extra: dict, result: Any) -> int | None:
    """One `tool_calls` row for a billed LLM call (parse or explain): its own duration, tokens and cost.

    LLM calls are not registry tools and carry no Citation; the row exists so the run trace and the
    latency split (parse, tools, explain) are on record. A failed write is logged, never raised. Returns the
    row id, or None when nothing was written."""
    if db is None or run_id is None:
        return None
    try:
        cost = None
        if usage is not None:
            try:
                cost = round(cost_usd(usage), 6)
            except KeyError:
                cost = None
        args = {
            "model": usage.model if usage else None,
            "input_tokens": usage.input_tokens if usage else 0,
            "output_tokens": usage.output_tokens if usage else 0,
            "cache_read_tokens": usage.cache_read_tokens if usage else 0,
            "cache_write_tokens": usage.cache_write_tokens if usage else 0,
            "cost_usd": cost,
            **extra,
        }
        return repo.insert_tool_call(db, run_id, tool, args, registry.result_hash(result), None, [], ms)
    except Exception:
        log.exception("run %s: logging the %s call failed", run_id, tool)
        return None


def _explain(explain: ExplainFn, spec: Spec, payload: dict, meter: _Meter, db=None,
             run_id: int | None = None, meta: dict | None = None) -> tuple[str | None, ExplanationCheck, str | None]:  # fmt: skip
    """Call the explainer, check its numbers against the payload (raw and as shown), log the call.

    When the offline summary wrote it, `meta` (if given) gets `explained_by: "offline"` and the reason, for the
    stored solution."""
    t0 = time.perf_counter()
    usage: Usage | None = None
    error: str | None = None
    refused: str | None = None  # "cap" or "busy": why the daily cap kept this call from Claude
    billed_first: Usage | None = None
    try:
        try:
            text, usage = explain(spec, payload)
        except (spend_cap.CapReached, spend_cap.CapBusy) as exc:
            # The cap filled after the up-front check, or calls in flight held the rest of it: the figure-only
            # summary instead, labelled by this refusal. A rewrite refused after a billed first attempt keeps that
            # cost on the run.
            refused = "busy" if isinstance(exc, spend_cap.CapBusy) else "cap"
            billed_first = exc.usage
            meter.add(billed_first)
            text, usage = offline_parse.explain_offline(spec, payload)
    except llm.ExplanationNotGrounded as exc:
        usage, error = exc.usage, f"{type(exc).__name__}: {exc}"
        out = (None, "failed", f"The explanation kept quoting numbers the solver did not produce and was dropped ({exc}).")
    except llm.LLMError as exc:
        usage, error = exc.usage, f"{type(exc).__name__}: {exc}"
        out = (None, "unavailable", _explain_message(exc))
    except anthropic.APIError as exc:
        error = f"{type(exc).__name__}: {exc}"
        out = (None, "unavailable", f"No explanation: {_api_reason(exc)} The decision above stands; Retry the "
                                    "explanation to try once more.")  # fmt: skip
    except Exception as exc:
        log.exception("explain failed")
        error = f"{type(exc).__name__}: {exc}"
        out = (None, "unavailable", f"The explanation step failed ({type(exc).__name__}). The solver table below is the answer.")
    else:
        bad = llm.ungrounded_in_shown(text, payload)
        if bad:
            out = (None, "failed", f"The explanation quoted numbers not in the solution ({', '.join(bad)}) and was dropped.")
        else:
            out = (text, "passed", None)
    meter.add(usage)
    ms = round((time.perf_counter() - t0) * 1000)
    by = ({"explained_by": "offline", "explained_by_reason": refused or offline_parse.reason()}
          if offline_parse.is_offline(usage) else {})  # fmt: skip
    if meta is not None:
        meta.update(by)
    extra = {"explanation_check": out[1], **by, **({"error": error} if error else {})}
    if billed_first is not None:  # on the run's cost already; named here so the trace adds up
        extra["billed_before_refusal_usd"] = round(spend_cap.usage_cost_usd(billed_first), 6)
    _log_llm(db, run_id, "explain", usage, ms, extra, {"check": out[1], "text": out[0], "issue": out[2]})
    return out


NO_PAYLOAD = "No explanation: the solution could not be summarised."


def _finalise(db, run_id: int, fields: dict) -> str | None:
    """Write the run's final row; retry once, then log to stderr. Returns the failure, if any."""
    for attempt in (1, 2):
        try:
            repo.update_run(db, run_id, **fields)
            return None
        except Exception as exc:
            if attempt == 2:
                msg = f"run {run_id}: final status write failed twice ({type(exc).__name__}: {exc}); row may still read 'running'"
                log.error(msg)
                print(f"tda: {msg}", file=sys.stderr)
                return msg
            time.sleep(0.2)
    return None


def run_request(
    text: str,
    as_of: date | None = None,
    trigger: Literal["user", "schedule", "event"] = "user",
    *,
    parse: ParseFn | None = None,
    explain: ExplainFn | None = None,
    db=None,
    vocab: Vocab | None = None,
    explain_when: ExplainWhen | None = None,
    link: dict | None = None,
    progress: ProgressFn | None = None,
    reader: dict | None = None,
) -> RunResult:
    """Run one request and store it. `parse`/`explain` default to the live LLM calls, or to the offline reader when
    no ANTHROPIC_API_KEY is set or TDA_PARSER=offline (`offline_parse.default_parse`); tests inject fakes.

    as_of defaults to min(today, the active snapshot's last valuation date). `db` is an open SQLite
    connection (default: `state/app.db`). Memory (`backend/agent/memory.py`: rejected players, stated
    caps, the club league) is applied to the parsed Spec before validation; the Spec as parsed is kept
    in the stored solution as `parsed_spec`. `explain_when(solution)` returning False skips the explain
    call (`explanation_check = "skipped"`, nothing billed); a watch re-solve uses it to explain only
    when the pick set changed. Returning `DEFER` (the `defer_explain` hook, used by the Ask page) stores
    the answer with `explanation_check = "pending"` and returns without the explain call; `explain_run`
    makes that call later for the stored run and adds its tokens, cost and latency to the run row.

    `latency_ms` on the run is the time spent working on it: this call's span, plus the deferred
    explain's own span when `explain_run` finishes (not the wall-clock gap between the two requests).
    Each billed LLM call is also a `tool_calls` row (`parse_request`, `explain`) with its own
    `duration_ms`, which records parse and explain latency separately without a schema change.

    `link` is set by `resolve_run` only: {"source_run_id": int, "overrides": dict}. It is stored in the
    solution payload and logged as a `resolve_run` tool call in place of the parse row.

    `reader` ({"reader": "offline", "reader_reason": ...}) labels a run whose injected parse reuses a Spec the
    offline reader read earlier (a "what if" re-solve, a watch re-solve), so the stored answer keeps the label.
    A parse that is itself the offline reader labels the run whatever this says.

    `progress`, when given, is told what happens as it happens (`ProgressFn`): the run id once the row exists,
    each logged call with its row id, duration and a short detail of real counts from its result, and the
    Spec's status after validation. A progress callback that raises is logged and ignored.
    """
    parse = parse or offline_parse.default_parse()
    explain = explain or offline_parse.default_explain()
    t0 = time.perf_counter()
    own_db = db is None
    dv = None
    try:
        dv = registry.data_version()
    except Exception:  # the snapshot is missing: the run still records the error below
        pass
    try:
        db = db if db is not None else connect()
        run_id = repo.insert_run(db, trigger, dv)
    except Exception as exc:
        log.exception("could not open a run")
        if own_db and db is not None:
            db.close()
        return RunResult(run_id=None, spec=None, solution=None, explanation=None, rigor=None, status="error",
                         error=f"The app could not record this run ({type(exc).__name__}: {exc}). Ask again.",
                         data_version=dv)  # fmt: skip

    meter = _Meter()
    res = RunResult(run_id=run_id, spec=None, solution=None, explanation=None, rigor=None, error=None,
                    status="error", data_version=dv,
                    source_run_id=(link or {}).get("source_run_id"))  # fmt: skip
    tap = _Tap(progress, run_id)
    tap.emit({"event": "run", "run_id": run_id})
    try:
        _pipeline(res, text, as_of, parse, explain, db, vocab, meter, explain_when, link, tap, reader)
    except llm.LLMError as exc:
        meter.add(exc.usage)
        res.status, res.error = "error", _llm_message(exc)
    except anthropic.APIError as exc:
        res.status, res.error = "error", _api_message(exc)
    except ToolError as exc:
        res.status, res.error = "error", str(exc)
    except Exception as exc:  # a bug or missing data must not take the panel down; the run keeps the message
        log.exception("run %s failed", run_id)
        res.status, res.error = "error", f"Internal error while solving ({type(exc).__name__}: {exc})."
    except BaseException as exc:  # interrupt or cancellation: record it, then let it propagate
        res.status, res.error = "error", f"Interrupted ({type(exc).__name__}) before the run finished. Ask again."
        raise
    finally:
        row = meter.row()
        res.cost_usd = row["cost_usd"]
        failure = _finalise(db, run_id, {"status": res.status, "error": res.error,
                                         "latency_ms": round((time.perf_counter() - t0) * 1000), **row})  # fmt: skip
        if failure:
            res.issues.append(failure)
        if own_db:
            try:
                db.close()
            except Exception:
                pass
    return res


def _degrade(res: RunResult, step: str, exc: Exception) -> None:
    log.exception("run %s: %s failed after the solver", res.run_id, step)
    res.issues.append(f"{step} failed ({type(exc).__name__}: {exc}); left out of this answer.")


def _pipeline(res: RunResult, text: str, as_of: date | None, parse: ParseFn, explain: ExplainFn, db,
              vocab: Vocab | None, meter: _Meter,
              explain_when: ExplainWhen | None = None, link: dict | None = None,
              tap: "_Tap | None" = None, reused_reader: dict | None = None) -> None:  # fmt: skip
    """Fills `res`; raises on failures up to and including the solver, degrades after it."""
    run_id = res.run_id
    tap = tap or _Tap(None, run_id)
    vocab = vocab or registry.vocab()
    as_of = as_of or _default_as_of(vocab)
    memory = [line] if (line := repo.club_profile_line(db)) else []

    t_parse = time.perf_counter()
    refused: str | None = None  # "cap" or "busy": why the daily cap kept this parse from Claude
    try:
        try:
            spec, usage = parse(text, as_of, memory)
        except (spend_cap.CapReached, spend_cap.CapBusy) as exc:
            # The cap filled after the up-front check, or calls in flight held the rest of it: the offline reader
            # reads it, labelled by this refusal (reason() read later could say "forced" once a call settles).
            refused = "busy" if isinstance(exc, spend_cap.CapBusy) else "cap"
            spec, usage = offline_parse.parse_offline(text, as_of, memory)
    except llm.LLMError as exc:  # billed before failing: keep the call on the trace
        if exc.usage is not None:
            ms = round((time.perf_counter() - t_parse) * 1000)
            row = _log_llm(db, run_id, "parse_request", exc.usage, ms,
                           {"error": f"{type(exc).__name__}: {exc}"}, {"error": str(exc)})  # fmt: skip
            tap.call("parse_request", row, ms, None, f"{type(exc).__name__}: {exc}")
        raise
    meter.add(usage)
    # Which reader read the request: stored on the parse row and in the solution, so the page can label it.
    reader: dict = ({"reader": "offline", "reader_reason": refused or offline_parse.reason()}
                    if offline_parse.is_offline(usage) else {})  # fmt: skip
    if not reader and reused_reader and reused_reader.get("reader"):  # a reused Spec keeps the label of its reader
        reader = {"reader": reused_reader["reader"], "reader_reason": reused_reader.get("reader_reason")}
    if usage is not None:  # a watch re-solve reuses its stored Spec: no model call, no row
        ms = round((time.perf_counter() - t_parse) * 1000)
        row = _log_llm(db, run_id, "parse_request", usage, ms, {"status": spec.status, **reader},
                       spec.model_dump(mode="json"))  # fmt: skip
        tap.call("parse_request", row, ms, spec, None)
    link_extra: dict = {}
    if link:  # a re-solve: the decision log names its source run and the changed constraint, no model call
        link_extra = {"source_run_id": link.get("source_run_id"), "overrides": link.get("overrides"),
                      "explanation_requested": False}  # fmt: skip
        try:
            repo.insert_tool_call(db, run_id, "resolve_run", {k: link_extra[k] for k in ("source_run_id", "overrides")},
                                  registry.result_hash(spec.model_dump(mode="json")), None, [], 0)  # fmt: skip
        except Exception:
            log.exception("run %s: logging the re-solve link failed", run_id)
    if spec.constraints.club_id is not None:  # the buying club comes from the club profile only, never the parse
        spec = spec.model_copy(deep=True, update={"constraints": spec.constraints.model_copy(update={"club_id": None})})
    res.parsed_spec = spec
    spec = agent_memory.apply(spec, db=db)  # before validate: a club-profile league fills target_league
    spec = close_profile_gaps(res.parsed_spec, spec)  # a profile budget or position answers the parse's question
    spec = validate(spec, vocab)  # idempotent; guards an injected parser
    if spec.status == "ok" and spec.constraints.squad_places_free is not None and spec.constraints.club_id is None:
        spec = spec.model_copy(deep=True, update={"status": "needs_clarification",
                                                  "clarification_question": _club_question(spec, db)})  # fmt: skip
    res.spec = spec
    spec_id = repo.insert_spec(db, spec)
    repo.update_run(db, run_id, spec_id=spec_id)
    tap.spec = spec
    tap.emit({"event": "spec", "status": spec.status, "squad_rule": spec.constraints.squad_places_free is not None,
              "style": spec.constraints.similar_to is not None})  # fmt: skip
    if spec.status != "ok":
        res.status = spec.status
        if spec.status == "needs_clarification":
            try:
                cl = clarify_for(spec, vocab, db)
                repo.insert_tool_call(db, run_id, "clarify", cl, registry.result_hash(cl), len(cl["options"]), [], 0)
            except Exception:
                log.exception("run %s: storing the clarification options failed", run_id)
        res.rigor = rigor.build(spec, None, None)
        return

    tools = ToolLog(db, run_id, tap.observe)
    cur = registry.duck()
    try:
        pool = tools.call("query_players", registry.query_players, spec, con=cur)
        scored = tools.call(
            "estimate_value", registry.estimate_value, pool.data["player_id"].tolist(), spec.as_of,
            target_league=spec.constraints.target_league, pool=pool.data, con=cur,
        )  # fmt: skip
        scored.data.attrs["data_version"] = res.data_version or scored.data.attrs.get("data_version")
        style = None
        if spec.constraints.similar_to is not None:
            style = tools.call("style_similarity", registry.style_similarity, spec, scored=scored.data, con=cur)
            scored.data = registry.with_style(spec, scored.data, sims=style.data)
        squad = None
        if spec.constraints.squad_places_free is not None:
            squad = tools.call("squad_as_of", registry.squad_as_of, spec.constraints.club_id, spec.as_of,
                               target_league=spec.constraints.target_league, con=cur)  # fmt: skip
            sol: Solution = tools.call("solve_spec", registry.solve_spec, spec, scored=scored.data, squad=squad.data,
                                       con=cur).data  # fmt: skip
        else:
            sol = tools.call("solve_spec", registry.solve_spec, spec, scored=scored.data, con=cur).data
        squad_frame = squad.data if squad is not None else None
        curve = None
        try:
            curve = tools.call("budget_curve", registry.budget_curve, spec, scored=scored.data, solution=sol,
                               squad=squad_frame).data  # fmt: skip
        except Exception as exc:
            _degrade(res, "budget curve", exc)

        # The answer exists from here on: store it, then add what the later steps can.
        res.solution = sol
        # A re-solve is stored as not requested from the start: a "pending" row, even for the moment before
        # the final write (or forever if that write fails), would let the page auto-fire a billed explain.
        if link:
            res.explanation_check, res.explanation_issue = "unavailable", NOT_REQUESTED_ISSUE
        else:
            res.explanation_check = "pending"
        parsed = res.parsed_spec.model_dump(mode="json") if res.parsed_spec else None
        view = None
        try:
            view = view_extras(spec, sol, scored.data, _bundle_label(scored.citations), squad=squad_frame,
                               budget_curve=curve)  # fmt: skip
        except Exception as exc:
            _degrade(res, "pool chart data", exc)
        first = {"explanation": None, "explanation_check": res.explanation_check, "parsed_spec": parsed, "view": view}
        if link:
            first["explanation_issue"] = res.explanation_issue
        solution_id = repo.insert_solution(db, spec_id, sol, {**first, **link_extra, **reader})
        res.status = "infeasible" if sol.status == "infeasible" else "ok"

        histories = {}
        for p in [*sol.picks, *([sol.runner_up] if sol.runner_up else [])]:
            try:
                histories[p.player_id] = tools.call(
                    "player_history", registry.player_history, p.player_id, spec.as_of, con=cur
                ).data
            except Exception as exc:
                _degrade(res, f"player_history for {p.name}", exc)
    finally:
        cur.close()

    bt = None
    try:
        bt = tools.call("backtest_spec", registry.backtest_spec, spec)
        res.backtest = bt.data
    except Exception as exc:
        _degrade(res, "backtest lookup", exc)
        res.backtest = {"available": False, "reason": f"backtest lookup failed ({type(exc).__name__})"}

    extra = [*pool.citations, *scored.citations, *(style.citations if style is not None else []),
             *(squad.citations if squad is not None else []), *(bt.citations if bt else [])]
    try:
        res.rigor = rigor.build(spec, sol, scored.data, histories=histories, extra_sources=extra, squad=squad_frame)
    except Exception as exc:
        _degrade(res, "rigor block", exc)
        try:
            res.rigor = rigor.build(spec, sol, None, extra_sources=extra)
        except Exception as exc2:
            _degrade(res, "fallback rigor block", exc2)

    payload = None
    try:
        sources = res.rigor["sources"] if res.rigor else extra
        payload = solution_payload(spec, sol, scored.data, res.backtest, sources, squad=squad_frame)
        res.solution_json = payload
    except Exception as exc:
        _degrade(res, "explanation payload", exc)

    wanted: Any = True
    explained_by: dict = {}  # filled by _explain when the offline summary wrote the explanation
    if explain_when is not None:
        try:
            wanted = explain_when(sol)
        except Exception as exc:
            wanted = False  # fail closed: a broken hook never turns into a billed call
            _degrade(res, "explain_when", exc)
    if payload is None and wanted:
        res.explanation_check, res.explanation_issue = "unavailable", NO_PAYLOAD
    elif wanted == DEFER:
        res.explanation_check, res.explanation_issue = "pending", None
    elif wanted == NOT_REQUESTED:
        res.explanation_check, res.explanation_issue = "unavailable", NOT_REQUESTED_ISSUE
    elif not wanted:
        res.explanation_check, res.explanation_issue = "skipped", None
    else:
        res.explanation, res.explanation_check, res.explanation_issue = _explain(explain, spec, payload, meter, db, run_id,
                                                                                 meta=explained_by)  # fmt: skip

    try:
        repo.update_solution(db, solution_id, sol, {
            "explanation": res.explanation,
            "explanation_check": res.explanation_check,
            "explanation_issue": res.explanation_issue,
            "solution_json": payload,
            "backtest": rigor.to_json(res.backtest),
            "rigor": rigor.to_json(res.rigor),
            "issues": list(res.issues),
            "parsed_spec": parsed,
            "view": view,
            **link_extra,
            **reader,
            **explained_by,
        })  # fmt: skip
    except Exception as exc:
        _degrade(res, "storing the explanation and rigor block", exc)


# ---------------------------------------------------------------- re-solve with a changed constraint


def _override(overrides: dict) -> dict:
    """Check `overrides` before any run is written. Returns only the keys given.

    - `max_non_eu`, `squad_places_free`, `max_over_29`: an int >= 0, or None (no cap, squad rule off, no limit);
      squad_places_free at most validator.MAX_SQUAD_PLACES (25), or the validator would store a clarification run.
    - `age_min`, `age_max`: an int from AGE_FLOOR to AGE_CEIL (15 to 45), or None for no bound; when both are
      given the range must not be empty. A preset sends both, so the other bound never lingers.
    - `foot`: "left", "right" or "both" (two-footed only), or None for any foot.
    - `budget_eur`: an int from MIN_RESOLVE_BUDGET_EUR to MAX_RESOLVE_BUDGET_EUR.
    - `target_league`: a league id in the data snapshot's vocabulary (e.g. "GB1"); never None, an ok Spec needs one.
    - `lam`, `kappa` (Weights): a number from 0 to MAX_RESOLVE_WEIGHT; `theta`: a number from 0 to 1.
    Bools are refused everywhere, never read as 0 or 1."""
    from backend.agent.validator import AGE_CEIL, AGE_FLOOR, MAX_SQUAD_PLACES

    if not isinstance(overrides, dict) or not overrides:
        raise ValueError("overrides must be a non-empty dict, e.g. {'max_non_eu': 1}")
    unknown = sorted(set(overrides) - RESOLVE_OVERRIDES - RESOLVE_WEIGHTS)
    if unknown:
        raise ValueError(f"cannot override {unknown}; supported: {sorted(RESOLVE_OVERRIDES | RESOLVE_WEIGHTS)}")
    out = {}
    for key, off in (("max_non_eu", "no cap"), ("squad_places_free", "squad rule off"), ("max_over_29", "no limit")):
        if key not in overrides:
            continue
        v = overrides[key]
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
            raise ValueError(f"{key} must be an integer >= 0 or None ({off}), not {v!r}")
        if key == "squad_places_free" and v is not None and v > MAX_SQUAD_PLACES:
            # The validator would turn this into a stored clarification run; refuse here so nothing is written.
            raise ValueError(f"squad_places_free must be at most {MAX_SQUAD_PLACES} (a whole squad list), not {v}")
        if key == "max_non_eu" and v is not None and v > repo.MAX_NON_EU:  # one cap range for every caller
            raise ValueError(f"max_non_eu must be at most {repo.MAX_NON_EU}, not {v}")
        out[key] = v
    for key in ("age_min", "age_max"):
        if key not in overrides:
            continue
        v = overrides[key]
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not AGE_FLOOR <= v <= AGE_CEIL):
            raise ValueError(f"{key} must be an age from {AGE_FLOOR} to {AGE_CEIL} or None (no bound), not {v!r}")
        out[key] = v
    if out.get("age_min") is not None and out.get("age_max") is not None and out["age_min"] > out["age_max"]:
        raise ValueError(f"the age range {out['age_min']} to {out['age_max']} is empty")
    if "foot" in overrides:
        v = overrides["foot"]
        if v is not None and v not in RESOLVE_FEET:
            raise ValueError(f"foot must be one of {list(RESOLVE_FEET)} or None (any foot), not {v!r}")
        out["foot"] = v
    if "budget_eur" in overrides:
        v = overrides["budget_eur"]
        if isinstance(v, bool) or not isinstance(v, int) or not MIN_RESOLVE_BUDGET_EUR <= v <= MAX_RESOLVE_BUDGET_EUR:
            raise ValueError(f"budget_eur must be whole euros from {MIN_RESOLVE_BUDGET_EUR:,} to "
                             f"{MAX_RESOLVE_BUDGET_EUR:,}, not {v!r}")  # fmt: skip
        out["budget_eur"] = v
    if "target_league" in overrides:
        v = overrides["target_league"]
        known = registry.vocab().competitions
        if not isinstance(v, str) or v not in known:
            raise ValueError(f"target_league must be a league id in the data ({', '.join(sorted(known))}), not {v!r}")
        out["target_league"] = v
    for key in sorted(RESOLVE_WEIGHTS & set(overrides)):
        v = overrides[key]
        hi = 1.0 if key == "theta" else MAX_RESOLVE_WEIGHT
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= hi:
            raise ValueError(f"{key} must be a number from 0 to {hi:g}, not {v!r}")
        out[key] = float(v)
    return out


def _split(ov: dict) -> tuple[dict, dict]:
    """(constraint overrides, weight overrides)."""
    return ({k: v for k, v in ov.items() if k not in RESOLVE_WEIGHTS},
            {k: v for k, v in ov.items() if k in RESOLVE_WEIGHTS})  # fmt: skip


def _age_text(lo: int | None, hi: int | None) -> str:
    """"23 or younger", "23 to 29", "18 or older", "any age": an age range in the words the Ask page uses."""
    if lo is None and hi is None:
        return "any age"
    if lo is None:
        return f"{hi} or younger"
    if hi is None:
        return f"{lo} or older"
    return f"age {lo}" if lo == hi else f"{lo} to {hi}"


def _foot_text(v: str | None) -> str:
    return {"left": "left-footed", "right": "right-footed", "both": "two-footed"}.get(v or "", "any foot")


def _over_29_text(v: int | None) -> str:
    if v is None:
        return "no limit"
    return "none over 29" if v == 0 else f"at most {v} over 29"


def _no_explain(spec: Spec, payload: dict) -> tuple[str, Usage]:
    raise AssertionError("resolve_run never calls the explainer; the explanation is written only on request")


SQUAD_NOTE_PREFIX = agent_memory.RESOLVE_SQUAD_NOTE  # "Squad places set to "; memory reads it to let the switch win
AGE_NOTE_PREFIX = "Age range set to "
FOOT_NOTE_PREFIX = "Foot set to "
OVER_29_NOTE_PREFIX = "Over-29 limit set to "
BUDGET_NOTE_PREFIX = "Budget set to "
LEAGUE_NOTE_PREFIX = "Target league set to "
WEIGHTS_NOTE_PREFIX = "Weights set to "


def _with_overrides(spec: Spec, ov: dict, notes: list[str]) -> Spec:
    """The Spec with the overridden constraints replaced; earlier re-solve notes (and parse-side drop notes) for
    the same constraints are dropped, so a chain of re-solves keeps one note per constraint."""
    cov, wov = _split(ov)
    c = spec.constraints.model_copy(update=cov)
    w = spec.weights.model_copy(update=wov)
    stale: tuple[str, ...] = ()
    if "max_non_eu" in ov:
        stale += (agent_memory.RESOLVE_NON_EU_NOTE, llm.NON_EU_DROPPED_NOTE)
    if "squad_places_free" in ov:
        stale += (SQUAD_NOTE_PREFIX, llm.SQUAD_DROPPED_NOTE)
    if "age_min" in ov or "age_max" in ov:
        stale += (AGE_NOTE_PREFIX,)
    if "foot" in ov:
        stale += (FOOT_NOTE_PREFIX,)
    if "max_over_29" in ov:
        stale += (OVER_29_NOTE_PREFIX,)
    if "budget_eur" in ov:
        stale += (BUDGET_NOTE_PREFIX,)
    if "target_league" in ov:
        stale += (LEAGUE_NOTE_PREFIX,)
    if wov:
        stale += (WEIGHTS_NOTE_PREFIX,)
    assumptions = [a for a in spec.assumptions if not a.startswith(stale)] + notes
    return spec.model_copy(deep=True, update={"constraints": c, "weights": w, "assumptions": assumptions})


def _with_cap(spec: Spec, cap: int | None, note: str) -> Spec:
    """The Spec with the non-EU cap replaced (`_with_overrides` for the cap alone)."""
    return _with_overrides(spec, {"max_non_eu": cap}, [note])


def _club_text(club_id: int | None) -> str:
    if club_id is None:
        return "none"
    name = agent_memory.club_name(club_id)
    return f"{name} (club {club_id})" if name else f"club {club_id}"


def _drift(before: Spec, after: Spec) -> list[str]:
    """What re-applying memory changed in the constraints since the source run, in plain words."""
    b, a = before.constraints, after.constraints
    out = []
    added = [p for p in a.exclude_player_ids if p not in b.exclude_player_ids]
    if added:
        out.append(f"{len(added)} more player{'s' if len(added) != 1 else ''} excluded")
    dropped = [p for p in b.exclude_player_ids if p not in a.exclude_player_ids]
    if dropped:
        out.append(f"{len(dropped)} player{'s' if len(dropped) != 1 else ''} no longer excluded")
    if a.max_non_eu != b.max_non_eu:  # overrides are applied to both sides, so this is memory's change
        out.append(f"non-EU cap {'none' if a.max_non_eu is None else a.max_non_eu} "
                   f"(was {'none' if b.max_non_eu is None else b.max_non_eu})")  # fmt: skip
    if a.squad_places_free != b.squad_places_free:
        out.append(f"free squad places {'rule off' if a.squad_places_free is None else a.squad_places_free} "
                   f"(was {'rule off' if b.squad_places_free is None else b.squad_places_free})")  # fmt: skip
    if a.age_max != b.age_max:
        out.append(f"maximum age {'none' if a.age_max is None else a.age_max} "
                   f"(was {'none' if b.age_max is None else b.age_max})")  # fmt: skip
    if a.target_league != b.target_league:
        out.append(f"target league {a.target_league} (was {b.target_league or 'none'})")
    if a.club_id != b.club_id:  # the club profile names another club (or none) since the source run
        out.append(f"club {_club_text(a.club_id)} (was {_club_text(b.club_id)})")
    rest = [k for k in type(a).model_fields
            if k not in {"exclude_player_ids", "age_max", "target_league", "max_non_eu", "squad_places_free", "club_id"}
            and getattr(a, k) != getattr(b, k)]  # fmt: skip
    out += [f"{k} changed" for k in rest]
    return out


def _as_parsed(stored: Spec, src: repo.SolutionRow | None, run_id: int) -> Spec:
    """The source run's Spec as parsed, before memory (`parsed_spec` in its stored solution), for a re-solve to
    apply the memory active now to, once. It takes the stored Spec's status ("ok"): any question the parse asked
    was answered by a profile default, and `validate` asks again for a gap that default no longer fills. A
    solution with no readable `parsed_spec` (stored before the key existed) gives the stored Spec, which already
    has the source run's memory in it."""
    raw = src.payload.get("parsed_spec") if src is not None else None
    if not raw:
        return stored
    try:
        parsed = Spec.model_validate(raw)
    except Exception:
        log.exception("run %s: the stored parsed_spec is unreadable; re-solving from the stored Spec", run_id)
        return stored
    return parsed.model_copy(deep=True, update={"status": stored.status, "clarification_question": None,
                                                "unsupported_reason": None})  # fmt: skip


def resolve_run(run_id: int, overrides: dict, *, db=None) -> RunResult:
    """Re-solve a stored run's Spec with changed constraints, with no LLM call, and store it as a new run.

    `overrides` supports `max_non_eu`, `squad_places_free`, `max_over_29`, `age_min`, `age_max`, `foot`,
    `budget_eur`, `target_league` and the weights `lam`, `kappa`, `theta` (checked by `_override`), alone or
    together. Anything else raises ValueError before a run is
    written; an unknown run, or one with no stored Spec, raises KeyError; a
    source Spec that is not "ok" (it asked a question or was unsupported) raises ValueError. So does an override
    the pipeline would turn into a stored question: an empty age range (after memory's stated maximum age), or
    the squad rule with no club in the club profile for the target league, or any other gap `validate` would ask
    about (a profile budget or position that answered the source parse and was removed since). Nothing is
    written then.

    The new run goes through `run_request` with a parse function that returns the source run's Spec as parsed
    (its stored `parsed_spec`, before memory; `_as_parsed`) with the override applied and no usage, so no parse
    call is made or billed. The pipeline applies the memory active now to it once, as for a watch re-solve: a
    player rejected since the source run stays out, and a preference or profile default removed since no
    longer applies. The override is noted in the Spec's assumptions, and the same note says when memory changed
    the other constraints since the source run or the data snapshot differs from the one the source run used.
    The stored `parsed_spec` of the new run is that un-baked Spec with the override, so a re-solve of it, or a
    watch made from it, also starts before memory. A source solution stored before `parsed_spec` existed is
    re-solved from its stored Spec. The stored solution carries `source_run_id`, `overrides` and
    `explanation_requested: False`, and the decision log gets a `resolve_run` row before the data tools.

    The explanation is not written: it is stored as "unavailable" with `NOT_REQUESTED_ISSUE`, so the run
    page does not fire the explain call on load. The user's Retry (`reopen_explanation`, POST
    /explain/{id}/retry) moves it to pending, and `explain_run` then makes the one billed call.
    No proposal is filed here (`run_request` files none; the Ask route queues the shortlist itself).
    """
    ov = _override(overrides)
    own_db = db is None
    db = db if db is not None else connect()
    try:
        run = repo.get_run(db, run_id)
        spec = repo.get_spec(db, run.spec_id) if run is not None and run.spec_id else None
        if spec is None:
            raise KeyError(run_id)
        if spec.status != "ok":
            raise ValueError(f"run {run_id} has no solved Spec to re-solve (its Spec is {spec.status})")

        def cap_text(v: int | None) -> str:
            return "no cap" if v is None else f"{v} non-EU place{'s' if v != 1 else ''}"

        def places_text(v: int | None) -> str:
            return "rule off" if v is None else f"{v} free registration place{'s' if v != 1 else ''}"

        # The re-solve starts from the source run's Spec as parsed, before memory, and the pipeline applies the
        # memory active now to it once, so a preference removed since the source run no longer applies.
        try:
            src = repo.latest_solution_for_spec(db, run.spec_id)
        except Exception:
            log.exception("run %s: reading the source run's solution failed", run_id)
            src = None
        base = _as_parsed(spec, src, run_id)

        c0 = spec.constraints  # what the source run solved: the "(was ...)" side of each note
        cov, wov = _split(ov)
        merged = c0.model_copy(update=cov)
        w0, w1 = spec.weights, spec.weights.model_copy(update=wov)
        asked = base.constraints.model_copy(update=cov)  # the override on the as-parsed Spec, before memory
        if asked.age_min is not None and asked.age_max is not None and asked.age_min > asked.age_max:
            raise ValueError(f"the age range {asked.age_min} to {asked.age_max} is empty")
        # The age range this re-solve will use, with the stated maximum age active now (not the source run's).
        ages = agent_memory.apply(base.model_copy(deep=True, update={
            "constraints": asked.model_copy(update={"club_id": None})}), db=db).constraints  # fmt: skip
        tail = f" on a re-solve of run R-{run_id:04d}; no new parse."
        notes = []
        if "max_non_eu" in ov:
            notes.append(f"{agent_memory.RESOLVE_NON_EU_NOTE}{cap_text(ov['max_non_eu'])} (was {cap_text(c0.max_non_eu)}){tail}")
        if "squad_places_free" in ov:
            notes.append(f"{SQUAD_NOTE_PREFIX}{places_text(ov['squad_places_free'])} "
                         f"(was {places_text(c0.squad_places_free)}){tail}")  # fmt: skip
        if "age_min" in ov or "age_max" in ov:
            notes.append(f"{AGE_NOTE_PREFIX}{_age_text(ages.age_min, ages.age_max)} "
                         f"(was {_age_text(c0.age_min, c0.age_max)}){tail}")  # fmt: skip
        if "foot" in ov:
            notes.append(f"{FOOT_NOTE_PREFIX}{_foot_text(merged.foot)} (was {_foot_text(c0.foot)}){tail}")
        if "max_over_29" in ov:
            notes.append(f"{OVER_29_NOTE_PREFIX}{_over_29_text(merged.max_over_29)} "
                         f"(was {_over_29_text(c0.max_over_29)}){tail}")  # fmt: skip
        if "budget_eur" in ov:
            notes.append(f"{BUDGET_NOTE_PREFIX}EUR {merged.budget_eur:,} (was EUR {c0.budget_eur:,}){tail}")
        if "target_league" in ov:
            notes.append(f"{LEAGUE_NOTE_PREFIX}{merged.target_league} (was {c0.target_league or 'none'}){tail}")
        if wov:
            def wtext(w) -> str:
                return ", ".join(f"{k} {getattr(w, k):g}" for k in ("lam", "kappa", "theta"))

            notes.append(f"{WEIGHTS_NOTE_PREFIX}{wtext(w1)} (was {wtext(w0)}){tail}")
        # What the pipeline will solve: the override on the as-parsed Spec, memory applied (club_id stripped
        # first, as the pipeline does), then validated. Compared with the source run's Spec plus the override, so
        # the override itself never reads as drift; the club compares against the one the profile names now.
        pre = spec.model_copy(deep=True, update={"constraints": merged, "weights": w1})
        trial = _with_overrides(base, ov, notes)  # the notes carry the switch lines memory reads
        bare = trial.model_copy(deep=True, update={"constraints": trial.constraints.model_copy(update={"club_id": None})})
        after = agent_memory.apply(bare, db=db)
        a = after.constraints
        # Refuse here what the pipeline would turn into a stored question, so a refused re-solve changes nothing.
        if a.age_min is not None and a.age_max is not None and a.age_min > a.age_max:
            raise ValueError(f"the age range {a.age_min} to {a.age_max} is empty once memory applies the stated "
                             f"maximum age {a.age_max}")  # fmt: skip
        if a.squad_places_free is not None and a.club_id is None:
            raise ValueError("the squad rule reads your club's squad, and the club profile names no club in "
                             f"{a.target_league or 'this league'}; set the club in the club profile first")  # fmt: skip
        checked = validate(after, registry.vocab())
        if checked.status != "ok":  # e.g. the profile budget that answered the source parse was removed since
            why = checked.clarification_question or checked.unsupported_reason or checked.status
            raise ValueError(f"the problem now needs an answer before it can be solved (\"{why}\")")
        changed = _drift(pre, checked)
        if changed:
            notes[-1] += f" Memory changed since run R-{run_id:04d}: {', '.join(changed)}, so the pool differs too."
        try:
            dv_now = registry.data_version()
        except Exception:
            dv_now = None
        if run.data_version and dv_now and dv_now != run.data_version:
            notes[-1] += (f" The data snapshot changed since run R-{run_id:04d} ({run.data_version} to {dv_now}), "
                          "so values and prices may differ too.")
        # Stored by the pipeline as this run's `parsed_spec`: un-baked, so a re-solve of it or a watch made from it
        # also applies only the memory active at its own solve.
        target = _with_overrides(base, ov, notes)

        def same_spec(text: str, a: date, mem: list[str]):
            return target.model_copy(deep=True), None  # no usage: no parse row, nothing billed

        link: dict = {"source_run_id": run_id, "overrides": ov}
        reader: dict | None = None
        # carry the reader label: the re-solve reuses the source run's Spec, read by the same reader
        if src is not None and src.payload.get("reader"):
            reader = {"reader": src.payload["reader"], "reader_reason": src.payload.get("reader_reason")}
        return run_request(target.source_text, target.as_of, "user", parse=same_spec, explain=_no_explain, db=db,
                           explain_when=lambda sol: NOT_REQUESTED, link=link, reader=reader)  # fmt: skip
    finally:
        if own_db:
            try:
                db.close()
            except Exception:
                pass


# ---------------------------------------------------------------- the deferred explanation


@dataclass
class ExplainOutcome:
    run_id: int
    explanation: str | None
    explanation_check: str
    explanation_issue: str | None
    called: bool = False  # True when this call made (and billed) the explain request
    cost_usd: float = 0.0


def _outcome(run_id: int, payload: dict, called: bool = False, cost: float = 0.0) -> ExplainOutcome:
    return ExplainOutcome(run_id, payload.get("explanation"), payload.get("explanation_check") or "skipped",
                          payload.get("explanation_issue"), called, cost)  # fmt: skip


def _store_terminal(db, sid: int, token: str, fields: dict, run_id: int) -> bool | None:
    """Write the result under the claim, retrying once. True: written. False: the claim is no longer ours
    (a later request owns the row), so nothing is written. None: both writes failed."""
    for attempt in (1, 2):
        try:
            return repo.finish_explanation(db, sid, token, fields)
        except Exception:
            log.exception("run %s: storing the explanation failed (attempt %s)", run_id, attempt)
    return None


def _bill(db, run_id: int, row: dict, ms: int) -> None:
    """Add the explain call's usage and duration to the run row, retrying once (the UPDATE is atomic)."""
    for attempt in (1, 2):
        try:
            repo.add_run_usage(db, run_id, models=(row["model"] or "").split(","), input_tokens=row["input_tokens"],
                               output_tokens=row["output_tokens"], cache_read_tokens=row["cache_read_tokens"],
                               cache_write_tokens=row["cache_write_tokens"], cost_usd=row["cost_usd"], latency_ms=ms)  # fmt: skip
            return
        except Exception:
            log.exception("run %s: adding the explanation's cost to the run failed (attempt %s)", run_id, attempt)


def explain_run(run_id: int, *, explain: ExplainFn | None = None, db=None) -> ExplainOutcome:
    """Explain a stored run whose explanation is pending (a run made with `explain_when=defer_explain`).

    At most one model call per pending state: the stored solution is claimed atomically
    (`repo.claim_explanation`), so a second request, tab or re-render gets the stored state back without
    calling the model. A "running" claim is never taken over; once older than `CLAIM_STALE_S` it ends as
    "unavailable" (`STALE_ISSUE`) with no call. "passed", "failed", "unavailable" and "skipped" are
    returned as stored; the user's Retry (`reopen_explanation`) moves failed or unavailable back to pending.

    The call goes through `_explain`, so its numbers are checked against the stored `solution_json` (as
    shown), it is logged as an `explain` tool call, and its tokens, cost and duration are added to the run
    row (`repo.add_run_usage`) before the result is stored. Every exit after the claim ends in a terminal
    state: the result is written under the claim (compare-and-set, so a slow holder never overwrites a
    later result), retried once, and if that fails "unavailable" (`UNSAVED_ISSUE`) is written instead. If
    even that fails, the claim goes stale and ends as above, never billed again. Nothing raises except
    KeyError for an unknown run or a run without a stored solution.
    """
    explain = explain or offline_parse.default_explain()
    own_db = db is None
    db = db if db is not None else connect()
    try:
        run = repo.get_run(db, run_id)
        srow = repo.latest_solution_for_spec(db, run.spec_id) if run is not None and run.spec_id else None
        if srow is None:
            raise KeyError(run_id)
        check0 = srow.payload.get("explanation_check")
        token = None
        if check0 == "running":
            repo.expire_explanation_claim(db, srow.id, CLAIM_STALE_S, STALE_ISSUE)
        elif check0 == "pending":
            token = repo.claim_explanation(db, srow.id)
        if token is None:
            fresh = repo.get_solution(db, srow.id)
            return _outcome(run_id, fresh.payload if fresh else srow.payload)

        meter = _Meter()
        called = False
        by: dict = {}
        t0 = time.perf_counter()
        text, check, issue = None, "unavailable", NO_PAYLOAD
        try:
            srow = repo.get_solution(db, srow.id) or srow  # re-read under the claim
            spec = repo.get_spec(db, run.spec_id)
            payload = srow.payload.get("solution_json")
            if spec is not None and payload is not None:
                called = True
                text, check, issue = _explain(explain, spec, payload, meter, db, run_id, meta=by)
        except Exception as exc:
            log.exception("run %s: the explanation step failed", run_id)
            text, check = None, "unavailable"
            issue = (f"No explanation: the explanation step failed on the server ({type(exc).__name__}). "
                     "The decision above stands; Retry the explanation to try once more.")  # fmt: skip
        ms = round((time.perf_counter() - t0) * 1000)
        row = meter.row()
        if called:
            _bill(db, run_id, row, ms)
        # explained_by is always written, so a Retry with a key set clears an earlier offline label.
        fields = {"explanation": text, "explanation_check": check, "explanation_issue": issue,
                  "explained_by": by.get("explained_by"), "explained_by_reason": by.get("explained_by_reason")}
        if "explanation_requested" in srow.payload:  # a re-solve: the user has now asked for it
            fields["explanation_requested"] = True
        written = _store_terminal(db, srow.id, token, fields, run_id)
        if written is None:
            written = _store_terminal(db, srow.id, token, {"explanation": None, "explanation_check": "unavailable",
                                                           "explanation_issue": UNSAVED_ISSUE}, run_id)  # fmt: skip
        try:
            fresh = repo.get_solution(db, srow.id)
        except Exception:
            fresh = None
        if fresh is not None and fresh.payload.get("explanation_check") != "running":
            return _outcome(run_id, fresh.payload, called, row["cost_usd"])
        return ExplainOutcome(run_id, None, "unavailable", UNSAVED_ISSUE, called, row["cost_usd"])
    finally:
        if own_db:
            try:
                db.close()
            except Exception:
                pass


def reopen_explanation(run_id: int, *, db=None) -> bool:
    """The user's Retry: move a failed or unavailable explanation back to pending. KeyError for an unknown run.

    Only the explain step runs again (`explain_run`, still claimed once at a time); the parse, the solve and
    the run's other figures are untouched. A passed, running or pending explanation is left alone."""
    own_db = db is None
    db = db if db is not None else connect()
    try:
        run = repo.get_run(db, run_id)
        srow = repo.latest_solution_for_spec(db, run.spec_id) if run is not None and run.spec_id else None
        if srow is None:
            raise KeyError(run_id)
        return repo.reopen_explanation(db, srow.id)
    finally:
        if own_db:
            try:
                db.close()
            except Exception:
                pass
