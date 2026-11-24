"""Fit classifier: P(>= 900 minutes in the target league next season).

`p_fit` is the raw HistGradientBoostingClassifier probability (log loss), not isotonic-calibrated.
Measured out of time (ECE over 5 quantile bins, test cohorts 1 July, pinned snapshot): raw vs
isotonic on the calibration cohort 0.033/0.018 (2018), 0.053/0.029 (2019), 0.065/0.059 (2020),
0.015/0.021 (2021), 0.020/0.083 (2022), 0.011/0.023 (2023). Isotonic helps only while training is
thin and hurts in three of the four headline years, so it is not applied. `CalibratedHGB` without
`calibrate()` returns the raw probability.

Label and target league are defined in cohorts.py. Features are the value features plus
`adaptation_rate` (design 6b.4: the adaptation rate feeds the fit term only, never the value model).

Training rows: training-cohort players with a known y_fit. Movers whose adaptation rate is NaN
(early cohorts, before any season of mover history into the target league) are dropped: at score
time NaN means "stays in his league", so keeping them would teach the model that some stayers are
movers. Their count is reported in `cohort_sizes`.

`p_fit` for a hypothetical mover is learned from players who really moved (a club chose them), so
it is conditional on a club wanting the player. Stated, not corrected.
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


class CalibratedHGB:
    """HistGradientBoostingClassifier on training cohorts, isotonic regression on the calibration cohort."""

    def __init__(self) -> None:
        params = {k: v for k, v in HGB_PARAMS.items()}
        params["max_iter"] = 200
        self.params = params
        self.clf: HistGradientBoostingClassifier | None = None
        self.iso: IsotonicRegression | None = None

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "CalibratedHGB":
        self.clf = HistGradientBoostingClassifier(categorical_features=categorical_mask(list(X.columns)), **self.params)
        self.clf.fit(X, y.astype(int))
        return self

    def raw(self, X: pd.DataFrame) -> np.ndarray:
        return self.clf.predict_proba(X)[:, 1]

    def calibrate(self, X: pd.DataFrame, y: np.ndarray) -> "CalibratedHGB":
        self.iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(self.raw(X), y.astype(float))
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        p = self.raw(X)
        if self.iso is not None:
            p = self.iso.predict(p)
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
