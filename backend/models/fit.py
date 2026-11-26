"""Fit classifier: P(>= 900 minutes in the target league next season).

`p_fit` is the raw HistGradientBoostingClassifier probability (log loss), not isotonic-calibrated.
Measured out of time on all rows before the 25 November fit-label change, about 90% stayers (ECE over 5 quantile bins,
test cohorts 1 July, pinned snapshot): raw vs
isotonic on the calibration cohort 0.033/0.018 (2018), 0.053/0.029 (2019), 0.065/0.059 (2020),
0.015/0.021 (2021), 0.020/0.083 (2022), 0.011/0.023 (2023). Isotonic helps only while training is
thin and hurts in three of the four headline years, so it is not applied. That choice was made on
headline test years (2021 to 2023); on 2018/2019 alone isotonic would have won. Movers, the
population the solver's fit term mostly prices, are worse calibrated than stayers: with the
movers label (fit club, stayers at clubs that leave the league unlabelled), raw ECE on the
calibration cohort of the 2018 to 2023 bundles is 0.040 to 0.099 for movers against 0.019 to
0.044 for stayers (0.024 to 0.043 on all rows), over-predicting movers in 3 of 6 years (2018,
2020, 2021). `diagnostics["fit"]`
records movers, stayers and all rows on the calibration cohort. `CalibratedHGB` without
`calibrate()` returns the raw probability.

Label and target league are defined in cohorts.py. Features are the value features plus
`adaptation_rate` (design 6b.4: the adaptation rate feeds the fit term only, never the value model).

Training rows: training-cohort players with a known y_fit. Movers whose adaptation rate is NaN
(early cohorts, before any season of mover history into the target league) are dropped: at score
time NaN means "stays in his league", so keeping them would teach the model that some stayers are
movers. Their count is reported in `cohort_sizes`.

`p_fit` for a hypothetical mover is learned from players who really moved (a club chose them), so
it is conditional on a club wanting the player. Stated, not corrected.

Bound on the isotonic output (p_beat_pool and p_left, the two calibrated outputs; p_fit is raw and
unaffected). Plain isotonic regression returns exactly 0 or 1 wherever the extreme block of the
calibration cohort is pure, and those blocks are small and chosen by the fit for being pure: in the
1 July 2022 bundle the top beat block was 35 of 35 and the bottom 0 of 39, the left blocks 3 of 3 and
0 of 1,094 (pinned snapshot, calibration cohort 1 July 2020). In the 1 July 2022 pool (3,872
players) 32 p_beat_pool values were exactly 1, shown as "100%". Rule, applied in `calibrate()` and
`predict_proba()` so every consumer sees it:
- sort the calibration rows by raw score and take the bottom and the top `END_BINS`-th (a tenth:
  312 to 396 rows per end in the 2018 to 2023 backtest bundles). These bins are fixed by the raw
  score alone, without looking at outcomes, so their rates are not selected for purity;
- lo and hi are Laplace's rule of succession on each, (k + 1) / (n + 2), so neither can be 0 or 1;
- the isotonic output is clipped to [lo, hi]. Clipping keeps the map monotone in the raw score.
On the 1 July 2022 bundle that is [0.048, 0.821] for p_beat_pool and [0.003, 0.295] for p_left; in
that pool 416 p_beat_pool values (11%) and 40 p_left values (1%) sit at hi and lose their ranking
among themselves. The solver's objective reads neither probability, so picks do not change. Ten
bins is the common reliability-diagram convention, not a value tuned on backtest results. For
p_left the cap lowers the top of a prediction that already under-predicts out of time in 2022 and
2023, when the left share drifts up (beat.py; reports/backtest.md, p_left ECE 0.156 and 0.183).
A bundle pickled before this rule has an isotonic map without bounds and refuses to predict; bundle
caches are keyed on a hash of backend/models, so they retrain instead.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression

from backend.models.value import HGB_PARAMS, SEED, categorical_mask


def fit_rows(cohort: pd.DataFrame) -> pd.Series:
    """Rows usable for fit training or calibration."""
    usable_mover = ~cohort["moved"].astype(bool) | cohort["adaptation_rate"].notna()
    return cohort["y_fit"].notna() & usable_mover


END_BINS = 10


def end_bounds(raw: np.ndarray, y: np.ndarray, bins: int = END_BINS) -> tuple[float, float]:
    """(lo, hi): rule of succession on the bottom and top `bins`-th of rows by raw score (module docstring)."""
    raw, y = np.asarray(raw, dtype=float), np.asarray(y, dtype=float)
    k = len(y) // bins
    if k < 1:
        raise ValueError(f"{len(y)} calibration rows cannot fill {bins} end bins")
    order = np.argsort(raw, kind="stable")
    lo = (y[order[:k]].sum() + 1) / (k + 2)
    hi = (y[order[-k:]].sum() + 1) / (k + 2)
    if lo >= hi:
        raise ValueError(f"end-bin bounds are not increasing (lo {lo:.3f}, hi {hi:.3f}): the classifier has no skill here")
    return float(lo), float(hi)


class CalibratedHGB:
    """HistGradientBoostingClassifier on training cohorts, isotonic regression on the calibration cohort,
    clipped to the end-bin bounds (module docstring)."""

    def __init__(self) -> None:
        params = {k: v for k, v in HGB_PARAMS.items()}
        params["max_iter"] = 200
        self.params = params
        self.clf: HistGradientBoostingClassifier | None = None
        self.iso: IsotonicRegression | None = None
        self.bounds: tuple[float, float] | None = None

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "CalibratedHGB":
        self.clf = HistGradientBoostingClassifier(categorical_features=categorical_mask(list(X.columns)), **self.params)
        self.clf.fit(X, y.astype(int))
        return self

    def raw(self, X: pd.DataFrame) -> np.ndarray:
        return self.clf.predict_proba(X)[:, 1]

    def calibrate(self, X: pd.DataFrame, y: np.ndarray) -> "CalibratedHGB":
        raw = self.raw(X)
        self.iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(raw, y.astype(float))
        self.bounds = end_bounds(raw, y)
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        p = self.raw(X)
        if self.iso is not None:
            bounds = self.__dict__.get("bounds")
            if bounds is None:
                raise RuntimeError("isotonic map without end-bin bounds (pickled before the bound): retrain the bundle")
            p = np.clip(self.iso.predict(p), *bounds)
        return np.clip(p, 0.0, 1.0)


def oof_isotonic_brier(raw: np.ndarray, y: np.ndarray, k: int = 5, seed: int = SEED) -> dict:
    """Brier score on the calibration cohort: raw classifier vs out-of-fold isotonic, and base rate."""
    n = len(y)
    folds = np.random.default_rng(seed).permutation(n) % k
    cal = np.zeros(n)
    for f in range(k):
        test = folds == f
        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(raw[~test], y[~test])
        cal[test] = iso.predict(raw[test])
    return {
        "n": int(n),
        "base_rate": float(y.mean()),
        "brier_raw": float(np.mean((raw - y) ** 2)),
        "brier_isotonic_oof": float(np.mean((cal - y) ** 2)),
        "brier_base_rate": float(np.mean((y.mean() - y) ** 2)),
    }


def reliability(p: np.ndarray, y: np.ndarray, bins: int = 5) -> dict:
    """n, base rate, mean prediction and ECE over `bins` quantile bins of the prediction."""
    p, y = np.asarray(p, dtype=float), np.asarray(y, dtype=float)
    if len(y) == 0:
        return {"n": 0, "base_rate": float("nan"), "mean_p": float("nan"), "ece": float("nan")}
    b = pd.qcut(p, bins, labels=False, duplicates="drop") if len(np.unique(p)) > 1 else np.zeros(len(p))
    d = pd.DataFrame({"p": p, "y": y, "b": b}).groupby("b").agg(p=("p", "mean"), y=("y", "mean"), n=("y", "size"))
    return {
        "n": int(len(y)),
        "base_rate": float(y.mean()),
        "mean_p": float(p.mean()),
        "ece": float((np.abs(d["p"] - d["y"]) * d["n"]).sum() / d["n"].sum()),
    }

