"""The squad rule ("make room") in the agent layer: parse guard, club profile, validator, orchestrator, rigor,
payload and re-solve. The LLM is faked; data, models and solver are real. The example club is the demo club,
Real Betis (club 150, LaLiga), on 2022-07-01."""

from __future__ import annotations

from datetime import date
import pandas as pd
import pytest

from backend.agent import llm, memory, rigor
from backend.agent.orchestrator import NEEDS_CLUB_QUESTION, _override, resolve_run, run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.agent.validator import load_vocab, validate
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry
from backend.tools.registry import ToolError

AS_OF = date(2022, 7, 1)
BETIS = 150
QUERY = "We need a left-back aged 23 or younger, budget 15 million euros, our squad is full"


def lb_spec(text: str = QUERY, **constraints) -> Spec:
    c = {"budget_eur": 15_000_000, "slots": [PositionSlot(position="Left-Back")], "age_max": 23} | constraints
    return Spec(problem_type="sign_one", as_of=AS_OF, constraints=Constraints(**c), status="ok", source_text=text)


@pytest.fixture(scope="module", autouse=True)
def no_real_backtest_report(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "BACKTEST_JSON", tmp_path_factory.mktemp("reports") / "backtest.json")
        yield


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "app.db")
    yield con
    con.close()


# ---------------------------------------------------------------- parse guard


@pytest.mark.parametrize("text,places", [
    ("a left back under 3M who fits LaLiga, our squad is full", 0),
    ("a left back under 3M who fits LaLiga, we must make room", 0),
    ("a left back under 3M who fits LaLiga, no room in the 25-man list", 0),
    ("a left back under 3M who fits LaLiga, we have 1 squad place left", 1),
    ("a left back under 3M who fits LaLiga, two registration places free", 2),
    ("a left back under 3M who fits LaLiga, the squad has room for 2 more", 2),
    ("a left back under 3M who fits LaLiga, we have 2 free places", 2),
    ("a left back under 3M who fits LaLiga, the squad list is full", 0),
    ("a left back under 3M who fits LaLiga, we have a full squad", 0),
    ("a left back under 3M who fits LaLiga, our squad's full", 0),
    ("a left back under 3M who fits LaLiga, our squad\u2019s full", 0),  # typographic apostrophe
])
def test_squad_wording_keeps_squad_places(text, places):
    spec = llm.check_parsed(lb_spec(text, budget_eur=3_000_000, target_league="ES1", squad_places_free=places), [],
                            load_vocab())  # fmt: skip
    assert spec.constraints.squad_places_free == places
    assert llm.SQUAD_DROPPED_NOTE not in spec.assumptions


@pytest.mark.parametrize("text,places", [
    ("a left back under 3M who fits LaLiga", 0),  # no squad wording
    ("a left back under 3M who fits LaLiga, we have 25 players", 0),  # a player count is not free places
    ("a left back under 3M who fits LaLiga, we only have one non-EU place left", 1),  # non-EU places are max_non_eu
    ("a left back under 3M for the Bundesliga, two overseas registration spots left", 2),
    ("a left back under 3M who fits LaLiga, our squad has places", 3),  # "3M" is a fee, not 3 places
    (QUERY, 23),  # "aged 23" is an age
    ("two centre backs for LaLiga, 10M in total, our squad is tight", 2),  # a slot count
    ("a left back under 3M who fits LaLiga, 25-man squad, we have places", 25),  # the list size
    ("a full-back to strengthen the squad, 10M, for LaLiga", 0),  # "full" in a position
    ("a left back at full price is fine, squad needs him, LaLiga", 0),
    ("a left back for LaLiga for a full season, squad depth", 0),
    ("fill two spots in the squad: left backs for LaLiga under 3M", 2),  # signings, not free places
    ("we need 2 free places filled in the squad, LaLiga, under 3M", 2),
])
def test_no_squad_wording_or_no_figure_drops_squad_places(text, places):
    s = lb_spec(text, budget_eur=3_000_000, target_league="ES1", squad_places_free=places)
    s = s.model_copy(update={"assumptions": ["Squad registration places read as full."]})
    spec = llm.check_parsed(s, [], load_vocab())
    assert spec.constraints.squad_places_free is None
    assert llm.SQUAD_DROPPED_NOTE in spec.assumptions
    assert "Squad registration places read as full." not in spec.assumptions


def test_parser_club_id_is_dropped():
    spec = llm.check_parsed(lb_spec("a left back under 3M who fits LaLiga", budget_eur=3_000_000, target_league="ES1",
                                    club_id=418), [], load_vocab())  # fmt: skip
    assert spec.constraints.club_id is None and llm.CLUB_ID_DROPPED_NOTE in spec.assumptions
    assert "club_id" not in llm.ParsedRequest.model_fields  # the model is never asked for it


def test_to_spec_maps_squad_places():
    parsed = llm.ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                               status="ok", squad_places_free=1)  # fmt: skip
    assert llm.to_spec(parsed, "x", AS_OF).constraints.squad_places_free == 1
    with pytest.raises(Exception):
        llm.ParsedRequest(problem_type="sign_one", slots=[], budget_eur=1, status="ok", squad_places_free=-1)


def test_validator_asks_about_more_than_a_squad_of_free_places():
    spec = validate(lb_spec(target_league="ES1", squad_places_free=30), load_vocab())
    assert spec.status == "needs_clarification" and "30 free squad places" in spec.clarification_question


# ---------------------------------------------------------------- club profile


def test_club_profile_with_the_club(db):
    memory.use_demo_club(db=db)
    prof = memory.club_profile(db=db)
    assert prof == {"league_id": "ES1", "league_name": "LaLiga", "club_id": BETIS, "club_name": "Real Betis Balompié"}
    assert repo.club_profile_line(db) == "Our club plays in LaLiga (ES1)"  # the parser line is unchanged
    spec = memory.apply(lb_spec(), db=db)
    assert spec.constraints.club_id == BETIS and spec.constraints.target_league == "ES1"
    assert "Club Real Betis Balompié (club 150) from the club profile." in spec.applied_from_memory
    assert memory.apply(spec, db=db) == spec  # idempotent
    other = memory.apply(lb_spec(target_league="GB1"), db=db)  # an ask for another league is not about this club
    assert other.constraints.club_id is None
    memory.add_preference("club_league", "GB1", db=db)  # a league alone replaces the profile and drops the club
    assert memory.club_profile(db=db) == {"league_id": "GB1", "league_name": "Premier League"}
    assert memory.apply(lb_spec(), db=db).constraints.club_id is None
    memory.add_preference("club", 11, db=db)  # league from the club's latest league game
    assert memory.club_profile(db=db)["league_id"] == "GB1" and memory.club_profile(db=db)["club_id"] == 11
    with pytest.raises(ValueError):
        memory.add_preference("club", 99999999, db=db)
    with pytest.raises(ValueError):
        memory.add_preference("club", "abc", db=db)


# ---------------------------------------------------------------- orchestrator


def test_squad_rule_without_a_club_asks_which_club(db):
    memory.add_preference("club_league", "ES1", db=db)
    res = run_request(QUERY, AS_OF, parse=lambda t, a, m: (lb_spec(squad_places_free=0), None), db=db)
    assert res.status == "needs_clarification" and res.spec.clarification_question == NEEDS_CLUB_QUESTION
    assert res.solution is None


def test_ask_for_another_league_than_the_profile_club_names_the_profile(db):
    memory.use_demo_club(db=db)
    res = run_request(QUERY, AS_OF, parse=lambda t, a, m: (lb_spec(target_league="GB1", squad_places_free=0), None),
                      db=db)  # fmt: skip
    assert res.status == "needs_clarification" and res.spec.constraints.club_id is None
    assert res.spec.clarification_question.startswith(
        "Your club profile is Real Betis Balompié (LaLiga), but this ask is for Premier League. Which club is this for?")


def test_mcp_spec_club_must_be_the_profile_club():
    from mcp.server.mcpserver.exceptions import ToolError as McpToolError

    from backend.mcp_server.server import _parse_spec

    raw = lb_spec(target_league="ES1", squad_places_free=0, club_id=418).model_dump(mode="json")
    betis = {"league_id": "ES1", "league_name": "LaLiga", "club_id": BETIS, "club_name": "Real Betis Balompié"}
    with pytest.raises(McpToolError, match="does not match the club profile"):
        _parse_spec(raw, betis)
    with pytest.raises(McpToolError, match="profile names no club"):
        _parse_spec(raw, {"league_id": "ES1", "league_name": "LaLiga"})
    with pytest.raises(McpToolError, match="profile names no club"):
        _parse_spec(raw, None)
    ok = lb_spec(target_league="ES1", squad_places_free=0, club_id=BETIS).model_dump(mode="json")
    assert _parse_spec(ok, betis).constraints.club_id == BETIS
    plain = lb_spec(target_league="ES1").model_dump(mode="json")
    assert _parse_spec(plain, None).constraints.club_id is None  # no club_id: nothing to check


def test_resolve_notes_a_club_change(tmp_path):
    con = connect(tmp_path / "app.db")
    try:
        memory.use_demo_club(db=con)
        first = run_request(QUERY, AS_OF, parse=lambda t, a, m: (lb_spec(squad_places_free=0), None), db=con,
                            explain_when=lambda sol: False)  # fmt: skip
        assert first.status == "ok" and first.spec.constraints.club_id == BETIS
        memory.add_preference("club", 368, db=con)  # Sevilla FC, also LaLiga
        again = resolve_run(first.run_id, {"squad_places_free": 1}, db=con)
        assert again.spec.constraints.club_id == 368
        note = next(a for a in again.spec.assumptions if a.startswith("Squad places set to "))
        assert "club Sevilla FC (club 368) (was Real Betis Balompié (club 150))" in note
    finally:
        con.close()


def test_injected_parser_cannot_set_the_club(db):
    memory.add_preference("club_league", "ES1", db=db)
    res = run_request(QUERY, AS_OF, parse=lambda t, a, m: (lb_spec(squad_places_free=0, club_id=418), None), db=db)
    assert res.parsed_spec.constraints.club_id is None
    assert res.status == "needs_clarification" and res.spec.constraints.club_id is None


def test_solve_spec_refuses_the_squad_rule_without_a_club():
    with pytest.raises(ToolError):
        registry.solve_spec(lb_spec(target_league="ES1", squad_places_free=0))


@pytest.fixture(scope="module")
def betis_run(tmp_path_factory):
    con = connect(tmp_path_factory.mktemp("betis") / "app.db")
    memory.use_demo_club(db=con)
    res = run_request(QUERY, AS_OF, parse=lambda t, a, m: (lb_spec(squad_places_free=0), None), db=con,
                      explain_when=lambda sol: False)  # fmt: skip
    yield con, res
    con.close()


def test_betis_full_squad_makes_room_with_one_departure(betis_run):
    con, res = betis_run
    assert res.status == "ok", res.error
    sol = res.solution
    assert sol.status == "optimal" and len(sol.picks) == 1 and len(sol.outgoing) == 1
    out = sol.outgoing[0]
    # pinned on the 2022-07-01 snapshot, the trained models and fee model prices (Betis as buyer and seller);
    # re-pinned after the calibration fix in 3a69e45 (was Truffert at 12_244_000 with Borja Iglesias sold for 13_049_000)
    assert sol.picks[0].name == "Adrien Truffert" and round(sol.picks[0].price_eur, -3) == 10_966_000
    assert (out.name, out.mode, round(out.price_eur, -3)) == ("Loren Morón", "sell", 3_486_000)
    assert round(out.minutes_share, 3) == 0.001
    # under the flat ratio this was Carvalho sold for 16M and an objective of 12_837_000
    assert round(sol.objective_value, -3) == 12_941_000
    assert sol.binding_constraints == ["budget", "age", "squad_places"]  # the sale adds value, yet the rule shaped the answer
    assert sol.deciding_constraint.endswith("squad_places: no free place, so Loren Morón is sold to make room.")
    assert out.age >= 23  # LaLiga: an under-23 own player is filial and frees nothing
    assert out.mode in {"sell", "loan"} and 0 <= out.minutes_share <= 1
    assert sol.objective_value == pytest.approx(sol.picks[0].objective_contrib + out.objective_contrib)
    pool_calls = [c for c in repo.list_tool_calls(con, res.run_id) if c.tool == "squad_as_of"]
    assert len(pool_calls) == 1 and pool_calls[0].citations and pool_calls[0].row_count == 27
    squad = res.solution_json["squad"]
    assert squad["squad_places_free"] == 0 and squad["squad_players"] == 27
    assert squad["sale_proceeds_added_to_budget"] is False
    assert [d["name"] for d in squad["outgoing"]] == [out.name]
    view = repo.latest_solution_for_spec(con, repo.get_run(con, res.run_id).spec_id).payload["view"]
    assert view["squad"]["club_id"] == BETIS and view["squad"]["outgoing"][0]["player_id"] == out.player_id
    assert view["squad"]["sources"]


def test_betis_rigor_states_the_rule_and_asks_about_the_departure(betis_run):
    _, res = betis_run
    texts = [a["text"] for a in res.rigor["assumptions"]]
    assert any(t.startswith("Registration places: LaLiga") for t in texts)
    assert any("filial" in t and "cannot see" in t for t in texts)
    # Every recorded citizenship (Transfermarkt plus Wikidata) leaves Betis with 3 non-EU squad players on 2022-07-01
    # (Pezzella, Guido Rodriguez, Lainez), within LaLiga's 3, so the over-count note stays quiet. Transfermarkt alone
    # counted 7. The note itself still fires on a squad over the cap.
    assert not any("non-EU players in this squad" in t for t in texts)
    over = pd.DataFrame({"is_eu": [False, False, None, False, False, True]})
    assert any("counts 5 non-EU players in this squad on 2022-07-01" in a["text"]
               for a in rigor._squad_assumptions(res.spec, over))  # fmt: skip
    assert any("Sale proceeds are not added" in t for t in texts)
    rule = next(a for a in res.rigor["assumptions"] if a["text"].startswith("Registration places"))
    assert rule["breaks_if"] and any("art" in u or "proliga" in u for u in rule["references"])
    name = res.solution.outgoing[0].name
    assert any(q.startswith(f"Does {name} want to leave, and ") for q in res.rigor["open_questions"])
    f = res.rigor["formulation"]
    assert any(c.startswith("squad_places:") for c in f["constraints"]) and "sell_j" in f["objective"]
    assert "sell_" in f["lp_text"]


def test_squad_payload_numbers_have_unit_classes(betis_run):
    _, res = betis_run

    def leaves(obj, key=None):
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield from leaves(v, k)
        elif isinstance(obj, list):
            for v in obj:
                yield from leaves(v, key)
        elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
            yield key

    assert sorted({k for k in leaves(res.solution_json["squad"]) if k not in llm._KEY_CLASS}) == []
    d = res.solution_json["squad"]["outgoing"][0]
    text = f"To make room, {d['name']} goes ({d['mode']}), a proxied fee of EUR {d['price_eur']:,}."
    assert llm.ungrounded_in_shown(text, res.solution_json) == []
    assert llm.ungrounded_in_shown(text + " He will fetch EUR 41,250,000.", res.solution_json) != []


def test_resolve_overrides_squad_places(betis_run):
    con, res = betis_run
    again = resolve_run(res.run_id, {"squad_places_free": 1}, db=con)
    assert again.status == "ok" and again.solution.outgoing == []
    assert again.spec.constraints.club_id == BETIS
    off = resolve_run(again.run_id, {"squad_places_free": None}, db=con)
    assert off.solution.outgoing == [] and "squad" not in off.solution_json
    assert sum(a.startswith("Squad places set to ") for a in off.spec.assumptions) == 1  # a chain keeps one note


def test_override_checks():
    assert _override({"squad_places_free": 0}) == {"squad_places_free": 0}
    assert _override({"max_non_eu": 1, "squad_places_free": None}) == {"max_non_eu": 1, "squad_places_free": None}
    for bad in ({"squad_places_free": -1}, {"squad_places_free": True}, {"squad_places_free": "2"}, {"budget_eur": 1}, {}):
        with pytest.raises(ValueError):
            _override(bad)


def test_rigor_without_the_rule_has_no_squad_lines():
    block = rigor.build(lb_spec(target_league="ES1"), None, None)
    assert not any("Registration places" in a["text"] for a in block["assumptions"])
    assert not any(c.startswith("squad_places") for c in block["formulation"]["constraints"])


def test_betis_with_25_free_places_needs_no_departure(betis_run):
    con, res = betis_run
    wide = resolve_run(res.run_id, {"squad_places_free": 25}, db=con)  # the most the validator and the form accept
    one = resolve_run(res.run_id, {"squad_places_free": 1}, db=con)
    assert wide.status == "ok" and wide.solution.status == "optimal", wide.solution.deciding_constraint
    assert wide.solution.outgoing == [] and "squad_places" not in wide.solution.binding_constraints
    assert [p.player_id for p in wide.solution.picks] == [p.player_id for p in one.solution.picks]
    assert wide.solution.picks[0].name == "Adrien Truffert"
