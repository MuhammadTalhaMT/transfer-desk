"""Fairer metrics: value created per budget euro, growth above the age curve, the age_curve baseline, pick reuse.

Small synthetic frames with hand-computed expected values; no snapshot reads.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import baselines as bl
from backend.backtest import report as rp
from backend.backtest import stats as st

Y = date(2021, 7, 1)


# ---------------------------------------------------------------- age curve table


def _cohort(rows: list[tuple]) -> pd.DataFrame:
    """rows: (cohort as_of, sub_position, age, y_growth, mv_24m_date)."""
    df = pd.DataFrame(rows, columns=["as_of", "sub_position", "age", "y_growth", "mv_24m_date"])
    df["as_of"] = pd.to_datetime(df["as_of"])
    df["mv_24m_date"] = pd.to_datetime(df["mv_24m_date"])
    return df


BASE_ROWS = [
    # Defender, age 20: growths 0.1, 0.3, 0.5 -> median 0.3 (n 3); Left-Back pools with Centre-Back
    ("2017-07-01", "Left-Back", 20.2, 0.1, "2019-06-20"),
    ("2017-07-01", "Centre-Back", 20.9, 0.3, "2019-06-20"),
    ("2018-07-01", "Centre-Back", 20.5, 0.5, "2020-06-20"),
    # Defender, age 21: 0.0, 0.2 -> median 0.1 (n 2)
    ("2017-07-01", "Centre-Back", 21.0, 0.0, "2019-06-20"),
    ("2018-07-01", "Centre-Back", 21.99, 0.2, "2020-06-20"),
    # Goalkeeper, age 20: one row (thin), so it falls back to the age-20 median over every position
    ("2018-07-01", "Goalkeeper", 20.1, -0.4, "2020-06-20"),
    # a left player (no growth) is not a growth row
    ("2018-07-01", "Centre-Back", 20.3, np.nan, pd.NaT),
]


def test_age_curve_table_medians_and_fallback():
    t = bl.age_curve_table(_cohort(BASE_ROWS), Y, min_n=2).set_index(["position_group", "age_years"])
    assert sorted(t.index.get_level_values(0).unique()) == ["Defender", "Goalkeeper"]
    assert t.loc[("Defender", 20), "age_curve"] == pytest.approx(0.3)
    assert t.loc[("Defender", 20), "n"] == 3
    assert t.loc[("Defender", 20), "basis"] == "position"
    assert t.loc[("Defender", 21), "age_curve"] == pytest.approx(0.1)
    # thin cell (n 1 < 2): the age-20 median over every position, 0.1 0.3 0.5 -0.4 -> (0.1 + 0.3) / 2
    assert t.loc[("Goalkeeper", 20), "age_curve"] == pytest.approx(0.2)
    assert t.loc[("Goalkeeper", 20), "basis"] == "age"
    # Goalkeeper 21 has no rows; the age-21 median over every position has n 2
    assert t.loc[("Goalkeeper", 21), "age_curve"] == pytest.approx(0.1)
    # with min_n 4 every position cell is thin; age 20 has 4 rows, age 21 only 2 -> NaN
    t4 = bl.age_curve_table(_cohort(BASE_ROWS), Y, min_n=4).set_index(["position_group", "age_years"])
    assert t4.loc[("Defender", 20), "age_curve"] == pytest.approx(0.2)
    assert np.isnan(t4.loc[("Defender", 21), "age_curve"])
    assert t4.loc[("Defender", 21), "basis"] is None


def test_position_group_covers_every_sub_position():
    subs = {"Attacking Midfield", "Central Midfield", "Centre-Back", "Centre-Forward", "Defensive Midfield", "Goalkeeper", "Left Midfield",
            "Left Winger", "Left-Back", "Right Midfield", "Right Winger", "Right-Back", "Second Striker"}
    assert set(bl.POSITION_GROUP) == subs
    assert set(bl.POSITION_GROUP.values()) == {"Goalkeeper", "Defender", "Midfield", "Attack"}


def test_age_curve_is_the_median_not_the_mean():
    """ln growth is right-skewed: one breakout must not move the cell value (median 0.1, mean 0.7)."""
    rows = [("2018-07-01", "Centre-Forward", 18.5, g, "2020-06-20") for g in (0.0, 0.1, 2.0)]
    t = bl.age_curve_table(_cohort(rows), Y, min_n=3).set_index(["position_group", "age_years"])
    assert t.loc[("Attack", 18), "age_curve"] == pytest.approx(0.1)


def test_age_curve_table_uses_no_outcome_dated_on_or_after_as_of():
    """The medians for as_of Y read only outcomes dated strictly before Y, from cohorts dated before Y."""
    clean = bl.age_curve_table(_cohort(BASE_ROWS), Y, min_n=2)
    leaky = BASE_ROWS + [
        ("2019-07-01", "Centre-Back", 20.4, 9.0, Y.isoformat()),  # outcome dated exactly on as_of
        ("2019-07-01", "Centre-Back", 20.4, 9.0, "2021-09-01"),  # outcome after as_of (the window's own horizon)
        ("2021-07-01", "Centre-Back", 21.4, 9.0, "2020-01-01"),  # cohort dated on as_of
        ("2022-07-01", "Goalkeeper", 20.4, 9.0, "2021-01-01"),  # cohort after as_of
    ]
    t = bl.age_curve_table(_cohort(leaky), Y, min_n=2)
    pd.testing.assert_frame_equal(t, clean)
    assert pd.Timestamp(t.attrs["outcome_max_date"]) < pd.Timestamp(Y)
    assert t.attrs["rows"] == 6


def test_with_age_curve_floors_age_and_looks_up_the_cell():
    table = bl.age_curve_table(_cohort(BASE_ROWS), Y, min_n=2)
    scored = pd.DataFrame({"player_id": [1, 2, 3, 4], "sub_position": ["Right-Back", "Centre-Back", "Goalkeeper", "Centre-Back"],
                           "age": [20.99, 21.0, 20.5, np.nan]})
    out = bl.with_age_curve(scored, table)
    assert out["age_curve"].tolist()[:3] == pytest.approx([0.3, 0.1, 0.2])
    assert np.isnan(out["age_curve"].iloc[3])
    assert out["age_curve_basis"].tolist() == ["position", "position", "age", "none"]
    assert bl.age_curve_basis_counts(out) == {"position": 2, "age": 1, "none": 1}
    assert list(out["player_id"]) == [1, 2, 3, 4]



def test_age_curve_table_keeps_the_age_level_row_count():
    t = bl.age_curve_table(_cohort(BASE_ROWS), Y, min_n=2).set_index(["position_group", "age_years"])
    assert t.loc[("Goalkeeper", 20), "age_n"] == 4 and t.loc[("Defender", 21), "age_n"] == 2


def test_age_curve_summary_young_ages():
    """Per age: groups with a value, how many use their own cell, the value range and the training rows behind it
    (the cell's rows on its own cell, the age's rows over every position on the fallback)."""
    t = bl.age_curve_table(_cohort(BASE_ROWS), Y, min_n=2)
    s = bl.age_curve_summary(t, ages=(20, 21, 22))
    assert s["outcome_max_date"] == "2020-06-20" and s["rows"] == 6 and s["min_n"] == 2
    # age 20: Defender own cell (0.3, 3 rows), Goalkeeper on the fallback (0.2, 4 rows)
    assert s["ages"]["20"] == {"groups": 2, "own_cells": 1, "value_min": pytest.approx(0.2), "value_max": pytest.approx(0.3),
                               "rows_min": 3, "rows_max": 4}
    assert s["ages"]["21"] == {"groups": 2, "own_cells": 1, "value_min": pytest.approx(0.1), "value_max": pytest.approx(0.1),
                               "rows_min": 2, "rows_max": 2}
    assert s["ages"]["22"] == {"groups": 0, "own_cells": 0, "value_min": None, "value_max": None, "rows_min": 0, "rows_max": 0}
    assert bl.YOUNG_AGES == (18, 19) and set(bl.age_curve_summary(t)["ages"]) == {"18", "19"}


def test_young_pool_residuals():
    """Mean of (realised log growth - curve value) over the window's valued pool players at each young age."""
    scored = pd.DataFrame({"player_id": [1, 2, 3, 4, 5, 6], "age": [18.2, 18.9, 18.5, 19.4, 19.0, 20.0],
                           "age_curve": [0.5, 0.5, 0.5, np.nan, 0.2, 0.1]})
    out = pd.DataFrame({"log_growth": [0.1, -0.2, np.nan, 0.3, 0.6, 0.0], "left": [False, False, True, False, False, False]},
                       index=pd.Index([1, 2, 3, 4, 5, 6], name="player_id"))
    r = bl.young_pool_residuals(scored, out, ages=(18, 19, 21))
    # 18: players 1 (0.1 - 0.5) and 2 (-0.2 - 0.5); 3 left. 19: player 5 (0.6 - 0.2); 4 has no curve value
    assert r["18"] == {"n": 2, "mean_residual": pytest.approx(-0.55)}
    assert r["19"] == {"n": 1, "mean_residual": pytest.approx(0.4)}
    assert r["21"] == {"n": 0, "mean_residual": None}


# ---------------------------------------------------------------- age_curve baseline


def _aff():
    return pd.DataFrame(
        {
            "player_id": [10, 11, 12, 13, 14],
            "sub_position": ["Centre-Back"] * 5,
            "age": [19.0, 20.5, 20.1, 20.7, 18.0],
            "mv_eur": [5.0, 3.0, 2.0, 2.0, 9.0],
            "prev_minutes": [900, 1000, 1100, 1200, 950],
            "price_eur": [5.0, 3.0, 2.0, 2.0, 9.0],
            "age_curve": [0.2, 0.4, 0.4, 0.4, np.nan],
        }
    )


def test_age_curve_pick_highest_median_then_lower_price_then_player_id():
    aff = _aff()
    # 11, 12, 13 share the top median 0.4; 12 and 13 share the lower price 2.0; 12 has the lower id
    assert bl.pick(aff, "age_curve") == 12
    assert bl.pick(aff, "age_curve", taken={12}) == 13
    assert bl.pick(aff, "age_curve", taken={12, 13}) == 11
    # 14 has no curve value (thin cell) and is never picked
    assert bl.pick(aff, "age_curve", taken={10, 11, 12, 13}) is None


def test_existing_rules_unchanged():
    aff = _aff()
    assert bl.pick(aff, "youngest") == 14
    assert bl.pick(aff, "max_mv") == 14
    assert bl.pick(aff, "most_minutes") == 13
    # equal mv: the lower player_id, not the price
    assert bl.pick(aff, "max_mv", taken={14, 10, 11}) == 12


def test_age_curve_is_a_deterministic_baseline_and_fills_squads():
    assert "age_curve" in bl.DETERMINISTIC and "age_curve" in bl.BASELINES
    scored = _aff().assign(club_id=1)
    # budget 6 for two Centre-Back slots: 12 (2.0), then 13 (2.0) leaves 2.0
    assert bl.fill_shared(scored, ["Centre-Back", "Centre-Back"], 6.0, set(), "age_curve") == [12, 13]


def test_attach_age_curve_per_strategy():
    scored = _aff()
    cases = pd.DataFrame({"player_id": [12, 99], "agent_id": [10, np.nan], "youngest_id": [14, 11], "max_mv_id": [14, 14],
                          "most_minutes_id": [13, 13], "age_curve_id": [12, 12]})
    out = bl.attach_age_curve(cases, scored)
    assert out["agent_age_curve"].iloc[0] == pytest.approx(0.2) and np.isnan(out["agent_age_curve"].iloc[1])
    # the real signing 99 is outside the pool: no age, no curve value
    assert out["actual_signing_age_curve"].iloc[0] == pytest.approx(0.4) and np.isnan(out["actual_signing_age_curve"].iloc[1])
    assert out["youngest_age_curve"].iloc[1] == pytest.approx(0.4)
    assert out["age_curve_age_curve"].tolist() == pytest.approx([0.4, 0.4])


# ---------------------------------------------------------------- value created per budget euro


def _cases() -> pd.DataFrame:
    """Four solved questions in three (window, buying club) clusters, agent and youngest only."""
    return pd.DataFrame(
        {
            "as_of": ["2021-07-01", "2021-07-01", "2022-07-01", "2021-07-01"],
            "to_club_id": [1, 2, 1, 1],
            "budget_eur": [10.0, 5.0, 20.0, 5.0],
            "status": ["optimal"] * 4,
            "player_id": [100, 101, 102, 103],
            "agent_id": [7.0, 7.0, 9.0, 8.0],
            "agent_price_eur": [8.0, 5.0, 10.0, 4.0],
            "agent_value_created": [4.0, np.nan, 10.0, -1.0],
            "agent_left": [False, True, False, False],
            "agent_log_growth": [0.5, np.nan, 0.2, -0.1],
            "agent_age_curve": [0.3, 0.4, 0.5, np.nan],
            "youngest_id": [20.0, 21.0, np.nan, 22.0],
            "youngest_price_eur": [2.0, 1.0, np.nan, 1.0],
            "youngest_value_created": [np.nan, 3.0, np.nan, 0.5],
            "youngest_left": [True, False, None, False],
            "youngest_log_growth": [np.nan, 0.4, np.nan, 0.1],
            "youngest_age_curve": [0.6, 0.1, np.nan, 0.2],
        }
    )


def test_value_created_with_leavers_at_zero():
    df = _cases()
    # agent: 4, leaver -5, 10, -1; youngest: leaver -2, 3, no pick 0, 0.5
    assert rp.value_created_ll(df, "agent").tolist() == pytest.approx([4.0, -5.0, 10.0, -1.0])
    assert rp.value_created_ll(df, "youngest").tolist() == pytest.approx([-2.0, 3.0, 0.0, 0.5])


def test_value_per_budget_point_estimates():
    v = rp.value_per_budget(_cases(), resamples=200, seed=0)
    assert v["n"] == 4 and v["clusters_club"] == 3
    assert v["strategies"]["agent"]["value"] == pytest.approx(8 / 40)
    assert v["strategies"]["youngest"]["value"] == pytest.approx(1.5 / 40)
    assert v["diff"]["youngest"]["value"] == pytest.approx(6.5 / 40)
    assert v["club"]["diff"]["youngest"]["value"] == pytest.approx(6.5 / 40)
    assert set(v["strategies"]) == {"agent", "youngest"}  # strategies without columns are skipped


def test_value_per_budget_main_interval_uses_the_report_linked_pick_groups():
    df = _cases()
    v = rp.value_per_budget(df, resamples=200, seed=0)
    rs = st.ClusterResampler(df, 200, 0)
    a, y, b = rp.value_created_ll(df, "agent"), rp.value_created_ll(df, "youngest"), df["budget_eur"].to_numpy()
    Ma = rs.M("agent")
    lo, hi = np.percentile((Ma @ a) / (Ma @ b), [2.5, 97.5])
    assert v["strategies"]["agent"]["lo"] == pytest.approx(lo) and v["strategies"]["agent"]["hi"] == pytest.approx(hi)
    ML = rs.M(("pair", "youngest"))
    dlo, dhi = np.percentile((ML @ (a - y)) / (ML @ b), [2.5, 97.5])
    d = v["diff"]["youngest"]
    assert d["lo"] == pytest.approx(dlo) and d["hi"] == pytest.approx(dhi) and d["verdict"] == st.verdict(dlo, dhi)
    # agent 7 answers rows 0 and 1; youngest picks and real signings are all distinct: groups {0, 1}, {2}, {3}
    assert d["groups"] == 3
    assert rp.value_per_budget(df, resamples=200, seed=0) == v


def test_value_per_budget_club_interval_resamples_window_club():
    df = _cases()
    v = rp.value_per_budget(df, resamples=200, seed=0)
    labels = pd.factorize(pd.Series(list(zip(df["as_of"], df["to_club_id"]))))[0]
    assert labels.tolist() == [0, 1, 2, 0]
    M = st._multiplicities(labels, 200, 0)
    a, y, b = rp.value_created_ll(df, "agent"), rp.value_created_ll(df, "youngest"), df["budget_eur"].to_numpy()
    lo, hi = np.percentile((M @ a) / (M @ b), [2.5, 97.5])
    c = v["club"]["strategies"]["agent"]
    assert c["lo"] == pytest.approx(lo) and c["hi"] == pytest.approx(hi)
    dlo, dhi = np.percentile((M @ (a - y)) / (M @ b), [2.5, 97.5])
    cd = v["club"]["diff"]["youngest"]
    assert cd["lo"] == pytest.approx(dlo) and cd["hi"] == pytest.approx(dhi) and cd["verdict"] == st.verdict(dlo, dhi)


def test_value_per_budget_single_cluster_interval_collapses():
    # one club, one window, one shared agent pick and one shared youngest pick: one group under both clusterings
    df = _cases().assign(as_of="2021-07-01", to_club_id=1, agent_id=7.0, youngest_id=20.0, player_id=100)
    v = rp.value_per_budget(df, resamples=100, seed=0)
    assert v["clusters_club"] == 1 and v["groups"]["agent"] == 1
    for s in (v["strategies"]["agent"], v["club"]["strategies"]["agent"]):
        assert s["lo"] == pytest.approx(s["value"]) and s["hi"] == pytest.approx(s["value"])


# ---------------------------------------------------------------- growth above the age curve


def test_growth_above_age_curve():
    g = rp.growth_above_age_curve(_cases(), resamples=200, seed=0)
    # agent: rows 0 (0.5 - 0.3) and 2 (0.2 - 0.5); row 1 left, row 3 has no curve value
    assert g["strategies"]["agent"]["value"] == pytest.approx(-0.05)
    assert g["strategies"]["agent"]["n"] == 2
    # youngest: rows 1 (0.4 - 0.1) and 3 (0.1 - 0.2)
    assert g["strategies"]["youngest"]["value"] == pytest.approx(0.1)
    assert g["diff"]["youngest"]["value"] == pytest.approx(-0.15)
    assert g["diff"]["youngest"]["verdict"] in {"ahead", "tie", "behind"}
    assert g["club"]["diff"]["youngest"]["value"] == pytest.approx(-0.15)


def test_growth_above_age_curve_missing_columns_is_empty():
    df = _cases().drop(columns=["agent_age_curve", "youngest_age_curve"])
    g = rp.growth_above_age_curve(df, resamples=50, seed=0)
    assert g["strategies"] == {} and g["diff"] == {}



def test_growth_above_age_curve_actual_signing_diff_is_paired():
    """Agent minus actual signing runs only on questions where both have a value; other baselines are unchanged."""
    df = _cases().assign(actual_log_growth=[0.0, 0.3, np.nan, 0.4], actual_age_curve=[0.1, 0.1, np.nan, np.nan],
                         actual_left=[False, False, True, False], actual_price_eur=[9.0, 4.0, 18.0, 5.0],
                         actual_value_created=[1.0, 2.0, np.nan, 0.0])
    df = df.rename(columns={c: c.replace("actual_", "actual_signing_") for c in df.columns if c.startswith("actual_")})
    g = rp.growth_above_age_curve(df, resamples=200, seed=0)
    # actual signing on its own: rows 0 (-0.1) and 1 (0.2) -> 0.05; agent on its own -0.05 (rows 0 and 2)
    assert g["strategies"]["actual_signing"]["value"] == pytest.approx(0.05)
    # paired rows: only row 0 has both (agent 0.2, actual -0.1): +0.3, not the unpaired -0.05 - 0.05 = -0.1
    d = g["diff"]["actual_signing"]
    assert d["value"] == pytest.approx(0.3) and d["paired_n"] == 1 and d["share"] == pytest.approx(0.25)
    assert g["club"]["diff"]["actual_signing"]["value"] == pytest.approx(0.3)
    assert g["club"]["diff"]["actual_signing"]["paired_n"] == 1
    assert d["lo"] == pytest.approx(0.3) and d["hi"] == pytest.approx(0.3)  # one paired row: every draw holds it or is empty
    assert g["diff"]["youngest"]["value"] == pytest.approx(-0.15) and "paired_n" not in g["diff"]["youngest"]


# ---------------------------------------------------------------- pick reuse


def test_pick_reuse_per_window_and_overall():
    df = pd.DataFrame({"as_of": ["2021-07-01"] * 4 + ["2022-07-01"] * 2, "agent_id": [7, 7, 9, 7, 7, 8]})
    r = rp.pick_reuse(df)
    assert r["windows"] == [
        {"as_of": "2021-07-01", "questions": 4, "distinct": 2, "max_reuse": 3},
        {"as_of": "2022-07-01", "questions": 2, "distinct": 2, "max_reuse": 1},
    ]
    assert r["overall"] == {"questions": 6, "distinct": 4, "distinct_players": 3, "max_reuse": 3, "max_reuse_player": 4}



def test_distinct_picks_per_strategy():
    df = pd.DataFrame({"as_of": ["2021-07-01"] * 3 + ["2022-07-01"] * 2, "agent_id": [7, 7, 9, 7, 8],
                       "youngest_id": [1.0, 1.0, 1.0, 1.0, np.nan], "max_mv_id": [3, 4, 5, 6, 7]})
    d = rp.distinct_picks(df)
    assert d["agent"] == {"questions": 5, "distinct": 4, "distinct_players": 3}
    assert d["youngest"] == {"questions": 4, "distinct": 2, "distinct_players": 1}
    assert d["max_mv"] == {"questions": 5, "distinct": 5, "distinct_players": 5}
    assert set(d) == {"agent", "youngest", "max_mv"}


# ---------------------------------------------------------------- ablation table


def _headline() -> dict:
    ci = lambda v, lo, hi: {"value": v, "lo": lo, "hi": hi}  # noqa: E731
    dv = lambda v, lo, hi, vd: {"value": v, "lo": lo, "hi": hi, "verdict": vd}  # noqa: E731
    return {
        "intervals": {
            "sign_one": {
                "valued": {
                    "n": 3346,
                    "strategies": {"agent": {"growth": ci(1.25, 0.9, 1.6), "beat_rate": ci(0.857, 0.8, 0.9), "left_share": ci(0.097, 0.07, 0.12)}},
                    "diff": {"youngest": {"growth": dv(0.25, -0.29, 0.78, "tie")}},
                }
            }
        },
        "fair": {
            "value_per_budget": {
                "strategies": {"agent": ci(0.734, 0.6, 0.9), "youngest": ci(0.343, 0.2, 0.5)},
                "diff": {"youngest": dv(0.391, 0.171, 0.621, "ahead")},
            },
            "above_age_curve": {
                "strategies": {"agent": ci(0.233, 0.1, 0.4) | {"n": 3000}},
                "diff": {"age_curve": dv(0.2, -0.1, 0.5, "tie")},
            },
            "pick_reuse": {"overall": {"questions": 3346, "distinct": 589, "distinct_players": 500, "max_reuse": 40, "max_reuse_player": 50}},
        },
    }


def test_ablation_table_renders_rows_and_na_for_missing_keys():
    text = rp.ablation_table([("R0 current", _headline()), ("R1 fees", {})])
    lines = text.splitlines()
    assert lines[0] == "| " + " | ".join(rp.ABLATION_HEADER) + " |"
    r0 = lines[2].strip("| ").split(" | ")
    assert r0 == [
        "R0 current", "3,346", "+125.0%", "tie, +25.0 pp (-29.0 to +78.0)", "85.7%", "9.7%",
        "0.734", "0.343", "ahead, +0.391 (+0.171 to +0.621)", "+0.233", "tie, +0.200 (-0.100 to +0.500)", "589", "40",
    ]
    r1 = lines[3].strip("| ").split(" | ")
    assert r1[0] == "R1 fees" and set(r1[1:]) == {"n/a"}
    assert "\u2014" not in text



def test_ablation_table_source_line():
    text = rp.ablation_table([("R0 current", _headline())], source="Source: snapshot x, windows as of 1 July 2020 to 2023.")
    assert text.endswith("\n\nSource: snapshot x, windows as of 1 July 2020 to 2023.")
    assert rp.ablation_table([("R0 current", _headline())]).count("Source:") == 0


# ---------------------------------------------------------------- report rendering, new and old window shapes


@pytest.fixture(scope="module")
def window():
    """One real 2021 window on a handful of signings (as tests/backtest/test_backtest.py runs it)."""
    from backend.backtest.run import run_window
    from backend.data.duck import open_duck

    con = open_duck()
    try:
        yield run_window(con, Y, limit=8, squad_limit=1)
    finally:
        con.close()


def _report(w):
    from backend.backtest.run import BacktestReport

    return BacktestReport(windows=[w], data_version=w.data_version, seconds=0.0, headline_years=(2021, 2021))


def _old_shape(w):
    """The window as a checkpoint written before the age_curve baseline: no age_curve columns, metrics or counts."""
    import copy

    old = copy.deepcopy(w)
    drop = lambda df: df[[c for c in df.columns if not (c.startswith("age_curve") or c.endswith("_age_curve"))]]  # noqa: E731
    old.cases, old.squads = drop(old.cases), drop(old.squads)
    for m in (old.metrics, old.squad_metrics):
        m.pop("age_curve", None)
    for k in ("age_curve_basis", "age_curve", "age_curve_pool_residual"):
        old.counts.pop(k, None)
    return old


def test_window_counts_carry_the_age_curve_cut_off(window):
    """The curve decide_window builds reads only outcomes dated before the window's as_of."""
    c = window.counts["age_curve"]
    assert c["outcome_max_date"] < Y.isoformat() and c["rows"] > 0
    assert set(c["ages"]) == {"18", "19"} and set(window.counts["age_curve_pool_residual"]) == {"18", "19"}


def test_report_renders_the_fair_section(window, tmp_path):
    import json

    assert "age_curve_id" in window.cases and "age_curve" in window.metrics
    md, js, _ = rp.write_report(_report(window), tmp_path / "backtest.md")
    text = md.read_text(encoding="utf-8")
    assert "## Value per budget euro, growth above the age curve, pick reuse" in text and "Age-only fallback" in text
    assert "Pool mean residual at 18" in text and window.counts["age_curve"]["outcome_max_date"] in text
    assert "pools about 70" not in text
    fair = json.loads(js.read_text(encoding="utf-8"))["headline"]["fair"]
    assert fair["value_per_budget"]["strategies"]["agent"]["value"] is not None
    assert fair["above_age_curve"]["strategies"]["age_curve"]["n"] > 0


def test_old_checkpoint_shape_still_renders(window, tmp_path):
    md, js, pq = rp.write_report(_report(_old_shape(window)), tmp_path / "backtest.md")
    text = md.read_text(encoding="utf-8")
    assert "Growth above the age curve: not available" in text
    assert "Pool mean residual at 18" not in text
    assert not any(line.startswith("| Age curve |") for line in text.splitlines())  # no Age curve row (headers may name it, as n/a)
    assert md.exists() and js.exists() and pq.exists()
