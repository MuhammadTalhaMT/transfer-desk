"""The Ask page's "Try one" chips (backend/api/context.py EXAMPLE_QUESTIONS) read by the offline reader.

When the daily spend cap is reached, or no key is set, the offline reader answers the chips. A chip it misreads
would look broken on the public demo, so each one is read here as the demo's club would send it: Brighton & Hove
Albion (club 1237, Premier League), whose club-profile memory line comes from the real store code. Every field
that shapes the answer is pinned, not only the position and budget ("nobody over 27" once read as an age floor
of 28 with status ok). Real snapshot data; no test calls an API.
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent import memory, offline_parse
from backend.agent.validator import load_vocab
from backend.store import repo
from backend.store.db import connect

AS_OF = date(2022, 7, 1)
BRIGHTON = 1237
DEFAULT_BUDGET = 20_000_000  # the demo profile's default budget (scripts/build_demo_db.py)

# chip text -> the reading the offline reader must produce. slots as (position, count), order-insensitive.
EXPECTED = {
    "We need a left-back aged 23 or younger. Budget is 15 million euros. Who should we sign?": {
        "problem_type": "sign_one", "slots": [("Left-Back", 1)], "budget_eur": 15_000_000,
        "age_min": None, "age_max": 23, "foot": None},
    "Fill a centre-back and a striker with 20M EUR total, both 27 or younger": {
        "problem_type": "squad_fill", "slots": [("Centre-Back", 1), ("Centre-Forward", 1)], "budget_eur": 20_000_000,
        "age_min": None, "age_max": 27, "foot": None},
    "A left-footed right winger under 10M EUR": {
        "problem_type": "sign_one", "slots": [("Right Winger", 1)], "budget_eur": 10_000_000,
        "age_min": None, "age_max": None, "foot": "left"},
    "A central midfielder aged 24 or younger. Budget is 12 million euros.": {
        "problem_type": "sign_one", "slots": [("Central Midfield", 1)], "budget_eur": 12_000_000,
        "age_min": None, "age_max": 24, "foot": None},
}  # fmt: skip


@pytest.fixture(scope="module")
def vocab():
    return load_vocab()


@pytest.fixture()
def brighton(tmp_path):
    """A state database whose club profile is Brighton with the demo's default budget, as the seed stores it."""
    con = connect(tmp_path / "state.db")
    memory.add_preference(memory.CLUB, str(BRIGHTON), db=con)
    memory.add_preference(repo.PROFILE_BUDGET, str(DEFAULT_BUDGET // 1_000_000), db=con)
    yield con
    con.close()


def _questions() -> list[str]:
    from backend.api.context import EXAMPLE_QUESTIONS

    return [q for q, _, _ in EXAMPLE_QUESTIONS]


def test_example_questions_are_the_four_checked_chips():
    from backend.api.context import EXAMPLE_QUESTIONS

    assert _questions() == list(EXPECTED)
    for q, kind, zones in EXAMPLE_QUESTIONS:
        assert kind.strip() and zones, q
        assert all(len(z) == 4 and all(isinstance(n, int) for n in z) for z in zones), q


def test_offline_reader_reads_every_chip(brighton, vocab):
    line = repo.club_profile_line(brighton)
    assert line == "Our club plays in Premier League (GB1)"
    for q in _questions():
        want = EXPECTED[q]
        spec, _ = offline_parse.parse_offline(q, AS_OF, [line], vocab)
        c = spec.constraints
        got = {
            "status": spec.status, "problem_type": spec.problem_type,
            "slots": sorted((s.position, s.count) for s in c.slots), "budget_eur": c.budget_eur,
            "target_league": c.target_league, "age_min": c.age_min, "age_max": c.age_max, "foot": c.foot,
            "max_non_eu": c.max_non_eu,
        }  # fmt: skip
        assert got == {"status": "ok", "target_league": "GB1", "max_non_eu": None, **want,
                       "slots": sorted(want["slots"])}, (q, spec.clarification_question)  # fmt: skip
        assert spec.applied_from_memory == [line], q


def test_memory_keeps_each_chip_budget_and_names_brighton(brighton, vocab):
    """After memory is applied (memory.parser), the chip's own budget beats the profile default, the club is
    Brighton, and no non-EU cap appears: the demo profile sets none."""
    line = repo.club_profile_line(brighton)
    for q in _questions():
        spec, _ = offline_parse.parse_offline(q, AS_OF, [line], vocab)
        out = memory.apply(spec, db=brighton)
        c = out.constraints
        assert (c.budget_eur, c.club_id, c.max_non_eu) == (EXPECTED[q]["budget_eur"], BRIGHTON, None), q
        assert not any(a.startswith("Budget") for a in out.applied_from_memory), q
