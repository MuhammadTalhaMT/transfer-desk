"""Orchestrator tests. The LLM is faked by injecting parse/explain callables; the data and models are real.

No test calls the Anthropic API: the missing-key test uses the real `parse_request` with the key unset,
which raises before any client is built, and the no-key default test runs the offline reader.
"""

from __future__ import annotations

from datetime import date

import sqlite3

import anthropic
import httpx
import pytest

from backend.agent import llm, rigor
from backend.agent import memory as agent_memory
from backend.agent.cost import Usage, cost_usd
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.agent.validator import load_vocab
from backend.data.citation import Citation
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

PDF_QUERY = "we need a left back under 3M EUR who fits LaLiga"
AS_OF = date(2022, 7, 1)
MODEL = "claude-opus-5-5"
PARSE_USAGE = Usage(MODEL, input_tokens=1200, output_tokens=300, cache_read_tokens=4000, cache_write_tokens=0)
EXPLAIN_USAGE = Usage(MODEL, input_tokens=2500, output_tokens=450)
DATA_TOOLS = {"query_players", "estimate_value", "solve_spec", "backtest_spec"}
LLM_TOOLS = {"parse_request", "explain"}  # billed model calls, logged with their own duration and tokens


def pdf_spec(as_of: date, **constraints) -> Spec:
    c = {"budget_eur": 3_000_000, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1"} | constraints
    return Spec(
        problem_type="sign_one",
        as_of=as_of,
        constraints=Constraints(**c),
        assumptions=["'fits LaLiga' read as the buying club playing in LaLiga (ES1)."],
        status="ok",
        source_text=PDF_QUERY,
    )


def fake_parse(text, as_of, memory):
    return pdf_spec(as_of), PARSE_USAGE


def grounded_explain(spec, payload):
    p = payload["picks"][0]
    lo, hi = p["value_range_24m_eur_80pct"]
    text = (
        f"{p['name']} is the pick at a proxied price of EUR {p['price_eur']:,} against a budget of "
        f"EUR {payload['budget_eur']:,}, decided as of {payload['decision_date']}. The 80% range for his value "
        f"on {payload['outcome_date']} is EUR {lo:,} to EUR {hi:,}. P(beat pool) is {p['p_beat_pool']} and "
        f"P({payload['fit_threshold_minutes']}+ league minutes in {payload['seasons']['fit']}) is {p['p_fit']}."
    )
    return text, EXPLAIN_USAGE


@pytest.fixture(scope="module", autouse=True)
def no_real_backtest_report(tmp_path_factory):
    """Keep tests independent of whatever reports/backtest.json holds today."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "BACKTEST_JSON", tmp_path_factory.mktemp("reports") / "backtest.json")
        yield


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "app.db")
    yield con
    con.close()


@pytest.fixture(scope="module")
def pdf_run(tmp_path_factory):
    con = connect(tmp_path_factory.mktemp("state") / "app.db")
    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=grounded_explain, db=con)
    yield con, res
    con.close()


def test_run_logs_tool_calls(pdf_run):
    con, res = pdf_run
    assert res.error is None, res.error
    assert res.status == "ok"
    run = repo.get_run(con, res.run_id)
    assert run.status == "ok"
    assert run.cost_usd >= 0
    assert run.cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(EXPLAIN_USAGE))
    assert (run.input_tokens, run.output_tokens, run.cache_read_tokens) == (3700, 750, 4000)
    assert run.latency_ms > 0 and run.spec_id is not None and run.data_version
    calls = repo.list_tool_calls(con, res.run_id)
    assert len(calls) >= 4
    assert DATA_TOOLS <= {c.tool for c in calls}
    assert all(c.duration_ms is not None and c.result_hash for c in calls)
    assert all(c.citations for c in calls if c.tool in {"query_players", "estimate_value", "solve_spec"})
    assert res.solution.status == "optimal" and len(res.solution.picks) == 1
    assert res.explanation_check == "passed" and res.explanation
    stored = repo.latest_solution_for_spec(con, run.spec_id)
    assert stored.solution.picks[0].player_id == res.solution.picks[0].player_id
    assert stored.payload["explanation_check"] == "passed"


def test_llm_cannot_inject_numbers(db):
    def inventive_explain(spec, payload):
        return f"Sign {payload['picks'][0]['name']} now: he will be worth EUR 41,250,000 by 2024.", EXPLAIN_USAGE

    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=inventive_explain, db=db)
    assert res.status == "ok" and res.solution.status == "optimal"
    assert res.explanation_check == "failed"
    assert res.explanation is None  # the UI shows the solver table only
    assert "41,250,000" in res.explanation_issue
    assert res.solution_json["picks"][0]["name"] == res.solution.picks[0].name
    stored = repo.latest_solution_for_spec(db, repo.get_run(db, res.run_id).spec_id)
    assert stored.payload["explanation_check"] == "failed" and stored.payload["explanation"] is None


def test_explanation_not_grounded_keeps_usage(db):
    spent = Usage(MODEL, input_tokens=5000, output_tokens=900)

    def stubborn_explain(spec, payload):
        raise llm.ExplanationNotGrounded("explanation still quotes ungrounded numbers: ['7']", usage=spent)

    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=stubborn_explain, db=db)
    assert res.status == "ok" and res.explanation is None and res.explanation_check == "failed"
    assert repo.get_run(db, res.run_id).cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(spent))


def test_missing_api_key(db, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    res = run_request(PDF_QUERY, AS_OF, parse=llm.parse_request, db=db)  # the real parser, no network
    assert res.status == "error"
    assert "ANTHROPIC_API_KEY" in res.error and "export ANTHROPIC_API_KEY" in res.error
    assert ".env" in res.error
    run = repo.get_run(db, res.run_id)
    assert run.status == "error" and run.error == res.error and run.cost_usd == 0
    assert repo.list_tool_calls(db, res.run_id) == []


def test_no_key_defaults_to_offline_reader(db, monkeypatch):
    """No key and nothing injected: the offline reader parses and summarises, at zero cost, and says so."""
    from backend.agent.offline_parse import OFFLINE_MODEL
    from backend.agent.orchestrator import resolve_run

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TDA_PARSER", raising=False)
    res = run_request(PDF_QUERY, AS_OF, db=db)
    assert res.status == "ok", res.error
    assert res.explanation_check == "passed" and res.explanation
    run = repo.get_run(db, res.run_id)
    assert run.cost_usd == 0 and OFFLINE_MODEL in (run.model or "")
    srow = repo.latest_solution_for_spec(db, run.spec_id)
    assert srow.payload["reader"] == "offline" and srow.payload["reader_reason"] == "no_key"
    assert srow.payload["explained_by"] == "offline"
    again = resolve_run(res.run_id, {"max_non_eu": 1}, db=db)  # a re-solve reuses the Spec, so keeps the label
    srow2 = repo.latest_solution_for_spec(db, repo.get_run(db, again.run_id).spec_id)
    assert srow2.payload["reader"] == "offline"


def test_no_key_squad_fill_summary_passes_the_check(db, monkeypatch):
    """A real squad fill with no key: the figure-only summary passes the orchestrator's number check."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TDA_PARSER", raising=False)
    res = run_request("We need two centre-backs for LaLiga with a shared budget of 25M euros.", AS_OF, db=db)
    assert res.status == "ok", res.error
    assert res.explanation_check == "passed", res.explanation_issue
    picks = repo.latest_solution_for_spec(db, repo.get_run(db, res.run_id).spec_id).solution.picks
    assert len(picks) == 2 and all(p.name in res.explanation for p in picks)


def _response(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


def test_auth_error_becomes_error_status(db):
    def rejected(text, as_of, memory):
        raise anthropic.AuthenticationError("invalid x-api-key", response=_response(401), body=None)

    res = run_request(PDF_QUERY, AS_OF, parse=rejected, db=db)
    assert res.status == "error" and "ANTHROPIC_API_KEY" in res.error and "export" in res.error


@pytest.mark.parametrize(
    "exc",
    [
        anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")),
        anthropic.InternalServerError("overloaded", response=_response(529), body=None),
    ],
)
def test_api_errors_never_escape(db, exc):
    def failing(text, as_of, memory):
        raise exc

    res = run_request(PDF_QUERY, AS_OF, parse=failing, db=db)
    assert res.status == "error" and res.error and "Traceback" not in res.error
    assert repo.get_run(db, res.run_id).status == "error"


def test_llm_error_usage_is_costed(db):
    billed = Usage(MODEL, input_tokens=1000, output_tokens=50, cache_write_tokens=3000)

    def refused(text, as_of, memory):
        raise llm.ParseRefused("model declined the request: None", usage=billed)

    res = run_request(PDF_QUERY, AS_OF, parse=refused, db=db)
    run = repo.get_run(db, res.run_id)
    assert res.status == "error" and "declined" in res.error
    assert (run.input_tokens, run.output_tokens, run.cache_write_tokens) == (1000, 50, 3000)
    assert run.cost_usd == pytest.approx(cost_usd(billed)) and run.cost_usd > 0


def test_rigor_keys(pdf_run):
    _, res = pdf_run
    assert set(res.rigor) == set(rigor.KEYS)
    assert res.rigor["sources"] and all(isinstance(s, Citation) for s in res.rigor["sources"])
    assert {s.table for s in res.rigor["sources"]} >= {"players", "player_valuations", "model"}
    assert res.rigor["formulation"]["status"] == "optimal" and "budget" in res.rigor["formulation"]["constraints"][0]
    assert res.rigor["runner_up"]["pick"].player_id == res.solution.runner_up.player_id
    assert res.rigor["runner_up"]["deciding_constraint"] == res.solution.deciding_constraint
    assert any(a["source"] == "parse" for a in res.rigor["assumptions"])
    assert all(a["breaks_if"] for a in res.rigor["assumptions"])
    assert res.rigor["open_questions"]
    for d in res.rigor["disagreements"]:
        assert d["text"] and all(isinstance(c, Citation) for c in d["citations"])


def test_citations_carry_data_version(pdf_run):
    _, res = pdf_run
    dv = registry.data_version()
    cites = [c for p in res.solution.picks for c in p.citations] + res.rigor["sources"]
    assert cites and all(c.data_version == dv for c in cites if c.table != "reports/backtest.json")


def test_rigor_present_when_clarifying(db):
    def vague(text, as_of, memory):
        spec = pdf_spec(as_of, budget_eur=0)
        return spec.model_copy(update={"status": "needs_clarification", "clarification_question": "What is the budget?"}), PARSE_USAGE

    res = run_request("we need a left back", AS_OF, parse=vague, db=db)
    assert res.status == "needs_clarification" and res.solution is None
    assert set(res.rigor) == set(rigor.KEYS)
    assert any("budget" in q for q in res.rigor["open_questions"])
    assert repo.get_run(db, res.run_id).status == "needs_clarification"


def test_live_default_as_of(db):
    seen = {}

    def capture(text, as_of, memory):
        seen["as_of"] = as_of
        return pdf_spec(as_of).model_copy(update={"status": "needs_clarification", "clarification_question": "?"}), PARSE_USAGE

    run_request(PDF_QUERY, parse=capture, db=db)
    assert seen["as_of"] == min(date.today(), load_vocab().data_end)


def test_club_profile_memory_is_passed(db):
    repo.set_club_profile(db, "GB1", "Premier League")
    repo.set_club_profile(db, "ES1", "LaLiga")  # replaces the first
    seen = {}

    def capture(text, as_of, memory):
        seen["memory"] = memory
        spec = pdf_spec(as_of).model_copy(
            update={"status": "needs_clarification", "clarification_question": "?", "applied_from_memory": memory}
        )
        return spec, PARSE_USAGE

    res = run_request("a left back under 3M EUR", AS_OF, parse=capture, db=db)
    assert seen["memory"] == ["Our club plays in LaLiga (ES1)"]
    assert res.spec.applied_from_memory == ["Our club plays in LaLiga (ES1)"]


def test_pool_filtered_to_source_leagues():
    pool = registry.query_players(pdf_spec(AS_OF, source_leagues=["NL1"])).data
    assert len(pool) > 0 and set(pool["league_id"]) == {"NL1"}
    assert pool.attrs["data_version"] == registry.data_version()


def test_backtest_spec_missing_report(tmp_path):
    out = registry.backtest_spec(pdf_spec(AS_OF), path=tmp_path / "backtest.json").data
    assert out["available"] is False


def test_model_date_too_early_is_plain_error(db):
    def early(text, as_of, memory):
        return pdf_spec(date(2015, 7, 1)), PARSE_USAGE

    res = run_request(PDF_QUERY, date(2015, 7, 1), parse=early, db=db)
    assert res.status == "error" and "2018-07-01" in res.error
    calls = repo.list_tool_calls(db, res.run_id)
    calls = [c for c in calls if c.tool not in LLM_TOOLS]  # the parse call is on the trace too
    assert [c.tool for c in calls] == ["query_players", "estimate_value"] and "error" in calls[-1].args


def test_fee_vs_value_disagreement_from_real_transfer():
    """A player whose last move before as_of carried a fee gets a fee-vs-market-value disagreement, cited."""
    from backend.solver.solution import Pick, Solution

    as_of = date(2026, 6, 12)
    hist = registry.player_history(594227, as_of).data  # moved for a fee on 2022-07-01
    paid = [t for t in hist["transfers"] if (t["fee_eur"] or 0) > 0 and (t["mv_at_transfer_eur"] or 0) > 0]
    assert paid
    pick = Pick(player_id=594227, name=hist["name"], sub_position="Left-Back", price_eur=1.0, ev_eur=2.0,
                growth_q10=0.0, growth_q50=0.1, growth_q90=0.2, p_fit=0.5, p_beat_pool=0.5, objective_contrib=1.0)
    block = rigor.build(pdf_spec(as_of), Solution(status="optimal", picks=[pick]), None, histories={594227: hist})
    (d,) = [d for d in block["disagreements"] if d["kind"] == "fee_vs_market_value"]
    assert d["fee_eur"] == float(paid[-1]["fee_eur"]) and d["market_value_eur"] == float(paid[-1]["mv_at_transfer_eur"])
    assert d["citations"][0].table == "transfers" and d["citations"][0] in block["sources"]


def test_infeasible_budget_is_answered_not_raised(db):
    def broke(text, as_of, memory):
        return pdf_spec(as_of, budget_eur=1), PARSE_USAGE

    res = run_request("a left back for 1 euro who fits LaLiga", AS_OF, parse=broke, explain=grounded_explain_any, db=db)
    assert res.status == "infeasible" and res.error is None
    assert repo.get_run(db, res.run_id).status == "infeasible"
    assert res.solution.status == "infeasible" and res.solution.picks == [] and res.solution.runner_up is None
    assert "budget" in res.solution.binding_constraints
    assert set(res.rigor) == set(rigor.KEYS)
    assert any("relaxation" in q and "budget" in q for q in res.rigor["open_questions"])
    assert res.solution_json["picks"] == [] and res.solution_json["deciding_constraint"]
    assert res.explanation_check == "passed"
    stored = repo.latest_solution_for_spec(db, repo.get_run(db, res.run_id).spec_id)
    assert stored.solution.status == "infeasible"


def grounded_explain_any(spec, payload):
    """Explains an infeasible answer using only payload figures."""
    return (f"No left back fits a budget of EUR {payload['budget_eur']:,} as of {payload['decision_date']}. "
            f"{payload['deciding_constraint']}"), EXPLAIN_USAGE


# ---- no run left running, degraded steps after the solver, backtest as-of, seasons, bundles

import json
import threading

from backend.agent import orchestrator


def clarify(text, as_of, memory):
    spec = pdf_spec(as_of).model_copy(update={"status": "needs_clarification", "clarification_question": "?"})
    return spec, PARSE_USAGE


def test_interrupt_is_recorded_then_reraised(db):
    def interrupted(text, as_of, memory):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_request(PDF_QUERY, AS_OF, parse=interrupted, db=db)
    (run,) = repo.list_runs(db)
    assert run.status == "error" and "Interrupted" in run.error and run.latency_ms is not None


def _failing_final_write(monkeypatch, failures: int):
    real, seen = repo.update_run, {"n": 0}

    def flaky(con, run_id, **fields):
        if "status" in fields and seen["n"] < failures:
            seen["n"] += 1
            raise __import__("sqlite3").OperationalError("database is locked")
        return real(con, run_id, **fields)

    monkeypatch.setattr(repo, "update_run", flaky)
    monkeypatch.setattr(orchestrator.time, "sleep", lambda s: None)
    return seen


def test_final_write_is_retried_once(db, monkeypatch):
    seen = _failing_final_write(monkeypatch, failures=1)
    res = run_request(PDF_QUERY, AS_OF, parse=clarify, db=db)
    assert seen["n"] == 1 and res.issues == []
    assert repo.get_run(db, res.run_id).status == "needs_clarification"


def test_final_write_failing_twice_logs_and_returns(db, monkeypatch, capsys):
    _failing_final_write(monkeypatch, failures=2)
    res = run_request(PDF_QUERY, AS_OF, parse=clarify, db=db)  # no exception
    assert res.status == "needs_clarification" and "failed twice" in res.issues[0]
    assert "final status write failed" in capsys.readouterr().err
    assert repo.get_run(db, res.run_id).status == "running"
    assert repo.sweep_running(db) == 1  # what app startup runs
    run = repo.get_run(db, res.run_id)
    assert run.status == "error" and run.error == repo.INTERRUPTED


def test_unopenable_state_db_returns_error(monkeypatch):
    def broken(*a, **k):
        raise __import__("sqlite3").OperationalError("unable to open database file")

    monkeypatch.setattr(orchestrator, "connect", broken)
    res = run_request(PDF_QUERY, AS_OF, parse=clarify)
    assert res.run_id is None and res.status == "error" and "could not record" in res.error


def test_malformed_backtest_report_keeps_the_answer(db, tmp_path, monkeypatch):
    bad = tmp_path / "backtest.json"
    bad.write_text('{"data_version": "x", "report": {"windows": [')  # half-written
    monkeypatch.setattr(registry, "BACKTEST_JSON", bad)
    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=grounded_explain, db=db)
    assert res.status == "ok" and res.error is None and res.solution.status == "optimal"
    assert res.backtest["available"] is False and "unreadable" in res.backtest["reason"]
    assert res.explanation_check == "passed"
    stored = repo.latest_solution_for_spec(db, repo.get_run(db, res.run_id).spec_id)
    assert stored.solution.picks[0].player_id == res.solution.picks[0].player_id
    assert stored.payload["backtest"]["available"] is False


def test_failures_after_the_solver_degrade_not_fail(db, monkeypatch):
    def crash(spec, **kw):
        raise RuntimeError("backtest exploded")

    def broken_explain(spec, payload):
        raise ValueError("explainer bug")

    monkeypatch.setattr(registry, "backtest_spec", crash)
    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=broken_explain, db=db)
    assert res.status == "ok" and res.error is None and res.solution.picks
    assert any("backtest lookup failed" in i for i in res.issues)
    assert res.explanation is None and res.explanation_check == "unavailable"
    assert "solver table" in res.explanation_issue and "parse" not in res.explanation_issue
    assert set(res.rigor) == set(rigor.KEYS)
    run = repo.get_run(db, res.run_id)
    stored = repo.latest_solution_for_spec(db, run.spec_id)
    assert run.status == "ok" and stored.payload["issues"] == res.issues
    calls = repo.list_tool_calls(db, res.run_id)
    data = [c for c in calls if c.tool not in LLM_TOOLS]
    assert data[-1].tool == "backtest_spec" and "error" in data[-1].args  # failure logged
    assert calls[-1].tool == "explain" and "ValueError" in calls[-1].args["error"]  # so is the explain failure


def test_explain_retry_api_error_usage_is_costed(db):
    first_attempt = Usage(MODEL, input_tokens=3000, output_tokens=600)

    def retry_failed(spec, payload):
        raise llm.ExplanationAPIError("the explain retry failed (RateLimitError)", usage=first_attempt)

    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=retry_failed, db=db)
    assert res.status == "ok" and res.explanation_check == "unavailable" and "retry" in res.explanation_issue
    assert repo.get_run(db, res.run_id).cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(first_attempt))


def _metric(n: int, beat_rate: float) -> dict:
    """One strategy's metrics with the fields backend/backtest/report.py writes; figures are test values."""
    return {"n": n, "valued": n, "growth": 0.1, "beat_rate": beat_rate, "hit_rate": None, "left_share": 0.0,
            "minutes_share": 0.3, "regret": 1.0, "coverage": 0.8, "coverage_n": n}  # fmt: skip


def _case(pos: str, agent_beat: float | None, actual_beat: float | None) -> dict:
    """A sign_one case row in the writer's public layout: `actual_*` columns, beats stored as 1.0 / 0.0 / null."""
    return {"sub_position": pos, "agent_beat": agent_beat, "actual_beat": actual_beat, "agent_id": 1,
            "player_id": 2, "status": "ok", "actual_in_pool": True, "actual_left": False}  # fmt: skip


def _positions(cases: list[dict]) -> dict:
    """The writer's per-window "positions"."sign_one" aggregates for these case rows (beat_n counts labelled beats)."""
    out: dict = {}
    for c in cases:
        row = out.setdefault(c["sub_position"], {"questions": 0})
        row["questions"] += 1
        for s in ("agent", "actual"):
            agg = row.setdefault(s, {"beat_n": 0, "beats": 0, "valued": 0, "left": 0, "growth": None})
            if c[f"{s}_beat"] is not None:
                agg["beat_n"] += 1
                agg["beats"] += int(c[f"{s}_beat"] == 1)
    return out


def _report(dv: str) -> dict:
    """A backtest.json shaped like reports/backtest.json (data_version, headline, panel, report.windows[]).

    Strategy keys are the writer's public names (`agent`, `actual`, baselines); the internal `actual_signing`
    never appears in the file. Figures are test values.
    """
    windows = []
    for y in range(2018, 2024):
        metrics = {"agent": _metric(10, 0.6), "actual": _metric(10, 0.5), "max_mv": _metric(10, 0.4),
                   "most_minutes": _metric(10, 0.4), "random": _metric(10, 0.3), "youngest": _metric(10, 0.3)}
        windows.append({
            "as_of": f"{y}-07-01",
            "metrics": metrics,
            "squad_metrics": {k: dict(v) for k, v in metrics.items()},
            "positions": {"sign_one": _positions([
                _case("Left-Back", 1.0, 1.0 if y % 2 == 0 else 0.0),
                _case("Centre-Back", 0.0, 1.0),
                _case("Left-Back", None, None),  # unresolved outcome: excluded from rates, counted as a question
            ])},
        })  # fmt: skip
    body = {"data_version": dv, "generated": "2026-11-24T21:05:00", "seconds": 1.0, "headline_years": [],
            "all_windows": {}, "ece": {}, "windows": windows}  # fmt: skip
    return {"data_version": dv, "headline": {"sign_one": {"beat_rate": 0.99}}, "panel": {}, "report": body}


def test_backtest_uses_only_windows_resolved_before_as_of(tmp_path):
    dv = registry.data_version()
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(_report(dv)))
    res = registry.backtest_spec(pdf_spec(AS_OF), path=path)
    out = res.data
    assert out["available"] is True
    # A window counts once its whole outcome window has closed (as_of + 821 days, `growth_window`), so the
    # 2020-07-01 window (closes 2022-09-30) is not yet known at 2022-07-01.
    assert [w["as_of"] for w in out["windows"]] == ["2018-07-01", "2019-07-01"]
    assert all(w["outcome_date"] <= AS_OF.isoformat() for w in out["windows"])
    assert out["outcomes_through"] == "2021-09-29" and "headline" not in out
    assert out["positions"]["Left-Back"] == {"questions": 4, "agent_beat_rate": 1.0, "actual_beat_rate": pytest.approx(1 / 2),
                                             "agent_valued": 0, "actual_valued": 0, "years": "2018 to 2019"}  # no "valued" in these cases
    assert out["positions"]["Left-Back"]["actual_beat_rate"] is not None
    assert all(w["agent"]["beat_rate"] == 0.6 and w["actual"]["beat_rate"] == 0.5 for w in out["windows"])
    assert res.citations[0].data_version == dv and "2021-09-29" in res.citations[0].key

    early = registry.backtest_spec(pdf_spec(date(2019, 7, 1)), path=path).data
    assert early["available"] is False and "2020-09-29" in early["reason"]

    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps(_report("1999-01-01-deadbeef")))
    assert registry.backtest_spec(pdf_spec(AS_OF), path=stale).data["available"] is False

    odd = tmp_path / "odd.json"
    odd.write_text(json.dumps({"data_version": dv, "report": {"windows": [{"as_of": "not a date"}]}}))
    assert "unexpected shape" in registry.backtest_spec(pdf_spec(AS_OF), path=odd).data["reason"]



def test_real_backtest_report_resolves_every_lookup_key():
    """Every key backtest_spec reads exists in the real reports/backtest.json, and none comes back None."""
    from backend.config import settings

    real = settings.reports_dir / "backtest.json"  # the autouse fixture redirects registry.BACKTEST_JSON
    if not real.exists():
        pytest.skip("reports/backtest.json not generated")
    try:
        report = json.loads(real.read_text(encoding="utf-8"))
    except ValueError:
        pytest.skip("reports/backtest.json is mid-write")
    body = report["report"]
    dv = report.get("data_version") or body.get("data_version")
    assert dv
    fields = ("n", "growth", "beat_rate", "hit_rate", "left_share")
    assert body["windows"]
    for w in body["windows"]:
        date.fromisoformat(str(w["as_of"])[:10])
        for block in ("metrics", "squad_metrics"):
            for strategy in ("agent", "actual"):
                assert set(fields) <= set(w[block][strategy]), (w["as_of"], block, strategy)
        assert "cases" not in w  # per-question rows live in reports/backtest_cases.parquet
        positions = w["positions"]["sign_one"]
        assert positions
        for pos, agg in positions.items():
            assert agg["questions"] > 0, (w["as_of"], pos)
            for strategy in ("agent", "actual"):
                assert {"beat_n", "beats"} <= set(agg[strategy]), (w["as_of"], pos, strategy)

    out = registry.backtest_spec(pdf_spec(date(2026, 6, 12)), path=real, current_data_version=dv).data
    assert out["available"] is True, out.get("reason")
    assert out["windows"] and all(w["agent"] and w["actual"] for w in out["windows"])
    assert all(w["agent"]["beat_rate"] is not None and w["actual"]["beat_rate"] is not None for w in out["windows"])
    left_back = out["positions"]["Left-Back"]
    assert left_back["agent_beat_rate"] is not None and left_back["actual_beat_rate"] is not None

@pytest.mark.parametrize(
    "as_of, expected",
    [
        (date(2022, 7, 1), {"evidence": "2021/22", "fit": "2022/23", "outcome": "2023/24"}),
        (date(2022, 10, 15), {"evidence": "2021/22 and 2022/23", "fit": "2022/23", "outcome": "2024/25"}),
        (date(2023, 1, 20), {"evidence": "2021/22 and 2022/23", "fit": "2023/24", "outcome": "2024/25"}),
        (date(2026, 6, 12), {"evidence": "2024/25 and 2025/26", "fit": "2026/27", "outcome": "2027/28"}),
    ],
)
def test_season_labels(as_of, expected):
    assert orchestrator.season_labels(as_of) == expected


def test_other_training_errors_are_internal_not_too_early(db, tmp_path, monkeypatch):
    def boom(con, test_as_of, **kw):
        raise ValueError("boom: bad training rows")

    monkeypatch.setattr(registry, "train_models", boom)
    monkeypatch.setattr(registry, "BUNDLE_DIR", tmp_path)  # no cached bundle, so training is attempted
    res = run_request(PDF_QUERY, date(2021, 3, 15), parse=lambda t, a, m: (pdf_spec(a), PARSE_USAGE), db=db)
    assert res.status == "error" and "Internal error" in res.error and "2018-07-01" not in res.error


def test_first_train_is_locked_per_key(tmp_path, monkeypatch):
    calls = []

    class Dummy:
        def save(self, path):
            path.write_bytes(b"x")

    def slow_train(con, test_as_of, **kw):
        calls.append(test_as_of)
        threading.Event().wait(0.3)
        return Dummy()

    monkeypatch.setattr(registry, "train_models", slow_train)
    monkeypatch.setattr(registry, "BUNDLE_DIR", tmp_path)
    got = []

    def worker():
        cur = registry.duck()
        try:
            got.append(registry.bundle_for(cur, date(2020, 2, 10)))
        finally:
            cur.close()

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1 and len(got) == 3 and all(g is got[0] for g in got)
    registry._bundles.clear()  # drop the dummy so later tests load real bundles


# ---- async explain: the answer is stored first, the explanation is a separate, billed follow-up call

from backend.agent.orchestrator import defer_explain, explain_run


def _never_called(spec, payload):
    raise AssertionError("explain must not run inside run_request when it is deferred")


def _counting(fn):
    calls = {"n": 0}

    def wrapped(spec, payload):
        calls["n"] += 1
        return fn(spec, payload)

    wrapped.calls = calls
    return wrapped


def _deferred(db):
    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=_never_called, db=db, explain_when=defer_explain)
    assert res.status == "ok" and res.solution.status == "optimal", res.error
    return res


def _stored_payload(db, run_id):
    return repo.latest_solution_for_spec(db, repo.get_run(db, run_id).spec_id).payload


def test_deferred_run_stores_the_answer_with_a_pending_explanation(db):
    res = _deferred(db)
    assert res.explanation is None and res.explanation_check == "pending" and res.explanation_issue is None
    stored = _stored_payload(db, res.run_id)
    assert stored["explanation_check"] == "pending" and stored["solution_json"]["picks"]
    assert stored["rigor"] and stored["view"]["pool_points"]
    run = repo.get_run(db, res.run_id)
    assert run.status == "ok" and run.cost_usd == pytest.approx(cost_usd(PARSE_USAGE))
    assert (run.input_tokens, run.output_tokens) == (1200, 300)
    tools = [c.tool for c in repo.list_tool_calls(db, res.run_id)]
    assert tools[0] == "parse_request" and "explain" not in tools


def test_explain_run_fills_the_explanation_and_adds_its_cost(db):
    res = _deferred(db)
    before = repo.get_run(db, res.run_id)
    explain = _counting(grounded_explain)
    out = explain_run(res.run_id, explain=explain, db=db)
    assert explain.calls["n"] == 1
    assert out.explanation_check == "passed" and out.explanation and out.called
    stored = _stored_payload(db, res.run_id)
    assert stored["explanation_check"] == "passed" and stored["explanation"] == out.explanation
    run = repo.get_run(db, res.run_id)
    assert run.cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(EXPLAIN_USAGE))
    assert (run.input_tokens, run.output_tokens, run.cache_read_tokens) == (3700, 750, 4000)
    assert run.model == MODEL and run.status == "ok"
    (call,) = [c for c in repo.list_tool_calls(db, res.run_id) if c.tool == "explain"]
    assert call.duration_ms is not None and call.result_hash
    assert call.args["input_tokens"] == 2500 and call.args["explanation_check"] == "passed"
    assert run.latency_ms >= before.latency_ms + call.duration_ms
    # parse latency is recorded on its own row as well
    (parse,) = [c for c in repo.list_tool_calls(db, res.run_id) if c.tool == "parse_request"]
    assert parse.duration_ms is not None and parse.args["output_tokens"] == 300


def test_explain_run_is_once_only(db):
    res = _deferred(db)
    explain = _counting(grounded_explain)
    explain_run(res.run_id, explain=explain, db=db)
    again = explain_run(res.run_id, explain=explain, db=db)
    assert explain.calls["n"] == 1 and not again.called and again.explanation_check == "passed"
    assert repo.get_run(db, res.run_id).input_tokens == 3700
    assert [c.tool for c in repo.list_tool_calls(db, res.run_id)].count("explain") == 1


def test_explain_run_respects_a_claim_held_by_another_request(db):
    res = _deferred(db)
    sid = repo.latest_solution_for_spec(db, repo.get_run(db, res.run_id).spec_id).id
    assert repo.claim_explanation(db, sid)
    assert repo.claim_explanation(db, sid) is None  # atomic: a second claim fails
    explain = _counting(grounded_explain)
    out = explain_run(res.run_id, explain=explain, db=db)
    assert explain.calls["n"] == 0 and not out.called and out.explanation_check == "running"


def test_a_stale_claim_ends_unavailable_without_a_new_call(db):
    """A claim left by a dead request is never retaken and billed again."""
    res = _deferred(db)
    sid = repo.latest_solution_for_spec(db, repo.get_run(db, res.run_id).spec_id).id
    assert repo.claim_explanation(db, sid)
    db.execute("update solutions set json = json_set(json, '$.explanation_claimed_at', '2000-01-01 00:00:00') "
               "where id = ?", (sid,))
    db.commit()
    out = explain_run(res.run_id, explain=_never_called, db=db)
    assert not out.called and out.explanation_check == "unavailable" and "interrupted" in out.explanation_issue
    assert _stored_payload(db, res.run_id)["explanation_check"] == "unavailable"


def test_explain_run_never_explains_a_skipped_watch_run(db):
    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=_never_called, db=db, explain_when=lambda s: False)
    assert res.explanation_check == "skipped"
    out = explain_run(res.run_id, explain=_never_called, db=db)
    assert not out.called and out.explanation_check == "skipped"
    assert _stored_payload(db, res.run_id)["explanation_check"] == "skipped"


def test_a_failing_explain_when_hook_fails_closed(db):
    """A hook that raises never turns into a billed explain call."""
    def broken(sol):
        raise RuntimeError("hook bug")

    res = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=_never_called, db=db, explain_when=broken)
    assert res.status == "ok" and res.explanation_check == "skipped"
    assert any("explain_when failed" in i for i in res.issues)


def test_explain_run_unknown_run_raises_keyerror(db):
    with pytest.raises(KeyError):
        explain_run(9999, explain=grounded_explain, db=db)


def test_deferred_explain_drops_invented_numbers_and_bills_them(db):
    res = _deferred(db)

    def inventive(spec, payload):
        return f"Sign {payload['picks'][0]['name']}: worth EUR 41,250,000 by 2024.", EXPLAIN_USAGE

    out = explain_run(res.run_id, explain=inventive, db=db)
    assert out.explanation is None and out.explanation_check == "failed" and "41,250,000" in out.explanation_issue
    stored = _stored_payload(db, res.run_id)
    assert stored["explanation"] is None and stored["explanation_issue"] == out.explanation_issue
    assert repo.get_run(db, res.run_id).cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(EXPLAIN_USAGE))


def test_deferred_explain_checks_the_shown_text(db):
    res = _deferred(db)
    out = explain_run(res.run_id, explain=lambda s, p: ("Risk 9**9**9 remains.", EXPLAIN_USAGE), db=db)
    assert out.explanation_check == "failed" and "999" in out.explanation_issue


def test_deferred_explain_not_grounded_keeps_usage(db):
    res = _deferred(db)
    spent = Usage(MODEL, input_tokens=5000, output_tokens=900)

    def stubborn(spec, payload):
        raise llm.ExplanationNotGrounded("explanation still quotes ungrounded numbers: ['7']", usage=spent)

    out = explain_run(res.run_id, explain=stubborn, db=db)
    assert out.explanation_check == "failed"
    assert repo.get_run(db, res.run_id).cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(spent))


def test_deferred_explain_timeout_becomes_the_failure_message(db):
    res = _deferred(db)

    def slow(spec, payload):
        raise anthropic.APITimeoutError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))

    out = explain_run(res.run_id, explain=slow, db=db)
    assert out.explanation is None and out.explanation_check == "unavailable"
    assert "did not answer in time" in out.explanation_issue
    assert _stored_payload(db, res.run_id)["explanation_check"] == "unavailable"
    (call,) = [c for c in repo.list_tool_calls(db, res.run_id) if c.tool == "explain"]
    assert "APITimeoutError" in call.args["error"]


def test_deferred_explain_retry_api_error_usage_is_costed(db):
    res = _deferred(db)
    first = Usage(MODEL, input_tokens=3000, output_tokens=600)

    def retry_failed(spec, payload):
        raise llm.ExplanationAPIError("the explain retry failed (APITimeoutError)", usage=first)

    out = explain_run(res.run_id, explain=retry_failed, db=db)
    assert out.explanation_check == "unavailable" and "retry" in out.explanation_issue
    assert repo.get_run(db, res.run_id).cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(first))


def test_deferred_explain_broken_explainer_is_unavailable(db):
    res = _deferred(db)

    def broken(spec, payload):
        raise ValueError("explainer bug")

    out = explain_run(res.run_id, explain=broken, db=db)
    assert out.explanation_check == "unavailable" and "solver table" in out.explanation_issue
    assert repo.get_run(db, res.run_id).status == "ok"


def test_inline_explain_is_logged_as_a_tool_call(pdf_run):
    con, res = pdf_run
    tools = [c.tool for c in repo.list_tool_calls(con, res.run_id)]
    assert tools[0] == "parse_request" and tools[-1] == "explain"


def test_the_claim_is_committed_before_the_model_call(db):
    """A second request must see "running" (not wait on a write lock) while the model call is in flight."""
    import sqlite3

    res = _deferred(db)
    path = db.execute("pragma database_list").fetchone()["file"]
    sid = repo.latest_solution_for_spec(db, repo.get_run(db, res.run_id).spec_id).id
    seen = {}

    def explain_while_watching(spec, payload):
        seen["in_tx"] = db.in_transaction
        other = sqlite3.connect(path, timeout=0.2)
        other.row_factory = sqlite3.Row
        try:
            row = other.execute("select json_extract(json, '$.explanation_check') c from solutions where id = ?",
                                (sid,)).fetchone()  # fmt: skip
            seen["check"] = row["c"]
            seen["second_claim"] = bool(repo.claim_explanation(other, sid))
            other.execute("begin immediate")  # raises "database is locked" if the first request holds the lock
            other.rollback()
            seen["write_free"] = True
        finally:
            other.close()
        return grounded_explain(spec, payload)

    out = explain_run(res.run_id, explain=explain_while_watching, db=db)
    assert seen == {"in_tx": False, "check": "running", "second_claim": False, "write_free": True}
    assert out.called and out.explanation_check == "passed"
    assert not db.in_transaction



# ---- every exit is terminal and billed once; a slow holder cannot overwrite


def _sid(db, run_id):
    return repo.latest_solution_for_spec(db, repo.get_run(db, run_id).spec_id).id


def test_a_failed_save_is_retried_and_the_run_never_stays_running(db, monkeypatch):
    res = _deferred(db)
    real = repo.finish_explanation
    fails = {"n": 0}

    def flaky(con, sid, token, fields):
        if fields.get("explanation_check") == "passed":  # every attempt to store the text fails
            fails["n"] += 1
            raise sqlite3.OperationalError("database is locked")
        return real(con, sid, token, fields)

    monkeypatch.setattr(repo, "finish_explanation", flaky)
    explain = _counting(grounded_explain)
    out = explain_run(res.run_id, explain=explain, db=db)
    assert fails["n"] == 2  # tried twice, then a terminal state
    stored = _stored_payload(db, res.run_id)
    assert stored["explanation_check"] == "unavailable" and "could not be saved" in stored["explanation_issue"]
    assert out.called and out.explanation_check == "unavailable"
    run = repo.get_run(db, res.run_id)
    assert run.cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + cost_usd(EXPLAIN_USAGE))  # billed usage kept
    again = explain_run(res.run_id, explain=explain, db=db)
    assert explain.calls["n"] == 1 and not again.called
    assert repo.get_run(db, res.run_id).cost_usd == pytest.approx(run.cost_usd)


def test_a_save_that_fails_entirely_never_bills_again(db, monkeypatch):
    res = _deferred(db)

    def broken(con, sid, token, fields):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(repo, "finish_explanation", broken)
    explain = _counting(grounded_explain)
    explain_run(res.run_id, explain=explain, db=db)
    monkeypatch.undo()
    # the row still reads running; once stale it ends unavailable, with no second model call
    db.execute("update solutions set json = json_set(json, '$.explanation_claimed_at', '2000-01-01 00:00:00') "
               "where id = ?", (_sid(db, res.run_id),))
    db.commit()
    out = explain_run(res.run_id, explain=explain, db=db)
    assert explain.calls["n"] == 1 and not out.called and out.explanation_check == "unavailable"


def test_an_exception_after_the_claim_ends_terminal(db, monkeypatch):
    res = _deferred(db)
    monkeypatch.setattr(repo, "get_spec", lambda con, spec_id: (_ for _ in ()).throw(RuntimeError("boom")))
    out = explain_run(res.run_id, explain=_never_called, db=db)
    assert out.explanation_check == "unavailable" and _stored_payload(db, res.run_id)["explanation_check"] == "unavailable"


def test_a_slow_holder_cannot_overwrite_a_later_explanation(db):
    res = _deferred(db)
    sid = _sid(db, res.run_id)

    def slow_first(spec, payload):
        # while this call is in flight its claim goes stale, the user retries, and a second request explains
        db.execute("update solutions set json = json_set(json, '$.explanation_claimed_at', '2000-01-01 00:00:00') "
                   "where id = ?", (sid,))
        db.commit()
        assert explain_run(res.run_id, explain=_never_called, db=db).explanation_check == "unavailable"
        assert orchestrator.reopen_explanation(res.run_id, db=db)
        second = explain_run(res.run_id, explain=lambda s, p: ("Second text.", EXPLAIN_USAGE), db=db)
        assert second.explanation == "Second text."
        return "First text.", EXPLAIN_USAGE

    out = explain_run(res.run_id, explain=slow_first, db=db)
    stored = _stored_payload(db, res.run_id)
    assert stored["explanation"] == "Second text." and stored["explanation_check"] == "passed"
    assert out.called and out.explanation == "Second text."
    run = repo.get_run(db, res.run_id)  # both calls were billed, so both are on the run
    assert run.cost_usd == pytest.approx(cost_usd(PARSE_USAGE) + 2 * cost_usd(EXPLAIN_USAGE))


def test_retry_reopens_only_a_failed_or_unavailable_explanation(db):
    res = _deferred(db)
    assert not orchestrator.reopen_explanation(res.run_id, db=db)  # pending: nothing to reopen
    explain_run(res.run_id, explain=lambda s, p: (_ for _ in ()).throw(_rate_limited_explain()), db=db)
    assert _stored_payload(db, res.run_id)["explanation_check"] == "unavailable"
    assert orchestrator.reopen_explanation(res.run_id, db=db)
    stored = _stored_payload(db, res.run_id)
    assert stored["explanation_check"] == "pending" and stored["explanation_issue"] is None
    explain = _counting(grounded_explain)
    assert explain_run(res.run_id, explain=explain, db=db).explanation_check == "passed"
    assert not orchestrator.reopen_explanation(res.run_id, db=db)  # passed: never billed again
    assert explain_run(res.run_id, explain=explain, db=db).called is False and explain.calls["n"] == 1


def test_retry_refuses_a_running_explanation(db):
    res = _deferred(db)
    assert repo.claim_explanation(db, _sid(db, res.run_id))
    assert not orchestrator.reopen_explanation(res.run_id, db=db)


def test_reopen_unknown_run_is_keyerror(db):
    with pytest.raises(KeyError):
        orchestrator.reopen_explanation(999_999, db=db)


def test_api_failure_copy_offers_the_explanation_retry_not_a_new_ask(db):
    res = _deferred(db)
    out = explain_run(res.run_id, explain=lambda s, p: (_ for _ in ()).throw(_rate_limited_explain()), db=db)
    assert "Retry the explanation" in out.explanation_issue and "Ask again" not in out.explanation_issue


def _rate_limited_explain():
    resp = httpx.Response(429, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return anthropic.RateLimitError("rate limited", response=resp, body=None)


# ---- re-solve with a changed non-EU cap: no model call, a new linked run, explanation only on request

from backend.agent.orchestrator import NOT_REQUESTED_ISSUE, reopen_explanation, resolve_run

VIEW_KEYS = {"club_name", "age", "foot", "league_id", "league_name", "citizenship", "is_eu", "prev_minutes",
             "adaptation_rate", "adaptation_n"}


def _no_call(*a, **k):
    raise AssertionError("no model call is allowed here")


def _n_runs(db):
    return db.execute("select count(*) from runs").fetchone()[0]


@pytest.fixture(scope="module")
def resolved(tmp_path_factory):
    con = connect(tmp_path_factory.mktemp("resolve") / "app.db")
    src = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=_never_called, db=con, explain_when=defer_explain)
    assert src.status == "ok", src.error
    capped = resolve_run(src.run_id, {"max_non_eu": 0}, db=con)
    yield con, src, capped
    con.close()


def test_resolve_stores_a_new_linked_run_without_billing(resolved, monkeypatch):
    con, src, res = resolved
    assert res.status == "ok" and res.error is None, res.error
    assert res.run_id != src.run_id and res.source_run_id == src.run_id
    assert res.spec.constraints.max_non_eu == 0 and res.spec.as_of == src.spec.as_of
    assert any(a.startswith("Non-EU cap set to 0 non-EU places (was no cap) on a re-solve of run R-")
               for a in res.spec.assumptions)
    run = repo.get_run(con, res.run_id)
    assert run.status == "ok" and run.cost_usd == 0 and (run.input_tokens, run.output_tokens) == (0, 0)
    tools = [c.tool for c in repo.list_tool_calls(con, res.run_id)]
    assert tools[0] == "resolve_run" and DATA_TOOLS <= set(tools) and not (LLM_TOOLS & set(tools))
    link = repo.list_tool_calls(con, res.run_id)[0].args
    assert link == {"source_run_id": src.run_id, "overrides": {"max_non_eu": 0}}
    stored = _stored_payload(con, res.run_id)
    assert stored["source_run_id"] == src.run_id and stored["overrides"] == {"max_non_eu": 0}
    assert stored["explanation_requested"] is False
    assert stored["explanation_check"] == "unavailable" and stored["explanation_issue"] == NOT_REQUESTED_ISSUE
    assert stored["solution_json"]["max_non_eu"] == 0
    assert any(c.startswith("max_non_eu: at most 0 players") for c in stored["rigor"]["formulation"]["constraints"])
    assert any("every citizenship on record" in a["text"] for a in stored["rigor"]["assumptions"])


def test_resolved_picks_are_all_eu_and_carry_the_view_keys(resolved):
    con, src, res = resolved
    players = _stored_payload(con, res.run_id)["view"]["players"]
    listed = [*res.solution.picks, *res.solution.top_alternatives, *([res.solution.runner_up] if res.solution.runner_up else [])]
    assert listed and all(VIEW_KEYS <= set(players[str(p.player_id)]) for p in listed)
    assert all(players[str(p.player_id)]["is_eu"] is True for p in listed)
    src_players = _stored_payload(con, src.run_id)["view"]["players"]
    if src_players[str(src.solution.picks[0].player_id)]["is_eu"] is not True:  # the cap binds: the pick moves
        assert res.solution.picks[0].player_id != src.solution.picks[0].player_id
    pick = players[str(res.solution.picks[0].player_id)]
    assert isinstance(pick["prev_minutes"], int) and pick["prev_minutes"] >= 900
    assert pick["league_id"] and pick["league_name"]


def test_resolve_explains_only_on_request(resolved):
    con, src, res = resolved
    out = explain_run(res.run_id, explain=_no_call, db=con)
    assert not out.called and out.explanation_check == "unavailable"
    assert reopen_explanation(res.run_id, db=con) is True
    explain = _counting(grounded_explain)
    out = explain_run(res.run_id, explain=explain, db=con)
    assert explain.calls["n"] == 1 and out.called and out.explanation_check == "passed"
    assert repo.get_run(con, res.run_id).cost_usd == pytest.approx(cost_usd(EXPLAIN_USAGE))
    assert _stored_payload(con, res.run_id)["explanation_requested"] is True


def test_resolve_is_never_pending_even_when_the_final_write_fails(resolved, monkeypatch):
    """The insert already stores the not-requested state, so a page load never auto-fires a billed explain."""
    con, src, _ = resolved

    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(repo, "update_solution", broken)
    res = resolve_run(src.run_id, {"max_non_eu": 1}, db=con)
    assert res.status == "ok"
    stored = _stored_payload(con, res.run_id)
    assert stored["explanation_check"] == "unavailable" and stored["explanation_issue"] == NOT_REQUESTED_ISSUE
    assert stored["explanation_requested"] is False
    out = explain_run(res.run_id, explain=_no_call, db=con)
    assert not out.called and out.explanation_check == "unavailable"


def test_resolve_note_says_when_memory_changed_since_the_source(tmp_path):
    con = connect(tmp_path / "app.db")
    src = run_request(PDF_QUERY, AS_OF, parse=fake_parse, explain=_never_called, db=con, explain_when=defer_explain)
    assert src.status == "ok", src.error
    quiet = resolve_run(src.run_id, {"max_non_eu": 2}, db=con)
    assert not any("Memory changed" in a for a in quiet.spec.assumptions)
    agent_memory.add_preference(agent_memory.EXCLUDE_PLAYER, src.solution.picks[0].player_id, db=con)
    agent_memory.add_preference(agent_memory.AGE_MAX, 24, db=con)
    res = resolve_run(src.run_id, {"max_non_eu": 2}, db=con)
    note = next(a for a in res.spec.assumptions if a.startswith("Non-EU cap set to"))
    assert f"Memory changed since run R-{src.run_id:04d}" in note
    assert "1 more player excluded" in note and "maximum age 24" in note
    assert src.solution.picks[0].player_id not in [p.player_id for p in res.solution.picks]
    assert sum(a.startswith("Non-EU cap set to") for a in res.spec.assumptions) == 1
    con.close()


def test_resolve_note_names_a_data_snapshot_change(resolved, monkeypatch):
    con, src, _ = resolved
    real = repo.get_run(con, src.run_id).data_version
    con.execute("update runs set data_version = 'older-snapshot' where id = ?", (src.run_id,))
    try:
        res = resolve_run(src.run_id, {"max_non_eu": 3}, db=con)
    finally:
        con.execute("update runs set data_version = ? where id = ?", (real, src.run_id))
    note = next(a for a in res.spec.assumptions if a.startswith("Non-EU cap set to"))
    assert "data snapshot changed since run" in note and "older-snapshot" in note


def test_resolve_back_to_no_cap_matches_the_source(resolved):
    con, src, _ = resolved
    again = resolve_run(src.run_id, {"max_non_eu": None}, db=con)
    assert again.status == "ok" and again.spec.constraints.max_non_eu is None
    assert [p.player_id for p in again.solution.picks] == [p.player_id for p in src.solution.picks]


@pytest.mark.parametrize("bad", [{}, {"budget_eur": 1}, {"max_non_eu": -1}, {"max_non_eu": True},
                                 {"max_non_eu": "2"}, {"max_non_eu": 1.5}])
def test_resolve_rejects_bad_overrides_before_writing_a_run(resolved, bad):
    con, src, _ = resolved
    before = _n_runs(con)
    with pytest.raises(ValueError):
        resolve_run(src.run_id, bad, db=con)
    assert _n_runs(con) == before


def test_resolve_unknown_or_unsolved_run(db):
    with pytest.raises(KeyError):
        resolve_run(999, {"max_non_eu": 1}, db=db)

    def vague(text, as_of, memory):
        return pdf_spec(as_of).model_copy(update={"status": "needs_clarification",
                                                  "clarification_question": "Which side?"}), PARSE_USAGE

    res = run_request("we need a full back", AS_OF, parse=vague, db=db)
    with pytest.raises(ValueError, match="no solved Spec"):
        resolve_run(res.run_id, {"max_non_eu": 1}, db=db)


# ---- unknown citizenship under a non-EU cap

import pandas as pd

from backend.solver.solution import Pick, Solution


def _cap_pick(pid: int, name: str) -> Pick:
    return Pick(player_id=pid, name=name, sub_position="Left-Back", price_eur=1e6, ev_eur=2e6, growth_q10=0.0,
                growth_q50=1e6, growth_q90=2e6, p_fit=0.5, p_beat_pool=0.5, objective_contrib=1e6)


@pytest.mark.parametrize("citizenship", [None, "", "   "])
def test_unknown_citizenship_under_a_cap_is_an_open_question(citizenship):
    pool = pd.DataFrame({"player_id": [1, 2, 3], "citizenship": [citizenship, "Spain", citizenship],
                         "is_eu": [None, True, None]})
    sol = Solution(status="optimal", picks=[_cap_pick(1, "Unknown Passport"), _cap_pick(2, "Known Passport")],
                   runner_up=_cap_pick(3, "Unknown Runner"))
    capped = pdf_spec(AS_OF).model_copy(update={"constraints": pdf_spec(AS_OF).constraints.model_copy(update={"max_non_eu": 1})})
    qs = rigor._open_questions(capped, sol, pool)
    hits = [q for q in qs if "citizenship is not recorded" in q]
    assert [h.split("'")[0] for h in hits] == ["Unknown Passport", "Unknown Runner"]
    assert all("counted as non-EU against the cap of 1" in h for h in hits)
    # no cap: no "counted against the cap" line; a pick with unknown citizenship still asks whether a non-EU place is
    # free, and the runner-up is not asked about
    uncapped = rigor._open_questions(pdf_spec(AS_OF), sol, pool)
    assert not any("against the cap" in q for q in uncapped)
    assert [q.split("'")[0] for q in uncapped if "non-EU place free" in q] == ["Unknown Passport"]


def test_resolve_drops_a_stale_parse_side_drop_note():
    from backend.agent.orchestrator import _with_cap

    spec = pdf_spec(AS_OF).model_copy(update={"assumptions": [llm.NON_EU_DROPPED_NOTE, "Kept."]})
    out = _with_cap(spec, 1, "Non-EU cap set to 1 non-EU place (was no cap) on a re-solve of run R-0001; no new parse.")
    assert llm.NON_EU_DROPPED_NOTE not in out.assumptions and "Kept." in out.assumptions


def test_blank_citizenship_is_shown_as_unknown():
    from backend.agent.orchestrator import _str

    assert _str("   ") is None and _str("") is None and _str(" Spain ") == "Spain" and _str(float("nan")) is None
