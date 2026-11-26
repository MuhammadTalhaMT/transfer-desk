"""Answer-quality and review fixes on the agent side (agentfix brief): folded names (I1), the infeasible run status,
the non-EU question without a cap, the Russia/Ukraine availability flag, unmeasured style words on the live path,
review items M1, M2, M3, M7, and the price_left wiring.

Data and models are real (the pinned snapshot); the LLM is faked by injected parse/explain callables or by calling
the deterministic half of the parse (`llm.check_parsed`) directly. No test calls an API.
"""

from __future__ import annotations

import unicodedata
from datetime import date

import pandas as pd
import pytest

from backend.agent import llm, memory, offline_parse, rigor
from backend.agent.cost import Usage
from backend.agent.orchestrator import SOLVED, pool_points, run_request, weights_json
from backend.agent.spec import Constraints, PositionSlot, Spec, Weights
from backend.agent.validator import (
    ADAPTATION_PROXY,
    NAME_FOLDS,
    fold_name,
    fold_sql,
    load_vocab,
    resolve_reference,
    validate,
)
from backend.data import ea
from backend.data.duck import open_duck
from backend.solver.solution import Pick, Solution
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

AS_OF = date(2022, 7, 1)
USAGE = Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)
ODEGAARD, HOJBJERG, KADIOGLU, BLASZCZYKOWSKI, KJAER, GROSS = 316264, 167799, 369316, 29835, 48859, 82873
GRIFFITHS = 45611  # Leigh Griffiths: an EA FC row at 2022-07-01 but no sub_position, so no style vector


@pytest.fixture(scope="module", autouse=True)
def no_real_backtest_report(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "BACKTEST_JSON", tmp_path_factory.mktemp("reports") / "backtest.json")
        yield


@pytest.fixture(scope="module")
def duck():
    c = open_duck()
    yield c
    c.close()


@pytest.fixture(scope="module")
def vocab():
    return load_vocab()


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "app.db")
    yield con
    con.close()


def spec_of(text: str, *, status="ok", reason=None, question=None, slots=("Left-Back",), budget=3_000_000,
            league="ES1", weights=None, **constraints) -> Spec:  # fmt: skip
    c = {"budget_eur": budget, "slots": [PositionSlot(position=s) for s in slots], "target_league": league}
    return Spec(problem_type="sign_one" if len(slots) == 1 else "squad_fill", as_of=AS_OF,
                constraints=Constraints(**(c | constraints)), status=status, unsupported_reason=reason,
                clarification_question=question, source_text=text, weights=weights or Weights())  # fmt: skip


def explain_any(spec, payload):
    return f"As of {payload['decision_date']}.", USAGE


# ---------------------------------------------------------------- I1: one fold on both sides


@pytest.mark.parametrize(("raw", "folded"), [
    ("Martin Ødegaard", "martin odegaard"), ("Pierre-Emile Højbjerg", "pierre-emile hojbjerg"),
    ("Ferdi Kadıoğlu", "ferdi kadioglu"), ("Jakub Błaszczykowski", "jakub blaszczykowski"),
    ("Novak Đoković", "novak dokovic"), ("Simon Kjær", "simon kjaer"), ("Pascal Groß", "pascal gross"),
    ("ØDEGAARD", "odegaard"), ("ŁUKASZ", "lukasz"), ("İlkay", "ilkay"), (None, ""),
])
def test_fold_name(raw, folded):
    assert fold_name(raw) == folded


def test_fold_covers_the_ea_fold():
    """Every letter the EA name matcher folds by hand is folded the same way here, so the two sides agree."""
    for ch, out in ea._FOLD.items():
        assert fold_name(chr(ch)) == out, chr(ch)
    assert all(not unicodedata.combining(c) for c in fold_name("".join(NAME_FOLDS)))


def test_sql_fold_matches_the_python_fold(duck):
    """The DuckDB pre-filter folds exactly as fold_name does, on the hard letters and on real player names."""
    samples = ["Martin Ødegaard", "Pierre-Emile Højbjerg", "Ferdi Kadıoğlu", "Jakub Błaszczykowski", "Novak Đoković",
               "Simon Kjær", "Pascal Groß", "Þórir Æsir Œuvre ẞ", "Ðuro", "ÆØÅ", "Müller", "Ñíguez"]  # fmt: skip
    for s in samples:
        (got,) = duck.execute(f"select {fold_sql('$s')}", {"s": s}).fetchone()
        assert got == fold_name(s), s
    rows = duck.execute(f"""select name, {fold_sql('name')} from players
                            where regexp_matches(name, '[øØæÆłŁßıđĐðÐþÞœŒ]') limit 400""").fetchall()  # fmt: skip
    assert len(rows) > 50
    assert [n for n, f in rows if f != fold_name(n)] == []


@pytest.mark.parametrize(("asked", "pid"), [
    ("Ødegaard", ODEGAARD), ("Odegaard", ODEGAARD), ("Martin Ødegaard", ODEGAARD), ("Højbjerg", HOJBJERG),
    ("Hojbjerg", HOJBJERG), ("Kadıoğlu", KADIOGLU), ("Kadioglu", KADIOGLU), ("Błaszczykowski", BLASZCZYKOWSKI),
    ("Kjær", KJAER), ("Kjaer", KJAER), ("Pascal Groß", GROSS), ("Pascal Gross", GROSS),
])
def test_names_with_hard_letters_resolve(duck, asked, pid):
    assert pid in [r.player_id for r in resolve_reference(duck, asked, AS_OF)]


def test_plays_like_odegaard_resolves_through_the_validator(duck, vocab):
    spec = spec_of("an attacking midfielder who plays like Martin Ødegaard for LaLiga, 30M euros",
                   slots=("Attacking Midfield",), budget=30_000_000, similar_to_name="Martin Ødegaard")  # fmt: skip
    out = validate(spec, vocab, duck)
    assert out.constraints.similar_to == ODEGAARD, (out.status, out.clarification_question, out.unsupported_reason)
    # the surname alone matches three Ødegaards and is asked about, by full name, never dropped
    bare = validate(spec.model_copy(update={"constraints": spec.constraints.model_copy(
        update={"similar_to_name": "Ødegaard"})}), vocab, duck)  # fmt: skip
    assert bare.status == "needs_clarification" and "Martin Ødegaard" in bare.clarification_question


# ---------------------------------------------------------------- M3: a reference with no style vector


def test_reference_without_a_style_vector_is_refused_with_the_proxy(duck, vocab):
    out = validate(spec_of("a striker who plays like Leigh Griffiths for the Premier League, 5M euros",
                           slots=("Centre-Forward",), league="GB1", budget=5_000_000, similar_to_name="Leigh Griffiths"),
                   vocab, duck)  # fmt: skip
    assert out.status == "unsupported"
    assert out.constraints.similar_to == GRIFFITHS
    assert "EA FC" in out.unsupported_reason and ADAPTATION_PROXY in out.unsupported_reason
    assert "no position" in out.unsupported_reason


def test_style_vector_needs_half_the_group_attributes():
    """Review minor 4: M3's second branch. A sub_position with under half of its group's attributes present has no
    vector (the model's MIN_PRESENT_SHARE rule); at or over half it has one."""
    from backend.agent import validator
    from backend.models.style import POSITION_GROUPS, group_columns

    group = POSITION_GROUPS["Centre-Back"]
    cols = group_columns(group)
    half = -(-len(cols) // 2)  # ceil
    row = pd.Series({c: (70 if i < half - 1 else None) for i, c in enumerate(cols)})
    assert not validator._has_style_vector(row, "Centre-Back")
    assert "only" in validator._no_vector_why(row, "Centre-Back") and "present" in validator._no_vector_why(row, "Centre-Back")
    full = pd.Series({c: (70 if i < half else None) for i, c in enumerate(cols)})
    assert validator._has_style_vector(full, "Centre-Back")


# ---------------------------------------------------------------- M2: a parser-expanded reference name


def test_reference_expanded_from_the_request_is_kept_with_a_note(vocab):
    text = "a left back who plays like Alba for LaLiga, 10M euros"
    out = llm.check_parsed(spec_of(text, budget=10_000_000, similar_to_name="Jordi Alba"), [], vocab)
    assert out.constraints.similar_to_name == "Jordi Alba" and out.status == "ok"
    assert llm.STYLE_COMPLETED_NOTE.format(name="Jordi Alba", asked="Alba") in out.assumptions


def test_reference_the_request_never_names_asks_who(vocab):
    text = "a left back who plays like our old captain for LaLiga, 10M euros"
    out = llm.check_parsed(spec_of(text, budget=10_000_000, similar_to_name="Jordi Alba"), [], vocab)
    assert out.constraints.similar_to_name is None
    assert out.status == "needs_clarification"
    assert "Jordi Alba" in out.clarification_question and "full name" in out.clarification_question
    assert llm.STYLE_ASKED_NOTE in out.assumptions and llm.STYLE_DROPPED_NOTE not in out.assumptions


def test_reference_named_in_full_gets_no_note(vocab):
    text = "a left back who plays like Jordi Alba for LaLiga, 10M euros"
    out = llm.check_parsed(spec_of(text, budget=10_000_000, similar_to_name="Jordi Alba"), [], vocab)
    assert out.status == "ok" and out.constraints.similar_to_name == "Jordi Alba"
    assert not any("parser's reading" in a for a in out.assumptions)


# ---------------------------------------------------------------- item 5: unmeasured style words, live path


@pytest.mark.parametrize(("text", "trait", "slot", "budget", "league"), [
    ("We need a striker who presses high, budget 20M euros, Premier League.", "Pressing", "Centre-Forward", 20, "GB1"),
    ("A centre-back who is good in the air for Serie A, up to 15M euros.", "Aerial ability", "Centre-Back", 15, "IT1"),
    ("A defensive midfielder who is a leader, LaLiga, 10M euros.", "Leadership", "Defensive Midfield", 10, "ES1"),
    ("A right winger with a high work rate for the Eredivisie, 5M euros.", "Work rate", "Right Winger", 5, "NL1"),
])
def test_live_parse_refusing_a_style_word_is_solved_without_it(vocab, text, trait, slot, budget, league):
    """The model may still answer unsupported for a style word; check_parsed turns that into an ok Spec with the
    trait's assumption line, exactly as the offline reader does."""
    parsed = spec_of(text, status="unsupported", reason=f"{trait} is not in the data.", slots=(slot,),
                     budget=budget * 1_000_000, league=league)  # fmt: skip
    out = llm.check_parsed(parsed, [], vocab)
    assert out.status == "ok" and out.unsupported_reason is None
    line = (offline_parse.STYLE_RATED if trait in offline_parse.EA_RATED_TRAITS else offline_parse.STYLE_NOT_MEASURED)
    assert line.format(trait=trait) in out.assumptions


def test_live_parse_style_line_matches_the_offline_reader(vocab):
    text = "We need a striker who presses high, budget 20M euros, Premier League."
    live = llm.check_parsed(spec_of(text, status="unsupported", reason="Pressing is not measured.",
                                    slots=("Centre-Forward",), budget=20_000_000, league="GB1"), [], vocab)  # fmt: skip
    off, _ = offline_parse.parse_offline(text, AS_OF, [], vocab=vocab)
    assert live.status == off.status == "ok"
    line = "Pressing is not measured in this data; the shortlist ignores it."
    assert line in live.assumptions and line in off.assumptions


@pytest.mark.parametrize("text", [
    "A pressing striker for Ligue 1 under 6M euros whose wages stay below 40k a week.",
    "A hard-working right winger for the Eredivisie, budget 5M euros, with no serious injury history.",
])
def test_style_words_never_unlock_an_out_of_scope_ask(vocab, text):
    parsed = spec_of(text, status="unsupported", reason="Wages and injuries are not in the data.",
                     slots=("Centre-Forward",), budget=5_000_000, league="FR1")  # fmt: skip
    assert llm.check_parsed(parsed, [], vocab).status == "unsupported"


# Review I-1: a style word removes only itself. Each request also asks for something the data cannot check; the
# result must stay unsupported or ask about it, on both readers. (request, slot, budget M, league, model's reason)
MIXED = [
    ("A centre-back who is a leader and speaks Spanish, LaLiga, 10M euros.", "Centre-Back", 10, "ES1",
     "Leadership and spoken language are not in the data.", "speaks Spanish"),
    ("A striker who presses high and has a Spanish passport, Premier League, 20M euros.", "Centre-Forward", 20, "GB1",
     "Pressing and a Spanish passport are not in the data.", "Spanish passport"),
    ("A right winger who is fast and has played in the Champions League, Eredivisie, 5M euros.", "Right Winger", 5,
     "NL1", "Pace and Champions League experience are not in the data.", "Champions League"),
]


@pytest.mark.parametrize(("text", "slot", "budget", "league", "reason", "other"), MIXED, ids=[m[5] for m in MIXED])
def test_style_word_never_drops_another_criterion_live(vocab, text, slot, budget, league, reason, other):
    parsed = spec_of(text, status="unsupported", reason=reason, slots=(slot,), budget=budget * 1_000_000, league=league)
    out = llm.check_parsed(parsed, [], vocab)
    assert out.status == "unsupported", out.assumptions
    assert out.unsupported_reason == reason


@pytest.mark.parametrize(("text", "slot", "budget", "league", "reason", "other"), MIXED, ids=[m[5] for m in MIXED])
def test_style_word_never_drops_another_criterion_offline(vocab, text, slot, budget, league, reason, other):
    out, _ = offline_parse.parse_offline(text, AS_OF, [], vocab=vocab)
    assert out.status in ("unsupported", "needs_clarification"), out.assumptions
    said = (out.clarification_question or "") + (out.unsupported_reason or "")
    assert other.lower() in said.lower(), said


@pytest.mark.parametrize("reason", [
    "The leading scorer in the league is not a criterion the data holds.",  # "leader"-like word, not style
    "Press conferences and media duties are not in the data.",
])
def test_a_reason_that_only_sounds_like_style_is_not_unlocked(vocab, reason):
    """Review minor 13: 'press conference' or 'league leader' in a reason is not a style word."""
    text = "A centre-back for LaLiga, 10M euros, who is good with the media."
    out = llm.check_parsed(spec_of(text, status="unsupported", reason=reason, slots=("Centre-Back",),
                                   budget=10_000_000), [], vocab)  # fmt: skip
    assert out.status == "unsupported"


# ---------------------------------------------------------------- review I-2: copy for traits EA FC rates


@pytest.mark.parametrize(("text", "line"), [
    ("A striker who presses high for the Premier League, 20M euros.",
     "Pressing is not measured in this data; the shortlist ignores it."),
    ("A defensive midfielder who is a leader, LaLiga, 10M euros.",
     "Leadership is not measured in this data; the shortlist ignores it."),
    ("A pacy right winger for the Eredivisie, 5M euros.", offline_parse.STYLE_RATED.format(trait="Pace")),
    ("A centre-back who is good in the air for Serie A, up to 15M euros.",
     offline_parse.STYLE_RATED.format(trait="Aerial ability")),
    ("A right winger with a high work rate for the Eredivisie, 5M euros.",
     offline_parse.STYLE_RATED.format(trait="Work rate")),
    ("A left winger who is good at dribbling, LaLiga, 5M euros.", offline_parse.STYLE_RATED.format(trait="Dribbling")),
])
def test_trait_copy_says_measured_only_when_true(vocab, text, line):
    off, _ = offline_parse.parse_offline(text, AS_OF, [], vocab=vocab)
    assert line in off.assumptions
    rated = offline_parse.STYLE_RATED.format(trait="X")
    assert "not measured" not in rated and "plays like" in rated and "EA FC" in rated


def test_rated_traits_are_ea_columns():
    """Every trait the copy calls rated has an EA FC column; the two called not measured have none."""
    from backend.data.duck import EA_ATTRIBUTES, EXTERNAL_INCLUDE

    cols = set(EA_ATTRIBUTES) | {"work_rate"}
    assert "work_rate" in EXTERNAL_INCLUDE["ea_players"][1]
    for trait, needs in offline_parse.EA_RATED_TRAITS.items():
        assert set(needs) <= cols, trait
    assert not any("press" in c or "leader" in c for c in cols)
    assert set(offline_parse.EA_RATED_TRAITS) == {"Pace", "Dribbling", "Aerial ability", "Work rate"}


def test_sign_him_quick_is_not_a_pace_trait(vocab):
    """Review minor 6: 'quick' about the deal is not the player's pace."""
    off, _ = offline_parse.parse_offline("We need a left back for LaLiga quick, 3M euros.", AS_OF, [], vocab=vocab)
    assert not any("Pace" in a for a in off.assumptions)
    assert offline_parse.style_notes("We need to sign him quick") == []


# ---------------------------------------------------------------- M1: an explicit "no cap" beats the profile


@pytest.mark.parametrize("text", [
    "a left back under 3M EUR who fits LaLiga, nationality does not matter",
    "a left back under 3M EUR who fits LaLiga, no non-EU cap",
    "a left back under 3M EUR who fits LaLiga, any nationality",
])
def test_explicit_no_cap_beats_the_profile_default(db, text):
    memory.add_preference("profile_non_eu", "2", db=db)
    out = memory.apply(spec_of(text), db=db)
    assert out.constraints.max_non_eu is None
    assert not any("Non-EU places" in a for a in out.applied_from_memory)
    assert memory.NON_EU_WAIVED_NOTE.format(n=2) in out.assumptions


def test_no_non_eu_places_is_still_a_cap_of_zero(db):
    """'no non-EU places' is a cap of 0 the parse sets, not a waiver: the profile must not replace it."""
    assert not memory.waives_non_eu_cap("a left back for LaLiga, 3M, no non-EU places")
    memory.add_preference("profile_non_eu", "2", db=db)
    out = memory.apply(spec_of("a left back for LaLiga, 3M, no non-EU places", max_non_eu=0), db=db)
    assert out.constraints.max_non_eu == 0


def test_plain_question_still_takes_the_profile_cap(db):
    memory.add_preference("profile_non_eu", "2", db=db)
    assert memory.apply(spec_of("we need a left back under 3M EUR who fits LaLiga"), db=db).constraints.max_non_eu == 2


# ---------------------------------------------------------------- M7: changing club clears free squad places


def test_changing_club_clears_free_squad_places(db):
    memory.add_preference("club", {"club_id": 150, "league_id": "ES1"}, db=db)  # Real Betis
    memory.add_preference("profile_squad_places", "3", db=db)
    assert memory.profile_defaults(db=db).get(repo.PROFILE_SQUAD_PLACES) == 3
    memory.add_preference("club", {"club_id": 150, "league_id": "ES1"}, db=db)  # same club again: kept
    assert memory.profile_defaults(db=db).get(repo.PROFILE_SQUAD_PLACES) == 3
    memory.add_preference("club", {"club_id": 418, "league_id": "ES1"}, db=db)  # Real Madrid: cleared
    assert memory.profile_defaults(db=db).get(repo.PROFILE_SQUAD_PLACES) is None


# ---------------------------------------------------------------- item 2: the infeasible status


def test_infeasible_run_has_its_own_status_and_keeps_the_diagnosis(db):
    def broke(text, as_of, mem):
        return spec_of(text, budget=1), USAGE

    res = run_request("a left back for 1 euro who fits LaLiga", AS_OF, parse=broke, explain=explain_any, db=db)
    assert res.status == "infeasible" and res.status in SOLVED and res.error is None
    run = repo.get_run(db, res.run_id)
    assert run.status == "infeasible" and run.error is None
    assert "budget" in res.solution.binding_constraints and res.solution_json["deciding_constraint"]
    stored = repo.latest_solution_for_spec(db, run.spec_id)
    assert stored.solution.status == "infeasible"


# ---------------------------------------------------------------- item 3 and item 4 on the rigor block


def pick(pid: int, name: str) -> Pick:
    return Pick(player_id=pid, name=name, sub_position="Left-Back", price_eur=1e6, ev_eur=2e6, growth_q10=0.0,
                growth_q50=0.1, growth_q90=0.2, p_fit=0.5, p_beat_pool=0.5, objective_contrib=1.0)  # fmt: skip


def pool_of(*rows) -> pd.DataFrame:
    return pd.DataFrame([{"player_id": p, "name": n, "is_eu": eu, "league_id": lg, "price_eur": 1e6, "ev_eur": 2e6}
                         for p, n, eu, lg in rows])  # fmt: skip


def test_non_eu_pick_without_a_cap_asks_if_a_place_is_free():
    spec = spec_of("a left back for LaLiga, 3M")
    sol = Solution(status="optimal", picks=[pick(1, "A Brazilian")])
    block = rigor.build(spec, sol, pool_of((1, "A Brazilian", False, "BRA1")))
    qs = [q for q in block["open_questions"] if "non-EU place free" in q]
    assert len(qs) == 1 and "A Brazilian" in qs[0] and "no non-EU cap" in qs[0] and "LaLiga" in qs[0]


@pytest.mark.parametrize("league", ["GB1", "L1", "NL1", "IT1"])
def test_no_non_eu_question_in_a_league_without_a_known_quota(league):
    """Review I-5: only leagues with a non-EU rule in the club-rules data (rigor.NON_EU_QUOTAS: LaLiga) are asked."""
    spec = spec_of("a left back, 3M", league=league)
    block = rigor.build(spec, Solution(status="optimal", picks=[pick(1, "A Brazilian")]),
                        pool_of((1, "A Brazilian", False, "BRA1")))  # fmt: skip
    assert not any("non-EU" in q for q in block["open_questions"])


def test_no_non_eu_question_when_nationality_does_not_matter():
    """Review I-5 with M1: the user already said nationality does not matter, so the page does not ask."""
    spec = spec_of("a left back for LaLiga, 3M, nationality does not matter")
    block = rigor.build(spec, Solution(status="optimal", picks=[pick(1, "A Brazilian")]),
                        pool_of((1, "A Brazilian", False, "BRA1")))  # fmt: skip
    assert not any("non-EU" in q for q in block["open_questions"])


def test_unknown_citizenship_without_a_cap_asks_too():
    block = rigor.build(spec_of("a left back for LaLiga, 3M"), Solution(status="optimal", picks=[pick(1, "Nobody")]),
                        pool_of((1, "Nobody", None, "ES1")))  # fmt: skip
    assert any("Nobody" in q and "non-EU place free" in q for q in block["open_questions"])


def test_eu_pick_without_a_cap_raises_no_non_eu_question():
    block = rigor.build(spec_of("a left back for LaLiga, 3M"), Solution(status="optimal", picks=[pick(1, "A Spaniard")]),
                        pool_of((1, "A Spaniard", True, "ES1")))  # fmt: skip
    assert not any("non-EU" in q for q in block["open_questions"])


@pytest.mark.parametrize(("league", "country"), [("RU1", "Russia"), ("UKR1", "Ukraine")])
def test_availability_flag_for_clubs_in_russia_and_ukraine(league, country):
    spec = spec_of("a left back for LaLiga, 3M")
    block = rigor.build(spec, Solution(status="optimal", picks=[pick(7, "Ivan")]),
                        pool_of((7, "Ivan", True, league), (8, "Juan", True, "ES1")))  # fmt: skip
    (flag,) = block["flags"]
    assert flag["player_id"] == 7 and flag["kind"] == "availability" and flag["league_id"] == league
    assert flag["label"] == f"Club in {country} after 24 Feb 2022: check availability"
    assert "FIFA" in flag["source"] and "7 March 2022" in flag["source"]
    assert flag["source"].endswith(rigor.AVAILABILITY_URL) and rigor.AVAILABILITY_URL.startswith("https://inside.fifa.com/")
    assert "foreign players and coaches" in flag["text"] and f"Check whether it still applies on {AS_OF.isoformat()}" in flag["text"]
    # review I-3: nothing the 7 March 2022 release does not say
    for unsupported in ("sanction", "bank", "extended", "disrupted", "30 June"):
        assert unsupported not in flag["text"].lower()
    assert any("Ivan" in q and "7 March 2022" in q for q in block["open_questions"])


def test_availability_flag_only_for_the_cards_shown():
    """Pool rows in Russia that are neither a pick nor the runner-up get no flag (they are never shown)."""
    sol = Solution(status="optimal", picks=[pick(1, "Juan")], runner_up=pick(2, "Ivan"))
    block = rigor.build(spec_of("a left back for LaLiga, 3M"), sol,
                        pool_of((1, "Juan", True, "ES1"), (2, "Ivan", True, "RU1"), (3, "Pavel", True, "RU1")))  # fmt: skip
    assert [f["player_id"] for f in block["flags"]] == [2]


def test_no_availability_flag_before_the_invasion_or_elsewhere():
    before = spec_of("a left back for LaLiga, 3M").model_copy(update={"as_of": date(2022, 2, 23)})
    block = rigor.build(before, Solution(status="optimal", picks=[pick(7, "Ivan")]), pool_of((7, "Ivan", True, "RU1")))
    assert block["flags"] == [] and not any("24 February" in q for q in block["open_questions"])
    assert rigor.availability_flag("Juan", "ES1", AS_OF) is None and rigor.availability_flag("Ivan", None, AS_OF) is None


def test_availability_flag_changes_no_score(db):
    """Review minor 2: the same ask decided before and after 24 February 2022 rules gives the same picks and score,
    whatever the flag says: a Russian-league ask solved at 2022-07-01 with the flag cut-off moved past it."""
    def ru(text, as_of, mem):
        return spec_of(text, budget=5_000_000, slots=("Centre-Back",), source_leagues=["RU1"]), USAGE

    text = "a centre-back from the Russian league for LaLiga, 5M euros"
    flagged = run_request(text, AS_OF, parse=ru, explain=explain_any, db=db)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rigor, "AVAILABILITY_FROM", date(2099, 1, 1))
        plain = run_request(text, AS_OF, parse=ru, explain=explain_any, db=db)
    assert flagged.rigor["flags"] and plain.rigor["flags"] == []
    assert [p.player_id for p in flagged.solution.picks] == [p.player_id for p in plain.solution.picks]
    assert [p.objective_contrib for p in flagged.solution.picks] == [p.objective_contrib for p in plain.solution.picks]
    assert flagged.solution.runner_up == plain.solution.runner_up


def test_flags_key_is_always_there():
    assert "flags" in rigor.KEYS
    assert rigor.build(spec_of("x"), None, None)["flags"] == []


# ---------------------------------------------------------------- price_left wiring


def test_price_left_shows_the_leaving_term_in_the_objective_and_weights():
    on = spec_of("a left back for LaLiga, 3M", weights=Weights(price_left=True))
    off = spec_of("a left back for LaLiga, 3M")
    f_on = rigor.build(on, None, None)["formulation"]
    f_off = rigor.build(off, None, None)["formulation"]
    assert "(1 - p_left_i) * ev_eur_i" in f_on["objective"] and "p_left" not in f_off["objective"]
    assert f_on["weights"].get("price_left") is True and "price_left" not in f_off["weights"]
    assert weights_json(on) == {"lam": 0.5, "kappa": 0.0, "price_left": True}
    assert weights_json(off) == {"lam": 0.5, "kappa": 0.0}
    assert any("(1 - p_left) * ev" in a["text"] for a in rigor.build(on, None, None)["assumptions"])


def test_price_left_scores_pool_points_with_the_leaving_term():
    from backend.agent import orchestrator

    scored = pd.DataFrame({"player_id": [1, 2], "name": ["A", "B"], "sub_position": ["Left-Back", "Left-Back"],
                           "price_eur": [1e6, 1e6], "ev_eur": [4e6, 4e6], "p_fit": [0.5, 0.5],
                           "downside_eur": [0.0, 0.0], "p_beat_pool": [0.5, 0.5], "p_left": [0.5, 0.0]})  # fmt: skip
    sol = Solution(status="optimal", picks=[pick(2, "B")])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(orchestrator, "_eligible", lambda spec, df: df)
        on = {p["player_id"]: p["score_eur"] for p in
              pool_points(spec_of("x", weights=Weights(price_left=True)), sol, scored)}
        off = {p["player_id"]: p["score_eur"] for p in pool_points(spec_of("x"), sol, scored)}
    assert off[1] == off[2] == pytest.approx(4e6 - 1e6 + 0.5 * 0.5 * 1e6)
    assert on[1] == pytest.approx(0.5 * 4e6 - 1e6 + 0.5 * 0.5 * 1e6) and on[2] == pytest.approx(off[2])
