"""One request end to end: parse, validate, pool, score, solve, explain, rigor, store. A plain state machine.

`run_request` never raises. Every outcome is a stored run with a status:
- ok: solved (optimal or infeasible; the Solution says which);
- needs_clarification / unsupported: the Spec says what is missing or out of scope;
- error: the parse call failed (missing key, API error, refusal, invalid output) or a tool failed.
  The message is plain and written for the user. There is no retry with another model.

Cost: tokens of every billed call, including calls that failed after billing (`LLMError.usage`), are
summed into the run row with an estimated USD cost from the price table in `backend/config.py`.

The explanation is checked: every number in it must be in the JSON the explainer was given
(`llm.ungrounded_numbers`). If it is not, the explanation is dropped, `explanation_check` is
"failed" and the caller shows the solver table only. The check runs here as well as inside
`llm.explain`, so an injected explainer cannot bypass it.

The app never reads a .env file: ANTHROPIC_API_KEY comes from the process environment only.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Literal

import anthropic
import pandas as pd

from backend.agent import llm, rigor
from backend.agent.cost import Usage, cost_usd
from backend.agent.spec import Spec
from backend.agent.validator import Vocab, load_vocab, validate
from backend.solver.solution import Pick, Solution
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry
from backend.tools.registry import ToolError, ToolLog

log = logging.getLogger(__name__)

ParseFn = Callable[[str, date, list[str]], tuple[Spec, Usage]]
ExplainFn = Callable[[Spec, dict], tuple[str, Usage]]
ExplanationCheck = Literal["passed", "failed", "unavailable", "skipped"]

FIT_THRESHOLD_MINUTES = 900
KEY_HELP = (
    "Set it in the shell that starts the app, for example `export ANTHROPIC_API_KEY=sk-ant-...`, then restart "
    "`uv run tda serve`. The app reads the key from the environment only; it does not load .env files."
)


@dataclass
class RunResult:
    run_id: int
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


# ---------------------------------------------------------------- explain payload


def _int(v: Any) -> int | None:
    return None if v is None or pd.isna(v) else int(round(float(v)))


def _r(v: Any, nd: int = 3) -> float | None:
    return None if v is None or pd.isna(v) else round(float(v), nd)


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
        })  # fmt: skip
    return d


def _season(y: int) -> str:
    return f"{y}/{str(y + 1)[-2:]}"


def solution_payload(spec: Spec, sol: Solution, scored: pd.DataFrame, backtest: dict | None, sources: list) -> dict:
    """The JSON the explainer sees and the only source of numbers it may quote. No ids, no LP text."""
    c = spec.constraints
    by_id = scored.set_index("player_id") if len(scored) else None

    def pj(p: Pick) -> dict:
        row = by_id.loc[p.player_id] if by_id is not None and p.player_id in by_id.index else None
        return _pick_json(p, row)

    # Seasons by the year of as_of: a summer or spring decision looks at the season that ends before it
    # (evidence), the one that starts next (fit), and the one that ends at the outcome date.
    y = spec.as_of.year
    try:
        outcome = spec.as_of.replace(year=spec.as_of.year + 2)
    except ValueError:
        outcome = spec.as_of.replace(year=spec.as_of.year + 2, day=28)
    changed = [s for s in sol.sensitivity if s.get("changed")]
    out: dict[str, Any] = {
        "decision_date": spec.as_of.isoformat(),
        "outcome_date": outcome.isoformat(),
        "horizon_months": rigor.GROWTH_HORIZON_MONTHS,
        "interval_level_pct": int(100 * rigor.INTERVAL_LEVEL),
        "quantiles_pct": [10, 50, 90],
        "seasons": {"evidence": _season(y - 1), "next": _season(y), "outcome": _season(y + 1)},
        "problem_type": spec.problem_type,
        "budget_eur": c.budget_eur,
        "positions": [{"position": s.position, "count": s.count} for s in c.slots],
        "target_league": c.target_league,
        "source_leagues": list(c.source_leagues),
        "age_min": c.age_min,
        "age_max": c.age_max,
        "foot": c.foot,
        "max_over_29": c.max_over_29,
        "min_prev_minutes": c.min_prev_minutes,
        "fit_threshold_minutes": FIT_THRESHOLD_MINUTES,
        "weights": {"lam": spec.weights.lam, "kappa": spec.weights.kappa},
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
        out["backtest"] = {k: backtest.get(k) for k in ("problem_type", "positions", "headline")}
    return out


# ---------------------------------------------------------------- the run


def _default_as_of(vocab: Vocab) -> date:
    return min(date.today(), vocab.data_end)


def _explain(explain: ExplainFn, spec: Spec, payload: dict, meter: _Meter) -> tuple[str | None, ExplanationCheck, str | None]:
    try:
        text, usage = explain(spec, payload)
    except llm.ExplanationNotGrounded as exc:
        meter.add(exc.usage)
        return None, "failed", str(exc)
    except llm.LLMError as exc:
        meter.add(exc.usage)
        return None, "unavailable", _llm_message(exc)
    except anthropic.APIError as exc:
        return None, "unavailable", _api_message(exc)
    meter.add(usage)
    bad = llm.ungrounded_numbers(text, payload)
    if bad:
        return None, "failed", f"explanation quotes numbers not in the solution: {', '.join(bad)}"
    return text, "passed", None


def run_request(
    text: str,
    as_of: date | None = None,
    trigger: Literal["user", "schedule", "event"] = "user",
    *,
    parse: ParseFn | None = None,
    explain: ExplainFn | None = None,
    db=None,
    vocab: Vocab | None = None,
) -> RunResult:
    """Run one request and store it. `parse`/`explain` default to the live LLM calls; tests inject fakes.

    as_of defaults to min(today, the snapshot's last valuation date). `db` is an open SQLite
    connection (default: `state/app.db`).
    """
    parse = parse or llm.parse_request
    explain = explain or llm.explain
    own_db = db is None
    db = db if db is not None else connect()
    t0 = time.perf_counter()
    meter = _Meter()
    dv = None
    try:
        dv = registry.data_version()
    except Exception:  # the snapshot is missing: the run still records the error below
        pass
    run_id = repo.insert_run(db, trigger, dv)
    res = RunResult(run_id=run_id, spec=None, solution=None, explanation=None, rigor=None, error=None,
                    status="running", data_version=dv)  # fmt: skip
    spec_id = None
    try:
        vocab = vocab or load_vocab()
        as_of = as_of or _default_as_of(vocab)
        memory = [line] if (line := repo.club_profile_line(db)) else []

        spec, usage = parse(text, as_of, memory)
        meter.add(usage)
        spec = validate(spec, vocab)  # idempotent; guards an injected parser
        res.spec = spec
        spec_id = repo.insert_spec(db, spec)
        repo.update_run(db, run_id, spec_id=spec_id)
        if spec.status != "ok":
            res.status = spec.status
            res.rigor = rigor.build(spec, None, None)
            return res

        tools = ToolLog(db, run_id)
        cur = registry.duck()
        try:
            pool = tools.call("query_players", registry.query_players, spec, con=cur)
            scored = tools.call(
                "estimate_value", registry.estimate_value, pool.data["player_id"].tolist(), spec.as_of,
                target_league=spec.constraints.target_league, pool=pool.data, con=cur,
            )  # fmt: skip
            scored.data.attrs["data_version"] = dv or scored.data.attrs.get("data_version")
            solved = tools.call("solve_spec", registry.solve_spec, spec, scored=scored.data, con=cur)
            sol: Solution = solved.data
            histories = {}
            for p in [*sol.picks, *([sol.runner_up] if sol.runner_up else [])]:
                histories[p.player_id] = tools.call("player_history", registry.player_history, p.player_id, spec.as_of, con=cur).data
            bt = tools.call("backtest_spec", registry.backtest_spec, spec)
        finally:
            cur.close()

        res.solution, res.backtest = sol, bt.data
        extra = [*pool.citations, *scored.citations, *bt.citations]
        res.rigor = rigor.build(spec, sol, scored.data, histories=histories, extra_sources=extra)
        payload = solution_payload(spec, sol, scored.data, bt.data, res.rigor["sources"])
        res.solution_json = payload
        res.explanation, res.explanation_check, res.explanation_issue = _explain(explain, spec, payload, meter)
        repo.insert_solution(db, spec_id, sol, {
            "explanation": res.explanation,
            "explanation_check": res.explanation_check,
            "explanation_issue": res.explanation_issue,
            "solution_json": payload,
            "backtest": rigor.to_json(bt.data),
            "rigor": rigor.to_json(res.rigor),
        })  # fmt: skip
        res.status = "ok"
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
    finally:
        row = meter.row()
        res.cost_usd = row["cost_usd"]
        try:
            repo.update_run(db, run_id, status=res.status, error=res.error,
                            latency_ms=round((time.perf_counter() - t0) * 1000), **row)  # fmt: skip
        finally:
            if own_db:
                db.close()
    return res
