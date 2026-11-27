"""Control panel routes, Backtest: the report's numbers, verdicts, sweep and unreadable reports.

Control panel routes. The LLM is faked by injecting parse/explain (as in tests/agent/test_orchestrator.py);
data, models, solver, queue and clock are real. No test calls the Anthropic API: ANTHROPIC_API_KEY is
removed from the environment for every test, and the no-key tests use the default reader, which is then the
offline reader (backend/agent/offline_parse.py), so no client is built.

The clock is set to 2022-07-01 in a temporary state database, so the cached 2022-07-01 model bundle is
reused (a cold cache trains it once, about 90 s).

Shared fixtures and helpers: tests/api/routes_common.py (split from the former tests/api/test_routes.py).
"""

from __future__ import annotations

import json
import re

import pytest
from markupsafe import escape

from backend.api.app import create_app

from tests.api.routes_common import (  # noqa: F401  (no_key and the env fixtures are used by pytest)
    REPORT,
    client_for,
    env,
    no_key,
)


# ---------------------------------------------------------------- backtest


def test_backtest_shows_real_numbers(env):
    r = env["client"].get("/backtest")
    assert r.status_code == 200
    html = r.text
    assert "No backtest report yet" not in html
    assert "no data" not in html
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    panel, headline = raw["panel"], raw["headline"]
    # Beat rate: pooled 2020 to 2023 figure, picks still valued, beside the leavers-as-losses rate.
    assert f"{100 * headline['sign_one']['agent']['beat_rate']:.1f}%" in html
    assert f"{100 * panel['comparison']['leavers_lost']['agent']['beat_rate']:.1f}%" in html
    assert "picks still valued" in html and "leavers counted as losses" in html
    # Coverage: whole pool and agent picks over the headline windows, plus agent picks over all windows.
    assert f"{100 * headline['coverage_pool']:.1f}%" in html
    assert f"{100 * headline['coverage_picks']:.1f}%" in html
    assert f"{100 * panel['coverage_80']:.1f}%" in html
    assert "2020 to 2023" in html


# ---------------------------------------------------------------- backtest verdict band

VERDICT_TILES = {
    "sign_one-actual": ("panel", "comparison", "agent_vs_actual", "growth"),
    "sign_one-youngest": ("panel", "comparison", "agent_vs_youngest", "growth"),
    "squad_fill-actual": ("headline", "intervals", "squad_fill", "valued", "diff", "actual", "growth"),
    "squad_fill-youngest": ("headline", "intervals", "squad_fill", "valued", "diff", "youngest", "growth"),
}


def _dig(d, path):
    for k in path:
        d = d[k]
    return d


def _tile(html: str, tile_id: str) -> str:
    """The HTML of one verdict group: the <tbody> holding its headline row and its other measures."""
    start = html.index(f'id="vt-{tile_id}"')
    return html[html.rindex("<tbody", 0, start) : html.index("</tbody>", start)]


def _hero_verdict(tile_html: str) -> str:
    m = re.search(r'<tbody id="vt-[^"]+" data-verdict="([^"]+)">', tile_html)
    assert m, "tile has no headline verdict"
    return m.group(1)


def test_backtest_verdict_tiles_show_the_reports_verdicts(env):
    html = env["client"].get("/backtest").text
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    assert "Verdicts, 2020 to 2023" in html
    for tile_id, path in VERDICT_TILES.items():
        cell = _dig(raw, path)
        t = _tile(html, tile_id)
        assert _hero_verdict(t) == cell["verdict"], tile_id
        hero = t.split("</tr>", 1)[0]
        assert re.search(rf"<i></i>{cell['verdict']}</span>", hero), f"{tile_id}: verdict word not printed"
        diff = cell.get("difference", cell.get("value"))
        assert f"{abs(diff) * 100:.1f}" in hero, f"{tile_id}: difference missing"
        assert f"{abs(cell['lo']) * 100:.1f}" in hero and f"{abs(cell['hi']) * 100:.1f}" in hero, f"{tile_id}: interval missing"
        # Ties are neutral: the pill never takes the winning style.
        pill = re.search(r'<span class="pill (\w+)"><i></i>' + cell["verdict"], hero).group(1)
        assert pill == {"ahead": "ok", "behind": "bad"}.get(cell["verdict"], "idle"), tile_id
        # Each figure cites the interval method of its own problem type.
        other = raw["report"]["intervals_method"]["cluster_sign_one" if tile_id.startswith("squad") else "cluster_squad_fill"]
        if tile_id.startswith("squad"):
            assert escape(raw["report"]["intervals_method"]["cluster_squad_fill"]) in t and escape(other) not in t, tile_id
        else:
            assert escape(raw["panel"]["comparison"]["method"]) in t and escape(other) not in t, tile_id
        # Every figure carries a source naming the report, its data version and the headline windows.
        assert "reports/backtest.json" in t and raw["data_version"] in t and "1 July 2020 to 2023" in t


def test_backtest_verdicts_come_from_the_report_not_the_template(tmp_path):
    """A synthetic report whose verdict words disagree with their intervals renders them unchanged."""
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    comp = raw["panel"]["comparison"]
    comp["agent_vs_actual"]["growth"]["verdict"] = "tie"  # interval excludes zero, report says tie
    comp["agent_vs_youngest"]["growth"].update(lo=0.02, hi=0.3, verdict="behind")
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(raw))
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    assert _hero_verdict(_tile(html, "sign_one-actual")) == "tie"
    assert '<span class="pill idle"><i></i>tie' in _tile(html, "sign_one-actual").split("</tr>", 1)[0]
    assert _hero_verdict(_tile(html, "sign_one-youngest")) == "behind"
    # The row states the interval as printed, so it never contradicts the numbers on screen.
    assert "the interval excludes zero" in _tile(html, "sign_one-actual").split("</tr>", 1)[0]


def test_backtest_without_comparison_still_renders(tmp_path):
    """An older report with no comparison or headline block drops the band, not the page."""
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    raw["panel"].pop("comparison")
    raw.pop("headline")
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(raw))
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200 and "No backtest report yet" not in r.text
    assert 'class="verdicts"' not in r.text
    assert f"{100 * raw['panel']['coverage_80']:.1f}%" in r.text


def test_backtest_missing_report_is_empty_state(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=tmp_path / "none.json", warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200 and "uv run tda backtest" in r.text


def _report_dir(tmp_path, sweep: dict | None):
    d = tmp_path / "reports"
    d.mkdir()
    (d / "backtest.json").write_text(REPORT.read_text(encoding="utf-8"))
    if sweep is not None:
        (d / "sweep.json").write_text(json.dumps(sweep))
    return d / "backtest.json"


SWEEP = {
    "generated": "2026-11-25T10:00:00", "data_version": "dv-test", "tune_years": [2018, 2019], "holdout_years": [2020, 2021, 2022, 2023],
    "weights": {"default": {"lam": 1.0, "kappa": 0.5}, "chosen": {"lam": 0.5, "kappa": 0.5}, "rule": "best tune-years beat rate",
                "grid": [{"lam": lam, "kappa": k, "tune_beat": 0.70 + 0.01 * i, "tune_n": 400, "holdout_beat": 0.80, "holdout_n": 900,
                          "tune_left": 30 + i, "holdout_left": 70}
                         for i, (lam, k) in enumerate((lam, k) for lam in (0.0, 0.5, 1.0, 2.0) for k in (0.0, 0.5, 1.0))]},
    "min_minutes": {"default": 900, "chosen": 900, "rule": "best tune-years beat rate",
                    "grid": [{"value": v, "tune_beat": 0.7, "tune_n": 400, "pool_size_mean": 60} for v in (450, 900, 1350, 1800)]},
    "horizon_months": {"default": 24, "role": "robustness: the success definition, not tuned",
                       "grid": [{"value": v, "agent_beat": 0.8, "actual_beat": 0.7, "n": 900} for v in (12, 24, 36)]},
}  # fmt: skip


def test_backtest_why_these_numbers_reads_the_sweep_when_present(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, SWEEP), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert table.count("Backed by test") == 4 and "Sweep next" not in table  # 80% range, minutes, months, weights
    assert "450, 900, 1,350, 1,800" in table and "12, 24, 36 months" in table and "&ldquo;best tune-years beat rate&rdquo;" in table
    assert "&lambda; 0.5, &kappa; 0.5" in table and "2018 and 2019" in table
    grid = html.split('class="sweep"', 1)[1].split("</div>", 1)[0]
    assert grid.count('class="c run') == 12 and "chosen" in grid and "70.0%" in grid
    assert "30 picks left the covered leagues" in grid and "70 left" in grid  # tune_left and holdout_left in the tooltip
    assert "reports/sweep.json" in html


def test_backtest_why_these_numbers_says_sweep_next_when_absent(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, None), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert table.count("Sweep next") == 3 and table.count("Backed by test") == 1  # only the 80% range is tested
    assert "Convention" in table and "1,000 resamples" in table
    grid = html.split('class="sweep"', 1)[1].split("</div>", 1)[0]
    assert "not run yet" in grid and 'class="c run' not in grid


def test_backtest_bars_and_honest_read_come_from_the_report(env):
    html = env["client"].get("/backtest").text
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    so = raw["headline"]["sign_one"]
    bars = html.split('id="bars"', 1)[1].split("</section>", 1)[0]
    for k in ("agent", "youngest", "actual", "random", "most_minutes", "max_mv"):
        assert f"{100 * so[k]['beat_rate']:.1f}%" in bars, k
    assert 'class="bar-row agent"' in bars and 'class="bar-row club"' in bars
    yv = raw["panel"]["comparison"]["agent_vs_youngest"]["beat_rate"]["verdict"]
    if yv == "tie":
        assert "tied with &#34;sign the youngest player you can afford&#34;" in bars or 'tied with "sign the youngest' in bars


# ---------------------------------------------------------------- fix round: unreadable reports never 500


@pytest.mark.parametrize("sweep", [
    "{not json",
    {"weights": {"default": 1.0, "grid": []}},
    {"weights": {"default": 1.0, "chosen": {"lam": 1.0, "kappa": 0.5}, "grid": [{"lam": 1.0, "kappa": 0.5, "tune_beat": 0.8}]}},
    {"weights": {"chosen": [1.0, 0.5], "grid": [{"lam": 1.0, "kappa": 0.5, "tune_beat": 0.8}]}},
    {"weights": {"chosen": {"lam": 1.0, "kappa": 0.5}}},
    {"weights": {"chosen": {"lam": 1.0, "kappa": 0.5}, "grid": [{"lam": 1.0, "kappa": 0.5}]}, "min_minutes": {"grid": "x"}},
    {"weights": {"chosen": {"lam": 1.0, "kappa": 0.5}, "grid": [{"lam": 1.0, "kappa": 0.5}]}, "tune_years": "2018"},
    [1, 2],
], ids=["garbage", "default-number", "default-number-full", "chosen-list", "no-grid", "bad-block", "bad-years", "list"])
def test_malformed_sweep_falls_back_to_sweep_next_with_a_note(tmp_path, sweep):
    path = _report_dir(tmp_path, None)
    (path.parent / "sweep.json").write_text(sweep if isinstance(sweep, str) else json.dumps(sweep))
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200
    table = r.text.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert table.count("Sweep next") == 3
    assert "reports/sweep.json is there but could not be read" in r.text


def test_absent_sweep_has_no_unreadable_note_and_cites_the_code_constants(tmp_path):
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, None), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    assert "could not be read" not in html
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert "900 minutes" in table and "Source: backend/agent/spec.py, Constraints.min_prev_minutes default" in table
    assert "24 months" in table and "Source: backend/agent/rigor.py, GROWTH_HORIZON_MONTHS" in table
    assert "&lambda; 0.5, &kappa; 0.0" in table and "Source: backend/agent/spec.py, Weights defaults" in table
    # the not-yet-run grid outlines the cell the code uses today
    assert 'class="c cur" aria-label="λ 0.5, κ 0, not run yet"' in html


@pytest.mark.parametrize("body", ["{half a report", json.dumps({"panel": [1]}), json.dumps({"panel": {"windows": [{}]}})],
                         ids=["garbage", "panel-list", "missing-keys"])
def test_unreadable_backtest_report_never_500(tmp_path, body):
    path = tmp_path / "backtest.json"
    path.write_text(body)
    app = create_app(tmp_path / "app.db", backtest_path=path, warm=False, scheduler=False)
    with client_for(app) as client:
        r = client.get("/backtest")
    assert r.status_code == 200 and "The backtest report could not be read" in r.text


@pytest.mark.parametrize("adopted, shown, note", [
    (None, "&lambda; 0.5, &kappa; 0.5", False),  # an older file: the chosen cell stands in
    ({"lam": 0.5, "kappa": 0.5}, "&lambda; 0.5, &kappa; 0.5", False),
    ({"lam": 1.0, "kappa": 0.5}, "&lambda; 1.0, &kappa; 0.5", True),  # chosen but not adopted: say so
])
def test_weights_row_shows_the_setting_in_use(tmp_path, adopted, shown, note):
    sweep = json.loads(json.dumps(SWEEP))
    if adopted is not None:
        sweep["weights"]["adopted"] = adopted
    app = create_app(tmp_path / "app.db", backtest_path=_report_dir(tmp_path, sweep), warm=False, scheduler=False)
    with client_for(app) as client:
        html = client.get("/backtest").text
    table = html.split("Why these numbers", 1)[1].split("</table>", 1)[0]
    assert shown in table
    assert ("not adopted" in table) is note
