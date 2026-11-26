"""Replay stories: the featured-story rule, the search, and the value path each story draws.

The value path is read from real player_valuations rows in the pinned snapshot, and its growth must equal the
log growth the backtest stored in reports/backtest_cases.parquet (the same start and end rule).
"""

from __future__ import annotations

import math
from datetime import date

import pandas as pd
import pytest

from backend.backtest import stories as st
from backend.config import settings
from backend.data.duck import open_duck

CASES = settings.reports_dir / st.CASES_NAME


@pytest.fixture(scope="module")
def con():
    c = open_duck()
    yield c
    c.close()


@pytest.fixture(scope="module")
def cases():
    return st.load_cases(CASES)


def test_load_cases_keeps_sign_one_only(cases):
    raw = pd.read_parquet(CASES)
    assert len(cases) == int((raw["problem_type"] == "sign_one").sum())
    assert set(cases["problem_type"]) == {"sign_one"}
    assert cases["key"].is_unique


def test_story_key_round_trips(cases):
    r = cases.iloc[0]
    k = st.story_key(r)
    assert st.parse_key(k) == (date.fromisoformat(r["as_of"]), int(r["player_id"]), int(r["to_club_id"]))
    with pytest.raises(ValueError):
        st.parse_key("2018-07-01-x-1")


def test_featured_rule_is_the_top_fee_per_window(cases):
    feat = st.featured(cases)
    assert [f["year"] for f in feat] == [2018, 2019, 2020, 2021, 2022, 2023]
    for f in feat:
        win = cases[cases["as_of"] == f"{f['year']}-07-01"]
        assert f["fee_check"] == win["fee_check"].max()
        # Ties break on the lowest player_id, then to_club_id, so the pick never depends on row order.
        top = win[win["fee_check"] == win["fee_check"].max()].sort_values(["player_id", "to_club_id"]).iloc[0]
        assert f["key"] == st.story_key(top)


def test_featured_is_not_cherry_picked(cases):
    """Shuffling the rows changes nothing: the rule reads fees only, never the outcome."""
    shuffled = cases.sample(frac=1.0, random_state=7)
    assert [f["key"] for f in st.featured(shuffled)] == [f["key"] for f in st.featured(cases)]


def test_featured_names_known_signings(cases):
    names = {f["year"]: f["name"] for f in st.featured(cases)}
    assert names[2018] == "Kylian Mbappé"
    assert names[2021] == "Jack Grealish"


def test_featured_outcome_words(cases):
    feat = {f["year"]: f for f in st.featured(cases)}
    assert feat[2018]["result"] == "club"  # Mbappé grew, the agent's Harry Kane fell
    assert feat[2019]["result"] == "same"  # the agent picked João Félix too
    assert feat[2021]["result"] == "club"  # Grealish held value better than Heung-min Son


def test_search_filters(cases):
    rows, total = st.search(cases, club="betis", window=2018)
    assert total >= 1 and all("Betis" in r["to_club_name"] for r in rows)
    assert all(r["as_of"] == "2018-07-01" for r in rows)
    rows, _ = st.search(cases, player="carvalho", window=2018)
    assert any(r["name"] == "William Carvalho" for r in rows)
    rows, total = st.search(cases, position="Goalkeeper", limit=5)
    assert len(rows) == 5 and total > 5 and all(r["sub_position"] == "Goalkeeper" for r in rows)


def test_search_matches_agent_pick_and_ignores_accents(cases):
    rows, _ = st.search(cases, player="rodri", club="betis", window=2018)
    assert any(r["agent_name"] == "Rodri" for r in rows)
    rows, _ = st.search(cases, player="mbappe", window=2018)
    assert any(r["name"] == "Kylian Mbappé" for r in rows)


def test_search_covers_answered_questions_only(cases):
    _, total = st.search(cases, limit=1)
    assert total == int((cases["status"] == "optimal").sum())


def test_search_sorts_by_fee_then_key(cases):
    rows, _ = st.search(cases, window=2020, limit=10)
    fees = [r["fee_check"] for r in rows]
    assert fees == sorted(fees, reverse=True)


def test_value_path_reads_real_rows_and_stops_at_the_horizon(con):
    p = st.value_path(con, 342229, date(2018, 7, 1))  # Mbappé
    assert p["start"]["date"] < date(2018, 7, 1)
    assert p["end"] is not None and date(2020, 4, 1) <= p["end"]["date"] < date(2020, 9, 29)
    assert all(date(2018, 7, 1) <= pt["date"] <= p["end"]["date"] for pt in p["after"])
    assert p["after"][-1] == p["end"]
    assert p["before"] and all(date(2017, 7, 1) <= pt["date"] < date(2018, 7, 1) for pt in p["before"])
    assert p["before"][-1] == p["start"]
    assert not p["left"]
    assert p["log_growth"] == pytest.approx(math.log(p["end"]["value"] / p["start"]["value"]))


def _check(con, row, side):
    pid = int(row["player_id"] if side == "actual" else row["agent_id"])
    p = st.value_path(con, pid, date.fromisoformat(row["as_of"]))
    stored = row[f"{side}_log_growth"]
    if pd.isna(stored):
        assert p["log_growth"] is None
        assert p["left"] == bool(row[f"{side}_left"])
    else:
        assert p["log_growth"] == pytest.approx(float(stored), abs=1e-6)


def test_growth_matches_the_backtest_on_featured(con, cases):
    by_key = cases.set_index("key")
    for f in st.featured(cases):
        row = by_key.loc[f["key"]]
        _check(con, row, "actual")
        _check(con, row, "agent")


def test_growth_matches_the_backtest_on_a_sample(con, cases):
    ok = cases[cases["status"] == "optimal"]
    sample = pd.concat([
        ok.sample(14, random_state=3),
        ok[ok["actual_in_pool"] == 0].sample(4, random_state=4),  # real signings priced outside the pool
        ok[ok["agent_left"] == 1].sample(2, random_state=5),  # picks that left the covered leagues
    ])  # fmt: skip
    for _, row in sample.iterrows():
        _check(con, row, "actual")
        _check(con, row, "agent")


def test_story_same_player(con, cases):
    key = next(f["key"] for f in st.featured(cases) if f["year"] == 2019)
    s = st.story(con, cases, key)
    assert s["same_player"] is True
    assert s["club"]["name"] == s["agent"]["name"] == "João Félix"


def test_story_carries_decision_and_outcome(con, cases):
    key = next(f["key"] for f in st.featured(cases) if f["year"] == 2018)
    s = st.story(con, cases, key)
    assert s["as_of"] == date(2018, 7, 1)
    assert s["to_club_name"] == "Paris Saint-Germain" and s["sub_position"] == "Centre-Forward"
    assert s["same_player"] is False
    assert s["club"]["name"] == "Kylian Mbappé" and s["agent"]["name"] == "Harry Kane"
    assert s["budget_eur"] >= s["agent"]["price_eur"]
    assert s["fee_eur"] == 180_000_000
    assert s["club"]["growth"] > 0 > s["agent"]["growth"]
    assert s["winner"] == "club"
    assert 0 <= s["club"]["minutes_share"] <= 1 and s["season"] == "2018/19"
    # The decision side is dated before as_of; everything after it is the outcome.
    assert s["agent"]["path"]["start"]["date"] < s["as_of"]
    assert all(pt["date"] >= s["as_of"] for pt in s["agent"]["path"]["after"])
    assert s["data_version"]


def test_story_unknown_key(con, cases):
    with pytest.raises(KeyError):
        st.story(con, cases, "2018-07-01-1-1")


def test_story_json_has_no_nan(con, cases):
    import json

    key = next(f["key"] for f in st.featured(cases) if f["year"] == 2021)
    json.dumps(st.chart_data(st.story(con, cases, key)), allow_nan=False)


def test_headline_reads_the_report():
    import json

    raw = json.loads((settings.reports_dir / "backtest.json").read_text(encoding="utf-8"))
    h = st.headline(raw)
    assert h["agent_growth"] == raw["headline"]["sign_one"]["agent"]["growth"]
    assert h["actual_growth"] == raw["headline"]["sign_one"]["actual"]["growth"]
    assert h["agent_beat"] == raw["headline"]["sign_one"]["agent"]["beat_rate"]
    assert h["growth_diff"]["lo"] == raw["panel"]["comparison"]["agent_vs_actual"]["growth"]["lo"]
    assert h["years"] == raw["panel"]["comparison"]["headline_years"]
    assert h["questions"] == raw["panel"]["comparison"]["questions"]
    assert h["method"]
    assert st.headline({}) is None
