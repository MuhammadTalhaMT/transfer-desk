"""Beat-pool label and classifier: P(realised 24-month growth > median growth of the same pool).

Label (`beat_label`), per cohort (one as_of date) and per `sub_position`:
- the pool is every cohort player at that sub_position. No budget is known at training time, so
  "affordable" is the whole position pool of the cohort. At score time the solver restricts the
  pool to the budget, so the classifier answers "beats the position median", not "beats the
  median of this exact budget band". The backtest's reliability table measures that gap.
- the median is taken over players with a realised growth (not left, not censored);
- 1 when y_growth is above that median, 0 when at or below it;
- NaN when sub_position is null (no pool to compare with);
- NaN when the player left (no valuation in the window) or is censored (calibration cohort only).
  Left is its own outcome (design, backtest section), so p_beat_pool is conditional on the player
  still being valued at 24 months, the same event the growth quantiles condition on.

Why not left = 0 ("a player who vanished did not beat the pool"): `y_left` mixes two things whose
mix drifts with the snapshot. In the 2013, 2016 and 2019 cohorts over half the left players are
valued again after the window (valuation gaps); in 2022 and 2023 almost none are, and the left share
jumps from 6% (2020) to 19% (2022) and 24% (2023). With left = 0 that drift is a base-rate shift the
calibration cohort cannot see: out-of-time ECE was 0.095 (2022) and 0.070 (2023) against 0.039 and
0.025 for the conditional label (pinned snapshot, test cohorts 1 July 2022 and 2023).

Classifier: `CalibratedHGB` on the value features (no adaptation rate), isotonic-calibrated on the
calibration cohort.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def beat_label(cohort: pd.DataFrame) -> pd.Series:
    """y_beat for one cohort frame (needs sub_position, y_growth, y_left, y_censored)."""
    median = cohort.groupby("sub_position")["y_growth"].transform("median")
    label = (cohort["y_growth"] > median).astype(float)
    label = label.where(cohort["y_growth"].notna(), np.nan)
    label = label.where(~cohort["y_left"].astype(bool) & ~cohort["y_censored"].astype(bool), np.nan)
    # no sub_position means no pool to compare with (groupby drops the NaN key, so the median is NaN)
    label = label.where(cohort["sub_position"].notna(), np.nan)
    return label
