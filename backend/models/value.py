"""Quantile value model with conformalised quantile regression (CQR).

Target: y_growth = ln(mv_24m / mv_eur) (see cohorts.py). Three `HistGradientBoostingRegressor`s
with pinball loss at the 0.1, 0.5 and 0.9 quantiles, trained on non-left training-cohort rows.

CQR (Romano, Patterson and Candes, 2019) at the 80% level on the calibration cohort:
- conformity score E_i = max(q10_i - y_i, y_i - q90_i);
- offset Q = the ceil((n + 1) * 0.8)-th smallest E_i;
- adjusted interval [q10 - Q, q90 + Q]. q50 is not adjusted.
Raw quantiles are sorted per row before the offset, and the adjusted bounds are clamped around q50,
so q10 <= q50 <= q90 holds on every row even when Q is negative.

Growth quantiles are conditional on the player still being valued at 24 months (left players are
not regression rows).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

QUANTILES = (0.1, 0.5, 0.9)
FREE_AGENT_CLUB_ID = 515  # Transfermarkt "Without Club": its club_strength averages every unattached player
ALPHA = 0.2
SEED = 0

NUMERIC_FEATURES = [
    "age",
    "age_sq",
    "height_cm",
    "log_mv",
    "mv_slope_6m",
    "mv_slope_12m",
    "mv_slope_24m",
    "days_since_valuation",
    "prev_minutes",
    "prev_starts_share",
    "ga_per90",
    "cards_per90",
    "log_club_strength",
    "log_league_strength",
]
CATEGORICAL_FEATURES = ["sub_position", "foot", "league_id"]
VALUE_FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
FIT_FEATURES = VALUE_FEATURES + ["adaptation_rate"]

HGB_PARAMS = dict(
    max_iter=300,
    learning_rate=0.05,
    max_leaf_nodes=31,
    min_samples_leaf=40,
    l2_regularization=1.0,
    early_stopping=False,
    random_state=SEED,
)


def category_lists(train: pd.DataFrame) -> dict[str, list[str]]:
    """Fixed category order per categorical feature, from the training rows. Unseen values become missing."""
    return {c: sorted(train[c].dropna().astype(str).unique().tolist()) for c in CATEGORICAL_FEATURES}


def _log_pos(s: pd.Series) -> pd.Series:
    s = s.astype(float)
    return np.log(s.where(s > 0))


def feature_frame(df: pd.DataFrame, categories: dict[str, list[str]], columns: list[str]) -> pd.DataFrame:
    """Numeric design matrix. Categoricals are integer codes in the stored order (NaN when unseen)."""
    out = pd.DataFrame(index=df.index)
    age = df["age"].astype(float)
    derived = {
        "age_sq": age**2,
        "log_mv": _log_pos(df["mv_eur"]),
        # a free agent has no club, so no club strength (missing, handled natively by the trees)
        "log_club_strength": _log_pos(df["club_strength"].where(df["club_id"] != FREE_AGENT_CLUB_ID)),
        "log_league_strength": _log_pos(df["league_strength"]),
    }
    for c in columns:
        if c in categories:
            mapping = {v: i for i, v in enumerate(categories[c])}
            out[c] = df[c].map(lambda v: mapping.get(str(v), np.nan) if pd.notna(v) else np.nan).astype(float)
        elif c in derived:
            out[c] = derived[c].astype(float)
        else:
            out[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return out


def categorical_mask(columns: list[str]) -> list[bool]:
    return [c in CATEGORICAL_FEATURES for c in columns]


class QuantileValueModel:
    def __init__(self) -> None:
        self.models: dict[float, HistGradientBoostingRegressor] = {}

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "QuantileValueModel":
        mask = categorical_mask(list(X.columns))
        for q in QUANTILES:
            m = HistGradientBoostingRegressor(loss="quantile", quantile=q, categorical_features=mask, **HGB_PARAMS)
            self.models[q] = m.fit(X, y)
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        """Raw quantiles, shape (n, 3), sorted per row so they never cross."""
        raw = np.column_stack([self.models[q].predict(X) for q in QUANTILES])
        return np.sort(raw, axis=1)


def conformity(q: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.maximum(q[:, 0] - y, y - q[:, 2])


def cqr_offset(scores: np.ndarray, alpha: float = ALPHA) -> float:
    n = len(scores)
    k = math.ceil((n + 1) * (1 - alpha))
    if n == 0 or k > n:
        return float("inf")
    return float(np.sort(scores)[k - 1])


def apply_cqr(q: np.ndarray, offset: float) -> np.ndarray:
    mid = q[:, 1]
    lo = np.minimum(q[:, 0] - offset, mid)
    hi = np.maximum(q[:, 2] + offset, mid)
    return np.column_stack([lo, mid, hi])


def covered(q: np.ndarray, y: np.ndarray) -> np.ndarray:
    return (q[:, 0] <= y) & (y <= q[:, 2])


def oof_cqr_coverage(q: np.ndarray, y: np.ndarray, alpha: float = ALPHA, k: int = 5, seed: int = SEED) -> float:
    """Out-of-fold CQR coverage on the calibration cohort.

    Each fold's offset is computed on the other k-1 folds and its coverage measured on the fold, so
    the figure is not the in-sample 80% that a single offset guarantees by construction.
    """
    n = len(y)
    folds = np.random.default_rng(seed).permutation(n) % k
    hits = np.zeros(n, dtype=bool)
    for f in range(k):
        test = folds == f
        off = cqr_offset(conformity(q[~test], y[~test]), alpha)
        hits[test] = covered(apply_cqr(q[test], off), y[test])
    return float(hits.mean())
