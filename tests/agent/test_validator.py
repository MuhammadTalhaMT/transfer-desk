"""Validator checks a parsed Spec against the data vocabulary. No network."""

from datetime import date

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.agent.validator import Vocab, load_vocab, validate

VOCAB = Vocab(
    competitions={"ES1", "GB1", "IT1", "L1", "FR1", "PO1", "NL1"},
    data_start=date(2013, 7, 1),
    data_end=date(2026, 6, 12),
)


def pdf_spec(**overrides) -> Spec:
    constraints = dict(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1")
    constraints.update(overrides.pop("constraints", {}))
    base = dict(
        problem_type="sign_one",
        as_of=date(2022, 7, 1),
        constraints=Constraints(**constraints),
        source_text="I need a left back under 3M€ who fits LaLiga",
    )
    base.update(overrides)
    return Spec(**base)


def test_unknown_league():
    out = validate(pdf_spec(constraints={"target_league": "XX9"}), VOCAB)
    assert out.status == "needs_clarification"
    assert "XX9" in out.clarification_question
    assert "ES1" in out.clarification_question


def test_asof_before_data():
    out = validate(pdf_spec(as_of=date(2010, 7, 1)), VOCAB)
    assert out.status == "needs_clarification"
    assert "2013-07-01 to 2026-06-12" in out.clarification_question


def test_asof_after_data():
    out = validate(pdf_spec(as_of=date(2027, 7, 1)), VOCAB)
    assert out.status == "needs_clarification"
    assert "2013-07-01 to 2026-06-12" in out.clarification_question


def test_budget_nonpositive():
    out = validate(pdf_spec(constraints={"budget_eur": 0}), VOCAB)
    assert out.status == "needs_clarification"
    assert "budget" in out.clarification_question.lower()


def test_slot_count_problem_type():
    two = [PositionSlot(position="Left-Back"), PositionSlot(position="Centre-Back")]
    out = validate(pdf_spec(constraints={"slots": two}), VOCAB)
    assert out.status == "needs_clarification"


def test_sign_one_with_count_two():
    out = validate(pdf_spec(constraints={"slots": [PositionSlot(position="Left-Back", count=2)]}), VOCAB)
    assert out.status == "needs_clarification"


def test_squad_fill_needs_two_players():
    out = validate(pdf_spec(problem_type="squad_fill"), VOCAB)
    assert out.status == "needs_clarification"


def test_no_slots():
    out = validate(pdf_spec(constraints={"slots": []}), VOCAB)
    assert out.status == "needs_clarification"
    assert "position" in out.clarification_question.lower()


def test_age_bounds_inverted():
    out = validate(pdf_spec(constraints={"age_min": 28, "age_max": 22}), VOCAB)
    assert out.status == "needs_clarification"


def test_ok_passthrough():
    spec = pdf_spec()
    out = validate(spec, VOCAB)
    assert out.status == "ok"
    assert out.clarification_question is None
    assert out == spec


def test_unsupported_never_downgraded():
    spec = pdf_spec(status="unsupported", unsupported_reason="style", constraints={"budget_eur": 0})
    out = validate(spec, VOCAB)
    assert out.status == "unsupported"
    assert out.unsupported_reason == "style"


def test_reasons_appended_to_llm_question():
    spec = pdf_spec(status="needs_clarification", clarification_question="Which foot?", constraints={"budget_eur": 0})
    out = validate(spec, VOCAB)
    assert out.clarification_question.startswith("Which foot?")
    assert "budget" in out.clarification_question.lower()


def test_validate_does_not_mutate_input():
    spec = pdf_spec(constraints={"budget_eur": 0})
    validate(spec, VOCAB)
    assert spec.status == "ok"


def test_load_vocab_from_snapshot():
    v = load_vocab()
    assert {"ES1", "GB1", "IT1", "L1", "FR1", "PO1"} <= v.competitions
    assert "CL" not in v.competitions  # international cups are not target leagues
    assert v.data_start == date(2013, 7, 1)
    assert v.data_end >= date(2024, 1, 1)
    assert v.league_labels["ES1"].startswith("ES1")


def test_unknown_source_league():
    out = validate(pdf_spec(constraints={"source_leagues": ["NL1", "GB2"]}), VOCAB)
    assert out.status == "needs_clarification"
    assert "GB2" in out.clarification_question and "ES1" in out.clarification_question


def test_known_source_leagues_pass():
    out = validate(pdf_spec(constraints={"source_leagues": ["NL1", "PO1"]}), VOCAB)
    assert out.status == "ok"


def test_source_league_without_club_league_asks_for_it():
    out = validate(pdf_spec(constraints={"source_leagues": ["NL1"], "target_league": None}), VOCAB)
    assert out.status == "needs_clarification"
    assert "Which league does your club play in?" in out.clarification_question
    assert out.constraints.source_leagues == ["NL1"]


def test_ok_requires_club_league_even_without_source_leagues():
    out = validate(pdf_spec(constraints={"target_league": None}), VOCAB)
    assert out.status == "needs_clarification"
    assert out.clarification_question == "Which league does your club play in?"


def test_non_eu_cap_negative_asks():
    out = validate(pdf_spec(constraints={"max_non_eu": -1}), VOCAB)
    assert out.status == "needs_clarification"
    assert "non-EU" in out.clarification_question


def test_non_eu_cap_zero_or_none_passes():
    for cap in (None, 0, 3):
        out = validate(pdf_spec(constraints={"max_non_eu": cap}), VOCAB)
        assert out.status == "ok" and out.constraints.max_non_eu == cap
