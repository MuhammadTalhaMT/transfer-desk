"""The explanation's safe markdown subset: paragraphs, bold, inline code, bullet and numbered lists.

`prose.blocks` is what the template prints; `prose.shown_text` is the same text as one string, and the
grounding check runs on it, so a number the page shows is always a number that was checked.
"""

from __future__ import annotations

from backend.agent import llm, prose


def runs_text(runs):
    return "".join(r["text"] for r in runs)


def test_paragraphs_bold_and_bullets():
    text = (
        "**Jane Doe** is the pick at EUR 2,500,000.\n"
        "She fits the budget.\n\n"
        "- Price EUR 2,500,000\n"
        "* P(beat pool) 0.61\n\n"
        "1. First risk\n"
        "2) Second risk\n"
        "## Main risk\n"
        "Minutes are `uncertain`."
    )
    b = prose.blocks(text)
    assert [x["kind"] for x in b] == ["p", "ul", "ol", "p", "p"]
    assert b[0]["runs"][0] == {"text": "Jane Doe", "style": "b"}
    assert runs_text(b[0]["runs"]) == "Jane Doe is the pick at EUR 2,500,000. She fits the budget."
    assert [runs_text(i) for i in b[1]["items"]] == ["Price EUR 2,500,000", "P(beat pool) 0.61"]
    assert [runs_text(i) for i in b[2]["items"]] == ["First risk", "Second risk"]
    assert b[3]["runs"] == [{"text": "Main risk", "style": "b"}]
    assert {"text": "uncertain", "style": "code"} in b[4]["runs"]


def test_shown_text_has_no_markup():
    shown = prose.shown_text("**Bold** start.\n\n- one item\n- two **items**\n\n## Head")
    assert "**" not in shown and "- " not in shown and "#" not in shown
    assert shown.splitlines() == ["Bold start.", "one item", "two items", "Head"]


def test_negative_numbers_are_not_bullets():
    b = prose.blocks("-0.2 is the q10 growth.")
    assert b == [{"kind": "p", "runs": [{"text": "-0.2 is the q10 growth.", "style": None}]}]


def test_unmatched_markers_stay_literal():
    assert prose.shown_text("A ** stray marker") == "A ** stray marker"


def test_grounding_runs_on_the_shown_text():
    payload = {"price_eur": 1}
    # Raw text holds "1" and "2" (small counts, allowed); the page shows "12", which is not in the payload.
    text = "Risk 1**2** remains."
    assert llm.ungrounded_numbers(text, payload) == []
    assert llm.ungrounded_in_shown(text, payload) == ["12"]
    assert llm.ungrounded_in_shown("**Price 1** stays.", payload) == []


def test_numbered_list_keeps_the_models_first_number():
    """"3. a / 4. b" must not be renumbered 1, 2 by the browser."""
    (b,) = prose.blocks("3. Third\n4. Fourth")
    assert b["kind"] == "ol" and b["start"] == 3
    (u,) = prose.blocks("- a\n- b")
    assert "start" not in u


# ---------------------------------------------------------------- plain words (sentences from stored runs)


def test_plain_drops_source_tags_and_sentences_about_them():
    assert prose.plain("He played 2,559 minutes last season (S3) and is valued at 5M (S2).") == \
        "He played 2,559 minutes last season and is valued at 5M."
    assert prose.plain("It uses EA FC ratings dated 2021-09-23 (S10, S11).") == "It uses EA FC ratings dated 2021-09-23."
    assert prose.plain("**Backtest (S13).** The method beat the pool 65% of the time.") == \
        "**Backtest.** The method beat the pool 65% of the time."
    text = "**Evidence**\n- Valuations come from S2 and the model from S9.\n- Based on 75 cases."
    assert prose.plain(text) == "**Evidence**\n- Based on 75 cases."
    assert prose.plain("**Data:** Inputs come from S1 to S15 as of 2022-07-01. The backtest (S10) shows 65%.") == \
        "**Data:** The backtest shows 65%."


def test_plain_writes_probabilities_as_the_page_rounds_them():
    musa = "His chance of earning regular minutes is 0.655, and his chance of beating the pool is 0.69."
    assert prose.plain(musa, [0.6553621881337731, 0.6909547738693468]) == \
        "His chance of earning regular minutes is 66%, and his chance of beating the pool is 69%."
    # the payload value decides a written x.xx5: 0.6549 shows as 65% on the page, so the text says 65% too
    assert prose.plain("Chance of regular minutes 0.655.", [0.6549]) == "Chance of regular minutes 65%."
    assert prose.plain("Chance of regular minutes 0.655.") == "Chance of regular minutes 66%."
    # similarity is a score, not a chance; money and signed values stay
    for keep in ("His similarity to Bukayo Saka is 0.39.", "He sits at -0.51 similarity, below the 0.3 cut.",
                 "The rate of return on 0.85M is fine."):
        assert prose.plain(keep) == keep


def test_plain_names_fit_as_the_chance_of_regular_minutes():
    assert prose.plain("He has a higher fit probability of 0.749.", [0.7490551758528303]) == \
        "He has a higher chance of regular minutes (75%)."
    assert prose.plain("- Fit probability of 82%, meaning likely to reach 900 minutes.") == \
        "- 82% chance of regular minutes, meaning likely to reach 900 minutes."
    assert prose.plain("He costs 2.99M and carries a 0.85 fit probability.") == \
        "He costs 2.99M and carries an 85% chance of regular minutes."
    assert "fit probability" not in prose.plain("Welbeck has the highest fit probability on the shortlist at 0.74.")


def test_plain_states_the_tenth_percentile_as_odds():
    assert prose.plain("The median change is +33%, but the 10th percentile is -65%.") == \
        "The median change is +33%, but there is a 1 in 10 chance he loses 65% or more of his value."
    assert prose.plain("The 10th percentile is a 34.0% loss.") == \
        "There is a 1 in 10 chance he loses 34.0% or more of his value."
    assert prose.plain("Change -49.6%, with a 10th to 90th range of -74.6% to 5.0%.") == \
        "Change -49.6%, with an 80% range of -74.6% to 5.0%."


def test_plain_never_turns_money_into_a_percentage():
    """Audit finding 4: "EUR 0.65 million" printed as "EUR 65% million" because the sentence held "chance"."""
    assert prose.plain("He costs EUR 0.65 million and has a 0.70 chance of regular minutes.") == \
        "He costs EUR 0.65 million and has a 70% chance of regular minutes."
    for keep in ("His chance of regular minutes is high at a price of EUR 0.65.",
                 "His chance of regular minutes is high and he costs €0.65.",
                 "The probability of beating the pool is high for a fee of 0.65 million.",
                 "His chance of minutes rises, for 0.65m.", "His chance of minutes rises, for 0.65 mn.",
                 "His chance of minutes rises, for 0.65 bn.", "His chance of minutes rises, for 0.65 billion.",
                 "His chance of minutes rises, for 0.65k."):
        assert prose.plain(keep) == keep, keep


def test_plain_converts_only_the_probability_itself():
    # a figure in a chance sentence that is not the chance stays as written
    for keep in ("He played 2,559 minutes and averaged 0.45 goals per 90.",
                 "His chance of regular minutes is high given 0.45 xG per 90."):
        assert prose.plain(keep) == keep, keep
    # an ordinary probability sentence still converts, before or after the number
    assert prose.plain("He has a 0.70 chance of regular minutes.") == "He has a 70% chance of regular minutes."
    assert prose.plain("The probability of beating the pool is 0.69.") == "The probability of beating the pool is 69%."
    assert prose.plain("His chance of regular minutes is 0.62 and 0.71 next season.") == \
        "His chance of regular minutes is 62% and 71% next season."
    assert prose.plain("He has a fit probability (0.75) above the pool.") == \
        "He has a chance of regular minutes (75%) above the pool."
    assert prose.plain("His chance of regular minutes, 0.66, is the highest.") == \
        "His chance of regular minutes, 66%, is the highest."
    assert prose.plain("His chances are 0.66 for regular minutes and 0.69 for beating the pool.") == \
        "His chances are 66% for regular minutes and 69% for beating the pool."
    # a number followed by a noun is that noun's figure, not the chance
    for keep in ("He is a good fit with 0.39 similarity to Saka.",
                 "His chance of regular minutes is high after 0.45 expected goals per 90.",
                 "His chance of minutes is high for 0.65 to 0.80 million.",
                 "His chance of minutes is high for EUR 0.50 to 0.65."):
        assert prose.plain(keep) == keep, keep


def test_plain_says_a_positive_tenth_percentile_is_still_a_gain():
    """Audit finding 5: a 10th percentile of +12% was worded as a 12% loss."""
    gain = "even the low case is a gain: there is a 9 in 10 chance he gains 12% or more of his value"
    assert prose.plain("The median change is +33%, but the 10th percentile is +12%.") == \
        f"The median change is +33%, but {gain}."
    assert prose.plain("The 10th percentile is 12%.") == "E" + gain[1:] + "."
    assert prose.plain("The 10th percentile is a 12% gain.") == "E" + gain[1:] + "."
    assert prose.plain("The 10th percentile is 0%.") == \
        "Even the low case holds his value: there is a 9 in 10 chance it does not fall."
    for text in ("The 10th percentile is +12%.", "The 10th percentile is 12%.", "The 10th percentile is 0%."):
        assert "loses" not in prose.plain(text)
    # the negative case keeps the loss wording
    assert prose.plain("The 10th percentile is -12%.") == \
        "There is a 1 in 10 chance he loses 12% or more of his value."


def test_plain_keeps_layout_and_empty_input():
    assert prose.plain(None) is None and prose.plain("") == ""
    text = "**Why.** One.\n\n1. First item.\n2. Second (S4) item."
    assert prose.plain(text) == "**Why.** One.\n\n1. First item.\n2. Second item."
    assert prose.probabilities({"a": 0.5, "b": [1.5, {"c": 0.25}], "d": 3}) == [0.5, 0.25]
