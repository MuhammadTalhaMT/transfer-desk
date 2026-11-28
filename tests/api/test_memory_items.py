"""The "Remembered" list under an answer: backend/api/context.py memory_items and its chip in partials/result.html."""

from __future__ import annotations

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from backend.api.app import FRONTEND
from backend.api.context import memory_items

REASON = "We already have a right winger of this profile; look elsewhere."
LINES = [
    "Our club plays in LaLiga (ES1)",
    f'Excluded Adrien Regattin (player 126796), rejected in proposal P-3: "{REASON}".',
    "Club Real Betis Balompié (club 150) from the club profile.",
    "Non-EU places 2 from your club profile.",
]


def test_lines_read_in_plain_words_with_the_club_first_and_merged():
    items = memory_items(LINES)
    assert [i["label"] for i in items] == [
        "Your club: Real Betis Balompié (LaLiga)",
        "Non-EU places: 2, from your club profile",
        "Leaving out Adrien Regattin: you rejected P-3",
    ]
    assert items[0]["note"] is None  # the remove route cannot clear the club: the list links to /club
    assert items[1]["note"] == LINES[3] and items[2]["note"] == LINES[1]  # the verbatim line the route matches
    assert items[2]["why"] == f'Your reason: "{REASON}"'
    assert not any("126796" in i["label"] or "club 150" in i["label"] or "ES1" in i["label"] for i in items)


def test_other_lines_keep_their_text_and_nothing_gives_an_empty_list():
    assert memory_items(["Maximum age 24 from a stated preference."])[0]["label"] == "Age 24 or younger: you asked"
    assert memory_items(["Something new."]) == [{"label": "Something new", "note": "Something new.", "why": None}]
    assert memory_items(None) == [] and memory_items([]) == []


def test_the_chip_counts_the_items_and_each_removable_line_has_its_x():
    env = Environment(loader=FileSystemLoader(FRONTEND / "templates"), autoescape=True, undefined=StrictUndefined)
    env.globals["memory_items"] = memory_items
    src = (
        '{%- import "partials/macros.html" as m -%}'
        "{%- set _mem = memory_items(lines) %}"
        "{{ _mem|length }}"
    )
    assert env.from_string(src).render(lines=LINES).strip() == "3"
    tpl = (FRONTEND / "templates" / "partials" / "result.html").read_text()
    assert "From memory:" not in tpl and "Remembered: {{ _mem|length }}" in tpl
    assert 'hx-post="/preferences/remove"' in tpl and 'href="/club" class="mem-edit"' in tpl
