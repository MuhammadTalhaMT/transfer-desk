"""Offline tests for the LLM layer: cost, key handling, output schema, grounding check. No network."""

import json
from datetime import date

import pytest
from anthropic import transform_schema
from pydantic import TypeAdapter

from backend.agent import llm
from backend.agent.cost import Usage, cost_usd
from backend.agent.llm import (
    MissingAPIKey,
    ParsedRequest,
    build_system_prompt,
    parse_request,
    to_spec,
    ungrounded_numbers,
)
from backend.agent.validator import Vocab
from backend.config import settings

VOCAB = Vocab(
    competitions={"ES1", "GB1", "L1", "A1"},
    data_start=date(2013, 7, 1),
    data_end=date(2026, 6, 12),
    league_labels={"ES1": "ES1 (Spain, laliga)", "GB1": "GB1 (England, premier-league)",
                   "L1": "L1 (Germany, bundesliga)", "A1": "A1 (Austria, bundesliga)"},
)


def test_cost_usd_matches_price_table():
    u = Usage("claude-opus-5-5", input_tokens=1_000_000, output_tokens=100_000,
              cache_read_tokens=2_000_000, cache_write_tokens=400_000)
    p = settings.prices["claude-opus-5-5"]
    expected = p["input"] + 0.1 * p["output"] + 2 * p["cache_read"] + 0.4 * p["cache_write"]
    assert cost_usd(u) == pytest.approx(expected)
    assert cost_usd(u) == pytest.approx(4.00 + 2.00 + 0.40 + 2.00)


def test_cost_usd_unknown_model_raises():
    with pytest.raises(KeyError, match="no-such-model"):
        cost_usd(Usage("no-such-model", 1, 1, 0, 0))


def test_usage_adds():
    a = Usage("claude-opus-5-5", 10, 5, 1, 2)
    b = Usage("claude-opus-5-5", 1, 1, 1, 1)
    assert a + b == Usage("claude-opus-5-5", 11, 6, 2, 3)


def test_parse_request_without_key_raises_before_client(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def boom(*a, **k):
        raise AssertionError("client must not be built without a key")

    monkeypatch.setattr(llm, "Anthropic", boom)
    with pytest.raises(MissingAPIKey, match="ANTHROPIC_API_KEY"):
        parse_request("I need a left back under 3M€ who fits LaLiga", date(2022, 7, 1), [])


def test_output_schema_transforms_offline():
    schema = transform_schema(TypeAdapter(ParsedRequest).json_schema())
    text = json.dumps(schema)
    assert "Left-Back" in text and "needs_clarification" in text


def test_system_prompt_is_stable_and_complete():
    a = build_system_prompt(VOCAB)
    b = build_system_prompt(VOCAB)
    assert a == b
    for needle in ["sign_one", "squad_fill", "Left-Back", "Centre-Forward", "ES1 (Spain, laliga)",
                   "A1 (Austria, bundesliga)", "unsupported", "900", "2013-07-01"]:
        assert needle in a
    assert "\u2014" not in a


def test_system_prompt_separates_club_league_from_source_leagues():
    a = " ".join(build_system_prompt(VOCAB).split())  # whitespace-normalised: line wrapping is free to change
    for needle in ["source_leagues", "target_league", "Which league does your club play in?", '"from"', '"out of"',
                   '"currently playing in"', '"fits LaLiga"', '"U23" -> age_max 23', '"under 23" -> age_max 22',
                   '"Our club plays in LaLiga (ES1)"', "do not ask which league the club plays in",
                   "L1 unless the text names Austria (A1)"]:
        assert needle in a, needle


def test_to_spec_maps_source_leagues():
    parsed = ParsedRequest(problem_type="sign_one", slots=[{"position": "Central Midfield"}], budget_eur=3_500_000,
                           target_league=None, source_leagues=["BE1"], status="needs_clarification",
                           clarification_question="Which league does your club play in?")
    spec = to_spec(parsed, "a box-to-box midfielder currently at a Belgian top-flight club", date(2022, 7, 1))
    assert spec.constraints.source_leagues == ["BE1"]
    assert spec.constraints.target_league is None


def test_to_spec_overwrites_code_owned_fields():
    parsed = ParsedRequest(
        problem_type="sign_one",
        slots=[{"position": "Left-Back", "count": 1}],
        budget_eur=None,
        target_league="ES1",
        status="ok",
    )
    spec = to_spec(parsed, "left back for LaLiga", date(2022, 7, 1))
    assert spec.constraints.budget_eur == 0
    assert spec.as_of == date(2022, 7, 1)
    assert spec.source_text == "left back for LaLiga"
    assert spec.constraints.min_prev_minutes == 900


def test_ungrounded_numbers_accepts_formatted_values():
    sol = {"player": {"fee_eur": 2_750_000, "p_adapt": 0.7234, "age": 24, "minutes": 2512}}
    text = "Fee about €2.75M (2,750,000 EUR), age 24, 2512 minutes, adaptation 72%, or 0.72."
    assert ungrounded_numbers(text, sol) == []


def test_ungrounded_numbers_flags_invented_values():
    sol = {"player": {"fee_eur": 2_750_000, "p_adapt": 0.7234}}
    text = "Fee €2.75M, adaptation 81%, value 4.1M."
    assert set(ungrounded_numbers(text, sol)) == {"81%", "4.1M"}


def test_ungrounded_numbers_allows_small_counts():
    assert ungrounded_numbers("Two options, ranked 1 and 2.", {"x": 5}) == []


# ---- call shape and control flow with a stand-in client (no network; verifies what we send and how we react)

from types import SimpleNamespace as NS


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def parse(self, **kw):
        self.calls.append(kw)
        return self.responses.pop(0)

    create = parse


def _usage():
    return NS(input_tokens=100, output_tokens=50, cache_read_input_tokens=900, cache_creation_input_tokens=None)


def _json_resp(payload: str, stop_reason="end_turn"):
    return NS(stop_reason=stop_reason, content=[NS(type="thinking", thinking=""), NS(type="text", text=payload)],
              usage=_usage())


def test_parse_request_call_shape_and_validation(monkeypatch):
    parsed = ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                           target_league="XX9", status="ok")
    fake = FakeMessages([_json_resp(parsed.model_dump_json())])
    monkeypatch.setattr(llm, "_client", lambda: NS(messages=fake))
    spec, usage = parse_request("left back for XX9 under 3M", date(2022, 7, 1), ["prefer under 27"])
    kw = fake.calls[0]
    assert kw["model"] == settings.parse_model
    assert kw["output_config"]["effort"] == llm.PARSE_EFFORT
    assert kw["output_config"]["format"] == {
        "type": "json_schema", "schema": transform_schema(TypeAdapter(ParsedRequest).json_schema())}
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "2022-07-01" in kw["messages"][0]["content"] and "prefer under 27" in kw["messages"][0]["content"]
    assert "2022-07-01" not in kw["system"][0]["text"]
    assert spec.status == "needs_clarification" and "XX9" in spec.clarification_question
    assert usage == Usage(settings.parse_model, 100, 50, 900, 0)


def test_parse_request_refusal_raises_with_usage(monkeypatch):
    resp = NS(stop_reason="refusal", stop_details=NS(category="other"), content=[], usage=_usage())
    monkeypatch.setattr(llm, "_client", lambda: NS(messages=FakeMessages([resp])))
    with pytest.raises(llm.ParseRefused) as ei:
        parse_request("x", date(2022, 7, 1), [])
    assert ei.value.usage == Usage(settings.parse_model, 100, 50, 900, 0)


def test_parse_request_truncation_is_classified_and_billed(monkeypatch):
    fake = FakeMessages([_json_resp('{"problem_type": "sign_one", "slots": [{"posi', stop_reason="max_tokens")])
    monkeypatch.setattr(llm, "_client", lambda: NS(messages=fake))
    with pytest.raises(llm.ParseTruncated) as ei:
        parse_request("x", date(2022, 7, 1), [])
    assert ei.value.usage == Usage(settings.parse_model, 100, 50, 900, 0)


def test_parse_request_invalid_output_is_billed(monkeypatch):
    bad = '{"problem_type": "sign_one", "slots": [{"position": "Left-Back", "count": 0}], "budget_eur": 1, "status": "ok"}'
    monkeypatch.setattr(llm, "_client", lambda: NS(messages=FakeMessages([_json_resp(bad)])))
    with pytest.raises(llm.ParseInvalid) as ei:
        parse_request("x", date(2022, 7, 1), [])
    assert ei.value.usage == Usage(settings.parse_model, 100, 50, 900, 0)


def _text_resp(text):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=text)], usage=_usage())


def test_explain_retries_once_then_accepts_grounded_text(monkeypatch):
    spec = to_spec(ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                                 status="ok"), "x", date(2022, 7, 1))
    sol = {"fee_eur": 2_750_000, "p_adapt": 0.72}
    fake = FakeMessages([_text_resp("Fee 2.75M, value 9.9M."), _text_resp("Fee 2.75M, adaptation 72%.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    text, usage = llm.explain(spec, sol)
    assert text == "Fee 2.75M, adaptation 72%."
    assert len(fake.calls) == 2 and "9.9M" in fake.calls[1]["messages"][-1]["content"]
    assert usage.output_tokens == 100


def test_explain_gives_up_on_repeated_invention(monkeypatch):
    spec = to_spec(ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=1,
                                 status="ok"), "x", date(2022, 7, 1))
    fake = FakeMessages([_text_resp("Value 9.9M."), _text_resp("Value 8.8M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(llm.ExplanationNotGrounded) as ei:
        llm.explain(spec, {"fee_eur": 2_750_000})
    assert ei.value.usage == Usage(settings.explain_model, 200, 100, 1800, 0)


# ---- grounding: signs and written-out units (fix round 1)

def test_negative_values_need_matching_sign_or_direction_word():
    sol = {"value_created_eur": -1_200_000}
    assert ungrounded_numbers("Value created -1.2M.", sol) == []
    assert ungrounded_numbers("Value created \u22121.2M.", sol) == []
    assert ungrounded_numbers("This is a loss of 1.2M on the deal.", sol) == []
    assert ungrounded_numbers("Expected value is negative at 1.2 million.", sol) == []
    # an unsigned figure with no direction word misstates the sign, so it stays flagged
    assert ungrounded_numbers("Value created 1.2M.", sol) == ["1.2M"]
    assert ungrounded_numbers("Fee -2.75M.", {"fee_eur": 2_750_000}) == ["-2.75M"]


def test_written_out_units_are_scaled():
    sol = {"fee_eur": 2_750_000, "other_eur": 3_500_000, "pool": 1_500_000_000, "wage": 40_000}
    text = "Fee 2.75 million euros, a 3.5 million fee, 3.5mn, a 1.5 billion pool, 40 thousand a week."
    assert ungrounded_numbers(text, sol) == []


def test_scaled_or_currency_numbers_never_count_as_small_counts():
    sol = {"fee_eur": 2_750_000}
    assert ungrounded_numbers("Fee EUR 9 million.", sol) == ["9 million"]
    assert ungrounded_numbers("Fee 9M.", sol) == ["9M"]
    assert ungrounded_numbers("Fee \u20ac9.", sol) == ["9"]
    assert ungrounded_numbers("Two of 3 shortlisted.", sol) == []


def test_club_profile_memory_goes_in_user_turn_not_system(monkeypatch):
    parsed = ParsedRequest(problem_type="sign_one", slots=[{"position": "Right Winger"}], budget_eur=8_000_000,
                           target_league="ES1", source_leagues=["NL1"], status="ok",
                           applied_from_memory=["Our club plays in LaLiga (ES1)"])
    fake = FakeMessages([_json_resp(parsed.model_dump_json())])
    monkeypatch.setattr(llm, "_client", lambda: NS(messages=fake))
    spec, _ = parse_request("right winger from the Eredivisie, 8M", date(2022, 7, 1), ["Our club plays in LaLiga (ES1)"])
    kw = fake.calls[0]
    assert "Our club plays in LaLiga (ES1)" in kw["messages"][0]["content"]
    assert kw["system"][0]["text"] == build_system_prompt(llm.load_vocab())  # unchanged by memory
    assert spec.status == "ok" and spec.constraints.target_league == "ES1"
    assert spec.applied_from_memory == ["Our club plays in LaLiga (ES1)"]


# ---- grounding: spelled-out numbers and percent words; explain retry usage (Task 9 fix round 1)

def test_spelled_out_numbers_are_checked():
    sol = {"price_eur": 3_000_000, "p_fit": 0.678, "interval_level_pct": 80}
    assert ungrounded_numbers("He will be worth forty-one million euros.", sol) == ["forty-one million"]
    assert ungrounded_numbers("He will be worth forty-one million euros.", {"ev_eur": 41_000_000}) == []
    assert ungrounded_numbers("A fee of three million.", sol) == []
    assert ungrounded_numbers("Two hundred and fifty thousand in fees.", sol) == ["Two hundred and fifty thousand"]
    assert ungrounded_numbers("Two options and seven players.", sol) == []  # small counts stay allowed


def test_percent_words_are_percentages():
    sol = {"p_fit": 0.678, "interval_level_pct": 80}
    assert ungrounded_numbers("An eighty percent interval, 68 per cent fit.", sol) == []
    assert ungrounded_numbers("A seventy percent chance.", sol) == ["seventy percent"]
    assert ungrounded_numbers("Only 8 percent.", sol) == ["8 percent"]
    assert ungrounded_numbers("Only eight per cent.", sol) == ["eight per cent"]


class RaisingMessages(FakeMessages):
    def parse(self, **kw):
        self.calls.append(kw)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    create = parse


def _rate_limited():
    import anthropic
    import httpx

    resp = httpx.Response(429, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return anthropic.RateLimitError("rate limited", response=resp, body=None)


def test_explain_retry_api_error_keeps_first_attempt_usage(monkeypatch):
    spec = to_spec(ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=1,
                                 status="ok"), "x", date(2022, 7, 1))
    fake = RaisingMessages([_text_resp("Value 9.9M.")] + [_rate_limited()] * (llm.EXPLAIN_TRANSIENT_RETRIES + 1))
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(llm.ExplanationAPIError) as ei:
        llm.explain(spec, {"fee_eur": 2_750_000})
    assert ei.value.usage == Usage(settings.explain_model, 100, 50, 900, 0)
    assert type(ei.value.__cause__).__name__ == "RateLimitError"


def test_explain_first_attempt_api_error_is_raw(monkeypatch):
    import anthropic

    spec = to_spec(ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=1,
                                 status="ok"), "x", date(2022, 7, 1))
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(RaisingMessages([_rate_limited()] * (llm.EXPLAIN_TRANSIENT_RETRIES + 1))))
    with pytest.raises(anthropic.RateLimitError):
        llm.explain(spec, {"fee_eur": 2_750_000})


# ---- the explain call is bounded: one deadline over both attempts, no SDK retries (async-explain task)


class FakeClient:
    """`_client()` stand-in that records `with_options` and hands back the same fake messages."""

    def __init__(self, messages):
        self.messages = messages
        self.options = []

    def with_options(self, **kw):
        self.options.append(kw)
        return self


def _timeout():
    import anthropic
    import httpx2

    return anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))


def _spec():
    return to_spec(ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=1,
                                 status="ok"), "x", date(2022, 7, 1))


def test_explain_sets_an_explicit_timeout_and_no_sdk_retries(monkeypatch):
    fake = FakeMessages([_text_resp("Fee 2.75M.")])
    client = FakeClient(fake)
    monkeypatch.setattr(llm, "_client", lambda: client)
    llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert client.options == [{"max_retries": 0}]
    t = fake.calls[0]["timeout"]
    assert 0 < t.read <= llm.EXPLAIN_TIMEOUT_S and t.connect <= 5.0  # connect bounded on its own (review M4)


def test_explain_timeout_on_first_attempt_is_raw(monkeypatch):
    import anthropic

    monkeypatch.setattr(llm, "_client", lambda: FakeClient(RaisingMessages([_timeout()])))
    with pytest.raises(anthropic.APITimeoutError):
        llm.explain(_spec(), {"fee_eur": 2_750_000})


def test_explain_timeout_on_retry_keeps_first_attempt_usage(monkeypatch):
    fake = RaisingMessages([_text_resp("Value 9.9M."), _timeout()])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(llm.ExplanationAPIError) as ei:
        llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert ei.value.usage == Usage(settings.explain_model, 100, 50, 900, 0)
    assert type(ei.value.__cause__).__name__ == "APITimeoutError"
    assert fake.calls[1]["timeout"].read <= llm.EXPLAIN_TIMEOUT_S


def test_explain_retry_gets_only_the_time_left(monkeypatch):
    clock = iter([0.0, 100.0, 100.0])  # start, then 100 s spent on the first attempt
    monkeypatch.setattr(llm.time, "monotonic", lambda: next(clock))
    fake = FakeMessages([_text_resp("Value 9.9M."), _text_resp("Fee 2.75M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert fake.calls[1]["timeout"].read == pytest.approx(llm.EXPLAIN_TIMEOUT_S - 100.0)


def test_explain_skips_the_retry_when_the_deadline_is_spent(monkeypatch):
    clock = iter([0.0, llm.EXPLAIN_TIMEOUT_S, llm.EXPLAIN_TIMEOUT_S])
    monkeypatch.setattr(llm.time, "monotonic", lambda: next(clock))
    fake = FakeMessages([_text_resp("Value 9.9M."), _text_resp("Fee 2.75M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(llm.ExplanationNotGrounded) as ei:
        llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert len(fake.calls) == 1 and ei.value.usage.output_tokens == 50


def test_explain_checks_the_text_the_page_shows(monkeypatch):
    fake = FakeMessages([_text_resp("Risk 1**2** remains."), _text_resp("Fee 2.75M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    text, _ = llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert text == "Fee 2.75M." and "12" in fake.calls[1]["messages"][-1]["content"]


# ---- fix round 1 (review I2, I3): transient errors retry inside the deadline; bold figures are grounded


@pytest.fixture(autouse=True)
def _no_backoff_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr(llm, "_sleep", slept.append, raising=False)
    return slept


def _status_error(code):
    import anthropic
    import httpx

    resp = httpx.Response(code, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    cls = {429: anthropic.RateLimitError, 529: anthropic.OverloadedError, 500: anthropic.InternalServerError,
           400: anthropic.BadRequestError}[code]  # fmt: skip
    return cls(f"HTTP {code}", response=resp, body=None)


def _connection_error():
    import anthropic
    import httpx2

    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))


def test_explain_total_limit_is_240_s():
    assert llm.EXPLAIN_TIMEOUT_S == 240.0


@pytest.mark.parametrize("err", [lambda: _status_error(429), lambda: _status_error(529), lambda: _status_error(500),
                                 _connection_error])  # fmt: skip
def test_explain_retries_a_transient_error_and_bills_only_the_answer(monkeypatch, _no_backoff_sleep, err):
    fake = RaisingMessages([err(), _text_resp("Fee 2.75M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    text, usage = llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert text == "Fee 2.75M." and len(fake.calls) == 2
    assert usage == Usage(settings.explain_model, 100, 50, 900, 0)  # the failed attempt returned no usage
    assert len(_no_backoff_sleep) == 1 and _no_backoff_sleep[0] > 0


def test_explain_transient_retries_are_bounded(monkeypatch):
    import anthropic

    fake = RaisingMessages([_status_error(529)] * 10)
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(anthropic.OverloadedError):
        llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert len(fake.calls) == llm.EXPLAIN_TRANSIENT_RETRIES + 1


def test_explain_does_not_retry_a_client_error(monkeypatch):
    import anthropic

    fake = RaisingMessages([_status_error(400), _text_resp("Fee 2.75M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(anthropic.BadRequestError):
        llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert len(fake.calls) == 1


def test_explain_transient_retry_stays_inside_the_deadline(monkeypatch):
    import anthropic

    t = {"now": 0.0}
    monkeypatch.setattr(llm.time, "monotonic", lambda: t["now"])

    class Slow(RaisingMessages):
        def create(self, **kw):
            t["now"] += llm.EXPLAIN_TIMEOUT_S - 5.0  # the failed attempt used nearly all the time
            return super().create(**kw)

    fake = Slow([_status_error(529), _text_resp("Fee 2.75M.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    with pytest.raises(anthropic.OverloadedError):
        llm.explain(_spec(), {"fee_eur": 2_750_000})
    assert len(fake.calls) == 1


@pytest.mark.parametrize("text", ["Expected value is **41** million.", "Expected value is €**41**m."])
def test_bold_figures_are_grounded(text):
    assert llm.ungrounded_in_shown(text, {"ev_eur": 41_000_000}) == []


def test_bold_figures_cost_no_rewrite(monkeypatch):
    fake = FakeMessages([_text_resp("He is worth **41** million and €**41**m by our model.")])
    monkeypatch.setattr(llm, "_client", lambda: FakeClient(fake))
    text, _ = llm.explain(_spec(), {"ev_eur": 41_000_000})
    assert len(fake.calls) == 1 and "**41**" in text
