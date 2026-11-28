"""Backtest harness: as-of discipline, one price basis, a seeded random baseline, and the report layout.

The tests run one 2021 window on a handful of real signings from the pinned snapshot (the first
`LIMIT` sign_one cases and `SQUAD_LIMIT` club-windows), so they finish in about a minute once the
2021 bundle is cached in state/models/bundles/.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime
from types import SimpleNamespace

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
    # both sides are priced for the question's buying club
    pools = {}
    # movers questions: the fee is the summer row's (1 June to 30 September), NaN without a fee row
    fees = con.execute(
        "select player_id, to_club_id, transfer_date, transfer_fee from transfers "
        "where transfer_date >= $a and transfer_date < $b",
        {"a": date(2021, 6, 1), "b": date(2021, 10, 1)},
    ).df()
    for r in cases.itertuples():
        own = proxy_price(con, [r.player_id], AS_OF, r.to_club_id).set_index("player_id")["price_eur"]
        if r.to_club_id not in pools:
            pools[r.to_club_id] = candidate_pool(con, AS_OF, [], None, 900, buyer_club_id=r.to_club_id).set_index("player_id")["price_eur"]
        assert r.actual_price_eur == pytest.approx(own.loc[r.player_id], rel=1e-9)
        assert r.budget_eur == math.ceil(r.actual_price_eur)
        assert r.agent_price_eur == pytest.approx(pools[r.to_club_id].loc[r.agent_id], rel=1e-9)
        assert r.agent_price_eur <= r.budget_eur
        real = fees[(fees.player_id == r.player_id) & (fees.to_club_id == r.to_club_id)]["transfer_fee"]
        if math.isnan(r.fee_check):
            assert not r.has_transfer_row or real.isna().any()
        else:
            assert r.has_transfer_row and r.fee_check in set(real)
    # the real fee appears in fee_check only (a free transfer's 0 would match any zero count, so positive fees)
    fee_cols = [c for c in cases.columns if c != "fee_check" and pd.api.types.is_numeric_dtype(cases[c])]
    for c in fee_cols:
        same = ((cases[c].astype(float) == cases["fee_check"].astype(float)) & (cases["fee_check"] != cases["actual_price_eur"])
                & (cases["fee_check"] > 0))
        assert not same.any(), c


def test_window_questions_are_movers(con, window):
    cases = window.cases
    assert set(cases["question_source"]) <= {"movers", "loan_made_permanent"}
    assert {"detected_by", "has_transfer_row", "move_date_source", "actual_is_buyers_own"} <= set(cases.columns)
    assert cases["buyer_league"].notna().all()  # movers buyers are in the covered leagues by construction
    # squad_fill is posed by the fee-paid signings whatever the sign_one set
    fee = real_signings(con, AS_OF, "fee_paid")
    paid = set(zip(fee["player_id"], fee["to_club_id"]))
    for r in window.squads.itertuples():
        assert all((pid, r.to_club_id) in paid for pid in r.actual_ids)


def test_report_has_fee_paid_section(con, window, tmp_path):
    fee = run_window(con, AS_OF, limit=LIMIT, squad_limit=SQUAD_LIMIT, source="fee_paid")
    assert (fee.cases["question_source"] == "fee_paid").all()
    # squad_fill is the same club-windows and picks on either question set
    drop = [c for c in ("seconds",) if c in window.squads.columns]
    pd.testing.assert_frame_equal(fee.squads.drop(columns=drop), window.squads.drop(columns=drop))
    rep = BacktestReport(windows=[window], data_version=window.data_version, seconds=1.0, fee_paid=[fee])
    md_path = tmp_path / "backtest.md"
    write_report(rep, md_path)
    text = md_path.read_text(encoding="utf-8")
    assert "## Fee-paid questions only" in text
    assert "Fee-paid questions only, 2020 to 2023, valued picks" in text
    assert "summer moves into clubs in the covered leagues" in text
    assert "Detected by" in text
    assert "\u2014" not in text
    assert "same question set as this report (2,716 tune questions), with fee-model prices" in text
    # the movers set is selected partly on the real signing's own outcome; the method text and caveats say so
    method = text.index("Method: ")
    assert "Selection on the outcome" in text[method:method + 1500]
    assert "favours the Actual signing on minutes share and left share" in text
    assert "Minutes share, valued picks, every strategy:" in text  # the subsets table carries the metric the text points to
    assert "appearance-detected questions exist only because" in text.split("## Caveats", 1)[1]
    assert "\"Actual signing in the pool and not already at the buyer\" compares like with like" in text
    data = json.loads((tmp_path / "backtest.json").read_text(encoding="utf-8"))
    fp = data["report"]["fee_paid"]
    assert fp["available"] and fp["windows"][0]["as_of"] == "2021-07-01"
    assert set(data["headline"]["sign_one"]) == set(fp["sign_one"])  # the headline sign_one block's fields
    assert {"valued", "leavers_lost"} <= set(fp["intervals"])
    assert "actual_signing" not in (tmp_path / "backtest.json").read_text(encoding="utf-8")  # public strategy keys only


def test_movers_question_kinds_decide_as_of_and_evaluate(con):
    """One question of each detection kind, and one loan made permanent, through decide and evaluate.

    The fixture window's first questions are all June moves, so this sends an appearance-only, an
    appearance-and-row and a row-only question (the latest-dated of each, so October first appearances
    are covered when present) through the same as-of probe as test_window_uses_asof_only.
    """
    sig = real_signings(con, AS_OF)
    picks = [sig[sig["detected_by"] == d].sort_values("transfer_date").tail(1) for d in ("appearance", "both", "transfer_row")]
    picks.append(sig[sig["question_source"] == "loan_made_permanent"].head(1))
    one = pd.concat(picks, ignore_index=True)
    assert len(one) == 4 and set(one["detected_by"]) == {"appearance", "both", "transfer_row"}
    rec = RecordingCon(con)
    dec = bt_run.decide_window(rec, AS_OF, one, squad_limit=0)
    assert rec.max_date is not None and rec.max_date <= AS_OF
    res = bt_run.evaluate_window(con, dec)
    assert len(res.cases) == 4 and res.squads.empty
    assert set(res.cases["detected_by"]) == {"appearance", "both", "transfer_row"}
    assert (res.cases["question_source"] == "loan_made_permanent").sum() == 1
    assert (res.cases["status"] == "optimal").any()


def test_checkpoint_path_differs_by_source(con):
    movers, fee = bt_run.checkpoint_path(con, AS_OF), bt_run.checkpoint_path(con, AS_OF, "fee_paid")
    assert movers != fee and movers.parent == fee.parent
    assert movers.name == "2021-07-01.joblib" and fee.name == "2021-07-01-fee_paid.joblib"


def test_fee_paid_backtest_skips_squad_fill(con, monkeypatch):
    """The fee-paid run feeds only the sign_one secondary table, so run_backtest does not re-solve squad_fill."""
    seen = []
    stub = SimpleNamespace(counts={"optimal": 0}, squads=[], seconds=0.0)
    monkeypatch.setattr(bt_run, "run_window", lambda c, as_of, **kw: seen.append(kw) or stub)
    monkeypatch.setattr(bt_run, "checkpoint_path", lambda c, as_of, source="movers": bt_run.settings.root / f"never-written-{source}.joblib")
    monkeypatch.setattr(bt_run, "dump_atomic", lambda obj, path: None)
    monkeypatch.setattr(bt_run, "BacktestReport", lambda **kw: kw)
    bt_run.run_backtest([2021], con=con, resume=False, log=lambda *_: None, source="fee_paid")
    bt_run.run_backtest([2021], con=con, resume=False, log=lambda *_: None)
    assert seen[0]["squad_limit"] == 0 and seen[1].get("squad_limit") is None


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
    text = md_path.read_text(encoding="utf-8")
    for h in ["What the agent is and is not better at", "Headline (2020 to 2023)", "Fee-paid questions only", "Leavers counted as losses", "Once per distinct pick",
              "Agent minus each baseline", "Pick concentration", "Like for like", "Squad fill", "Calibration", "Baselines", "Caveats"]:
        assert h in text
    assert "\u2014" not in text
    data = json.loads((tmp_path / "backtest.json").read_text(encoding="utf-8"))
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
    assert "actual_signing" not in (tmp_path / "backtest.json").read_text(encoding="utf-8")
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
            prices = proxy_price(con, ids, AS_OF, r.to_club_id).set_index("player_id")["price_eur"]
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
    """Clustering on the agent's pick alone treats Youngest's 50 questions with one leaver as 50 draws;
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
    """Youngest fills 40 club-windows from four players, one of whom left. Club-window clusters treat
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
    """Size check of the player-and-club-window resample: 300 club-windows draw 3-player portfolios from shared pools at about the headline's reuse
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


@pytest.fixture(scope="module")
def flat_window(con):
    """The golden window, always under the flat ratio, whatever the default `PRICE_MODEL` is."""
    from backend.data import price

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(price, "PRICE_MODEL", "flat")
        return run_window(con, AS_OF, limit=LIMIT, squad_limit=SQUAD_LIMIT)


def test_flat_window_matches_golden(flat_window):
    """The flat-price window equals the saved golden fixture exactly (tests/backtest/golden.py).

    The fixture was generated by the branch code before the fee model (movers questions, flat prices),
    with the same golden.py. Matching it shows the fee model leaves flat pricing unchanged on this
    window, and any later change to the flat backtest fails here. What it does not pin is listed in
    golden.py.
    """
    from tests.backtest import golden

    assert flat_window.price_model == "flat"
    assert (golden.AS_OF, golden.LIMIT, golden.SQUAD_LIMIT) == (AS_OF, LIMIT, SQUAD_LIMIT)
    assert golden.golden_payload(flat_window) == json.loads(golden.FIXTURE.read_text(encoding="utf-8"))


def test_report_names_the_price_method(window, monkeypatch):
    """The report states the basis the windows were computed with, not the switch at render time."""
    import dataclasses

    from backend.backtest.report import FEE_MODEL_METHOD, render_markdown
    from backend.data import price

    flat = dataclasses.replace(window, price_model="flat")
    fee = dataclasses.replace(window, price_model="fee_model")
    monkeypatch.setattr(price, "PRICE_MODEL", "fee_model")
    md = render_markdown(BacktestReport(windows=[flat], data_version=window.data_version, seconds=1.0))
    assert "own proxied price (as-of market value x fee/value ratio fitted on fees before as_of)." in md
    assert ("- Price: as-of market value x median fee/value ratio over fee-paid transfers before as_of "
            "(`backend/data/price.py`), for picks and actual signings alike.") in md
    assert "HistGradientBoosting" not in md
    monkeypatch.setattr(price, "PRICE_MODEL", "flat")
    md = render_markdown(BacktestReport(windows=[fee], data_version=window.data_version, seconds=1.0))
    assert (f"own proxied price ({FEE_MODEL_METHOD})." in md
            and "for the question's buying club: HistGradientBoosting median on log(fee/value) trained on fee-paid transfers before as_of" in md)
    assert f"- Price: {FEE_MODEL_METHOD} (`backend/data/fee_model.py`), for picks and actual signings alike." in md
    assert "median fee/value ratio over" not in md and "ratio fitted on fees" not in md
    assert "\u2014" not in md
    with pytest.raises(ValueError, match="different models"):
        render_markdown(BacktestReport(windows=[flat, fee], data_version=window.data_version, seconds=1.0))
    with pytest.raises(ValueError, match="different models"):  # the fee-paid run must share the headline's model
        render_markdown(BacktestReport(windows=[flat], fee_paid=[fee], data_version=window.data_version, seconds=1.0))


def test_checkpoints_are_keyed_by_price_model(con, monkeypatch):
    from backend.backtest import sweep as sw
    from backend.data import price

    d = date(2021, 7, 1)
    paths = {}
    for m in ("flat", "fee_model"):
        monkeypatch.setattr(price, "PRICE_MODEL", m)
        paths[m] = (bt_run.checkpoint_path(con, d), bt_run.checkpoint_path(con, d, "fee_paid"),
                    sw.variant_checkpoint_path(con, d, min_minutes=900, horizon_months=24), sw.sweep_dir(con))
    assert all(a != b for a, b in zip(paths["flat"], paths["fee_model"]))
    for m, (movers, fee_paid, *_) in paths.items():
        assert movers.parent == fee_paid.parent and movers.parent.name.endswith(f"-{m}")
        assert (movers.name, fee_paid.name) == ("2021-07-01.joblib", "2021-07-01-fee_paid.joblib")


def test_holdout_window_holds_no_left_cell(window):
    """The price_left cell is decided in the tune windows only (`run.LEFT_CELL_YEARS`): the 2021 window and its golden
    payload carry none of its columns, so no holdout checkpoint holds the candidate's outcomes before the decision."""
    from backend.backtest.run import LEFT_KEY as K
    from tests.backtest import golden

    assert not [c for c in window.cases.columns if c.startswith(f"{K}_")]
    assert not [k for k in golden.golden_payload(window)["cases"]["columns"] if k.startswith(f"{K}_")]


def test_backtest_stores_the_left_cell(con, monkeypatch):
    """Where the cell is decided, each solved sign_one question carries the price_left pick and its ex-ante figures.
    Decisions only (`decide_window`, reads before as_of and the question): no outcome is computed. The 2021 slice
    stands in for a tune window by widening `LEFT_CELL_YEARS` for this test."""
    from backend.backtest import sweep as sw
    from backend.backtest.run import LEFT_KEY as K

    monkeypatch.setattr(bt_run, "LEFT_CELL_YEARS", (AS_OF.year, AS_OF.year))
    dec = bt_run.decide_window(con, AS_OF, real_signings(con, AS_OF), limit=LIMIT, squad_limit=0)
    c = dec.cases[dec.cases["status"] == "optimal"]
    assert len(c) > 0
    assert not [x for x in ("beat", "left", "minutes_share", "value_created") if f"{K}_{x}" in c.columns]
    assert c[f"{K}_id"].notna().all()
    assert c[[f"{K}_age", f"{K}_ask_eur"]].notna().all().all()
    assert set(sw.LEFT_EX_ANTE_CELL) <= {x[len(K) + 1:] for x in c.columns if x.startswith(f"{K}_")}
    assert (c[f"{K}_ask_eur"] <= c["budget_eur"] + 1e-6).all()
    # where the option leaves the pick alone, the ex-ante figures are the agent's
    same = c[f"{K}_id"] == c["agent_id"]
    assert np.allclose(c.loc[same, f"{K}_p_left"], c.loc[same, "agent_p_left"], equal_nan=True)
