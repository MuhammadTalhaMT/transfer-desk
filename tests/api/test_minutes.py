"""The "His last 12 months" strip under the pitch: minutes per calendar month (backend/api/minutes.py, shaped by
`minutes_view` in backend/api/context.py). The bars must add up to the minutes figure in the sentence above them,
which is the candidate pool's prev_minutes (backend/data/asof.py), so every test compares against that figure,
never against a copy of the strip's own query."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import context as cx
from backend.api import minutes
from backend.data.asof import PREV_WINDOW_DAYS, candidate_pool
from backend.store.db import connect
from backend.tools import registry

ORIGIN = "http://localhost"
ROTS = 983677  # Mats Rots, the left-back pick as of the data end
DATA_END = date(2026, 6, 12)
OUFKIR = 1078350  # Ayoub Oufkir, the right-winger pick as of the data end: 1,033 minutes, never 360 in a month


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture()
def cur():
    c = registry.duck()
    yield c
    c.close()


def sample(pool) -> list[tuple[int, int]]:
    """Four players spread over the minutes range: the most, the least, and two in between."""
    p = pool[pool["prev_minutes"] > 0].sort_values(["prev_minutes", "player_id"]).reset_index(drop=True)
    idx = sorted({0, len(p) // 3, 2 * len(p) // 3, len(p) - 1})
    return [(int(p.loc[i, "player_id"]), int(p.loc[i, "prev_minutes"])) for i in idx]


# ---------------------------------------------------------------- the months (DuckDB)


@pytest.mark.parametrize("as_of", [
    date(2022, 7, 1),   # on the 1st: twelve whole calendar months
    date(2024, 3, 15),  # the window crosses 29 February 2024
    DATA_END,           # mid-month, and appearances exist after it
])  # fmt: skip
def test_bars_sum_to_the_pool_figure(cur, as_of):
    pool = candidate_pool(cur, as_of, ["Left-Back"], None, 0)
    for pid, prev in sample(pool):
        h = minutes.monthly_minutes(pid, as_of)
        assert h["total"] == prev, (pid, as_of)
        assert sum(mo["minutes"] for mo in h["months"]) == prev, (pid, as_of)


def test_rots_matches_the_sentence_on_the_demo_run():
    h = minutes.monthly_minutes(ROTS, DATA_END)
    assert h["total"] == 3241
    by = {(mo["year"], mo["month"]): mo["minutes"] for mo in h["months"]}
    assert by[(2026, 1)] == 450 and by[(2025, 7)] == 0


def test_months_on_the_first_are_twelve_whole_calendar_months():
    h = minutes.monthly_minutes(ROTS, date(2022, 7, 1))
    assert [(mo["year"], mo["month"]) for mo in h["months"]][0] == (2021, 7)
    assert [(mo["year"], mo["month"]) for mo in h["months"]][-1] == (2022, 6)
    assert len(h["months"]) == 12 and not any(mo["part"] for mo in h["months"])
    assert h["start"] == date(2021, 7, 1) and h["end"] == date(2022, 6, 30)


def test_months_mid_month_are_thirteen_with_part_months_at_both_ends():
    h = minutes.monthly_minutes(ROTS, DATA_END)
    ms = h["months"]
    assert len(ms) == 13 and h["start"] == DATA_END - timedelta(days=PREV_WINDOW_DAYS)
    assert ms[0]["part"] and ms[-1]["part"] and not any(mo["part"] for mo in ms[1:-1])
    assert (ms[0]["first"], ms[0]["last"]) == (date(2025, 6, 12), date(2025, 6, 30))
    assert (ms[-1]["first"], ms[-1]["last"]) == (date(2026, 6, 1), date(2026, 6, 11))


def test_every_month_in_the_window_is_listed_even_with_no_minutes():
    h = minutes.monthly_minutes(ROTS, DATA_END)
    assert [mo["minutes"] for mo in h["months"]].count(0) >= 2  # June and July 2025, out of season
    assert all(mo["apps"] == 0 for mo in h["months"] if mo["minutes"] == 0)


def test_uses_only_rows_strictly_before_as_of(cur):
    # a day he played: the strip as of that day must leave that game out, as prev_minutes does
    d, played = cur.execute(
        "select date, minutes_played from appearances where player_id = $p and date >= '2026-01-01' and minutes_played > 0 order by date limit 1",
        {"p": ROTS},
    ).fetchone()  # fmt: skip
    h = minutes.monthly_minutes(ROTS, d)
    pool = candidate_pool(cur, d, ["Left-Back"], None, 0)
    prev = int(pool.loc[pool["player_id"] == ROTS, "prev_minutes"].iloc[0])
    assert h["total"] == prev
    after = minutes.monthly_minutes(ROTS, d + timedelta(days=1))
    last = {(mo["year"], mo["month"]): mo["minutes"] for mo in after["months"]}
    mine = {(mo["year"], mo["month"]): mo["minutes"] for mo in h["months"]}
    assert last[(d.year, d.month)] - mine[(d.year, d.month)] == played
    later = cur.execute("select count(*) from appearances where date >= $a", {"a": DATA_END}).fetchone()[0]
    assert later > 0  # the snapshot really holds games on and after the data end, so the bound is tested


def test_history_is_cached_per_player_and_as_of():
    minutes.clear_cache()
    minutes.monthly_minutes(ROTS, DATA_END)
    before = dict(minutes.cache_stats)
    minutes.monthly_minutes(ROTS, DATA_END)
    assert minutes.cache_stats["hits"] == before["hits"] + 1
    minutes.monthly_minutes(ROTS, date(2022, 7, 1))
    assert minutes.cache_stats["misses"] == before["misses"] + 1
    # another player on the same date is his own entry, not the first player's rows
    other = minutes.monthly_minutes(OUFKIR, DATA_END)
    assert minutes.cache_stats["misses"] == before["misses"] + 2
    assert other["total"] == 1033 != minutes.monthly_minutes(ROTS, DATA_END)["total"]


def test_history_names_the_snapshot_it_read():
    assert minutes.monthly_minutes(ROTS, DATA_END)["version"] == registry.data_version()


# ---------------------------------------------------------------- view


def pick(**kw) -> dict:
    return {"player_id": ROTS, "name": "Mats Rots", "prev_minutes": 3241} | kw


def view(p: dict, **kw):
    kw.setdefault("as_of", DATA_END)
    if "data_version" not in kw:
        kw["data_version"] = registry.data_version()
    return cx.minutes_view(p, **kw)


def test_view_bars_add_up_to_the_sentence():
    v = view(pick())
    assert v["total"] == 3241 == sum(b["minutes"] for b in v["bars"])
    assert len(v["bars"]) == 13


def test_view_draws_an_empty_slot_for_every_month_without_minutes():
    v = view(pick())
    empty = [b for b in v["bars"] if b["minutes"] == 0]
    assert empty and all(b["h"] == 0 and b["slot_h"] > 0 for b in empty)
    assert all(b["h"] > 0 for b in v["bars"] if b["minutes"] > 0)


def test_view_reference_line_is_four_full_matches_and_always_in_range():
    v = view(pick())
    assert v["ref"]["minutes"] == 4 * 90
    assert v["ref"]["y"] >= v["top"]  # inside the plot even when no month reaches it
    tallest = max(v["bars"], key=lambda b: b["minutes"])
    assert tallest["y"] >= v["top"] and tallest["y"] + tallest["h"] == pytest.approx(v["base"])
    # a player who never reached 360 in a month: the line still sets the scale, so his bars stay short
    sparse = view({"player_id": 1078350, "name": "Ayoub Oufkir", "prev_minutes": 1033})
    assert max(b["minutes"] for b in sparse["bars"]) < 360
    assert sparse["ref"]["y"] == pytest.approx(sparse["top"])
    assert all(b["y"] > sparse["ref"]["y"] for b in sparse["bars"] if b["minutes"])


def test_view_labels_disambiguate_the_repeated_months():
    v = view(pick())
    years = [b["year_label"] for b in v["bars"] if b["year_label"]]
    assert years == ["2025", "2026"]
    assert v["bars"][0]["ini"] == "J" and v["bars"][-1]["ini"] == "J"
    assert "Jun 2025" in v["aria"] and "Jun 2026" in v["aria"]


def pool_minutes(cur, pid: int, as_of: date) -> int:
    pool = candidate_pool(cur, as_of, ["Left-Back"], None, 0)
    return int(pool.loc[pool["player_id"] == pid, "prev_minutes"].iloc[0])


def test_a_december_first_slot_leaves_the_year_to_january(cur):
    as_of = date(2025, 12, 20)  # the window starts 20 Dec 2024: two year labels would collide on adjacent slots
    v = view(pick(prev_minutes=pool_minutes(cur, ROTS, as_of)), as_of=as_of)
    assert v is not None
    assert (v["bars"][0]["ini"], v["bars"][0]["year_label"]) == ("D", None)
    assert v["bars"][1]["year_label"] == "2025"


def test_view_counts_whole_months_apart_from_the_part_months():
    v = view(pick())
    assert (v["played_whole"], v["n_whole"]) == (10, 11) and len(v["parts"]) == 2


def test_mid_month_wording_names_both_ends():
    v = view(pick())
    assert v["part_ends"] == ["first", "last"]
    assert v["part_cap"] == "the dashed first and last months are part months"
    assert "12 to 30 Jun 2025 and 1 to 11 Jun 2026" in v["part_help"] and "13 calendar months" in v["part_help"]


def test_first_of_the_month_across_29_february_has_only_a_part_first_month(cur):
    # 365 days before 2024-03-01 is 2023-03-02: twelve slots, only March 2023 is a part month
    as_of = date(2024, 3, 1)
    pid, prev = sample(candidate_pool(cur, as_of, ["Left-Back"], None, 0))[-1]
    v = view({"player_id": pid, "name": "x", "prev_minutes": prev}, as_of=as_of)
    assert v["n"] == 12 and v["part_ends"] == ["first"]
    assert [b["part"] for b in v["bars"]] == [True] + [False] * 11
    assert v["part_cap"] == "the dashed first month is a part month"
    assert "(2 to 31 Mar 2023)" in v["part_help"] and "ends" not in v["part_help"] and "mid-month" not in v["part_help"]
    assert (v["played_whole"], v["n_whole"])[1] == 11


def test_twelve_whole_months_have_no_part_wording(cur):
    as_of = date(2022, 7, 1)
    pid, prev = sample(candidate_pool(cur, as_of, ["Left-Back"], None, 0))[-1]
    v = view({"player_id": pid, "name": "x", "prev_minutes": prev}, as_of=as_of)
    assert v["part_ends"] == [] and v["part_cap"] is None and "all whole" in v["part_help"]


@pytest.mark.parametrize("kw", [
    {"data_version": "2020-01-01-deadbeef"},  # the run used another snapshot
    {"data_version": None},                   # an old run with no data version
    {"as_of": None},                          # no as-of date
])  # fmt: skip
def test_view_hides_when_it_cannot_be_backed(kw):
    assert view(pick(), **kw) is None


@pytest.mark.parametrize("p", [
    pick(prev_minutes=None),       # an old run stored no minutes figure
    pick(prev_minutes=3240),       # the stored figure disagrees with the rows
    pick(player_id=None),
    {"name": "Nobody"},
])  # fmt: skip
def test_view_hides_without_a_matching_figure(p):
    assert view(p) is None


def test_view_hides_a_player_with_no_appearances():
    assert view(pick(player_id=-1, prev_minutes=0)) is None


def test_view_survives_a_broken_snapshot(monkeypatch):
    minutes.clear_cache()

    def boom():
        raise OSError("no snapshot")

    monkeypatch.setattr(registry, "duck", boom)
    assert view(pick(), data_version="any") is None


# ---------------------------------------------------------------- page


@pytest.fixture(scope="module")
def app_run(tmp_path_factory):
    """One stored left-back question as of 2022-07-01, solved end to end without an API key."""
    tmp = tmp_path_factory.mktemp("minutes")
    as_of = date(2022, 7, 1)
    spec = Spec(problem_type="sign_one", as_of=as_of, source_text="A left back under 3M EUR who fits LaLiga",
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"))  # fmt: skip
    con = connect(tmp / "app.db")
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        res = run_request(spec.source_text, as_of, parse=lambda t, a, m: (spec.model_copy(deep=True), None), db=con,
                          explain_when=lambda s: False)  # fmt: skip
    con.close()
    assert res.status == "ok", res.error
    return tmp, res.run_id


def page_w1(app_run) -> str:
    from fastapi.testclient import TestClient

    from backend.api.app import create_app

    tmp, run_id = app_run
    app = create_app(tmp / "app.db", warm=False, scheduler=False, backtest_path=tmp / "none.json")
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        html = client.get(f"/?run_id={run_id}").text
    # The bars sit in the plain answer ("Does he play?", ab1); the sentence and the chart notes in the details (w1).
    secs = [re.search(rf'<section aria-labelledby="{s}">.*?</section>', html, re.S) for s in ("ab1", "w1")]
    assert all(secs), "the about sections were not drawn"
    return "".join(s.group(0) for s in secs)


def test_ask_page_bars_add_up_to_the_sentence(app_run):
    sec = page_w1(app_run)
    said = re.search(r"([\d,]+) minutes in the last 12 months before", sec)
    assert said, "the sentence with the minutes figure is missing"
    bars = [int(x) for x in re.findall(r'data-min="(\d+)"', sec)]
    assert len(bars) == 12  # as of 2022-07-01: twelve whole calendar months
    assert sum(bars) == int(said.group(1).replace(",", ""))
    assert 'class="mn"' in sec and 'role="img"' in sec
    assert "Source for Minutes per month" in sec and "About: His last 12 months" in sec
    assert "\u2014" not in sec


def test_ask_page_on_another_snapshot_hides_the_strip(app_run, monkeypatch):
    real = minutes.monthly_minutes
    monkeypatch.setattr(minutes, "monthly_minutes", lambda p, a: real(p, a) | {"version": "someone-else"})
    sec = page_w1(app_run)
    assert 'class="mn"' not in sec and "minutes in the last 12 months before" in sec
