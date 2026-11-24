"""Orchestrator tests. The LLM is faked by injecting parse/explain callables; the data and models are real.

No test calls the Anthropic API: the missing-key test uses the real `parse_request` with the key unset,
which raises before any client is built.
"""

from __future__ import annotations

from datetime import date

import anthropic
import httpx
import pytest

from backend.agent import llm, rigor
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
        f"P({payload['fit_threshold_minutes']}+ league minutes in {payload['seasons']['next']}) is {p['p_fit']}."
    )
    return text, EXPLAIN_USAGE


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
    assert res.status == "error" and "2017-07-01" in res.error
    calls = repo.list_tool_calls(db, res.run_id)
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
    assert res.status == "ok" and res.error is None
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
