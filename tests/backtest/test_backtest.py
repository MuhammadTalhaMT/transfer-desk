"""Backtest harness: as-of discipline, one price basis, a seeded random baseline, and the report layout.

The tests run one 2021 window on a handful of real signings from the pinned snapshot (the first
`LIMIT` sign_one cases and `SQUAD_LIMIT` club-windows), so they finish in about a minute once the
2021 bundle is cached in state/models/bundles/.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime

import pandas as pd
import pytest

from backend.backtest import run as bt_run
from backend.backtest.report import ahead_line, panel_context, write_report
import numpy as np

from backend.backtest import stats as st
from backend.backtest.stats import verdict
from backend.backtest.run import BacktestReport, run_window
from backend.backtest.windows import real_signings
from backend.data.asof import candidate_pool
from backend.data.duck import open_duck
from backend.data.price import proxy_price

AS_OF = date(2021, 7, 1)
LIMIT = 8
SQUAD_LIMIT = 1


@pytest.fixture(scope="module")
def con():
    c = open_duck()
    yield c
    c.close()


class _Result:
    """Wraps a DuckDB result so `.df()`, `.fetchone()` and `.fetchall()` pass through."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)


class RecordingCon:
    """A DuckDB connection proxy that records every date bound passed as a query parameter.

    Every query in the data layer bounds rows with `date < $param` (or `<` a value derived from
    it), so the largest date parameter is an upper bound on the rows read. A query with no date
    parameter (a players lookup, the meta table) reads no dated rows.
    """

    def __init__(self, inner, log=None):
        self._inner = inner
        self.log = log if log is not None else {"max": None, "n": 0}

    @property
    def max_date(self):
        return self.log["max"]

    def _note(self, params):
        vals = params.values() if isinstance(params, dict) else (params or [])
        for v in vals:
            if isinstance(v, datetime):
                v = v.date()
            if isinstance(v, date):
                if self.log["max"] is None or v > self.log["max"]:
                    self.log["max"] = v
        self.log["n"] += 1

    def execute(self, sql, params=None):
        self._note(params)
        return _Result(self._inner.execute(sql, params) if params is not None else self._inner.execute(sql))

    def cursor(self):
        return RecordingCon(self._inner.cursor(), self.log)

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.fixture(scope="module")
def window(con):
    return run_window(con, AS_OF, limit=LIMIT, squad_limit=SQUAD_LIMIT)


def test_recorder_sees_future_reads(con):
    """Sanity check of the probe: the real-signings read (the question) is dated after as_of."""
    rec = RecordingCon(con)
    real_signings(rec, AS_OF)
    assert rec.max_date is not None and rec.max_date > AS_OF


def test_window_uses_asof_only(con):
    """Every read that decides (pool, prices, model, solver, baselines) is dated before 1 July 2021.

    The question (real signings, 1 July to 31 August) and the 24-month outcomes go through
    `future_con`, which is not recorded.
    """
    rec = RecordingCon(con)
    res = run_window(rec, AS_OF, future_con=con, limit=LIMIT, squad_limit=SQUAD_LIMIT)
    assert rec.log["n"] > 10
    assert rec.max_date is not None and rec.max_date <= AS_OF  # all bounds are exclusive: rows < 2021-07-01
    assert res.bundle_info["outcome_max_date"] < AS_OF.isoformat()
    assert (res.cases["status"] == "optimal").any()
    assert not res.squads.empty


def test_same_price_basis(con, window):
    cases = window.cases[window.cases["status"] == "optimal"]
    assert len(cases) >= 3
    ids = cases["player_id"].astype(int).tolist()
    pp = proxy_price(con, ids, AS_OF).set_index("player_id")["price_eur"]
    pool = candidate_pool(con, AS_OF, [], None, 900).set_index("player_id")["price_eur"]
    fees = con.execute(
        "select player_id, to_club_id, transfer_date, transfer_fee from transfers "
        "where transfer_fee > 0 and transfer_date >= $a and transfer_date < $b",
        {"a": AS_OF, "b": date(2021, 9, 1)},
    ).df()
    for r in cases.itertuples():
        assert r.actual_price_eur == pytest.approx(pp.loc[r.player_id], rel=1e-12)
        assert r.budget_eur == math.ceil(r.actual_price_eur)
        assert r.agent_price_eur == pytest.approx(pool.loc[r.agent_id], rel=1e-12)
        assert r.agent_price_eur <= r.budget_eur
        real = fees[(fees.player_id == r.player_id) & (fees.to_club_id == r.to_club_id)]["transfer_fee"]
        assert r.fee_check in set(real)
    # the real fee appears in fee_check only
    fee_cols = [c for c in cases.columns if c != "fee_check" and pd.api.types.is_numeric_dtype(cases[c])]
    for c in fee_cols:
        same = (cases[c].astype(float) == cases["fee_check"].astype(float)) & (cases["fee_check"] != cases["actual_price_eur"])
        assert not same.any(), c


def test_random_baseline_seeded(con, window):
    again = run_window(con, AS_OF, limit=LIMIT, squad_limit=SQUAD_LIMIT)
    assert window.metrics["random"] == again.metrics["random"]
    assert window.metrics["random"]["draws"] == 1000
    assert window.random_seed == 7


def test_data_version_on_scored_picks(window):
    cases = window.cases[window.cases["status"] == "optimal"]
    assert (cases["data_version"] != "unknown").all()
    assert window.data_version in set(cases["data_version"])


def test_report_has_sections(window, tmp_path):
    rep = BacktestReport(windows=[window], data_version=window.data_version, seconds=1.0)
    md_path = tmp_path / "backtest.md"
    md, js, pq = write_report(rep, md_path)
    text = md_path.read_text()
    for h in ["What the agent is and is not better at", "Headline (2020 to 2023)", "Leavers counted as losses", "Once per distinct pick",
              "Agent minus each baseline", "Pick concentration", "Like for like", "Squad fill", "Calibration", "Baselines", "Caveats"]:
        assert h in text
    assert "\u2014" not in text
    data = json.loads((tmp_path / "backtest.json").read_text())
    assert data["data_version"] == window.data_version
    panel = data["panel"]
    ruled = {"available", "windows", "calibration", "coverage_80", "headline_years", "caveat"}
    assert set(panel) == ruled | {"comparison"}  # the ruled keys unchanged, the comparison added beside them
    assert panel["available"] is True
    cmp_ = panel["comparison"]
    assert cmp_["available"] is True and cmp_["headline_years"] == panel["headline_years"]
    for key in ("growth", "growth_leavers_lost", "hit_rate", "hit_rate_leavers_lost"):
        assert {"agent", "baseline", "difference", "lo", "hi", "verdict"} == set(cmp_["agent_vs_actual"][key])
    assert cmp_["agent_vs_actual"]["hit_rate"]["baseline"] == 0.5
    for key in ("growth", "growth_leavers_lost", "growth_distinct", "beat_rate", "beat_rate_leavers_lost", "regret"):
        assert cmp_["agent_vs_youngest"][key]["verdict"] in {"ahead", "tie", "behind", None}
    assert "actual" in cmp_["leavers_lost"] and "agent" in cmp_["leavers_lost"]
    assert all("cases" not in w and "squads" not in w for w in data["report"]["windows"])
    assert data["report"]["windows"][0]["positions"]["sign_one"]
    detail = pd.read_parquet(pq)
    assert pq == tmp_path / "backtest_cases.parquet"
    assert set(detail["problem_type"]) <= {"sign_one", "squad_fill"} and "sign_one" in set(detail["problem_type"])
    assert {"actual_beat", "agent_beat", "sub_position", "data_version"} <= set(detail.columns)
    assert not any(c.startswith("actual_signing") for c in detail.columns)
    assert (detail["problem_type"] == "sign_one").sum() == len(window.cases)
    w = panel["windows"][0]
    assert set(w) == {"as_of", "agent_growth", "agent_beat_rate", "baselines"}
    assert set(w["baselines"]) == {"actual", "max_mv", "youngest", "most_minutes", "random"}
    assert "actual_signing" not in (tmp_path / "backtest.json").read_text()
    for b in panel["calibration"]:
        assert set(b) == {"bin_mid", "predicted", "observed", "n"} and b["n"] > 0
    assert panel == panel_context(rep)


def test_ahead_wording_says_tie_when_interval_crosses_zero():
    diffs = {
        "actual_signing": {"growth": {"value": 0.45, "lo": 0.26, "hi": 0.80, "verdict": verdict(0.26, 0.80)}},
        "youngest": {"growth": {"value": 0.105, "lo": -0.15, "hi": 0.39, "verdict": verdict(-0.15, 0.39)}},
        "max_mv": {"growth": {"value": -0.2, "lo": -0.3, "hi": -0.1, "verdict": verdict(-0.3, -0.1)}},
    }
    assert verdict(-0.15, 0.39) == "tie"
    assert verdict(0.0, 0.2) == "tie"  # touching zero is not a win
    assert verdict(0.01, 0.2, higher_is_better=False) == "behind"
    line = ahead_line(diffs, "growth")
    assert "tie with Youngest" in line
    assert "ahead of Actual signing" in line
    assert "behind Highest MV" in line
    assert "ahead of Youngest" not in line and "behind Youngest" not in line


def test_squad_baselines_share_the_budget(con, window):
    sq = window.squads[window.squads["status"] == "optimal"]
    assert len(sq)
    for r in sq.itertuples():
        for rule in ["max_mv", "youngest", "most_minutes"]:
            ids = [i for i in getattr(r, f"{rule}_ids") if i is not None]
            assert len(set(ids)) == len(ids)
            prices = proxy_price(con, ids, AS_OF).set_index("player_id")["price_eur"]
            assert prices.reindex(ids).sum() <= r.budget_eur + 1e-6


def _sign_one_frame(n: int = 200, players: int = 4) -> pd.DataFrame:
    """Synthetic sign_one questions: the agent picks a different player every time and none leaves;
    Youngest answers every question with one of `players` players, and one of them left."""
    q = np.arange(n)
    young = q % players
    df = pd.DataFrame({"as_of": "2021-07-01", "player_id": 10_000 + q, "agent_id": 20_000 + q, "youngest_id": young,
                       "max_mv_id": 20_000 + q, "most_minutes_id": 20_000 + q})
    for s_ in st.STRATEGIES:
        df[f"{s_}_left"] = 0.0
        df[f"{s_}_dlog"] = 0.1
        df[f"{s_}_beat"] = 1.0
        df[f"{s_}_minutes_share"] = 0.5
        df[f"{s_}_regret"] = 1.0
    df["youngest_left"] = (young == 0).astype(float)  # one reused player answers a quarter of the questions
    return df


def test_sign_one_differences_resample_the_baselines_reuse():
    """N1: clustering on the agent's pick alone treats Youngest's 50 questions with one leaver as 50 draws;
    the difference interval then excludes zero. Resampling the joint (agent pick, Youngest pick) groups,
    here four, lets the one leaver drop out of a resample, so the interval reaches zero: a tie."""
    df = _sign_one_frame()
    arrays = st.sign_one_arrays(df, "valued")
    old = st.bootstrap_old_clusters(arrays, (df["as_of"] + ":" + df["agent_id"].astype(str)).to_numpy())
    assert old["diff"]["youngest"]["left_share"]["verdict"] == "ahead"
    new = st.sign_one_views(df, {}, views=("valued",))["valued"]
    d = new["diff"]["youngest"]["left_share"]
    assert d["hi"] >= 0 and d["verdict"] == "tie"
    assert new["units"]["pairs"]["youngest"] == 4 and new["units"]["agent"] == 200
    # where neither side reuses a player the joint groups are the agent's picks: nothing changes
    assert new["units"]["pairs"]["max_mv"] == 200


def test_squad_differences_resample_players_shared_across_club_windows():
    """N2: Youngest fills 40 club-windows from four players, one of whom left. Club-window clusters treat
    the 40 portfolios as independent and call the agent ahead on left share; resampling players as well
    lets the shared leaver drop out, so the interval reaches zero."""
    n = 40
    r = np.arange(n)
    df = pd.DataFrame({"as_of": "2021-07-01", "to_club_id": r, "status": "optimal"})
    df["agent_ids"] = [[30_000 + 2 * i, 30_001 + 2 * i] for i in r]
    df["actual_ids"] = [[40_000 + 2 * i, 40_001 + 2 * i] for i in r]
    df["youngest_ids"] = [[int(i % 4), 100 + int(i % 4)] for i in r]
    for rule in ("max_mv", "most_minutes"):
        df[f"{rule}_ids"] = df["agent_ids"]
    for s_ in st.STRATEGIES:
        for c, v in (("dlog", 0.1), ("beat", 1.0), ("left", 0.0), ("minutes_share", 0.5), ("regret", 1.0)):
            df[f"{s_}_{c}"] = v
    df["youngest_left"] = np.where(r % 4 == 0, 0.5, 0.0)  # player 0 left; he sits in every fourth portfolio
    arrays = st.squad_arrays(df, "valued")
    old = st.bootstrap_old_clusters(arrays, (df["as_of"] + ":" + df["to_club_id"].astype(str)).to_numpy())
    assert old["diff"]["youngest"]["left_share"]["verdict"] == "ahead"
    new = st.squad_views(df, {}, views=("valued",))["valued"]
    d = new["diff"]["youngest"]["left_share"]
    assert d["hi"] >= 0 and d["verdict"] == "tie"
    assert new["units"]["pairs"]["youngest"] == {"club_windows": n, "players": 2 * n + 8}


def test_squad_multiway_resample_holds_its_size_under_the_null():
    """N2, size check: 300 club-windows draw 3-player portfolios from shared pools at about the headline's reuse
    (agent 190 players, about 4.7 slots each; Youngest 100, about 9). Portfolio value is the mean of its players'
    effects and both pools have the same effect distribution, so there is no true difference. Club-window
    clusters alone exclude zero about half the time; the multiway resample stays under 5% (seeded)."""
    rng = np.random.default_rng(0)
    R, k, pa, py, sims = 300, 3, 190, 100, 100
    df = pd.DataFrame({"as_of": "2021-07-01", "to_club_id": np.arange(R)})
    df["agent_ids"] = [sorted(rng.choice(pa, k, replace=False).tolist()) for _ in range(R)]
    df["youngest_ids"] = [sorted((1000 + rng.choice(py, k, replace=False)).tolist()) for _ in range(R)]
    df["actual_ids"] = [[5000 + k * i + j for j in range(k)] for i in range(R)]
    rs = st.MultiwayResampler(df, 300, st.SEED)
    A, B = np.zeros((R, pa)), np.zeros((R, py))
    for i, (a, b) in enumerate(zip(df["agent_ids"], df["youngest_ids"])):
        A[i, a] = 1 / k
        B[i, np.array(b) - 1000] = 1 / k
    rejected = {"club": 0, "multiway": 0}
    for _ in range(sims):
        xa, xb = A @ rng.normal(size=pa), B @ rng.normal(size=py)
        for name, M in (("club", rs.Mc), ("multiway", rs.M(("pair", "youngest")))):
            with np.errstate(invalid="ignore"):
                d = (M @ xa - M @ xb) / M.sum(axis=1)
            lo, hi = np.percentile(d[np.isfinite(d)], [2.5, 97.5])
            rejected[name] += int(lo > 0 or hi < 0)
    assert rejected["club"] / sims > 0.3
    assert rejected["multiway"] / sims <= 0.05
