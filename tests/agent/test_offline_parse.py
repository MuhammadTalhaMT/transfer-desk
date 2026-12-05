"""The offline reader (backend/agent/offline_parse.py): a rule-based parse used when no Anthropic key is set.

Each row of PHRASINGS is one request and the fields the reader must produce, scored after `check_parsed` and the
validator exactly as the live parse is. Only the keys given are checked. No test calls the API.
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent import llm, offline_parse
from backend.agent.cost import Usage, cost_usd
from backend.agent.offline_parse import OFFLINE_MODEL, parse_offline, use_offline
from backend.agent.validator import load_vocab

AS_OF = date(2022, 7, 1)
LB = [("Left-Back", 1)]
CB = [("Centre-Back", 1)]

# (request, memory, expected fields). slots as (position, count) pairs, order-insensitive.
PHRASINGS = [
    # positions and abbreviations
    ("We need a left back under 3M EUR who fits LaLiga", [], {"slots": LB, "budget_eur": 3_000_000, "target_league": "ES1",
                                                           "problem_type": "sign_one", "status": "ok", "age_max": None}),
    ("Need a LB for La Liga, budget 3M", [], {"slots": LB, "budget_eur": 3_000_000, "target_league": "ES1", "status": "ok"}),
    ("A CB and a DM for the EPL, 20 million euros total", [],
     {"slots": [("Centre-Back", 1), ("Defensive Midfield", 1)], "problem_type": "squad_fill", "budget_eur": 20_000_000,
      "target_league": "GB1", "status": "ok"}),
    ("two centre-halves for Serie A, budget €15m", [],
     {"slots": [("Centre-Back", 2)], "problem_type": "squad_fill", "budget_eur": 15_000_000, "target_league": "IT1"}),
    ("a number 6 for Ligue 1, 2.5 million euros", [], {"slots": [("Defensive Midfield", 1)], "budget_eur": 2_500_000,
                                                      "target_league": "FR1", "status": "ok"}),
    ("A box-to-box midfielder for the Eredivisie, budget 4M€", [], {"slots": [("Central Midfield", 1)], "target_league": "NL1"}),
    ("We want a striker for Liga Portugal, 6M EUR", [], {"slots": [("Centre-Forward", 1)], "target_league": "PO1"}),
    ("A keeper for the Bundesliga, 3M euros", [], {"slots": [("Goalkeeper", 1)], "target_league": "L1"}),
    ("A right winger and a left winger for LaLiga, 30M€ for both", [],
     {"slots": [("Right Winger", 1), ("Left Winger", 1)], "problem_type": "squad_fill"}),
    ("An attacking midfielder for Serie A, 12M euros", [], {"slots": [("Attacking Midfield", 1)]}),
    ("A second striker for Ligue 1, 5M euros", [], {"slots": [("Second Striker", 1)]}),
    ("one Right-Back and one Left Midfield for the Premier League, 10M EUR", [],
     {"slots": [("Right-Back", 1), ("Left Midfield", 1)], "problem_type": "squad_fill"}),
    # a left-footed centre-back is a centre-back with a foot, not a left-back
    ("Looking for a left-footed centre-back for the Premier League, budget 15M euros", [],
     {"slots": CB, "foot": "left", "target_league": "GB1", "budget_eur": 15_000_000}),
    ("a two-footed DM for Serie A, 8M€", [], {"foot": "both"}),
    ("a right-footed right back for Ligue 1, 4M euros", [], {"foot": "right", "slots": [("Right-Back", 1)]}),
    # money forms
    ("a left back for LaLiga, 3M€", [], {"budget_eur": 3_000_000}),
    ("a left back for LaLiga, €3m", [], {"budget_eur": 3_000_000}),
    ("a left back for LaLiga, 3 million euros", [], {"budget_eur": 3_000_000}),
    ("a left back for LaLiga, up to 15m", [], {"budget_eur": 15_000_000, "status": "ok"}),
    ("a left back for LaLiga, 500k euros", [], {"budget_eur": 500_000}),
    ("a left back for LaLiga, budget EUR 2,500,000", [], {"budget_eur": 2_500_000}),
    ("two centre-backs for LaLiga at up to 5M each", [], {"budget_eur": 10_000_000, "slots": [("Centre-Back", 2)],
                                                          "status": "ok"}),
    # ages
    ("a striker under 26 for Serie A, 10M EUR", [], {"age_max": 25, "age_min": None}),
    ("a striker 26 or younger for Serie A, 10M EUR", [], {"age_max": 26}),
    ("a striker aged 23 or younger for Serie A, 10M EUR", [], {"age_max": 23}),
    ("a striker aged between 20 and 24 for Serie A, 10M EUR", [], {"age_min": 20, "age_max": 24}),
    ("a striker aged 21 to 26 for Serie A, 10M EUR", [], {"age_min": 21, "age_max": 26}),
    ("a U23 striker for Serie A, 10M EUR", [], {"age_max": 23}),
    ("a keeper over 24 for Serie A, 10M EUR", [], {"age_min": 25, "age_max": None}),
    ("a striker no older than 27 for Serie A, 10M EUR", [], {"age_max": 27}),
    ("a young striker for Serie A, 10M EUR", [], {"age_min": None, "age_max": None, "status": "ok"}),
    ("a striker for Serie A, 10M EUR, no more than one player over 29", [], {"max_over_29": 1, "age_min": None}),
    # leagues: target vs source
    ("Our LaLiga side wants a striker currently playing in the Eredivisie, budget 12M€", [],
     {"target_league": "ES1", "source_leagues": ["NL1"], "status": "ok"}),
    ("We play in Serie A and need a left back from Ligue 1 or Liga Portugal, 9M EUR", [],
     {"target_league": "IT1", "source_leagues": ["FR1", "PO1"]}),
    ("A centre-back out of the Belgian Pro League, 3M euros", [],
     {"target_league": None, "source_leagues": ["BE1"], "status": "needs_clarification"}),
    ("A centre-back for the Austrian Bundesliga, 2M euros", [], {"target_league": "A1"}),
    ("A centre-back for the Scottish Premiership, 2M euros", [], {"target_league": "SC1"}),
    ("A centre-back for a Superliga club, 2M euros", [], {"target_league": None, "status": "needs_clarification"}),
    ("A centre-back for the Championship, 2M euros", [], {"target_league": None, "status": "needs_clarification"}),
    ("A centre-back for 2. Bundesliga, 2M euros", [], {"target_league": None, "status": "needs_clarification"}),
    # club profile memory: fills a blank league, the question's own league wins
    ("Get us a right winger from the Eredivisie, 8M€ budget.", ["Our club plays in LaLiga (ES1)"],
     {"target_league": "ES1", "source_leagues": ["NL1"], "applied_from_memory": ["Our club plays in LaLiga (ES1)"],
      "status": "ok"}),
    ("We were just promoted to the Premier League and need a centre-back, up to 10M EUR.",
     ["Our club plays in Ligue 1 (FR1)"], {"target_league": "GB1", "applied_from_memory": [], "status": "ok"}),
    # non-EU places and squad places
    ("a left back for LaLiga, 4M euros, we only have one non-EU place left", [], {"max_non_eu": 1}),
    ("two centre-backs for Serie A, 12M euros. No non-EU slots free.", [], {"max_non_eu": 0}),
    ("a winger on the right for the Bundesliga, 6M euros. We have two overseas registration spots left.", [],
     {"max_non_eu": 2, "slots": [("Right Winger", 1)]}),
    ("A striker for LaLiga, 10M EUR. His passport does not matter to us.", [], {"max_non_eu": None}),
    ("A striker for LaLiga, 12M euros. We have 1 squad place left.", [], {"squad_places_free": 1}),
    ("A striker for LaLiga, 12M euros. Our squad is full.", [], {"squad_places_free": 0}),
    ("A DM for Serie A, 10M euros. We have 25 players.", [], {"squad_places_free": None, "status": "ok"}),
    # when unsure, ask
    ("I need a left back who fits LaLiga.", [], {"slots": LB, "target_league": "ES1", "status": "needs_clarification",
                                                 "budget_eur": 0}),
    ("Get me a defender for the Premier League, budget 10M€.", [],
     {"slots": [], "budget_eur": 10_000_000, "target_league": "GB1", "status": "needs_clarification"}),
    ("We want a winger for the Bundesliga with £12m to spend.", [],
     {"slots": [], "target_league": "L1", "budget_eur": 0, "status": "needs_clarification"}),
    ("A full back for LaLiga, 5M euros", [], {"slots": [], "status": "needs_clarification"}),
    ("A midfielder for LaLiga, 5M euros", [], {"slots": [], "status": "needs_clarification"}),
    ("A left back, 5M euros", [], {"target_league": None, "status": "needs_clarification"}),
    ("hello there", [], {"status": "needs_clarification"}),
    # out of scope and style
    # a style described only in words is solved without it, with an assumption line
    ("We need a striker who is good at pressing, budget 20M euros, Premier League.", [],
     {"target_league": "GB1", "status": "ok", "slots": [("Centre-Forward", 1)],
      "assumption": "Pressing is not measured in this data; the shortlist ignores it."}),
    ("A ball-playing centre-back for Serie A, up to 15M€.", [],
     {"status": "ok", "slots": CB, "target_league": "IT1",
      "assumption": "The style trait 'ball-playing' described in words is not filtered on; the shortlist ignores it."}),
    ("Find a centre-back for Ligue 1 under 6M€ whose wages stay below 40k a week.", [],
     {"target_league": "FR1", "status": "unsupported", "budget_eur": 6_000_000}),
    ("a right winger for the Eredivisie, budget 5M€, with no serious injury history.", [],
     {"target_league": "NL1", "status": "unsupported"}),
    # a named style model is supported and resolved by the validator, like the live parse
    ("Find a left back who plays like Jordi Alba for LaLiga, under 10M€.", [],
     {"slots": LB, "budget_eur": 10_000_000, "status": "ok", "similar_to": 69751}),
    ("We'd like a left back for LaLiga, 5M euros", [], {"similar_to": None, "status": "ok"}),
    # precision: one of two positions, a plural with no number, an idiom that names no position
    ("a left back or a right back, 5M, LaLiga", [], {"slots": [], "status": "needs_clarification"}),
    ("our number one priority is a striker, 10M, LaLiga", [],
     {"slots": [("Centre-Forward", 1)], "problem_type": "sign_one", "status": "ok"}),
    ("we need cover for our centre-backs, 5M, LaLiga", [], {"status": "needs_clarification"}),
    # the club's own league, however the club is named
    ("My team plays in Serie A and needs a left back for 5M", [], {"target_league": "IT1", "source_leagues": [],
                                                                  "status": "ok"}),
    ("The club plays in Serie A, find a left back for 5M", [], {"target_league": "IT1", "source_leagues": []}),
    # "pay" is a fee, a weekly figure is a wage
    ("we can pay up to 5M for a left back, LaLiga", [], {"budget_eur": 5_000_000, "status": "ok"}),
    ("left back, 5M fee, LaLiga, we pay him 50k a week max", [], {"budget_eur": 5_000_000}),
    # our own injured player is the reason to buy, not a filter on candidates
    ("our left back is injured, need a replacement, 5M, LaLiga", [], {"slots": LB, "status": "ok"}),
    ("a left back with no injury history, 5M, LaLiga", [], {"status": "unsupported"}),
]


def _check(spec, expected: dict) -> list[str]:
    c = spec.constraints
    wrong = []
    for k, want in expected.items():
        if k == "slots":
            got = sorted((s.position, s.count) for s in c.slots)
            want = sorted(want)
        elif k in ("status", "problem_type", "applied_from_memory"):
            got = getattr(spec, k)
        elif k == "proxy_offered":
            got = bool(spec.unsupported_reason and ("minutes" in spec.unsupported_reason or "900" in spec.unsupported_reason))
        elif k == "assumption":  # a substring of one assumption line
            got = want if any(want in line for line in spec.assumptions) else spec.assumptions
        elif k == "source_leagues":
            got, want = sorted(c.source_leagues), sorted(want)
        else:
            got = getattr(c, k)
        if got != want:
            wrong.append(f"{k}: got {got!r}, want {want!r}")
    return wrong


@pytest.fixture(scope="module")
def vocab():
    return load_vocab()


@pytest.mark.parametrize(("text", "memory", "expected"), PHRASINGS, ids=[p[0][:60] for p in PHRASINGS])
def test_phrasings(vocab, text, memory, expected):
    spec, _ = parse_offline(text, AS_OF, memory, vocab=vocab)
    assert _check(spec, expected) == [], spec.model_dump(mode="json")


def test_usage_is_an_offline_row_at_zero_cost(vocab):
    _, usage = parse_offline("a left back for LaLiga, 3M euros", AS_OF, [], vocab=vocab)
    assert isinstance(usage, Usage) and usage.model == OFFLINE_MODEL
    assert (usage.input_tokens, usage.output_tokens) == (0, 0)
    assert cost_usd(usage) == 0.0  # priced at zero in backend/config.py, so no pricing lookup fails


def test_spec_is_shaped_by_the_live_path(vocab):
    """The reader goes through llm.to_spec and llm.check_parsed: source text, as_of and the checks are the live ones."""
    text = "a left back for LaLiga, 3M euros"
    spec, _ = parse_offline(text, AS_OF, [], vocab=vocab)
    assert spec.source_text == text and spec.as_of == AS_OF
    assert spec.constraints.club_id is None and spec.constraints.similar_to is None


def test_style_in_words_is_solved_without_it_and_says_how_to_filter(vocab):
    """A style trait the data does not measure does not refuse the request: it is left out of the solve, named
    in an assumption line, and the reader says a named player ('plays like ...') is how to filter on style."""
    spec, _ = parse_offline("A progressive passer in central midfield for Serie A, up to 15M€.", AS_OF, [], vocab=vocab)
    assert spec.status == "ok" and spec.unsupported_reason is None
    assert spec.constraints.similar_to is None
    assert any("described in words is not filtered on; the shortlist ignores it." in a for a in spec.assumptions)
    assert offline_parse.STYLE_HINT in spec.assumptions


@pytest.mark.parametrize(("text", "trait"), [
    ("A centre-back who is good in the air for Serie A, up to 15M€.", "Aerial ability"),
    ("A defensive midfielder who is a leader, for LaLiga, 10M euros.", "Leadership"),
    ("A right winger with a high work rate for the Eredivisie, 5M euros.", "Work rate"),
    ("A striker who presses high for the Premier League, 20M euros.", "Pressing"),
])
def test_each_unmeasured_trait_gets_its_own_line(vocab, text, trait):
    spec, _ = parse_offline(text, AS_OF, [], vocab=vocab)
    assert spec.status == "ok", (spec.clarification_question, spec.unsupported_reason)
    line = offline_parse.STYLE_RATED if trait in offline_parse.EA_RATED_TRAITS else offline_parse.STYLE_NOT_MEASURED
    assert line.format(trait=trait) in spec.assumptions


def test_style_words_do_not_hide_an_unsupported_ask(vocab):
    """Wages stay out of scope even when the request also describes a style in words."""
    spec, _ = parse_offline("A pressing striker for Ligue 1 under 6M€ whose wages stay below 40k a week.", AS_OF, [],
                            vocab=vocab)
    assert spec.status == "unsupported" and "wage" in spec.unsupported_reason.lower()


def test_non_euro_budget_asks_for_euros(vocab):
    spec, _ = parse_offline("A left back for LaLiga with £12m to spend", AS_OF, [], vocab=vocab)
    assert spec.status == "needs_clarification" and spec.constraints.budget_eur == 0
    assert "euro" in spec.clarification_question.lower()


def test_ambiguous_full_back_asks_which_side(vocab):
    spec, _ = parse_offline("A full back for LaLiga, 5M euros", AS_OF, [], vocab=vocab)
    assert "Left-Back" in spec.clarification_question and "Right-Back" in spec.clarification_question


def test_unread_clause_asks_once(vocab):
    """A qualifier the reader cannot read is asked about, never dropped silently; the answer settles it."""
    text = "A striker for LaLiga who scores lots of headers in derbies, 10M euros"
    spec, _ = parse_offline(text, AS_OF, [], vocab=vocab)
    assert spec.status in ("needs_clarification", "unsupported")
    spec2, _ = parse_offline(text + offline_parse.CLARIFY_MARKER + " ignore it", AS_OF, [], vocab=vocab)
    if spec.status == "needs_clarification":
        assert spec2.status == "ok"


# ---------------------------------------------------------------- clarification round trip


@pytest.mark.parametrize(("first", "answer", "expected"), [
    ("I need a left back who fits LaLiga.", "3M", {"budget_eur": 3_000_000, "status": "ok"}),
    ("I need a left back who fits LaLiga.", "3 million euros", {"budget_eur": 3_000_000, "status": "ok"}),
    ("A left back, 5M euros", "LaLiga (ES1)", {"target_league": "ES1", "status": "ok"}),
    ("A left back, 5M euros", "Superliga (DK1)", {"target_league": "DK1", "status": "ok"}),
    ("A left back, 5M euros", "we play in Serie A", {"target_league": "IT1", "status": "ok"}),
    ("Get me a defender for the Premier League, budget 10M€.", "Centre-Back", {"slots": CB, "status": "ok"}),
    ("A full back for LaLiga, 5M euros", "Right-Back", {"slots": [("Right-Back", 1)], "status": "ok"}),
    ("We want a winger for the Bundesliga with £12m to spend.", "Left Winger, 12M euros",
     {"slots": [("Left Winger", 1)], "budget_eur": 12_000_000, "status": "ok"}),
    ("A centre-back out of the Belgian Pro League, 3M euros", "LaLiga (ES1)",
     {"target_league": "ES1", "source_leagues": ["BE1"], "status": "ok"}),
    ("a left back or a right back, 5M, LaLiga", "Left-Back", {"slots": LB, "status": "ok"}),
    ("we need centre-backs, 10M, LaLiga", "two", {"slots": [("Centre-Back", 2)], "problem_type": "squad_fill"}),
    ("we need centre-backs, 10M, LaLiga", "just one", {"slots": CB, "problem_type": "sign_one", "status": "ok"}),
    ("Replace our left back, \u00a310m budget, Premier League", "9 million euros",
     {"budget_eur": 9_000_000, "status": "ok"}),
])
def test_clarification_answer_fills_the_gap(vocab, first, answer, expected):
    spec, _ = parse_offline(first, AS_OF, [], vocab=vocab)
    assert spec.status == "needs_clarification"
    spec2, _ = parse_offline(f"{first}{offline_parse.CLARIFY_MARKER} {answer}", AS_OF, [], vocab=vocab)
    assert _check(spec2, expected) == [], spec2.model_dump(mode="json")


def test_answer_fee_overrides_an_earlier_answer(vocab):
    text = CLARIFY_JOIN.join(["Replace our left back, \u00a310m budget, Premier League", "\u00a38m", "9 million euros"])
    spec, _ = parse_offline(text, AS_OF, [], vocab=vocab)
    assert spec.status == "ok" and spec.constraints.budget_eur == 9_000_000


def test_answer_position_keeps_clear_slots(vocab):
    """An answer about money does not touch positions that were already clear."""
    text = CLARIFY_JOIN.join(["Two strikers, LaLiga", "15M per striker"])
    spec, _ = parse_offline(text, AS_OF, [], vocab=vocab)
    assert sorted((s.position, s.count) for s in spec.constraints.slots) == [("Centre-Forward", 2)]
    assert spec.constraints.budget_eur == 30_000_000 and spec.status == "ok"


CLARIFY_JOIN = offline_parse.CLARIFY_MARKER + " "


def test_clarify_marker_matches_the_page():
    from backend.api import context as cx

    assert offline_parse.CLARIFY_MARKER == cx.CLARIFY_MARKER


# ---------------------------------------------------------------- selection


@pytest.mark.parametrize(("env", "offline"), [
    ({}, True),
    ({"ANTHROPIC_API_KEY": "  "}, True),
    ({"ANTHROPIC_API_KEY": "sk-test"}, False),
    ({"ANTHROPIC_API_KEY": "sk-test", "TDA_PARSER": "offline"}, True),
    ({"ANTHROPIC_API_KEY": "sk-test", "TDA_PARSER": "OFFLINE "}, True),
    ({"ANTHROPIC_API_KEY": "sk-test", "TDA_PARSER": "live"}, False),
])
def test_use_offline(env, offline):
    assert use_offline(env) is offline


def test_selection_reads_the_environment_at_call_time(monkeypatch):
    """No key is ever set in a test: the key-present branch is checked through the `env` mapping."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TDA_PARSER", raising=False)
    assert offline_parse.default_parse() is parse_offline
    assert offline_parse.default_explain() is offline_parse.explain_offline
    keyed = {"ANTHROPIC_API_KEY": "placeholder"}
    assert offline_parse.default_parse(keyed) is llm.parse_request
    assert offline_parse.default_explain(keyed) is llm.explain
    assert offline_parse.default_parse(keyed | {"TDA_PARSER": "offline"}) is parse_offline
    monkeypatch.setenv("TDA_PARSER", "offline")
    assert offline_parse.reason() == "no_key"  # no key: the full reader would not help, whatever TDA_PARSER says
    monkeypatch.delenv("TDA_PARSER")
    assert offline_parse.reason() == "no_key"


# --- harder phrasings: cost, club names, age caps, guards against silent drops -----------------------------


def test_offline_usage_costs_zero_without_a_config_price_row():
    """The offline reader's zero price lives in backend/agent/cost.py, not backend/config.py: config.py feeds the
    cohort and model cache keys, so a row there would invalidate every cached cohort and model."""
    from backend.config import settings

    assert OFFLINE_MODEL not in settings.prices
    assert cost_usd(Usage(model=OFFLINE_MODEL, input_tokens=10)) == 0.0


def _parse(vocab, *parts: str):
    return parse_offline(CLARIFY_JOIN.join(parts), AS_OF, [], vocab=vocab)[0]


def _slots(spec) -> list[tuple[str, int]]:
    return sorted((s.position, s.count) for s in spec.constraints.slots)


# A position word is a slot only when it names a signing. Club names and players the club lost are context.
@pytest.mark.parametrize(("text", "expected"), [
    # an abbreviation inside a club name is not a position
    ("Need a left back like the one Sevilla FC... no, like the one Getafe CF sold us, 6m euros, LaLiga", LB),
    ("A right back who could come from RB Salzburg's league, LaLiga, 6m euros", [("Right-Back", 1)]),
    ("Sign a striker from Deportivo CF? No: from any club. LaLiga, 6m euros", [("Centre-Forward", 1)]),
    # but an ordinary capitalised word next to an abbreviation is not a club
    ("Need CB, 10m euros, LaLiga", CB),
    ("Want a CB. Budget is 10m euros, LaLiga", CB),
    ("We need a CB For LaLiga, 10m euros", CB),
    # a position the club sold or lost, next to the one it wants, is context
    ("We sold our centre-back last week, need a left back, 6m euros, LaLiga", LB),
    ("We lost our first-choice striker; we want a right winger, 9m euros, Serie A", [("Right Winger", 1)]),
    ("A left back to replace our left back, 6m euros, LaLiga", LB),
    # these stay as they were: "our" further back is not next to the position
    ("Our LaLiga club wants a centre-forward, 10m euros", [("Centre-Forward", 1)]),
])
def test_position_context(vocab, text, expected):
    spec = _parse(vocab, text)
    assert _slots(spec) == sorted(expected), spec.model_dump(mode="json")


def test_sold_position_alone_asks_which_position(vocab):
    spec = _parse(vocab, "We sold our centre-back, 8m euros, LaLiga")
    assert spec.status == "needs_clarification"
    assert "Which position should I fill" in spec.clarification_question
    assert spec.clarification_question.count("Which position should I fill") == 1
    spec2 = _parse(vocab, "We sold our centre-back, 8m euros, LaLiga", "Centre-Back")
    assert spec2.status == "ok" and _slots(spec2) == CB


def test_replacing_a_named_position_keeps_it(vocab):
    spec = _parse(vocab, "Replace our right back, 8m euros, LaLiga")
    assert spec.status == "ok" and _slots(spec) == [("Right-Back", 1)]


# A cap on how many signings may be older is never a minimum age.
@pytest.mark.parametrize(("text", "expected"), [
    ("Two centre-backs and a striker, 30m euros, LaLiga. At most one of them may be 30 or older.",
     {"max_over_29": 1, "age_min": None, "status": "ok"}),
    ("Two centre-backs, 20m euros, LaLiga, only one of the pair can be over 29",
     {"max_over_29": 1, "age_min": None, "status": "ok"}),
    ("Two centre-backs, 20m euros, LaLiga, just one of the two may be aged 32 or above",
     {"age_min": None, "status": "needs_clarification"}),
    ("Three midfielders: a 6, an 8 and a 10, 30m euros, LaLiga. No more than one of those can be older than 31.",
     {"age_min": None, "status": "needs_clarification"}),
])
def test_count_cap_is_not_a_minimum_age(vocab, text, expected):
    spec = _parse(vocab, text)
    assert _check(spec, expected) == [], spec.model_dump(mode="json")


# Age bounds and their boundaries. A negated floor ("nobody over 27") is a ceiling on every signing (27 or under),
# never a floor of 28; a negated ceiling ("nobody under 21") is a floor of 21. (age_min, age_max), status ok.
AGE_BOUNDS = [
    ("over 27", (28, None)), ("older than 27", (28, None)), ("above 27", (28, None)), ("aged over 27", (28, None)),
    ("27 or older", (27, None)), ("27 or over", (27, None)), ("27+", (27, None)), ("at least 27 years old", (27, None)),
    ("under 27", (None, 26)), ("younger than 27", (None, 26)), ("below 27", (None, 26)),
    ("27 or younger", (None, 27)), ("27 or under", (None, 27)), ("aged at most 27", (None, 27)),
    ("at most 27 years old", (None, 27)), ("no older than 27", (None, 27)), ("not older than 27", (None, 27)),
    # negated floors: a ceiling
    ("nobody over 27", (None, 27)), ("nobody older than 27", (None, 27)), ("nobody above 27", (None, 27)),
    ("no one over 27", (None, 27)), ("no-one older than 27", (None, 27)), ("none over 27", (None, 27)),
    ("no players over 27", (None, 27)), ("no signing older than 27", (None, 27)), ("nobody aged over 27", (None, 27)),
    ("not over 27", (None, 27)), ("nobody who is over 27", (None, 27)), ("nobody 28 or older", (None, 27)),
    ("no one 28+", (None, 27)),
    # negated ceilings: a floor
    ("nobody under 21", (21, None)), ("no one younger than 21", (21, None)), ("no players below 21", (21, None)),
    ("not under 21", (21, None)), ("nobody 20 or younger", (21, None)),
    # with "of them": still a ceiling
    ("none of them over 27", (None, 27)), ("neither of them older than 27", (None, 27)),
    ("none of the signings should be over 27", (None, 27)),
    # a negation in an earlier clause does not touch the bound
    ("no agents, under 25", (None, 24)),
]  # fmt: skip


@pytest.mark.parametrize(("phrase", "bounds"), AGE_BOUNDS, ids=[p for p, _ in AGE_BOUNDS])
def test_age_bound_boundaries(vocab, phrase, bounds):
    spec = _parse(vocab, f"A striker for Serie A, 10M EUR, {phrase}")
    got = (spec.status, spec.constraints.age_min, spec.constraints.age_max, spec.constraints.max_over_29)
    assert got == ("ok", *bounds, None), spec.model_dump(mode="json")


@pytest.mark.parametrize("phrase", [
    "we don't want anyone over 30",
    "none of the new signings should really be over 27",
    "never anybody older than 27",
    "not a player 28 or older",
])
def test_negated_bound_it_cannot_place_is_asked_not_read(vocab, phrase):
    """A negation before a bound the reader cannot tie to it: asked about, never read the wrong way round."""
    spec = _parse(vocab, f"A striker for Serie A, 10M EUR, {phrase}")
    c = spec.constraints
    assert (spec.status, c.age_min, c.age_max) == ("needs_clarification", None, None), spec.model_dump(mode="json")
    assert "could not read" in spec.clarification_question


# A negation that belongs to money, a count or another noun leaves the age bound alone.
@pytest.mark.parametrize(("text", "bounds"), [
    ("no more than 10M EUR for a striker under 25, for Serie A", (None, 24)),
    ("we can't spend more than 10M on a striker under 25, for Serie A", (None, 24)),
    ("we do not want to spend over 10M on a striker under 25, for Serie A", (None, 24)),
    ("we have no striker so need one under 25 for 10M EUR, for Serie A", (None, 24)),
    ("a striker, 10M EUR, never older than 28, for Serie A", (None, 28)),
])  # fmt: skip
def test_negation_elsewhere_leaves_the_age_bound(vocab, text, bounds):
    spec = _parse(vocab, text)
    got = (spec.status, spec.constraints.age_min, spec.constraints.age_max)
    assert got == ("ok", *bounds), spec.model_dump(mode="json")


def test_double_negated_bound_is_asked_not_read(vocab):
    spec = _parse(vocab, "A striker for Serie A, 10M EUR, nobody not over 27")
    c = spec.constraints
    assert (spec.status, c.age_min, c.age_max) == ("needs_clarification", None, None), spec.model_dump(mode="json")


# The demo club's memory line (repo.club_profile_line for Brighton, pinned in tests/agent/test_example_chips.py).
BRIGHTON_LINE = "Our club plays in Premier League (GB1)"


def _parse_brighton(vocab, text: str):
    return parse_offline(text, AS_OF, [BRIGHTON_LINE], vocab=vocab)[0]


# A negation in the same clause before an age bound declines it unless the negation belongs to money or a count:
# read plainly, each of these filtered for the opposite age group with status ok.
DECLINED = [
    "nothing over 25 please", "avoid anyone over 30", "no old guys over 30", "no youngsters under 21",
    "no strikers over 30", "no forwards older than 28", "we don't want anyone over 30", "never anybody older than 27",
    "not a player 28 or older", "nobody not over 27", "without anyone over 30", "excluding anyone over 30",
    "we cannot have anyone over 30",
    # "and"/"or" join the people, not two clauses
    "no strikers or wingers over 30", "we don't want defenders or midfielders older than 28", "nobody slow and over 30",
    # a money word with no amount does not consume the negation
    "we can't afford anyone over 30", "no budget for anyone over 30", "we won't pay for anyone over 30",
]  # fmt: skip


@pytest.mark.parametrize("phrase", DECLINED)
def test_a_negated_bound_with_the_club_memory_is_asked_not_read(vocab, phrase):
    spec = _parse_brighton(vocab, f"A striker, 10M EUR, {phrase}")
    c = spec.constraints
    assert (spec.status, c.age_min, c.age_max) == ("needs_clarification", None, None), spec.model_dump(mode="json")
    assert "could not read" in spec.clarification_question


@pytest.mark.parametrize(("text", "bounds"), [
    ("no more than 10M EUR for a striker under 25", (None, 24)),
    ("we can't spend more than 10M on a striker under 25", (None, 24)),
    ("we do not want to spend over 10M on a striker under 25", (None, 24)),
    ("we have no striker so need one under 25 for 10M EUR", (None, 24)),
    ("we cannot pay more than 10M EUR for a striker under 25", (None, 24)),
    ("not more than 10M EUR, a striker under 25", (None, 24)),
    ("a striker, 10M EUR, never older than 28", (None, 28)),
    ("a striker, 10M EUR, none over 27", (None, 27)),
    ("a striker, 10M EUR, nobody over 27", (None, 27)),
    ("a striker under 25, 10M EUR, no agents", (None, 24)),
    # "but" still ends a clause unless it follows "anyone", "anybody", "everyone" or "everybody"
    ("a striker, 10M EUR, no agents but under 25", (None, 24)),
])  # fmt: skip
def test_a_negation_on_money_or_elsewhere_keeps_the_bound_with_the_club_memory(vocab, text, bounds):
    spec = _parse_brighton(vocab, text)
    got = (spec.status, spec.constraints.age_min, spec.constraints.age_max)
    assert got == ("ok", *bounds), spec.model_dump(mode="json")


# Exclusion verbs and "anyone but" forms. Read plainly, "skip anyone over 30" filtered for age_min 31 with status ok,
# the opposite group. Each must make the reader ask, never flip the bound.
EXCLUDING = [
    "skip anyone over 30", "skipping anyone older than 30", "rule out anyone over 30", "ruling out anyone over 30",
    "ban anyone over 30", "we banned players over 30", "steer clear of anyone over 30", "steering clear of anyone over 30",
    "anyone but players over 30", "anybody but someone older than 30", "anyone except players over 30",
    "everyone except players over 30", "except anyone over 30", "anyone other than players over 30",
    "players other than those over 30", "everyone but players over 30", "everybody but those older than 30",
    "anyone  but players over 30",
]  # fmt: skip


@pytest.mark.parametrize("phrase", EXCLUDING)
def test_an_exclusion_before_a_bound_is_asked_not_read(vocab, phrase):
    for spec in (_parse(vocab, f"A striker for Serie A, 10M EUR, {phrase}"),
                 _parse_brighton(vocab, f"A striker, 10M EUR, {phrase}")):  # fmt: skip
        c = spec.constraints
        assert (spec.status, c.age_min, c.age_max) == ("needs_clarification", None, None), spec.model_dump(mode="json")
        assert "could not read" in spec.clarification_question


def test_declined_bound_is_quoted_from_a_word_start(vocab):
    spec = _parse(vocab, "A striker for Serie A, 10M EUR, we don't want anyone over 30")
    assert "'don't want anyone over 30'" in spec.clarification_question, spec.clarification_question


def test_negated_floor_in_a_squad_fill_is_a_ceiling(vocab):
    """The Ask page's former example chip: it read as age_min 28 with status ok, the opposite filter."""
    spec = _parse(vocab, "Fill a centre-back and a striker with 8M EUR total, nobody over 27, Premier League")
    c = spec.constraints
    assert (spec.status, c.age_min, c.age_max, c.budget_eur) == ("ok", None, 27, 8_000_000), spec.model_dump(mode="json")


def test_nobody_over_29_stays_a_zero_over_29_cap(vocab):
    spec = _parse(vocab, "A striker for Serie A, 10M EUR, nobody over 29")
    c = spec.constraints
    assert (spec.status, c.max_over_29, c.age_min) == ("ok", 0, None), spec.model_dump(mode="json")


def test_count_cap_other_age_asks_the_cap_question(vocab):
    spec = _parse(vocab, "Two centre-backs, 20m euros, LaLiga, just one of the two may be aged 32 or above")
    assert "can cap only how many are in their thirties" in spec.clarification_question


# Guard 1 against silent drops: a figure the reader did not use is asked about, and a restated answer is read.
@pytest.mark.parametrize("text", [
    "A striker for LaLiga, 10m euros, 23-28 yrs",
    "A striker for LaLiga, 10m euros, ages 23 thru 28",
    "A striker for LaLiga, 10m euros, at least 12 goals last season",
    "A striker for LaLiga, 10m euros, born after 1997",
])
def test_leftover_figure_asks(vocab, text):
    spec = _parse(vocab, text)
    assert spec.status == "needs_clarification", spec.model_dump(mode="json")
    assert "could not read" in spec.clarification_question


def test_leftover_figure_answer_restates_it(vocab):
    spec = _parse(vocab, "A striker for LaLiga, 10m euros, 23-28 yrs", "aged 23 to 28")
    assert spec.status == "ok" and (spec.constraints.age_min, spec.constraints.age_max) == (23, 28)
    spec2 = _parse(vocab, "A striker for LaLiga, 10m euros, 23-28 yrs", "go on without it")
    assert spec2.status == "ok" and spec2.constraints.age_min is None


@pytest.mark.parametrize("text", [
    "A striker for LaLiga, 10m euros, for the 2022/23 season",
    "A striker for LaLiga, 10m euros, to play in our 4-3-3",
    "A striker for LaLiga, 10m euros, 22/23 season",
    "A striker for LaLiga, 10m euros, before 2023",
])
def test_years_and_formations_are_not_leftover_figures(vocab, text):
    assert _parse(vocab, text).status == "ok"


# Guard 2: a place the reader cannot match to a league is asked about.
def test_unmatched_source_place_asks(vocab):
    spec = _parse(vocab, "A left back currently at a club in Cyprus, 5m euros, LaLiga")
    assert spec.status == "needs_clarification", spec.model_dump(mode="json")
    assert "Cyprus" in spec.clarification_question and spec.constraints.source_leagues == []


def test_unmatched_source_place_answer_is_a_source_league(vocab):
    first = "A left back currently at a club in Cyprus, 5m euros, LaLiga"
    spec = _parse(vocab, first, "Super League Greece")
    assert spec.status == "ok", spec.model_dump(mode="json")
    assert spec.constraints.source_leagues == ["GR1"] and spec.constraints.target_league == "ES1"
    spec2 = _parse(vocab, first, "any league")
    assert spec2.status == "ok" and spec2.constraints.source_leagues == []


def test_unmatched_club_league_asks(vocab):
    spec = parse_offline("We play in the Cypriot league; a left back, 5m euros", AS_OF,
                         ["Our club plays in LaLiga (ES1)"], vocab=vocab)[0]
    assert spec.status == "needs_clarification" and spec.constraints.target_league is None


# Guard 3: a stated total that disagrees with the positions read is asked about.
def test_total_mismatch_asks_and_the_answer_fixes_it(vocab):
    first = "Two centre-backs and a holding six-type mid, 20m euros for the three, LaLiga"
    spec = _parse(vocab, first)
    assert spec.status == "needs_clarification", spec.model_dump(mode="json")
    assert "three" in spec.clarification_question
    spec2 = _parse(vocab, first, "two centre-backs and a defensive midfielder")
    assert spec2.status == "ok", spec2.model_dump(mode="json")
    assert _slots(spec2) == [("Centre-Back", 2), ("Defensive Midfield", 1)]


def test_total_that_agrees_solves(vocab):
    spec = _parse(vocab, "A right winger and a left winger for LaLiga, 30m euros for both")
    assert spec.status == "ok"


# Guard 4: "like <Name>" the reader did not take as a style model is asked about.
def test_unresolved_like_name_asks(vocab):
    first = "A box-to-box 8 like Busquets for LaLiga, 10m euros"
    spec = _parse(vocab, first)
    assert spec.status == "needs_clarification" and "Busquets" in spec.clarification_question
    assert spec.constraints.similar_to is None


def test_would_like_is_not_a_style_model(vocab):
    assert _parse(vocab, "We would like a left back for LaLiga, 5m euros").status == "ok"


# Guard 5: a league the request rules out is asked about, never used.
def test_negated_league_asks(vocab):
    spec = _parse(vocab, "A striker, 10m euros, not from the Eredivisie, we play in LaLiga")
    assert spec.status == "needs_clarification", spec.model_dump(mode="json")
    assert "NL1" not in spec.constraints.source_leagues and spec.constraints.target_league != "NL1"


# An explicit German Bundesliga stays German.
def test_german_bundesliga_is_never_flipped(vocab):
    spec = _parse(vocab, "We play in LaLiga; a striker from the German Bundesliga, no Austrian players, 10m euros")
    assert spec.constraints.source_leagues == ["L1"], spec.model_dump(mode="json")


def test_austria_qualifying_bundesliga_flips(vocab):
    spec = _parse(vocab, "We play in LaLiga; a striker from Austria's Bundesliga, 10m euros")
    assert spec.constraints.source_leagues == ["A1"] and spec.status == "ok"


def test_bare_bundesliga_with_austria_elsewhere_asks(vocab):
    spec = _parse(vocab, "We play in LaLiga; a striker from the Bundesliga, ideally Austrian-born, 10m euros")
    assert spec.status == "needs_clarification" and spec.constraints.source_leagues == []


# "healthy" and "contract" decline only when they are about the player.
@pytest.mark.parametrize(("text", "status"), [
    ("We have a healthy budget of 10m euros for a left back, LaLiga", "ok"),
    ("A left back for LaLiga, 10m euros, the contract talks are mine", "ok"),
    ("A left back for LaLiga, 10m euros, he must be fully fit", "unsupported"),
    ("A left back for LaLiga, 10m euros, with two years left on his contract", "unsupported"),
    ("A left back for LaLiga, 10m euros, on a contract until 2025", "unsupported"),
])
def test_scope_words_need_their_subject(vocab, text, status):
    assert _parse(vocab, text).status == status


# With no key, the reason is "no_key" whatever TDA_PARSER says.
@pytest.mark.parametrize(("env", "why"), [
    ({}, "no_key"),
    ({"TDA_PARSER": "offline"}, "no_key"),
    ({"ANTHROPIC_API_KEY": "placeholder", "TDA_PARSER": "offline"}, "forced"),
])
def test_reason(env, why):
    assert offline_parse.reason(env) == why


# An adjective before an abbreviation drops no slot.
@pytest.mark.parametrize(("text", "expected"), [
    ("A Spanish CB and a striker, 20m euros, LaLiga", [("Centre-Back", 1), ("Centre-Forward", 1)]),
    ("Two Brazilian CBs, 20m euros, LaLiga", [("Centre-Back", 2)]),
])
def test_adjective_before_an_abbreviation_is_not_a_club(vocab, text, expected):
    spec = _parse(vocab, text)
    assert _slots(spec) == sorted(expected), spec.model_dump(mode="json")


def test_sentence_initial_word_before_an_abbreviation_asks(vocab):
    first = "Tall CB and a left back, 20m euros, LaLiga"
    spec = _parse(vocab, first)
    assert spec.status == "needs_clarification", spec.model_dump(mode="json")
    spec2 = _parse(vocab, first, "a centre-back and a left back")
    assert spec2.status == "ok" and _slots(spec2) == [("Centre-Back", 1), ("Left-Back", 1)]


@pytest.mark.parametrize("text", [
    "Replace our left back and sign a striker, 20m euros, LaLiga",
    "Cover for our right back and a new striker, 20m euros, LaLiga",
    "A left back to cover for our injured right back, 6m euros, LaLiga",
])
def test_own_player_next_to_another_position_asks(vocab, text):
    spec = _parse(vocab, text)
    assert spec.status == "needs_clarification", spec.model_dump(mode="json")


def test_own_player_answer_lists_the_positions(vocab):
    first = "Replace our left back and sign a striker, 20m euros, LaLiga"
    spec = _parse(vocab, first, "a left back and a striker")
    assert spec.status == "ok" and _slots(spec) == [("Centre-Forward", 1), ("Left-Back", 1)]


def test_cap_question_reads_a_count_answer(vocab):
    first = "Two centre-backs, 20m euros, LaLiga, just one of the two may be aged 32 or above"
    spec = _parse(vocab, first, "yes, one")
    assert spec.status == "ok" and spec.constraints.max_over_29 == 1 and spec.constraints.age_min is None
    spec2 = _parse(vocab, first, "no cap")
    assert spec2.status == "ok" and spec2.constraints.max_over_29 is None
    spec3 = _parse(vocab, first, "10m is fine")
    assert spec3.status == "needs_clarification"


def test_young_cap_on_a_subset_asks(vocab):
    spec = _parse(vocab, "Two centre-backs, 20m euros, LaLiga, at most one of them may be under 21")
    assert spec.status == "needs_clarification" and spec.constraints.age_max is None, spec.model_dump(mode="json")


def test_total_mismatch_partial_answer_keeps_the_rest(vocab):
    first = "Two centre-backs and a holding six-type mid, 20m euros for the three, LaLiga"
    spec = _parse(vocab, first, "a defensive midfielder")
    assert spec.status == "ok", spec.model_dump(mode="json")
    assert _slots(spec) == [("Centre-Back", 2), ("Defensive Midfield", 1)]
    spec2 = _parse(vocab, first, "a goalkeeper and a defensive midfielder")
    assert spec2.status == "needs_clarification"


def test_every_unread_item_is_quoted(vocab):
    spec = _parse(vocab, "A striker for LaLiga, 10m euros, at least 12 goals, born after 1997")
    q = spec.clarification_question
    assert "12 goals" in q and "1997" in q


def test_like_name_answer_sets_the_style_model(vocab):
    first = "A box-to-box 8 like Busquets for LaLiga, 10m euros"
    spec = _parse(vocab, first, "no, go on without it")
    assert spec.status == "ok" and spec.constraints.similar_to_name is None
    spec2 = _parse(vocab, first, "plays like Busquets")
    assert spec2.constraints.similar_to_name is not None and "Busquets" in spec2.constraints.similar_to_name


def test_negated_league_answers(vocab):
    first = "A striker, 10m euros, not from the Eredivisie, we play in LaLiga"
    spec = _parse(vocab, first, "any league")
    assert spec.status == "ok" and spec.constraints.source_leagues == [] and spec.constraints.target_league == "ES1"
    spec2 = _parse(vocab, first, "Ligue 1")
    assert spec2.status == "ok" and spec2.constraints.source_leagues == ["FR1"]
    assert spec2.constraints.target_league == "ES1"
