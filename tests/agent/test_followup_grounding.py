"""First contact between each tool's output and the grounding check, with answers written as a person writes
them (72%, 2.75M, a season label, a date, window years, a run number). A scripted client stands in for Claude;
the data, the value model and the solver are real. Also: follow-ups on an infeasible answer, and a re-solve
that comes back infeasible."""

from __future__ import annotations

import json
import shutil

import pytest

from backend.agent import followup as fu
from backend.agent.orchestrator import run_request
from backend.config import settings
from backend.store import repo
from backend.tools import registry
from tests.agent.test_followup import (  # noqa: F401  (fixtures)
    AS_OF, FakeClient, QUERY, block_text, block_tool, last_tool_result, no_explain, no_real_backtest_report, parent,
    response, spec_for,
)


def ask_then(tool: str, inp: dict, write):
    """A client that calls one tool, then answers with write(tool_output)."""
    return FakeClient([response([block_tool(tool, inp)], stop="tool_use"),
                       lambda messages: response([block_text(write(last_tool_result(messages)))])])  # fmt: skip


def m(v) -> str:
    return f"{v / 1e6:.2f}M"


def test_history_quoted_with_seasons_dates_and_minutes(parent):
    con, run = parent
    pick = run.solution.picks[0].name

    def write(out):
        s, v = out["seasons"][-1], out["valuations"][-1]
        return (f"In {s['season']} {out['name']} played {s['minutes']:,} minutes in {s['games']} games, with "
                f"{s['goals']} goals. His last valuation before the decision, on {v['date']}, was EUR "
                f"{m(v['market_value_eur'])}.")  # fmt: skip

    res = fu.answer_followup(run.run_id, f"how did {pick} do last season", db=con,
                             client=ask_then("player_history", {"player": pick}, write))  # fmt: skip
    assert res.status == "ok", res.error


def test_why_not_quoted_with_gaps_percentages_and_grid(parent):
    con, run = parent
    ru = run.solution.runner_up.name

    def write(out):
        p = out["player"]
        terms = {t["term"]: t for t in out["compared_with_pick"]["terms"]}
        bc = out["budget_curve"]
        return (f"{p['name']} trails the pick by EUR {m(terms['solver_score_eur']['gap_eur'])} on the solver's score. "
                f"His chance of playing regularly is {round(p['p_fit'] * 100)}% and of beating the pool "
                f"{round(p['p_beat_pool'] * 100)}%, with an 80% value range of EUR {m(p['value_range_24m_eur_80pct'][0])} "
                f"to {m(p['value_range_24m_eur_80pct'][1])} over 24 months. On the budget grid from EUR "
                f"{m(bc['grid_from_eur'])} to {m(bc['grid_to_eur'])} the solver never picks him.")  # fmt: skip

    res = fu.answer_followup(run.run_id, f"why not {ru}", db=con, client=ask_then("why_not", {"player": ru}, write))
    assert res.status == "ok", res.error


def test_budget_curve_quoted_in_millions(parent):
    con, run = parent

    def write(out):
        lo, hi = out["points"][0], out["points"][-1]
        return (f"At EUR {lo['budget_eur'] / 1e6:g}M the best score is EUR {m(lo['objective_eur'])}; at EUR "
                f"{hi['budget_eur'] / 1e6:g}M it is EUR {m(hi['objective_eur'])}. Your budget is EUR "
                f"{out['asked_budget_eur'] / 1e6:g}M.")  # fmt: skip

    res = fu.answer_followup(run.run_id, "what would more money buy", db=con, client=ask_then("budget_curve", {}, write))
    assert res.status == "ok", res.error


def test_resolve_quoted_with_its_run_number(parent):
    con, run = parent

    def write(out):
        p = out["picks"][0]
        return (f"Re-solved as run R-{out['run_id']:04d}: at EUR {out['budget_eur'] / 1e6:g}M the solver picks "
                f"{p['name']} for EUR {m(p['price_eur'])}, objective EUR {m(out['objective_value_eur'])}.")  # fmt: skip

    res = fu.answer_followup(run.run_id, "what if the budget is 4M", db=con,
                             client=ask_then("resolve_with", {"budget_eur": 4_000_000}, write))  # fmt: skip
    assert res.status == "ok", res.error


def test_backtest_evidence_quoted_with_window_years_and_rates(parent, tmp_path, monkeypatch):
    """The backtest only counts windows whose outcomes closed before the decision date, so a 2022 run sees none;
    read the real report as of a later date and check the grounding on its figures directly."""
    src = settings.reports_dir / "backtest.json"
    if not src.exists():
        pytest.skip("reports/backtest.json is not built here")
    monkeypatch.setattr(registry, "BACKTEST_JSON", shutil.copy(src, tmp_path / "backtest.json"))
    con, run = parent
    ctx = fu._Context(con, run.run_id, None)
    try:
        from datetime import date

        ctx.spec = ctx.spec.model_copy(update={"as_of": date(2025, 9, 1)})
        out = fu._tool_backtest_evidence(ctx, {}).data
        if not out.get("available"):
            pytest.skip(f"no closed backtest window: {out.get('reason')}")
        corpus = {"run_context": ctx.context_json(), "tool_results": [json.loads(json.dumps(out, default=str))]}
    finally:
        ctx.close()
    w = out["windows"][-1]
    pos = next(iter(out["positions"].values()))
    text = (f"In the {w['as_of'][:4]} window the agent's picks beat the pool {round(w['agent']['beat_rate'] * 100)}% "
            f"of the time against {round(w['actual']['beat_rate'] * 100)}% for the real signings, over "
            f"{w['agent']['n']:,} questions, with outcomes read on {w['outcome_date']}. "
            f"{round(w['agent']['left_share'] * 100)}% of the agent's picks left the covered leagues. At this position, "
            f"{pos['questions']} questions, the agent beat the pool {round(pos['agent_beat_rate'] * 100)}% of the time.")  # fmt: skip
    assert fu._check(text, corpus) == []


# ---------------------------------------------------------------- infeasible, both sides


@pytest.fixture(scope="module")
def infeasible(tmp_path_factory):
    from backend.store.db import connect
    from backend.agent.cost import Usage

    con = connect(tmp_path_factory.mktemp("inf") / "app.db")
    spec = spec_for(AS_OF, budget_eur=20_000)  # no left-back costs EUR 20k
    res = run_request(QUERY, AS_OF, parse=lambda t, a, mem: (spec, Usage(fu.followup_model(), 1, 1)),
                      explain=no_explain, db=con)  # fmt: skip
    assert res.solution is not None and res.solution.status == "infeasible" and not res.solution.picks, res.status
    yield con, res
    con.close()


def test_follow_up_on_an_infeasible_answer(infeasible, monkeypatch):
    con, run = infeasible
    ctx = fu._Context(con, run.run_id, None)
    try:
        assert ctx.context_json()["run_id"] == run.run_id  # no pick needed
        assert fu.route_offline("what if the budget is 5M", ctx) == ("resolve_with", {"budget_eur": 5_000_000})
        assert fu.route_offline("compare him with Elmali", ctx)[0] in ("compare_players", None)
    finally:
        ctx.close()
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    res = fu.answer_followup(run.run_id, "what if the budget is 5M", db=con)  # the offline reader
    assert res.status == "ok", res.error
    assert res.steps[0].name == "resolve_with" and res.steps[0].run_id
    # Claude's path too
    res = fu.answer_followup(run.run_id, "why was nothing picked", db=con, client=ask_then(
        "budget_curve", {}, lambda out: f"Your budget is EUR {out['asked_budget_eur']:,}."))  # fmt: skip
    assert res.status == "ok", res.error


def test_resolve_that_comes_back_infeasible_keeps_its_run(parent):
    con, run = parent

    def write(out):
        return f"Run R-{out['run_id']:04d} found no signing at EUR {out['budget_eur']:,}: status {out['status']}."

    res = fu.answer_followup(run.run_id, "what if the budget is 20k", db=con,
                             client=ask_then("resolve_with", {"budget_eur": 20_000}, write))  # fmt: skip
    assert res.status == "ok", res.error
    step = res.steps[0]
    assert step.ok and step.run_id and step.output["status"] == "infeasible" and step.output["picks"] == []
    assert repo.get_run(con, step.run_id) is not None
