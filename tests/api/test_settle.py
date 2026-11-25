"""The "Will he settle in?" evidence: the 80% range, the per-league comparison and the named past movers
(backend/api/settle.py, shaped by `settle_view` in backend/api/context.py)."""

from __future__ import annotations

import re
from datetime import date

import pytest

from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import context as cx
from backend.api import settle
from backend.data.adaptation import PRIOR_STRENGTH, adaptation_rate
from backend.store.db import connect
from backend.tools import registry

AS_OF = date(2022, 7, 1)
ORIGIN = "http://localhost"


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")


@pytest.fixture()
def cur():
    c = registry.duck()
    yield c
    c.close()


# ---------------------------------------------------------------- range


@pytest.mark.parametrize("rate, n", [(0.5248, 3), (0.5028, 4), (0.4319, 1), (0.6005, 93), (0.3702, 561), (0.99, 2)])
def test_range_always_holds_the_headline(rate, n):
    lo, hi = settle.rate_range(rate, n)
    assert 0 <= lo < rate < hi <= 1


def test_range_is_the_beta_posterior_the_shrinkage_implies():
    # IT1 into ES1 as of 2022-07-01: k = 51 of n = 76, p0 = 0.6270; posterior Beta(k + 20 p0, n - k + 20 (1 - p0))
    k, n, p0 = 51, 76, 0.6269662921348315
    rate = (k + PRIOR_STRENGTH * p0) / (n + PRIOR_STRENGTH)
    from scipy.special import betaincinv

    a, b = k + PRIOR_STRENGTH * p0, n - k + PRIOR_STRENGTH * (1 - p0)
    assert settle.rate_range(rate, n) == pytest.approx((float(betaincinv(a, b, 0.1)), float(betaincinv(a, b, 0.9))))


def test_range_narrows_with_more_moves():
    lo_s, hi_s = settle.rate_range(0.6, 10)
    lo_b, hi_b = settle.rate_range(0.6, 500)
    assert hi_b - lo_b < hi_s - lo_s


@pytest.mark.parametrize("rate, n", [(None, 10), (0.5, 0), (0.5, None), (float("nan"), 10), (1.2, 10)])
def test_no_range_without_a_usable_figure(rate, n):
    assert settle.rate_range(rate, n) is None


# ---------------------------------------------------------------- history (DuckDB)


def test_comparison_row_for_his_league_is_the_headline(cur):
    h = settle.move_history("ES1", AS_OF)
    rate, n = adaptation_rate(cur, "IT1", "ES1", AS_OF)
    it = next(r for r in h["rows"] if r["source"] == "IT1")
    assert it["n"] == n and it["rate"] == pytest.approx(rate)
    assert h["p0"] == pytest.approx(sum(r["k"] for r in h["rows"]) / sum(r["n"] for r in h["rows"]))


def test_history_uses_only_moves_finished_before_as_of():
    h = settle.move_history("ES1", AS_OF)
    for src, ex in h["examples"].items():
        for e in ex:
            assert e["first_app_date"] is None or e["first_app_date"] < AS_OF
            assert date(e["season"] + 1, 7, 1) <= AS_OF
    later = settle.move_history("ES1", date(2024, 7, 1))
    assert sum(r["n"] for r in later["rows"]) > sum(r["n"] for r in h["rows"])


def test_examples_are_the_three_most_recent_with_their_minutes():
    ex = settle.move_history("ES1", AS_OF)["examples"]["IT1"]
    assert len(ex) == 3
    keys = [(e["season"], e["first_app_date"] or date.min, e["player_id"]) for e in ex]
    assert keys == sorted(keys, reverse=True)
    for e in ex:
        assert e["name"] and e["to_club"]
        assert e["reached"] == (e["minutes"] >= 900)


def test_a_move_with_one_past_mover_shows_one():
    # UKR1 into NL1 as of 2019-07-01 has one mover (backend/data/movers.py)
    assert len(settle.move_history("NL1", date(2019, 7, 1))["examples"]["UKR1"]) == 1


def test_history_is_cached_per_target_and_as_of():
    settle.move_history("GB1", AS_OF)
    hits = settle.cache_stats["hits"]
    assert settle.move_history("GB1", AS_OF) is settle.move_history("GB1", AS_OF)
    assert settle.cache_stats["hits"] >= hits + 2
    assert settle.move_history("GB1", date(2021, 7, 1)) is not settle.move_history("GB1", AS_OF)


def test_history_names_the_snapshot_it_read():
    assert settle.move_history("GB1", AS_OF)["version"] == registry.data_version()


def test_rows_match_adaptation_table(cur):
    from backend.data.adaptation import adaptation_table

    t, p0 = adaptation_table(cur, "GB1", AS_OF)
    h = settle.move_history("GB1", AS_OF)
    assert h["p0"] == pytest.approx(p0)
    want = {r.source_league: (int(r.n), int(r.k), float(r.rate)) for r in t.itertuples()}
    assert {r["source"]: (r["n"], r["k"], pytest.approx(r["rate"])) for r in h["rows"]} == want


# ---------------------------------------------------------------- settle_view


def route(source: str, target: str = "ES1", as_of: date = AS_OF) -> dict:
    """A stored pick on a real route: the shrunk rate and n exactly as the pool stores them."""
    r = next(r for r in settle.move_history(target, as_of)["rows"] if r["source"] == source)
    return {"adaptation_rate": round(r["rate"], 4), "adaptation_n": r["n"], "league_id": source, "k": r["k"]}


def view(pick: dict, **kw) -> dict:
    pick = {k: v for k, v in pick.items() if k != "k"}
    kw.setdefault("as_of", AS_OF)
    if "data_version" not in kw:
        kw["data_version"] = registry.data_version()
    return cx.settle_view(pick, "LaLiga", "ES1", **kw)


def test_old_three_argument_call_shows_the_estimate_only():
    v = cx.settle_view(route("IT1"), "LaLiga", "ES1")
    assert v["show"] and v["lo"] is not None and v["hi"] is not None
    assert v["dots"] is None and v["k"] is None and v["compare"] is None and v["examples"] is None


def test_view_carries_raw_count_comparison_and_examples():
    it = route("IT1")
    v = view(it)
    assert v["k"] == it["k"] and sum(v["dots"]) == it["k"] and len(v["dots"]) == it["adaptation_n"]
    rows = v["compare"]["rows"]
    assert [r["rate"] for r in rows] == sorted((r["rate"] for r in rows), reverse=True)
    assert sum(r["his"] for r in rows) == 1
    assert all(r["n"] >= settle.COMPARE_MIN_N or r["his"] for r in rows)
    assert v["compare"]["rank"] and v["compare"]["of"] >= v["compare"]["rank"]
    assert len(v["examples"]) == 3


def test_small_route_lights_the_real_regulars_and_says_it_is_an_estimate():
    # DK1 into ES1 as of 2018-07-01: 3 of 3 became regulars, shrunk towards the pooled rate
    small = date(2018, 7, 1)
    dk = route("DK1", as_of=small)
    assert (dk["k"], dk["adaptation_n"]) == (3, 3)
    v = view(dk, as_of=small)
    assert v["dots"] == [True, True, True] and v["shifted"] and v["raw"] == 1
    assert v["lo"] < v["rate"] < v["hi"]
    assert all(e["reached"] for e in v["examples"]) and len(v["examples"]) == 3


def test_one_mover_route_shows_its_row_unranked_and_the_one_player():
    # UKR1 into ES1 as of 2016-07-01 has one mover
    one = date(2016, 7, 1)
    v = view(route("UKR1", as_of=one), as_of=one)
    mine = [r for r in v["compare"]["rows"] if r["his"]]
    assert len(mine) == 1 and mine[0]["few"] and v["compare"]["rank"] is None
    assert len(v["examples"]) == 1 and sum(v["dots"]) == v["k"] == int(v["examples"][0]["reached"])


def test_view_hides_the_new_parts_when_the_run_used_another_snapshot():
    v = view(route("IT1"), data_version="2020-01-01-deadbeef")
    assert v["compare"] is None and v["examples"] is None and v["k"] is None and v["dots"] is None
    assert v["show"] and v["lo"] is not None


def test_view_hides_the_new_parts_without_a_run_data_version():
    v = view(route("IT1"), data_version=None)
    assert v["compare"] is None and v["k"] is None


def test_view_hides_the_new_parts_when_the_figure_disagrees():
    v = view(route("IT1") | {"adaptation_n": 61})
    assert v["compare"] is None and v["examples"] is None and v["lo"] is not None


@pytest.mark.parametrize("change, target", [
    ({"adaptation_n": 0}, "ES1"),
    ({"adaptation_rate": None}, "ES1"),
    ({}, None),
])  # fmt: skip
def test_view_without_movers_or_league_never_errors(change, target):
    pick = {k: v for k, v in route("IT1").items() if k != "k"} | change
    v = cx.settle_view(pick, "LaLiga" if target else None, target, as_of=AS_OF, data_version=registry.data_version())
    assert v["compare"] is None and v["examples"] is None


def test_view_survives_a_broken_snapshot(monkeypatch):
    pick = route("IT1")
    settle.clear_cache()

    def boom():
        raise OSError("no snapshot")

    monkeypatch.setattr(registry, "duck", boom)
    v = view(pick, data_version="any")
    assert v["compare"] is None and v["examples"] is None and v["show"]


# ---------------------------------------------------------------- page


@pytest.fixture(scope="module")
def app_run(tmp_path_factory):
    """One stored ES1 question as of 2022-07-01. The page tests below force the pick's stored route, so the
    section is always drawn whatever the pick's own league is."""
    tmp = tmp_path_factory.mktemp("settle")
    spec = Spec(problem_type="sign_one", as_of=AS_OF, source_text="A left back under 3M EUR who fits LaLiga",
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"))  # fmt: skip
    con = connect(tmp / "app.db")
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        res = run_request(spec.source_text, AS_OF, parse=lambda t, a, m: (spec.model_copy(deep=True), None), db=con,
                          explain_when=lambda s: False)  # fmt: skip
    con.close()
    assert res.status == "ok", res.error
    return tmp, res.run_id


def page_section(app_run, monkeypatch, source: str) -> tuple[str, dict]:
    from fastapi.testclient import TestClient

    from backend.api.app import create_app

    tmp, run_id = app_run
    forced = route(source)
    seen = {}
    real = cx.settle_view

    def settle_view(pick, *a, **kw):
        stored = {k: v for k, v in forced.items() if k != "k"}
        seen["v"] = real(dict(pick) | stored | {"league_name": None}, *a, **kw)
        return seen["v"]

    monkeypatch.setattr(cx, "settle_view", settle_view)
    app = create_app(tmp / "app.db", warm=False, scheduler=False, backtest_path=tmp / "none.json")
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        html = client.get(f"/?run_id={run_id}").text
    sec = re.search(r'<section aria-labelledby="w2">.*?</section>', html, re.S)
    assert sec, "the settle-in section was not drawn"
    return sec.group(0), seen["v"]


@pytest.mark.parametrize("source", ["IT1", "DK1", "UKR1"])
def test_ask_page_shows_raw_count_estimate_comparison_and_names(app_run, monkeypatch, source):
    sec, s = page_section(app_run, monkeypatch, source)
    assert s["k"] is not None and s["compare"] and s["examples"]
    assert "Regular = 900+ league minutes in his first season." in sec
    assert f"<strong>{s['k']} of {s['n']}</strong> player{'' if s['n'] == 1 else 's'} who made this move became regulars." in sec
    assert sec.count('<i class="on">') == s["k"]
    assert "our estimate for this move, likely " f"{round(s['lo'] * 100)} to {round(s['hi'] * 100)}%" in sec
    assert ("Pulled " in sec) == s["shifted"]
    assert 'class="st-row his' in sec
    for e in s["examples"]:
        assert e["name"].replace("'", "&#39;") in sec
    assert "\u2014" not in sec


def test_ask_page_on_another_snapshot_shows_only_the_estimate(app_run, monkeypatch):
    real = settle.move_history
    monkeypatch.setattr(settle, "move_history", lambda t, a: real(t, a) | {"version": "someone-else"})
    sec, s = page_section(app_run, monkeypatch, "IT1")
    assert s["k"] is None and "our estimate for this move" in sec
    assert 'class="dots"' not in sec and "st-cmp" not in sec and "st-ex" not in sec
