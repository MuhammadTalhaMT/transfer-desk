"""Train the value, fit and beat-pool models for one test date, and score an as-of pool.

Windows for `train_models(con, test_as_of)` at the default 24-month horizon (`horizon_days` moves
the offset k = `calibration_offset_years`: 2 up to 24 months, 3 at 36 months):
- calibration cohort: 1 July of the latest year Y with 1 July Y <= test_as_of minus k years;
- training cohorts: 1 July of every year from the data start (2013) to Y - 1, so every training
  as_of is <= test_as_of minus (k + 1) years;
- every cohort is built with `outcome_before=test_as_of`: no outcome dated on or after the test date
  is read. Training windows end about 9 months before it anyway; the calibration cohort's growth
  window is clipped at it (see cohorts.py for the censoring rule).

Leakage argument: features come from `candidate_pool(con, cohort_as_of, ...)`, which reads only rows
dated before the cohort as_of. Outcomes are read only in [cohort_as_of, test_as_of). The category
lists, quantile models, CQR offset and isotonic maps are fitted on those rows alone, so the bundle
is a function of data dated before test_as_of. `test_poisoned_future_changes_nothing` checks it by
rewriting every later row and asserting identical output. `score` refuses an as_of earlier than
test_as_of, where training outcomes would be in the scorer's future.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import joblib
import numpy as np
import pandas as pd

from backend.config import settings
from backend.data.schema import CANDIDATE_COLUMNS, SCORE_COLUMNS, SCORED_COLUMNS
from backend.models.cohorts import GROWTH_HORIZON_DAYS, build_cohort
from backend.models.cohorts import data_version as cohort_data_version
from backend.models.fit import CalibratedHGB, fit_rows, oof_isotonic_brier, reliability
from backend.models.value import (
    ALPHA,
    FIT_FEATURES,
    VALUE_FEATURES,
    QuantileValueModel,
    apply_cqr,
    category_lists,
    conformity,
    covered,
    cqr_offset,
    feature_frame,
    oof_cqr_coverage,
)

COHORT_MONTH_DAY = (7, 1)
# Additive output beyond the SCORED_COLUMNS contract: P(no valuation in the 24-month window). The
# growth quantiles, ev_eur and p_beat_pool all condition on the player still being valued.
EXTRA_SCORE_COLUMNS = ["p_left"]
LEFT_ISOTONIC = True


def _years_back(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:  # 29 February
        return d.replace(year=d.year - years, day=28)


def calibration_offset_years(horizon_days: int = GROWTH_HORIZON_DAYS) -> int:
    """Years between the calibration cohort and the test date: at least 2, and at least the horizon.

    The calibration cohort's outcomes must be realised before the test date (its growth window is
    clipped there). 2 years is the floor even for shorter horizons: with 1 year, the fit label's
    season (to 1 September) would end after a 1 July test date and the fit calibration rows would
    all be clipped away.
    """
    return max(2, -(-int(horizon_days) // 365))


def cohort_dates(test_as_of: date, horizon_days: int = GROWTH_HORIZON_DAYS) -> tuple[list[date], date]:
    """(training cohort dates, calibration cohort date) for a test date and outcome horizon (default 24 months)."""
    t2 = _years_back(test_as_of, calibration_offset_years(horizon_days))
    y_cal = t2.year if t2 >= date(t2.year, *COHORT_MONTH_DAY) else t2.year - 1
    first = date.fromisoformat(settings.data_start).year
    train = [date(y, *COHORT_MONTH_DAY) for y in range(first, y_cal)]
    if len(train) < 2:
        raise ValueError(f"test_as_of {test_as_of} leaves {len(train)} training cohorts; need 2 (data starts {first})")
    return train, date(y_cal, *COHORT_MONTH_DAY)


def training_cohorts(
    con: duckdb.DuckDBPyConnection, test_as_of: date, *, cache: bool = True, horizon_days: int = GROWTH_HORIZON_DAYS
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(training rows, calibration rows), every outcome strictly before `test_as_of`."""
    train_dates, cal_date = cohort_dates(test_as_of, horizon_days)
    train = pd.concat(
        [build_cohort(con, d, outcome_before=test_as_of, cache=cache, horizon_days=horizon_days) for d in train_dates],
        ignore_index=True,
    )
    cal = build_cohort(con, cal_date, outcome_before=test_as_of, cache=cache, horizon_days=horizon_days)
    return train, cal


def _sizes(df: pd.DataFrame) -> dict:
    return {
        "rows": int(len(df)),
        "growth_rows": int(df["y_growth"].notna().sum()),
        "left": int(df["y_left"].sum()),
        "censored": int(df["y_censored"].sum()),
        "fit_rows": int(fit_rows(df).sum()),
        "fit_movers": int((fit_rows(df) & df["moved"]).sum()),
        "fit_movers_dropped_no_rate": int((df["y_fit"].notna() & df["moved"] & df["adaptation_rate"].isna()).sum()),
        "fit_stayers_dropped_club_off_league": int(df["fit_club_off_league"].sum()),
        "beat_rows": int(df["y_beat"].notna().sum()),
    }


@dataclass
class ModelBundle:
    test_as_of: date
    train_as_ofs: list[date]
    calibration_as_of: date
    data_version: str
    categories: dict[str, list[str]]
    value_model: QuantileValueModel
    cqr_offset: float
    fit_model: CalibratedHGB
    beat_model: CalibratedHGB
    left_model: CalibratedHGB
    coverage_80: float
    cohort_sizes: dict
    outcome_max_date: date
    diagnostics: dict = field(default_factory=dict)

    def score(
        self,
        pool: pd.DataFrame,
        as_of: date,
        *,
        con: duckdb.DuckDBPyConnection | None = None,
        data_version: str | None = None,
    ) -> pd.DataFrame:
        """`SCORED_COLUMNS` plus `EXTRA_SCORE_COLUMNS` (p_left) for an as-of pool.

        `attrs["data_version"]` names the snapshot the pool came from, never the bundle's training
        snapshot by default. Sources, any of which may be given: `data_version`, `pool.attrs
        ["data_version"]`, `data_version_of(con)` for the connection the pool was built on. They must
        agree. With none given, `score` raises: the bundle's training snapshot is never assumed, since a
        newer snapshot scored with an older bundle would otherwise cite the wrong data.
        `attrs["model_data_version"]` names the training snapshot.
        """
        if as_of < self.test_as_of:
            raise ValueError(
                f"as_of {as_of} is before this bundle's test_as_of {self.test_as_of}: "
                "its training outcomes would be in the scorer's future; train a bundle for this date"
            )
        dv = self._scoring_data_version(pool, con, data_version)
        out = pool[CANDIDATE_COLUMNS].reset_index(drop=True).copy()
        if out.empty:
            for c in SCORE_COLUMNS + EXTRA_SCORE_COLUMNS:
                out[c] = pd.Series(dtype=float)
        else:
            Xv = feature_frame(out, self.categories, VALUE_FEATURES)
            q = apply_cqr(self.value_model.predict(Xv), self.cqr_offset)
            mv = out["mv_eur"].astype(float).to_numpy()
            out["growth_q10"], out["growth_q50"], out["growth_q90"] = q[:, 0], q[:, 1], q[:, 2]
            out["ev_eur"] = mv * np.exp(q[:, 1])
            out["downside_eur"] = mv * (np.exp(q[:, 1]) - np.exp(q[:, 0]))
            out["p_fit"] = self.fit_model.predict_proba(feature_frame(out, self.categories, FIT_FEATURES))
            out["p_beat_pool"] = self.beat_model.predict_proba(Xv)
            out["p_left"] = self.left_model.predict_proba(Xv)
        out = out[SCORED_COLUMNS + EXTRA_SCORE_COLUMNS]
        out.attrs = {
            "data_version": dv,
            "model_data_version": self.data_version,
            "model_test_as_of": self.test_as_of.isoformat(),
            "as_of": as_of.isoformat(),
        }
        return out

    def _scoring_data_version(
        self, pool: pd.DataFrame, con: duckdb.DuckDBPyConnection | None, data_version: str | None
    ) -> str:
        given = {
            "data_version argument": data_version,
            "pool.attrs": pool.attrs.get("data_version"),
            "connection": cohort_data_version(con) if con is not None else None,
        }
        found = {k: v for k, v in given.items() if v}
        if not found:
            raise ValueError(
                "score() needs the pool's data_version: pass con= (the connection the pool was built on), "
                "data_version=, or set pool.attrs['data_version']. The bundle's training snapshot "
                f"({self.data_version}) is not assumed."
            )
        if len(set(found.values())) > 1:
            raise ValueError(f"conflicting data_version sources for the pool: {found}")
        return next(iter(found.values()))

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)
        return path

    @classmethod
    def load(cls, path: str | Path) -> "ModelBundle":
        # joblib unpickles: load only bundles this app wrote itself (state/models/), never a downloaded file.
        obj = joblib.load(Path(path))
        if not isinstance(obj, cls):
            raise TypeError(f"{path} does not hold a ModelBundle")
        return obj


def load(path: str | Path) -> ModelBundle:
    return ModelBundle.load(path)


def train_models(
    con: duckdb.DuckDBPyConnection, test_as_of: date, *, cache: bool = True, horizon_days: int = GROWTH_HORIZON_DAYS
) -> ModelBundle:
    """Train on cohorts with as_of <= test_as_of - (k + 1) years, calibrate on test_as_of - k years, where
    k = calibration_offset_years(horizon_days): 2 at the default 24 months, 3 at 36 months."""
    t0 = time.perf_counter()
    train, cal = training_cohorts(con, test_as_of, cache=cache, horizon_days=horizon_days)
    t_cohorts = time.perf_counter() - t0
    train_dates, cal_date = cohort_dates(test_as_of, horizon_days)
    cats = category_lists(train)

    # value model + CQR
    g_tr = train[train["y_growth"].notna()]
    g_cal = cal[cal["y_growth"].notna()]
    value = QuantileValueModel().fit(feature_frame(g_tr, cats, VALUE_FEATURES), g_tr["y_growth"].to_numpy())
    q_cal = value.predict(feature_frame(g_cal, cats, VALUE_FEATURES))
    y_cal = g_cal["y_growth"].to_numpy()
    offset = cqr_offset(conformity(q_cal, y_cal), ALPHA)
    coverage = oof_cqr_coverage(q_cal, y_cal, ALPHA)

    # fit classifier
    f_tr, f_cal = train[fit_rows(train)], cal[fit_rows(cal)]
    fit = CalibratedHGB().fit(feature_frame(f_tr, cats, FIT_FEATURES), f_tr["y_fit"].to_numpy())
    Xf_cal = feature_frame(f_cal, cats, FIT_FEATURES)
    # p_fit stays the raw classifier output: isotonic on the calibration cohort made out-of-time ECE
    # worse in 2021 to 2023 (0.020 -> 0.083 in 2022; see fit.py). The diagnostic is still recorded.
    fit_diag = oof_isotonic_brier(fit.raw(Xf_cal), f_cal["y_fit"].to_numpy())

    # beat-pool classifier
    b_tr, b_cal = train[train["y_beat"].notna()], cal[cal["y_beat"].notna()]
    beat = CalibratedHGB().fit(feature_frame(b_tr, cats, VALUE_FEATURES), b_tr["y_beat"].to_numpy())
    Xb_cal = feature_frame(b_cal, cats, VALUE_FEATURES)
    beat_diag = oof_isotonic_brier(beat.raw(Xb_cal), b_cal["y_beat"].to_numpy())
    beat.calibrate(Xb_cal, b_cal["y_beat"].to_numpy())

    # left classifier: P(no valuation in the 24-month window); censored rows carry no label
    l_tr, l_cal = train[~train["y_censored"]], cal[~cal["y_censored"]]
    left = CalibratedHGB().fit(feature_frame(l_tr, cats, VALUE_FEATURES), l_tr["y_left"].to_numpy().astype(int))
    Xl_cal = feature_frame(l_cal, cats, VALUE_FEATURES)
    left_diag = oof_isotonic_brier(left.raw(Xl_cal), l_cal["y_left"].to_numpy().astype(float))
    if LEFT_ISOTONIC:
        left.calibrate(Xl_cal, l_cal["y_left"].to_numpy().astype(float))

    # fit reliability by mover status on the calibration cohort (raw p_fit is what ships); the solver's
    # fit term mostly prices movers, who are about 7% of rows, so the all-rows figure hides them
    p_fit_cal = fit.predict_proba(Xf_cal)
    y_fit_cal = f_cal["y_fit"].to_numpy()
    mv_mask = f_cal["moved"].to_numpy().astype(bool)
    fit_diag["movers"] = reliability(p_fit_cal[mv_mask], y_fit_cal[mv_mask])
    fit_diag["stayers"] = reliability(p_fit_cal[~mv_mask], y_fit_cal[~mv_mask])
    fit_diag["all"] = reliability(p_fit_cal, y_fit_cal)

    # skill check for the value model: out-of-sample pinball loss of q50 on the calibration cohort,
    # against a constant forecast (the training median). CQR coverage is about 0.80 for any model,
    # so this is the check that can fail.
    const = float(np.median(g_tr["y_growth"]))
    pinball_model = float(np.mean(np.abs(y_cal - q_cal[:, 1])) / 2)
    pinball_const = float(np.mean(np.abs(y_cal - const)) / 2)

    dates = pd.concat([train["mv_24m_date"], cal["mv_24m_date"], train["fit_last_date"], cal["fit_last_date"]])
    outcome_max = pd.to_datetime(dates).max().date()
    if outcome_max >= test_as_of:  # cohorts.py guarantees this; fail loudly if it ever regresses
        raise AssertionError(f"outcome dated {outcome_max} is not before test_as_of {test_as_of}")

    per_cohort = {d.isoformat(): _sizes(train[pd.to_datetime(train["as_of"]).dt.date == d]) for d in train_dates}
    per_cohort[cal_date.isoformat()] = _sizes(cal)
    tr, ca = _sizes(train), _sizes(cal)
    sizes = {f"train_{k}": v for k, v in tr.items()} | {f"calibration_{k}": v for k, v in ca.items()}
    sizes["per_cohort"] = per_cohort

    diagnostics = {
        # p_beat_pool and the growth quantiles condition on still being valued at 24 months; this is
        # the share that was not, in the calibration cohort (p_left estimates it per player)
        "calibration_left_share": float(cal["y_left"].mean()),
        "train_left_share": float(train["y_left"].mean()),
        "coverage_80_raw": float(covered(q_cal, y_cal).mean()),
        "coverage_80_in_sample": float(covered(apply_cqr(q_cal, offset), y_cal).mean()),
        "interval_width_median": float(np.median(q_cal[:, 2] - q_cal[:, 0] + 2 * offset)),
        "pinball_q50_model": pinball_model,
        "pinball_q50_constant": pinball_const,
        "fit": fit_diag,
        "beat": beat_diag,
        "left": left_diag | {"isotonic": LEFT_ISOTONIC},
        "seconds_cohorts": round(t_cohorts, 2),
        "seconds_total": round(time.perf_counter() - t0, 2),
    }
    return ModelBundle(
        test_as_of=test_as_of,
        train_as_ofs=train_dates,
        calibration_as_of=cal_date,
        data_version=cohort_data_version(con),
        categories=cats,
        value_model=value,
        cqr_offset=offset,
        fit_model=fit,
        beat_model=beat,
        left_model=left,
        coverage_80=coverage,
        cohort_sizes=sizes,
        outcome_max_date=outcome_max,
        diagnostics=diagnostics,
    )
