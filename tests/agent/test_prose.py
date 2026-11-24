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
    """Review M6: "3. a / 4. b" must not be renumbered 1, 2 by the browser."""
    (b,) = prose.blocks("3. Third\n4. Fourth")
    assert b["kind"] == "ol" and b["start"] == 3
    (u,) = prose.blocks("- a\n- b")
    assert "start" not in u
