"""Does the odds-implied club rating beat Elo for the value model's under-22 rank skill on TUNE_YEARS (2018, 2019)?

Run (from the repo root):
    OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python -m scripts.odds_selection

Writes reports/odds.json; reports/odds.md is written from it by hand.

Same machinery as scripts/feature_selection.py, imported rather than copied: training cohorts, `with_extras`
(context features and `elo_rel` per cohort as_of), `fit_predict` (the real QuantileValueModel on
VALUE_FEATURES plus the arm's columns), Spearman rank skill on test-cohort under-22s, and the paired,
club-clustered bootstrap (`cluster_resamples`, `boot_delta`, B = 1000, seed 0).

Columns added per cohort as_of, for the player's as-of club:
- `odds_rel`: `odds_strength(con, cohort_as_of)`, already relative to its league's mean (Elo points);
- `elo_lg`: club Elo minus its league's mean Elo (`league_elo`), the within-league Elo, like for like with
  `odds_rel`. The league is the cohort's `league_id`, the player's as-of league.
`elo_rel` is the existing rung 4 column (Elo minus one mean over every covered-league club, so it keeps the
league level). It is rerun here so its row can be checked against reports/features.md.

Rule (set before the run): odds is added to rung 4's features only if it beats Elo alone: odds_rel arm minus Elo arm on
under-22 rank skill above zero with the bootstrap interval above zero, in both 2018 and 2019. Judged against
`elo_rel` (the column rung 4 would use); the same pair against `elo_lg` is reported beside it.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date

import numpy as np
import pandas as pd

from backend.backtest.windows import TUNE_YEARS, window_as_of
from backend.config import settings
from backend.data.context_features import NON_CLUBS
from backend.data.duck import data_version_of, open_duck
from backend.data.elo import club_elo, league_elo
from backend.data.odds import odds_strength, source_shares
from backend.models.cohorts import build_cohort
from backend.models.score import cohort_dates
from backend.models.value import VALUE_FEATURES, category_lists
from scripts.feature_selection import B, SEED, U22, _nulls, boot_delta, cluster_resamples, fit_predict, log, spearman
from scripts.feature_selection import with_extras as fs_with_extras

ARMS: dict[str, list[str]] = {
    "base": [],
    "elo_rel": ["elo_rel"],
    "elo_lg": ["elo_lg"],
    "odds_rel": ["odds_rel"],
    "elo_rel+odds_rel": ["elo_rel", "odds_rel"],
    "elo_lg+odds_rel": ["elo_lg", "odds_rel"],
}
# (arm, reference arm) pairs with a paired bootstrap interval
PAIRS = [
    ("elo_rel", "base"), ("elo_lg", "base"), ("odds_rel", "base"), ("elo_rel+odds_rel", "base"),
    ("elo_lg+odds_rel", "base"),
    ("odds_rel", "elo_rel"), ("odds_rel", "elo_lg"), ("elo_rel+odds_rel", "elo_rel"), ("elo_lg+odds_rel", "elo_lg"),
]  # fmt: skip


def with_odds(con, cohort: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """`feature_selection.with_extras` plus `odds_rel` and `elo_lg` of the as-of club, both read before as_of."""
    df = fs_with_extras(con, cohort, as_of)
    club = pd.to_numeric(df["club_id"], errors="coerce")
    club = club.where(~club.isin(NON_CLUBS))
    rating = odds_strength(con, as_of).set_index("club_id")["implied_rating"]
    df["odds_rel"] = club.map(rating).astype(float)
    elo = club_elo(con, as_of).set_index("club_id")["elo"]
    lg = league_elo(con, as_of).set_index("competition_id")["elo"]
    df["elo_lg"] = (club.map(elo) - df["league_id"].map(lg)).astype(float)
    return df


def club_missing(df: pd.DataFrame) -> pd.Series:
    """True where the row has no real as-of club (none, or a NON_CLUBS id such as Without Club)."""
    club = pd.to_numeric(df["club_id"], errors="coerce")
    return club.isna() | club.isin(NON_CLUBS)


def main() -> None:
    t_all = time.perf_counter()
    con = open_duck()
    rows, pairs, sizes = [], [], {}
    for year in TUNE_YEARS:
        as_of = window_as_of(year)
        train_dates, _ = cohort_dates(as_of)
        t0 = time.perf_counter()
        train = pd.concat(
            [with_odds(con, build_cohort(con, d, outcome_before=as_of, cache=True), d) for d in train_dates],
            ignore_index=True,
        )
        test = with_odds(con, build_cohort(con, as_of, cache=True), as_of)
        log(f"{year}: cohorts and features {time.perf_counter() - t0:.1f} s")
        cats = category_lists(train)
        tr = train[train["y_growth"].notna()].reset_index(drop=True)
        te = test[test["y_growth"].notna()].reset_index(drop=True)
        u22 = te["age"].to_numpy(dtype=float) < U22
        cov_cols = ["elo_rel", "elo_lg", "odds_rel"]
        sizes[year] = dict(
            train_cohorts=[d.isoformat() for d in train_dates], train_growth_rows=len(tr), test_growth_rows=len(te),
            test_under_22=int(u22.sum()),
            coverage_test={c: float(te[c].notna().mean()) for c in cov_cols},
            coverage_test_under_22={c: float(te.loc[u22, c].notna().mean()) for c in cov_cols},
            coverage_train={c: float(tr[c].notna().mean()) for c in cov_cols},
            odds_missing_by_league=te.loc[te["odds_rel"].isna(), "league_id"].fillna("no league").value_counts().to_dict(),
            odds_missing_no_club=int((te["odds_rel"].isna() & club_missing(te)).sum()),
            odds_sources_test_window=source_shares(con, as_of),
            odds_sources_train_windows={d.isoformat(): source_shares(con, d) for d in train_dates},
        )  # fmt: skip
        log(f"{year}: sizes {sizes[year]}")
        preds = {}
        for arm, extra in ARMS.items():
            t1 = time.perf_counter()
            preds[arm] = fit_predict(tr, te, cats, VALUE_FEATURES + extra)
            log(f"  {year} {arm}: fit {time.perf_counter() - t1:.1f} s")
        y = te["y_growth"].to_numpy()
        clubs = pd.to_numeric(te["club_id"], errors="coerce").to_numpy(dtype=float)
        masks = {"under_22": u22, "all_ages": np.ones(len(y), bool)}
        for mname, mk in masks.items():
            for arm in ARMS:
                rows.append(dict(year=year, arm=arm, rows=mname, n=int(mk.sum()), spearman=spearman(preds[arm][mk], y[mk])))
            idx = cluster_resamples(clubs[mk])
            for arm, ref in PAIRS:
                d = spearman(preds[arm][mk], y[mk]) - spearman(preds[ref][mk], y[mk])
                lo, hi = boot_delta(preds[arm][mk], preds[ref][mk], y[mk], idx)
                pairs.append(dict(year=year, arm=arm, ref=ref, rows=mname, n=int(mk.sum()), delta=d, ci_lo=lo, ci_hi=hi))
                log(f"  {year} {mname} {arm} - {ref}: {d:+.3f} [{lo:+.3f}, {hi:+.3f}]")

    def passes(arm: str, ref: str) -> bool:
        ps = [p for p in pairs if p["arm"] == arm and p["ref"] == ref and p["rows"] == "under_22"]
        return len(ps) == 2 and all(p["delta"] > 0 and p["ci_lo"] > 0 for p in ps)

    out = dict(
        data_version=data_version_of(con), generated=date.today().isoformat(), bootstrap=B, seed=SEED,
        omp_num_threads=os.environ.get("OMP_NUM_THREADS"), seconds=round(time.perf_counter() - t_all, 1),
        bootstrap_unit="as-of club", sizes={str(k): v for k, v in sizes.items()}, results=rows, pairs=pairs,
        rule="odds_rel minus Elo on under-22 rank skill above zero with the interval above zero in 2018 and 2019",
        decision=dict(
            vs_elo_rel=passes("odds_rel", "elo_rel"), vs_elo_lg=passes("odds_rel", "elo_lg"),
            adopted=passes("odds_rel", "elo_rel"),
        ),
    )  # fmt: skip
    path = settings.reports_dir / "odds.json"
    path.write_text(json.dumps(_nulls(out), indent=1, default=float, allow_nan=False))
    log(f"wrote {path} in {out['seconds']} s")


if __name__ == "__main__":
    sys.exit(main())
