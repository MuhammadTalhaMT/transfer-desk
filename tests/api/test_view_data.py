"""What a new run stores for the Ask page's charts (build contract section 1): per-point scores, the weights, the
budget curve, the squad picture when the make-room rule fired, and the clarification options. Checked on the
stored payload, not on rendered HTML. The LLM is faked; data, models and solver are real (2022-07-01)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from backend.agent import memory
from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.data import squad as squad_data
from backend.solver import milp
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

AS_OF = date(2022, 7, 1)
MODEL = "claude-opus-5-5"
PDF_QUERY = "We need a left back under 3M EUR who fits LaLiga"
BETIS_QUERY = "We need a left-back aged 23 or younger, budget 15 million euros, our squad is full"


def spec_for(text: str = PDF_QUERY, **constraints) -> Spec:
    c = {"budget_eur": 3_000_000, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1"} | constraints
    return Spec(problem_type="sign_one", as_of=AS_OF, constraints=Constraints(**c), source_text=text)


def parse_returning(spec: Spec):
    return lambda text, as_of, mem: (spec.model_copy(deep=True), Usage(MODEL, input_tokens=10, output_tokens=5))


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture(scope="module", autouse=True)
def no_real_backtest_report(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "BACKTEST_JSON", tmp_path_factory.mktemp("reports") / "backtest.json")
        yield


def stored(con, run_id: int) -> dict:
    return repo.latest_solution_for_spec(con, repo.get_run(con, run_id).spec_id).payload


@pytest.fixture(scope="module")
def pdf(tmp_path_factory):
    con = connect(tmp_path_factory.mktemp("pdf") / "app.db")
    res = run_request(PDF_QUERY, AS_OF, parse=parse_returning(spec_for()), db=con, explain_when=lambda s: False)
    assert res.status == "ok", res.error
    yield con, res, stored(con, res.run_id)["view"]
    con.close()


@pytest.fixture(scope="module")
def betis(tmp_path_factory):
    con = connect(tmp_path_factory.mktemp("betis") / "app.db")
    memory.use_demo_club(db=con)
    spec = spec_for(BETIS_QUERY, budget_eur=15_000_000, age_max=23, target_league=None, squad_places_free=0)
    res = run_request(BETIS_QUERY, AS_OF, parse=lambda t, a, m: (spec.model_copy(deep=True), None), db=con,
                      explain_when=lambda s: False)  # fmt: skip
    assert res.status == "ok", res.error
    yield con, res, stored(con, res.run_id)["view"]
    con.close()


# ---------------------------------------------------------------- scores


def test_pick_score_is_the_milp_coefficient(pdf):
    _, res, view = pdf
    pick = res.solution.picks[0]
    (pt,) = [p for p in view["pool_points"] if p["player_id"] == pick.player_id]
    assert pt["score_eur"] == pick.objective_contrib


def test_every_point_carries_its_score_terms(pdf):
    _, res, view = pdf
    lam, kappa = res.spec.weights.lam, res.spec.weights.kappa
    assert view["weights"] == {"lam": lam, "kappa": kappa}
    pts = view["pool_points"]
    assert pts
    frame = pd.DataFrame(pts)
    coef = milp._coef(frame, lam, kappa)  # the solver's own coefficient on the stored columns
    for p, c in zip(pts, coef):
        assert p["score_eur"] == pytest.approx(c, abs=1e-6)
        assert p["fit_bonus_eur"] == pytest.approx(lam * p["p_fit"] * p["price_eur"])
        assert p["risk_eur"] == pytest.approx(kappa * p["downside_eur"])
        assert p["score_eur"] == pytest.approx(p["ev_eur"] - p["price_eur"] + p["fit_bonus_eur"] - p["risk_eur"])
        assert p["affordable"] is (p["price_eur"] <= 3_000_000)
    assert any(p["affordable"] for p in pts) and not all(p["affordable"] for p in pts)


# ---------------------------------------------------------------- budget curve


def test_budget_curve_is_stored_and_logged(pdf):
    con, res, view = pdf
    bc = view["budget_curve"]
    assert [p["budget_eur"] for p in bc] == sorted(p["budget_eur"] for p in bc)
    (asked,) = [p for p in bc if p["asked"]]
    assert asked["budget_eur"] == 3_000_000 and asked["objective_eur"] == pytest.approx(res.solution.objective_value)
    assert [p["player_id"] for p in asked["picks"]] == [p.player_id for p in res.solution.picks]
    tools = [c.tool for c in repo.list_tool_calls(con, res.run_id)]
    assert tools.index("solve_spec") < tools.index("budget_curve") < tools.index("backtest_spec")
    (row,) = [c for c in repo.list_tool_calls(con, res.run_id) if c.tool == "budget_curve"]
    assert row.row_count == len(bc) and row.duration_ms < 1500


def test_no_squad_fit_without_departures(pdf):
    assert "squad_fit" not in pdf[2]


# ---------------------------------------------------------------- squad fit


def test_squad_fit_when_the_make_room_rule_fires(betis):
    con, res, view = betis
    sol = res.solution
    assert sol.outgoing, "the Betis ask sells one player to make room"
    sf = view["squad_fit"]
    pick = sol.picks[0]
    assert sf["position"] == pick.sub_position and sf["as_of"] == AS_OF.isoformat()
    assert sf["departure"] == view["squad"]["outgoing"][0]
    squad = registry.squad_as_of(150, AS_OF, target_league="ES1").data
    held = squad_data.places(squad, "ES1", AS_OF, own=True)
    assert sf["held"] == int(held.sum()) and sf["places"] == sf["held"] + 0
    # rows: the signing and every own player at his position, with the rule's minutes share and place status
    signing = [r for r in sf["rows"] if r["status"] == "signing"]
    assert [r["player_id"] for r in signing] == [pick.player_id]
    own = squad[squad["sub_position"] == pick.sub_position]
    by_id = {int(r["player_id"]): r for r in sf["rows"]}
    assert set(by_id) == {pick.player_id, *own["player_id"].astype(int)}
    for _, r in own.iterrows():
        row = by_id[int(r["player_id"])]
        assert row["minutes_share"] == pytest.approx(min(1.0, max(0.0, float(r["minutes_share"]))))
        assert row["status"] == ("holding" if float(r["age"]) >= 23 else "filial")
    # cells: every held place, the departure marked sold, the signing, no empty place (F = 0)
    status = [c["status"] for c in sf["cells"]]
    assert status.count("signing") == 1 and status.count("sold") == len(sol.outgoing) and "empty" not in status
    assert status.count("held") + status.count("sold") == sf["held"]
    sold = [c for c in sf["cells"] if c["status"] == "sold"]
    assert [c["player_id"] for c in sold] == [d.player_id for d in sol.outgoing]
    assert sf["minutes_source"].startswith("appearances")


# ---------------------------------------------------------------- clarification


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "app.db")
    yield con
    con.close()


def test_clarify_league_offers_the_snapshot_leagues(db):
    res = run_request("a left back under 3M", AS_OF, parse=parse_returning(spec_for(target_league=None)), db=db)
    assert res.status == "needs_clarification"
    cl = repo.get_clarify(db, res.run_id)
    assert cl["slot"] == "league" and cl["question"] == res.spec.clarification_question
    by_value = {o["value"]: o["label"] for o in cl["options"]}
    assert by_value["LaLiga (ES1)"] == "LaLiga" and by_value["Premier League (GB1)"] == "Premier League"
    understood = {u["slot"]: u["value"] for u in cl["understood"]}
    assert understood["position"] == "Left-Back" and understood["budget"] == "EUR 3,000,000"
    assert "league" not in understood


def test_clarify_budget_has_no_options(db):
    res = run_request("a left back for LaLiga", AS_OF, parse=parse_returning(spec_for(budget_eur=0)), db=db)
    cl = repo.get_clarify(db, res.run_id)
    assert cl["slot"] == "budget" and cl["options"] == []
    assert {u["slot"]: u["value"] for u in cl["understood"]}["league"] == "LaLiga"


def test_clarify_position_offers_the_sub_positions(db):
    res = run_request("someone for LaLiga under 3M", AS_OF, parse=parse_returning(spec_for(slots=[])), db=db)
    cl = repo.get_clarify(db, res.run_id)
    assert cl["slot"] == "position" and len(cl["options"]) == 13
    assert {"value": "Left-Back", "label": "Left-Back"} in cl["options"]


def test_clarify_club_for_the_squad_rule(db):
    spec = spec_for("a left back under 3M for LaLiga, our squad is full", squad_places_free=0)
    res = run_request(spec.source_text, AS_OF, parse=parse_returning(spec), db=db)
    cl = repo.get_clarify(db, res.run_id)
    assert cl["slot"] == "club" and cl["question"] == res.spec.clarification_question


def test_no_clarify_on_a_solved_run(pdf):
    con, res, _ = pdf
    assert repo.get_clarify(con, res.run_id) is None


def test_two_gaps_follow_the_question_order(db):
    """The validator asks for the budget before the league: the buttons answer the first question asked."""
    res = run_request("a left back", AS_OF, parse=parse_returning(spec_for(budget_eur=0, target_league=None)), db=db)
    q = res.spec.clarification_question
    assert q.index("budget") < q.index("league")
    cl = repo.get_clarify(db, res.run_id)
    assert cl["slot"] == "budget" and cl["options"] == [] and cl["missing"] == ["budget", "league"]


def test_a_model_question_first_sets_the_slot(db):
    spec = spec_for(budget_eur=0, target_league=None).model_copy(
        update={"status": "needs_clarification", "clarification_question": "Which league is your club in?"})
    res = run_request("a left back", AS_OF, parse=parse_returning(spec), db=db)
    q = res.spec.clarification_question
    assert q.index("league") < q.index("budget")
    cl = repo.get_clarify(db, res.run_id)
    assert cl["slot"] == "league" and cl["missing"] == ["league", "budget"] and cl["options"]


def test_a_failing_squad_fit_keeps_the_rest_of_the_view(tmp_path, monkeypatch):
    from backend.agent import orchestrator

    def boom(*a, **k):
        raise RuntimeError("squad_fit broke")

    monkeypatch.setattr(orchestrator, "squad_fit", boom)
    con = connect(tmp_path / "app.db")
    try:
        memory.use_demo_club(db=con)
        spec = spec_for(BETIS_QUERY, budget_eur=15_000_000, age_max=23, target_league=None, squad_places_free=0)
        res = run_request(BETIS_QUERY, AS_OF, parse=lambda t, a, m: (spec.model_copy(deep=True), None), db=con,
                          explain_when=lambda s: False)  # fmt: skip
        view = stored(con, res.run_id)["view"]
        assert view is not None and view["pool_points"] and view["budget_curve"] and view["squad"]
        assert "squad_fit" not in view
    finally:
        con.close()
