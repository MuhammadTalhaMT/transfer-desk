"""Summary prose takes its direction from the computed verdicts, so it cannot contradict the tables.

Synthetic analyses only: every agent-minus-baseline difference is set to one verdict, and the sentences that
state a direction (left share against the real signing and against each squad baseline, reuse against Youngest)
must say that verdict, never a fixed "more".
"""

from __future__ import annotations

import pytest

from backend.backtest.report import summary_lines
from backend.backtest.stats import verdict

METRICS = ("growth", "beat_rate", "hit_rate", "left_share", "minutes_share", "regret")
LOWER_IS_BETTER = {"left_share", "regret"}
STRATEGIES = ("agent", "actual_signing", "max_mv", "youngest", "most_minutes", "random")
# Agent-minus-baseline intervals that give each verdict, from the agent's side.
SPAN = {"tie": (-0.05, 0.05), "ahead": (0.02, 0.10), "behind": (-0.10, -0.02)}


def _diff(metric: str, v: str) -> dict:
    lo, hi = SPAN[v]
    if metric in LOWER_IS_BETTER:  # lower is better: a lead is a negative difference
        lo, hi = -hi, -lo
    d = {"value": (lo + hi) / 2, "lo": lo, "hi": hi, "verdict": verdict(lo, hi, metric not in LOWER_IS_BETTER)}
    assert d["verdict"] == v
    return d


def _view(v: str, n: int | None = None) -> dict:
    strategies = {s: {m: {"value": 0.10 + 0.01 * i, "lo": 0.05, "hi": 0.20} for m in METRICS} for i, s in enumerate(STRATEGIES)}
    out = {"strategies": strategies, "diff": {b: {m: _diff(m, v) for m in METRICS} for b in STRATEGIES if b != "agent"}}
    if n is not None:
        out["n"] = n
    return out


def _analysis(v: str, youngest_per_pick: float) -> dict:
    return {"headline": {
        "sign_one": {"valued": _view(v), "leavers_lost": _view(v), "distinct": _view(v)},
        "squad_fill": {"valued": _view(v, n=40), "leavers_lost": _view(v, n=40)},
        "squad_by_window": [{"agent": 0.5, "youngest": 0.4}],
        "squad_concentration": {"agent": {"max_reuse": 7}},
        "concentration": {
            "agent": {"questions": 100, "distinct": 25, "questions_per_pick": 4.0, "top10_picks": 2, "top10_share": 0.3, "max_reuse": 9},
            "youngest": {"questions": 100, "distinct": int(100 / youngest_per_pick), "questions_per_pick": youngest_per_pick,
                         "top10_picks": 1, "top10_share": 0.5, "max_reuse": 20},
        },
    }}


def _bullet(lines: list[str], start: str) -> str:
    hit = [x for x in lines if x.startswith(start)]
    assert len(hit) == 1, (start, lines)
    return hit[0]


def test_tie_on_left_share_is_said_as_a_tie():
    lines = summary_lines(_analysis("tie", youngest_per_pick=4.0))
    text = "\n".join(lines)
    sign_one = _bullet(lines, "- Question by question")
    squad = _bullet(lines, "- squad_fill (")
    assert "leave the covered leagues more often" not in sign_one and "less often" not in sign_one
    assert "about as often as the real signings, a tie" in sign_one
    assert "lose more members" not in squad and "larger share" not in squad and "smaller share" not in squad
    assert "about the same share of members as the actual squads, a tie" in squad
    assert "about the same share of members as Youngest, a tie" in squad
    assert "reuses more" not in text and "reuses less" not in text
    assert "Youngest reuses as much as the agent" in text


@pytest.mark.parametrize("v, word_sign_one, word_squad", [
    ("behind", "more often than the real signings", "a larger share of members than"),
    ("ahead", "less often than the real signings", "a smaller share of members than"),
])
def test_left_share_direction_follows_the_verdict(v, word_sign_one, word_squad):
    lines = summary_lines(_analysis(v, youngest_per_pick=2.0))
    sign_one = _bullet(lines, "- Question by question")
    squad = _bullet(lines, "- squad_fill (")
    assert f"leave the covered leagues {word_sign_one}" in sign_one
    assert f"{word_squad} the actual squads" in squad and f"{word_squad} Youngest" in squad
    assert ", a tie" not in sign_one and ", a tie" not in squad
    # Youngest reuses less here (2.0 questions per pick against the agent's 4.0): the sentence must not say more.
    assert "Youngest reuses less than the agent" in "\n".join(lines)
    assert "Youngest reuses more" not in "\n".join(lines)


def test_mixed_squad_verdicts_name_each_baseline():
    """The I-1 shape: behind the actual squads on left share, tied with Youngest."""
    an = _analysis("tie", youngest_per_pick=12.6)
    an["headline"]["squad_fill"]["valued"]["diff"]["actual_signing"]["left_share"] = _diff("left_share", "behind")
    squad = _bullet(summary_lines(an), "- squad_fill (")
    assert "a larger share of members than the actual squads" in squad
    assert "about the same share of members as Youngest, a tie" in squad
    assert "larger share of members than Youngest" not in squad


def test_window_count_beside_a_tie_does_not_read_as_a_lead():
    """m5: "above Youngest's in 4 of 4 headline windows" next to a tie must say the count is not a test."""
    tie = _bullet(summary_lines(_analysis("tie", youngest_per_pick=4.0)), "- squad_fill against Youngest")
    assert "(tie)" in tie
    assert "1 of 1 headline windows" in tie
    assert "too few windows to test, so this is not evidence of a lead" in tie
    ahead = _bullet(summary_lines(_analysis("ahead", youngest_per_pick=4.0)), "- squad_fill against Youngest")
    assert "not evidence of a lead" not in ahead
