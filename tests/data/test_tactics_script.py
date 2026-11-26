"""scripts/tactical_test.py on synthetic outcomes: window refusal, dry-run labels, the evaluation and the rule."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.data.tactics.features import TAC_FEATURES
from backend.models.value import CATEGORICAL_FEATURES, FIT_FEATURES, category_lists
from scripts import tactical_test as tt


@pytest.mark.parametrize("years", [[2020], [2018, 2021], [2023], [], [2018], [2019]])
def test_other_windows_are_refused(years):
    with pytest.raises(SystemExit):
        tt.check_years(years)


def test_tune_windows_are_allowed():
    assert tt.check_years([2019, 2018, 2018]) == [2018, 2019]


def test_main_refuses_a_later_window_before_reading_data(monkeypatch):
    monkeypatch.setattr(tt, "open_duck", lambda: (_ for _ in ()).throw(AssertionError("data was opened")))
    with pytest.raises(SystemExit):
        tt.main(["--years", "2020"])


def test_dry_run_cannot_write_the_report():
    with pytest.raises(SystemExit):
        tt.main(["--dry-run"])
    with pytest.raises(SystemExit):
        tt.main(["--dry-run", "--out", str(tt.REPORT)])
    with pytest.raises(SystemExit):
        tt.main(["--coverage-only"])


def test_single_run_discipline(tmp_path, monkeypatch):
    """Review I6: one real run to reports/tactical.json; a later one is post hoc, in its own file."""
    report = tmp_path / "tactical.json"
    monkeypatch.setattr(tt, "REPORT", report)
    assert tt.output_path("test", None, None) == report
    with pytest.raises(SystemExit):
        tt.output_path("test", str(tmp_path / "elsewhere.json"), None)  # no --out in test mode
    report.write_text("{}")
    with pytest.raises(SystemExit):
        tt.output_path("test", None, None)  # the first result exists
    from datetime import UTC, datetime
    p = tt.output_path("test", None, "a definition changed", now=datetime(2026, 12, 1, 9, 30, tzinfo=UTC))
    assert p == tmp_path / "tactical-post-hoc-20261201T093000Z.json" and p != report
    with pytest.raises(SystemExit):
        tt.output_path("dry-run", None, "reason")  # post hoc is for the test only
    assert tt.output_path("coverage-only", str(tmp_path / "x" / "cov.json"), None) == tmp_path / "x" / "cov.json"
    with pytest.raises(SystemExit):
        tt.output_path("coverage-only", str(tmp_path / "tactical-mine.json"), None)


def test_main_refuses_a_second_run_before_reading_data(tmp_path, monkeypatch):
    report = tmp_path / "tactical.json"
    report.write_text("{}")
    monkeypatch.setattr(tt, "REPORT", report)
    monkeypatch.setattr(tt, "open_duck", lambda: (_ for _ in ()).throw(AssertionError("data was opened")))
    with pytest.raises(SystemExit):
        tt.main([])


def test_post_hoc_is_refused_before_a_first_result_exists(tmp_path, monkeypatch):
    """Review r1 N2: --post-hoc only once reports/tactical.json holds the pre-registered result."""
    report = tmp_path / "tactical.json"
    monkeypatch.setattr(tt, "REPORT", report)
    with pytest.raises(SystemExit, match="Run without --post-hoc"):
        tt.output_path("test", None, "rerun after frame fix")
    monkeypatch.setattr(tt, "open_duck", lambda: (_ for _ in ()).throw(AssertionError("data was opened")))
    with pytest.raises(SystemExit, match="Run without --post-hoc"):
        tt.main(["--post-hoc", "rerun after frame fix"])
    report.write_text("{}")
    assert tt.output_path("test", None, "rerun after frame fix").name.startswith("tactical-post-hoc-")


def test_out_check_ignores_case(tmp_path, monkeypatch):
    """Review r1 m4: on a case-insensitive disk reports/Tactical.json is reports/tactical.json."""
    monkeypatch.setattr(tt, "REPORT", tmp_path / "tactical.json")
    with pytest.raises(SystemExit):
        tt.output_path("dry-run", str(tmp_path / "Tactical.json"), None)


def _stub_run(monkeypatch, tmp_path, events):
    """main() with the data, coverage and fits stubbed; records log lines and the report state at each."""
    report = tmp_path / "tactical.json"
    monkeypatch.setattr(tt, "REPORT", report)
    monkeypatch.setattr(tt, "open_duck", lambda: None)
    monkeypatch.setattr(tt, "data_version_of", lambda con: "v")
    monkeypatch.setattr(tt, "coverage", lambda con, years: {})
    monkeypatch.setattr(tt, "features_json_base", lambda: {})
    monkeypatch.setattr(tt, "git_head", lambda: "abc")
    row = dict(year=2018, arm=tt.DECIDING, rows=10, n=5, log_loss=0.61, delta_log_loss=-0.01, ll_lo=-0.02,
               ll_hi=0.0, delta_brier=-0.001, auc=0.6, delta_log_loss_vs_constant=-0.01)  # fmt: skip
    monkeypatch.setattr(tt, "run_test", lambda con, years, dry, check=None: ([row], {}))
    monkeypatch.setattr(tt, "log", lambda msg: events.append((str(msg), report.exists())))
    return report


def test_the_record_is_written_before_any_result_is_shown(tmp_path, monkeypatch):
    """Review r1 N1: the report exists before the table and the decision are printed."""
    events: list = []
    report = _stub_run(monkeypatch, tmp_path, events)
    assert tt.main([]) == 0
    shown = [exists for msg, exists in events if "0.6100" in msg or "adopted" in msg]
    assert shown and all(shown)
    assert '"results"' in report.read_text(encoding="utf-8")


def test_the_record_is_created_exclusively(tmp_path, monkeypatch):
    """Review r1 N1: a report that appears during the run (a second run racing) is not overwritten, and no
    result is shown."""
    events: list = []
    report = _stub_run(monkeypatch, tmp_path, events)

    def racing_run(con, years, dry, check=None):
        report.write_text("{}")
        return [dict(year=2018, arm=tt.DECIDING, rows=10, n=5, log_loss=0.61)], {}

    monkeypatch.setattr(tt, "run_test", racing_run)
    with pytest.raises(FileExistsError):
        tt.main([])
    assert report.read_text(encoding="utf-8") == "{}"
    assert not any("0.6100" in msg or "adopted" in msg for msg, _ in events)


def test_frame_check_stops_on_a_mismatch():
    ref = {"2018": dict(n=366, log_loss=0.6317328002924578)}
    assert tt.frame_check(2018, 366, 0.6317328002924578, False, ref)["compared"] == "n and log loss"
    with pytest.raises(SystemExit):
        tt.frame_check(2018, 366, 0.6317328102924578, False, ref)  # 1e-8 off
    with pytest.raises(SystemExit):
        tt.frame_check(2018, 365, 0.5, True, ref)  # random labels: n only, and n differs
    assert tt.frame_check(2018, 366, 0.9, True, ref)["compared"] == "n only (random labels)"
    with pytest.raises(SystemExit):
        tt.frame_check(2019, 399, 0.6, False, ref)  # no reference row


def test_arms_follow_the_addendum():
    a = tt.ARMS
    assert a[tt.DECIDING] == ["tac_system_familiarity", "tac_role_familiarity", "tac_manager_continuity",
                              "rel_club_mv", "club_ppg", "club_euro_games"]  # fmt: skip
    assert a[tt.CLUB] == ["rel_club_mv", "club_ppg", "club_euro_games"] and tt.INCREMENTS == {tt.DECIDING: tt.CLUB}
    assert not any("club_family_share" in c or "same_family" in c for cols in a.values() for c in cols)
    assert a["base + incumbent_minutes_share (information)"] == ["incumbent_minutes_share"]


def test_random_labels_keep_the_missing_mask_and_ignore_the_real_ones():
    df = pd.DataFrame({"y_fit": [1.0, np.nan, 0.0, 1.0, np.nan] * 40})
    a = tt.randomise_labels(df, 1)
    b = tt.randomise_labels(df.assign(y_fit=1.0 - df["y_fit"]), 1)
    assert a["y_fit"].isna().equals(df["y_fit"].isna())
    assert a["y_fit"].equals(b["y_fit"])  # the draw does not depend on the real labels
    assert set(a["y_fit"].dropna()) == {0.0, 1.0}


def _frame(n: int, seed: int, signal: bool) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({c: rng.normal(size=n) for c in FIT_FEATURES if c not in CATEGORICAL_FEATURES})
    for c in CATEGORICAL_FEATURES:
        df[c] = rng.choice(["a", "b"], n)
    df["age"] = rng.uniform(18, 34, n)
    df["mv_eur"] = rng.uniform(1e5, 1e7, n)
    df["club_strength"] = rng.uniform(1e6, 1e8, n)
    df["league_strength"] = rng.uniform(1e6, 1e8, n)
    df["club_id"] = rng.integers(1, 40, n)
    for c in [*TAC_FEATURES, *tt.CLUB_CONTEXT, "incumbent_minutes_share"]:
        df[c] = rng.uniform(0, 1, n)
    df.loc[rng.random(n) < 0.3, TAC_FEATURES] = np.nan  # missing parts stay missing
    z = 8.0 * (df["tac_system_familiarity"].fillna(0.5) - 0.5) if signal else 0.0
    df["y_fit"] = (rng.random(n) < 1 / (1 + np.exp(-z))).astype(float)
    df["moved"] = rng.random(n) < 0.4
    df["next_club_id"] = rng.integers(1, 60, n).astype(float)
    return df


def test_evaluate_rows_and_rule_on_synthetic_outcomes(monkeypatch):
    monkeypatch.setattr(tt, "B", 50)
    monkeypatch.setattr("scripts.feature_selection.B", 50)
    train, test = _frame(2000, 0, True), _frame(1000, 1, True)
    cats = category_lists(train)
    arms = {k: tt.ARMS[k] for k in ("base", tt.CLUB, tt.DECIDING)}
    rows = tt.evaluate(train, test, cats, 2018, arms) + tt.evaluate(train, _frame(1000, 2, True), cats, 2019, arms)
    mv = {(r["year"], r["arm"]): r for r in rows if r["rows"] == "movers"}
    # the synthetic label depends on system familiarity, so the tactical arm must help on these rows
    for y in (2018, 2019):
        r = mv[(y, tt.DECIDING)]
        assert r["delta_log_loss"] < 0 and r["ll_hi"] < 0 and r["auc"] > mv[(y, "base")]["auc"]
        assert {"br_lo", "br_hi", "vs_constant_lo", "vs_constant_hi"} <= set(r)
        inc = r["increment"]  # over base + club context, which does not see the signal
        assert inc["reference"] == tt.CLUB and inc["delta_log_loss"] < 0 and inc["ll_hi"] < 0
        assert mv[(y, tt.CONSTANT)]["delta_log_loss_vs_constant"] == pytest.approx(0.0)
        assert (y, tt.HINDSIGHT) in mv
    d = tt.decision(rows, [2018, 2019])
    assert d["rule"] == "pass on point estimates" and d["adopted"] is True


def test_rule_fails_without_signal(monkeypatch):
    monkeypatch.setattr(tt, "B", 50)
    rows = []
    for y in (2018, 2019):
        r = dict(year=y, arm=tt.DECIDING, rows="movers", delta_log_loss=0.001 if y == 2018 else -0.002,
                 ll_lo=-0.01, ll_hi=0.01)  # fmt: skip
        rows.append(r)
    assert tt.decision(rows, [2018, 2019]) == dict(
        rule="fail", adopted=False, movers_interval={"2018": "includes zero", "2019": "includes zero"},
        increment_over_club_context={"2018": None, "2019": None},
        reason="not adopted: movers' log loss does not fall in both years")
    # passing point estimates with an interval that includes zero is not adopted
    rows[0]["delta_log_loss"] = -0.001
    d = tt.decision(rows, [2018, 2019])
    assert d["rule"] == "pass on point estimates" and d["adopted"] is False
    assert tt.decision(rows[:1], [2018])["adopted"] is False


def test_a_base_mismatch_stops_before_any_other_arm_is_fitted(monkeypatch):
    fitted = []

    class Counting(tt.CalibratedHGB):
        def fit(self, X, y):
            fitted.append(X.shape[1])
            return super().fit(X, y)

    monkeypatch.setattr(tt, "CalibratedHGB", Counting)
    train, test = _frame(400, 0, False), _frame(200, 1, False)
    cats = category_lists(train)

    def check(year, n, ll):
        tt.frame_check(year, n, ll, False, {"2018": dict(n=n + 1, log_loss=ll)})

    with pytest.raises(SystemExit):
        tt.evaluate(train, test, cats, 2018, tt.ARMS, check=check)
    assert len(fitted) == 1  # the base arm only
