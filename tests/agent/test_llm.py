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


# ---- review B-I2: the parser validates against the active snapshot, not the pinned one

def test_parse_validates_against_the_active_snapshot_after_a_switch(monkeypatch):
    """After the upstream trigger switches to a snapshot with later valuations, a live-clock ask dated after
    the pinned end parses ok (it went through the real parse_request, with only the client faked)."""
    import dataclasses

    from backend.tools import registry

    pinned = llm.load_vocab()
    switched = dataclasses.replace(pinned, data_end=pinned.data_end.replace(year=pinned.data_end.year + 1))
    monkeypatch.setattr(registry, "vocab", lambda: switched)
    as_of = switched.data_end  # what _default_as_of gives on the live clock after the switch
    parsed = ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                           target_league="ES1", status="ok")
    fake = FakeMessages([_json_resp(parsed.model_dump_json())])
    monkeypatch.setattr(llm, "_client", lambda: NS(messages=fake))
    spec, _ = parse_request("a left back under 3M who fits LaLiga", as_of, [])
    assert spec.status == "ok", spec.clarification_question
    assert switched.data_end.isoformat() in fake.calls[0]["system"][0]["text"]


# ---- review B-I4: parse-side text and the parsed budget are checked against the request

def _parse_with(monkeypatch, text, memory=(), **fields):
    base = dict(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                target_league="ES1", status="ok")
    parsed = ParsedRequest(**(base | fields))
    monkeypatch.setattr(llm, "_client", lambda: NS(messages=FakeMessages([_json_resp(parsed.model_dump_json())])))
    spec, _ = parse_request(text, date(2022, 7, 1), list(memory))
    return spec


def test_parse_assumption_with_invented_figures_is_dropped(monkeypatch):
    spec = _parse_with(monkeypatch, "a left back under 3M who fits LaLiga under 23", age_max=22, assumptions=[
        "Typical LaLiga left backs in this range cost 2 to 4M.",
        "Budget read as 3,000,000 EUR.",
        "'under 23' read as age 22 or younger.",
        "Previous-season minutes default to 900.",
        "Decision date 2022-07-01.",
    ])
    assert spec.status == "ok"
    assert "Typical LaLiga left backs in this range cost 2 to 4M." not in spec.assumptions
    assert spec.assumptions[:4] == ["Budget read as 3,000,000 EUR.", "'under 23' read as age 22 or younger.",
                                    "Previous-season minutes default to 900.", "Decision date 2022-07-01."]
    assert any("dropped" in a for a in spec.assumptions)


def test_parse_assumptions_from_the_live_run_and_prompt_conventions_pass(monkeypatch):
    """The six assumptions of the live run (frontend/preview/shots/live-fresh-first-answer.png) and the
    prompt's over-29 convention are kept as written."""
    live = ["Request is for exactly one player, so problem type is sign_one.", "'Left back' mapped to Left-Back.",
            "'Under 3M EUR' interpreted as a total fee budget of 3,000,000 euros.",
            "'Fits LaLiga' interpreted as the club's own league being LaLiga (ES1).",
            "No restriction on where candidates currently play, so source_leagues is empty.",
            "No age or foot constraints stated."]
    spec = _parse_with(monkeypatch, "we need a left back under 3M EUR who fits LaLiga", assumptions=live)
    assert spec.assumptions == live
    veteran = ["'No veterans' read as no players aged 30 or more (max_over_29 = 0)."]
    spec = _parse_with(monkeypatch, "a left back under 3M for LaLiga, no veterans", max_over_29=0, assumptions=veteran)
    assert spec.assumptions == veteran


def test_parse_memory_lines_must_be_in_memory(monkeypatch):
    line = "Our club plays in LaLiga (ES1)"
    spec = _parse_with(monkeypatch, "a left back under 3M", [line],
                       applied_from_memory=[line, "Never sign players over 30"])
    assert spec.applied_from_memory == [line]
    assert any("not in memory" in a for a in spec.assumptions)


def test_parse_budget_not_in_the_request_asks_back(monkeypatch):
    spec = _parse_with(monkeypatch, "a left back under 3M who fits LaLiga", budget_eur=30_000_000)
    assert spec.status == "needs_clarification"
    assert "30,000,000" in spec.clarification_question and "euros" in spec.clarification_question
    # the answer is appended to the request text (routes.ask), and a stated figure then passes
    again = _parse_with(monkeypatch, "a left back under 3M who fits LaLiga\n\nAnswer to your question: 30M",
                        budget_eur=30_000_000)
    assert again.status == "ok"


@pytest.mark.parametrize("text, budget", [
    ("I need a left back under 3M€ who fits LaLiga", 3_000_000),
    ("budget 2.5 million euros", 2_500_000),
    ("max fee €750k", 750_000),
    ("up to three million euros", 3_000_000),
    ("EUR 12,000,000 for a striker", 12_000_000),
])
def test_parse_budget_written_any_way_passes(monkeypatch, text, budget):
    spec = _parse_with(monkeypatch, text, budget_eur=budget)
    assert "budget I read" not in (spec.clarification_question or "")


def test_parse_question_and_reason_with_invented_figures_fall_back(monkeypatch):
    spec = _parse_with(monkeypatch, "a left back who plays like Jordi Alba under 3M", status="unsupported",
                       unsupported_reason="Players like him cost 40M and press 12 times a game.")
    assert spec.status == "unsupported" and "40M" not in spec.unsupported_reason and spec.unsupported_reason
    spec = _parse_with(monkeypatch, "a left back under 3M", status="needs_clarification", target_league=None,
                       clarification_question="Most clubs in your range play in a league with 18 teams; which one?")
    assert spec.status == "needs_clarification" and "18" not in spec.clarification_question
    assert spec.clarification_question


def test_eval_case_budgets_all_pass_the_request_check():
    """Every eval case that expects a budget states it in its text in a form the check reads."""
    from pathlib import Path

    for path in sorted(Path(settings.root, "evals").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            budget = case["expected"].get("budget_eur")
            if budget:
                assert llm.budget_in_request(budget, case["text"], case.get("memory", [])), (path.name, case["text"])


# ---- review B-I3: unit-aware grounding, checked against a real payload and real explanation phrasing

FIXTURES = __import__("pathlib").Path(__file__).with_name("fixtures")


def _real_payload() -> dict:
    """`solution_payload` for the left-back ask at 2022-07-01 (pinned snapshot 2026-06-12-c629edba), captured
    offline from `run_request` with a fake parse; no model call."""
    return json.loads((FIXTURES / "explain_payload_left_back_2022-07-01.json").read_text(encoding="utf-8"))


def test_real_explanation_phrasing_still_passes():
    """The text of the one live explanation (frontend/preview/shots/live-fresh-first-answer.png, 2026-11-25),
    with its figures moved to the current payload, plus a horizon and season sentence. Every phrasing the
    model used there must still pass the tighter check."""
    text = (FIXTURES / "explain_text_left_back_2022-07-01.md").read_text(encoding="utf-8")
    assert llm.ungrounded_in_shown(text, _real_payload()) == []


@pytest.mark.parametrize("text", [
    "He scored 7 goals and has 3 years left on his contract.",  # fact nouns: no tool produced these
    "There is a 9 in 10 chance he plays.",                       # invented odds
    "One-in-three moves into LaLiga fail.",
    "Locko costs a third of the budget.",                        # computed ratios
    "Meijer is twice as valuable as Doig.",
    "Meijer has a 19% chance of failing.",                       # age 19 is not a percentage
    "Roughly 10% of his value is at risk.",                      # a quantile label outside a quantile sentence
    "He is 90% likely to succeed.",                              # a quantile label used as a probability
    "A gain of 303M.",                                           # a pool count is not money
    "He costs €19.",                                        # currency marks money, not an age
    "Valued 2022% higher.",                                      # a year from a date string is not a percentage
])
def test_hostile_figures_are_flagged(text):
    assert ungrounded_numbers(text, _real_payload()), text


@pytest.mark.parametrize("text", [
    "The 90th percentile is +539%.",
    "An 80% interval runs from 1.65M to 19.2M.",
    "The median outcome is a 38% gain.",
    "Doig was valued 4 days before the decision.",
    "Over the next two years the value could fall 45%.",
    "Two options, ranked 1 and 2.",
    "Oleg Reabciuk costs EUR 4,000,000, EUR 1,000,000 over the limit.",
    "The evidence season is 2021/22.",
    "8 of 12 weight settings change the pick.",
    "The pick has 0.82 odds of beating the pool, or 82%.",
    "There is a 10% chance he is worth less than 1.65M.",     # a quantile read as a probability of a value
    "About half of comparable moves reach 900 minutes.",      # adaptation_rate 0.515
    "He ranks 1 in 303 candidates.",
])
def test_grounded_phrasings_pass(text):
    assert ungrounded_numbers(text, _real_payload()) == [], text


def test_odds_that_restate_a_probability_pass():
    assert ungrounded_numbers("Roughly 82 in 100 picks like him beat the pool.", {"p_beat_pool": 0.821}) == []
    assert ungrounded_numbers("Roughly 8 in 10 picks like him beat the pool.", {"p_beat_pool": 0.821}) == []
    assert ungrounded_numbers("Roughly 9 in 10 picks like him beat the pool.", {"p_beat_pool": 0.821}) == ["9 in 10"]
    assert ungrounded_numbers("About half of such moves work.", {"adaptation_rate": 0.515}) == []
    assert ungrounded_numbers("He costs half the price.", {"adaptation_rate": 0.7}) == ["half"]


def test_every_payload_number_has_a_unit_class():
    """Every numeric leaf of the real payload is in `_KEY_CLASS`, so no figure is matched in a unit by accident."""
    def leaves(obj, key=None):
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield from leaves(v, k)
        elif isinstance(obj, list):
            for v in obj:
                yield from leaves(v, key)
        elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
            yield key

    missing = sorted({k for k in leaves(_real_payload()) if k not in llm._KEY_CLASS})
    assert missing == []


# ---- re-review of the fix wave, items 1 to 4

def test_odds_that_quote_two_payload_counts_pass():
    payload = {"settings_where_pick_changes": 5, "weight_settings_tested": 12, "p_fit": 0.2, "p_beat_pool": 0.9}
    assert ungrounded_numbers("The pick changes in 5 out of 12 weight settings.", payload) == []
    assert ungrounded_numbers("The pick changes in 7 out of 12 weight settings.", payload) == ["7 out of 12"]


def test_odds_that_restate_a_quantile_pass_only_about_a_value():
    """Before 2020-09-29 the payload has no backtest block, so no share is near 0.1 by coincidence."""
    payload = {k: v for k, v in _real_payload().items() if k != "backtest"}
    assert ungrounded_numbers("There is a 1 in 10 chance he ends up below 1.65M.", payload) == []
    assert ungrounded_numbers("Nine out of ten outcomes stay below 19.2M.", payload) == []
    assert ungrounded_numbers("There is a 1 in 5 chance his value lands outside the 80% interval.", payload) == []
    assert ungrounded_numbers("There is a 9 in 10 chance he plays.", payload) == ["9 in 10"]
    assert ungrounded_numbers("One in three moves into LaLiga fail.", payload) == ["One in three"]
    # 1 and 4 are both in the payload's count class; a denominator of 10 or less is never read as a count pair
    assert ungrounded_numbers("One in four moves into LaLiga fail.", payload) == ["One in four"]


@pytest.mark.parametrize("text, budget", [
    ("two centre backs for LaLiga", 2_000_000),
    ("a left back under 23 for LaLiga", 23_000_000),
    ("a left back with 900 minutes for LaLiga", 900_000),
    ("one left back for LaLiga", 1_000_000),
    ("a left back under 23 Milan cannot outbid", 23_000_000),
])
def test_budget_check_does_not_scale_counts_or_ages(text, budget):
    assert not llm.budget_in_request(budget, text)


@pytest.mark.parametrize("text, budget", [
    ("un lateral izquierdo, 4 mil euros", 4_000_000),
    ("lateral izquierdo hasta 15 millones", 15_000_000),
    ("budget 7,5 M€", 7_500_000),
    ("max 2.5 milion", 2_500_000),
    ("massimo 8 milioni", 8_000_000),
    ("até 5 milhões", 5_000_000),
    ("budget 900 k", 900_000),
    ("up to 3 mio", 3_000_000),
    ("budget of 6 euros million", 6_000_000),
    ("budget: EUR 4", 4_000_000),
])
def test_budget_check_scales_a_number_next_to_a_money_word(text, budget):
    assert llm.budget_in_request(budget, text), text


def test_squad_budget_per_player_times_slots_passes(monkeypatch):
    spec = _parse_with(monkeypatch, "two centre backs at up to 5M each for our LaLiga side",
                       problem_type="squad_fill", slots=[{"position": "Centre-Back", "count": 2}],
                       budget_eur=10_000_000)
    assert spec.status == "ok" and "budget I read" not in (spec.clarification_question or "")
    spec = _parse_with(monkeypatch, "two centre backs at up to 5M each for our LaLiga side",
                       problem_type="squad_fill", slots=[{"position": "Centre-Back", "count": 2}],
                       budget_eur=15_000_000)
    assert spec.status == "needs_clarification"


def test_parse_assumptions_may_name_the_seasons_and_the_pool_window(monkeypatch):
    kept = ["Fit is judged on the 2022/23 season.",
            "Candidates need 900+ minutes in the 365 days before the decision date.",
            "Evidence comes from the 2021/22 season."]
    spec = _parse_with(monkeypatch, "a left back under 3M who fits LaLiga", assumptions=kept)
    assert spec.assumptions == kept
    spec = _parse_with(monkeypatch, "a left back under 3M who fits LaLiga",
                       assumptions=["Fit is judged on the 2025/26 season."])
    assert spec.assumptions[0] != "Fit is judged on the 2025/26 season."


# ---- non-EU registration cap (max_non_eu)


def test_prompt_states_the_non_eu_convention_and_never_infers_the_cap():
    text = " ".join(build_system_prompt(VOCAB).split())
    assert '"we only have one non-EU place left" -> 1' in text
    assert "Never infer it from the league's rules" in text
    assert "max_non_eu" in json.dumps(llm._PARSED_SCHEMA)


def test_parse_fills_the_non_eu_cap_and_keeps_its_assumption(monkeypatch):
    said = ["'Only one non-EU place left' read as max_non_eu = 1."]
    spec = _parse_with(monkeypatch, "a left back under 3M for LaLiga, we only have one non-EU place left",
                       max_non_eu=1, assumptions=said)
    assert spec.status == "ok" and spec.constraints.max_non_eu == 1
    assert spec.assumptions == said


def test_a_cap_without_non_eu_wording_is_dropped(monkeypatch):
    """'fits LaLiga' says nothing about non-EU places: a cap read from the league's rules is removed."""
    invented = ["LaLiga clubs may register 3 non-EU players, so max_non_eu = 3.", "Budget read as 2,000,000 EUR."]
    spec = _parse_with(monkeypatch, "a left back under 2M who fits LaLiga", budget_eur=2_000_000,
                       max_non_eu=3, assumptions=invented)
    assert spec.status == "ok" and spec.constraints.max_non_eu is None
    assert invented[0] not in spec.assumptions and "Budget read as 2,000,000 EUR." in spec.assumptions
    assert llm.NON_EU_DROPPED_NOTE in spec.assumptions


@pytest.mark.parametrize("text", ["we have one non-EU place left", "only 1 non EU slot", "one foreign player at most",
                                  "room for one overseas signing", "one player from outside the EU",
                                  "one NON-EU spot", "EU players only", "he must be EU",
                                  "EU-only signing", "needs an EU passport"])
def test_non_eu_wording_keeps_the_cap(monkeypatch, text):
    spec = _parse_with(monkeypatch, f"a left back under 3M who fits LaLiga, {text}", max_non_eu=1)
    assert spec.constraints.max_non_eu == 1 and llm.NON_EU_DROPPED_NOTE not in spec.assumptions


def test_non_eu_wording_in_memory_keeps_the_cap(monkeypatch):
    line = "We have 2 non-EU places left this season"
    spec = _parse_with(monkeypatch, "a left back under 3M who fits LaLiga", memory=[line], max_non_eu=2)
    assert spec.constraints.max_non_eu == 2


def test_parse_without_a_stated_cap_leaves_it_null(monkeypatch):
    spec = _parse_with(monkeypatch, "a left back under 3M who fits LaLiga")
    assert spec.constraints.max_non_eu is None


def test_to_spec_maps_the_non_eu_cap():
    parsed = ParsedRequest(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                           target_league="ES1", status="ok", max_non_eu=0)
    assert llm.to_spec(parsed, "must be EU", date(2022, 7, 1)).constraints.max_non_eu == 0


def test_parsed_request_rejects_a_bool_cap():
    from pydantic import ValidationError

    base = dict(problem_type="sign_one", slots=[{"position": "Left-Back"}], budget_eur=3_000_000,
                target_league="ES1", status="ok")
    with pytest.raises(ValidationError):
        ParsedRequest.model_validate_json(json.dumps(base | {"max_non_eu": True}))
    assert ParsedRequest.model_validate_json(json.dumps(base | {"max_non_eu": 1})).max_non_eu == 1
