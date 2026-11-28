"""Track record page (/backtest): the figures backend/api/backtest_view.py adds to backtest_context.

Every expected value is read from the real reports/backtest.json (committed) or recomputed from
reports/backtest_cases.parquet, never typed in, so a re-run backtest keeps these tests honest. The test fixture
report (tests/api/fixtures/backtest.json) has no headline.fair block and no age_curve strategy: the tests on it
check the page drops those parts instead of failing.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from backend.api import backtest_view as bv
from backend.api.app import create_app

from tests.api.routes_common import REPORT, client_for, no_key  # noqa: F401  (no_key is used by pytest)

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "reports" / "backtest.json"
CASES = ROOT / "reports" / "backtest_cases.parquet"

pytestmark = pytest.mark.skipif(not REAL.exists(), reason="reports/backtest.json is not built here")


def _raw() -> dict:
    return json.loads(REAL.read_text(encoding="utf-8"))


def _real_dir(tmp_path, cases: bool = True) -> Path:
    d = tmp_path / "reports"
    d.mkdir()
    shutil.copy(REAL, d / "backtest.json")
    if cases and CASES.exists():
        shutil.copy(CASES, d / "backtest_cases.parquet")
    return d / "backtest.json"


def _page(tmp_path, path: Path) -> str:
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200
    return r.text


# ---------------------------------------------------------------- the view, on the real report


def test_value_per_budget_reads_the_fair_block():
    raw = _raw()
    fair = raw["headline"]["fair"]["value_per_budget"]
    ctx = bv.track_record(REAL, raw["data_version"])
    vpb = ctx["value_per_budget"]
    assert vpb["agent"] == fair["strategies"]["agent"]
    assert vpb["actual"] == fair["strategies"]["actual"]
    assert vpb["youngest"] == fair["strategies"]["youngest"]
    assert vpb["vs_actual"] == fair["diff"]["actual"]["verdict"]
    assert vpb["source"] == "headline.fair.value_per_budget"


def test_goals_name_the_leader_on_each_measure_and_the_reports_verdict():
    raw = _raw()
    ctx = bv.track_record(REAL, raw["data_version"])
    goals = {g["key"]: g for g in ctx["goals"]}
    assert list(goals) == ["growth", "value_per_budget", "minutes_share"]
    so = raw["headline"]["intervals"]["sign_one"]["valued"]
    for key in ("growth", "minutes_share"):
        vals = {s: m[key]["value"] for s, m in so["strategies"].items() if m.get(key) and m[key]["value"] is not None}
        leader = max(vals, key=vals.get)
        g = goals[key]
        assert g["leader"] == leader and g["leader_value"] == vals[leader]
        assert g["agent_value"] == vals["agent"]
        if leader != "agent":
            assert g["verdict"] == so["diff"][leader][key]["verdict"]
        assert g["vs_youngest"] == so["diff"]["youngest"][key]["verdict"]
    fair = raw["headline"]["fair"]["value_per_budget"]
    vals = {s: v["value"] for s, v in fair["strategies"].items()}
    leader = max(vals, key=vals.get)
    g = goals["value_per_budget"]
    assert g["leader"] == leader
    if leader == "agent":
        runner = max((s for s in vals if s != "agent"), key=vals.get)
        assert g["runner_up"] == runner and g["verdict"] == fair["diff"][runner]["verdict"]


def test_weak_spot_is_the_worst_position_with_enough_decisions():
    raw = _raw()
    bp = raw["headline"]["sign_one"]["by_position"]
    gaps = {p: v["agent"]["beat_rate"] - v["actual"]["beat_rate"] for p, v in bp.items()
            if v["questions"] >= bv.WEAK_SPOT_MIN and v["agent"]["beat_rate"] is not None and v["actual"]["beat_rate"] is not None}
    worst = min(gaps, key=gaps.get)
    ws = bv.track_record(REAL, raw["data_version"])["weak_spot"]
    assert ws["position"] == worst
    assert ws["agent"] == bp[worst]["agent"]["beat_rate"] and ws["actual"] == bp[worst]["actual"]["beat_rate"]
    assert ws["questions"] == bp[worst]["questions"]
    assert ws["behind"] is (gaps[worst] < 0)
    assert "_" not in ws["label"]


def test_head_to_head_split_matches_the_report():
    raw = _raw()
    iv = raw["headline"]["intervals"]
    h2h = bv.track_record(REAL, raw["data_version"])["head_to_head"]
    assert h2h["all"] == iv["sign_one"]["valued"]["strategies"]["agent"]["hit_rate"]
    assert h2h["verdict"] == iv["sign_one"]["valued"]["diff"]["actual"]["hit_rate"]["verdict"]
    assert h2h["in_pool"] == iv["like_for_like"]["valued"]["strategies"]["agent"]["hit_rate"]
    assert h2h["in_pool_n"] == iv["like_for_like"]["valued"]["n"]
    if not CASES.exists():
        pytest.skip("reports/backtest_cases.parquet is not built here")
    out = h2h["outside"]
    assert out is not None
    # The cases file reproduces the report's all-questions figure, so its outside-the-pool split is the same run's.
    assert abs(out["all_check"] - h2h["all"]["value"]) < 1e-9
    assert out["n"] + h2h["in_pool_n"] == raw["headline"]["sign_one"]["agent"]["n"]
    assert 0 < out["value"] < h2h["in_pool"]["value"]


def test_head_to_head_without_cases_file_drops_only_the_outside_split(tmp_path):
    path = _real_dir(tmp_path, cases=False)
    h2h = bv.track_record(path, _raw()["data_version"])["head_to_head"]
    assert h2h["all"] is not None and h2h["in_pool"] is not None and h2h["outside"] is None


def test_report_date_and_question_count_are_read_from_the_report():
    raw = _raw()
    ctx = bv.track_record(REAL, raw["data_version"])
    assert ctx["report_date"] == raw["report"]["generated"][:10]
    assert ctx["headline_n"] == raw["headline"]["sign_one"]["agent"]["n"]


def test_fixture_report_has_no_fair_block_and_the_view_drops_it():
    ctx = bv.track_record(REPORT, "dv")
    assert ctx["available"] and ctx["value_per_budget"] is None
    assert [g["key"] for g in ctx["goals"]] == ["growth", "minutes_share"]
    assert ctx["weak_spot"] is not None


def test_view_never_raises_on_odd_reports(tmp_path):
    for body in ("{half", json.dumps({"panel": [1]}), json.dumps({"headline": {"fair": [1], "sign_one": {"by_position": 3}}})):
        p = tmp_path / "backtest.json"
        p.write_text(body)
        ctx = bv.track_record(p, "dv")
        for k in ("value_per_budget", "goals", "weak_spot", "head_to_head", "bar_extra", "report_date"):
            assert k in ctx
    empty = bv.empty(unreadable=True)
    assert empty["report_unreadable"] and empty["goals"] == [] and empty["value_per_budget"] is None


# ---------------------------------------------------------------- the page


def test_page_shows_the_new_figures_with_sources(tmp_path):
    raw = _raw()
    html = _page(tmp_path, _real_dir(tmp_path))
    assert "<h1>Track record</h1>" in html and "<title>Track record" in html
    n = raw["headline"]["sign_one"]["agent"]["n"]
    hy = raw["report"]["headline_years"]
    assert f"We replayed {n:,} real signing decisions from {hy[0]} to {hy[-1]}" in html
    fair = raw["headline"]["fair"]["value_per_budget"]["strategies"]
    assert f"&euro;{fair['agent']['value']:.2f}" in html
    assert f"&euro;{fair['agent']['lo']:.2f} to &euro;{fair['agent']['hi']:.2f}" in html
    assert "headline.fair.value_per_budget" in html
    assert "What is your club&#39;s goal?" in html or "What is your club's goal?" in html
    assert html.count('role="tab"') >= 3 and 'data-goal="value_per_budget"' in html
    ws = bv.track_record(REAL, raw["data_version"])["weak_spot"]
    assert f"{100 * ws['agent']:.1f}%" in html and f"{100 * ws['actual']:.1f}%" in html and f"{ws['questions']:,} decisions" in html
    h2h = raw["headline"]["intervals"]["sign_one"]["valued"]["strategies"]["agent"]["hit_rate"]
    assert f"{100 * h2h['value']:.1f}%" in html
    assert f"{100 * raw['headline']['intervals']['like_for_like']['valued']['strategies']['agent']['hit_rate']['value']:.1f}%" in html
    if CASES.exists():
        assert "reports/backtest_cases.parquet" in html
    assert raw["report"]["generated"][:10] in html
    assert chr(0x2014) not in html.split("<main", 1)[1]  # no em dashes


def test_page_on_the_fixture_drops_the_value_tile_without_saying_no_data(tmp_path):
    d = tmp_path / "reports"
    d.mkdir()
    shutil.copy(REPORT, d / "backtest.json")
    html = _page(tmp_path, d / "backtest.json")
    assert "No backtest report yet" not in html and "no data" not in html
    assert "Value created per" not in html
    assert 'data-goal="growth"' in html and 'data-goal="value_per_budget"' not in html


def test_every_fixed_number_has_a_why(tmp_path):
    html = _page(tmp_path, _real_dir(tmp_path, cases=False))
    fixed = html.split('id="fixedNums"', 1)[1].split("</section>", 1)[0]
    for label in ("900", "24 months", "80%"):
        assert label in fixed, label
    assert fixed.count('class="q"') >= 4  # one "why" per fixed number
