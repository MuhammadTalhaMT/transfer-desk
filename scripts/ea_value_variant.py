"""EA value-model variant (rung 5) and the EA join's match rate per as_of.

Run (from the repo root):
    OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python scripts/ea_value_variant.py

Writes reports/ea.json; reports/ea.md is written from it by hand.

Match rate: for each as_of 1 July 2016 to 1 July 2023, the share of the backtest pool
(`build_cohort(con, as_of)`: as-of pool, 900+ previous minutes) that `ea_as_of` matches, leaves
ambiguous or does not match, plus the same for valued under-22s (the rows the rank metric scores) and
the share of matched rows read from an edition older than the latest one before as_of.

Variant: the value model of `scripts/feature_selection.py` (same training cohorts, same
`QuantileValueModel`, same under-22 Spearman metric and club-clustered paired bootstrap, imported from
it) with ea_overall, ea_potential and ea_headroom added. Each training cohort gets EA as of its own
as_of, the test cohort as of the test as_of. Unmatched and ambiguous rows are NaN, which the HGB model
handles natively. Test years TUNE_YEARS (2018, 2019).

Rule (stricter than rung 3's, set before the run): adopt only if the under-22 change is above zero in
both years with both 95% intervals above zero. Nothing is wired into a model either way.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.backtest.windows import TUNE_YEARS, window_as_of  # noqa: E402
from backend.config import settings  # noqa: E402
from backend.data.duck import data_version_of, open_duck  # noqa: E402
from backend.data.ea import AMBIGUOUS, MATCHED, NO_MATCH, ea_as_of  # noqa: E402
from backend.models.cohorts import build_cohort  # noqa: E402
from backend.models.score import cohort_dates  # noqa: E402
from backend.models.value import category_lists  # noqa: E402
from scripts.feature_selection import B, SEED, U22, _nulls, evaluate, log  # noqa: E402

EA_FEATURES = ["ea_overall", "ea_potential", "ea_headroom"]
ARMS = {"base": [], "ea": EA_FEATURES}
MATCH_YEARS = range(2016, 2024)


def with_ea(con, cohort: pd.DataFrame, as_of: date) -> pd.DataFrame:
    df = cohort.copy()
    df["player_id"] = df["player_id"].astype("int64")
    ea = ea_as_of(con, df["player_id"].tolist(), as_of)[["player_id", "ea_match", "ea_update_date", *EA_FEATURES]]
    return df.merge(ea, on="player_id", how="left", validate="one_to_one")


def shares(df: pd.DataFrame, latest: pd.Timestamp | None) -> dict:
    m = df["ea_match"]
    matched = df[m == MATCHED]
    stale = float((matched["ea_update_date"] < latest).mean()) if latest is not None and len(matched) else None
    return dict(n=len(df), matched=float((m == MATCHED).mean()), ambiguous=float((m == AMBIGUOUS).mean()),
                none=float((m == NO_MATCH).mean()), stale_edition_of_matched=stale)  # fmt: skip


def match_rates(con) -> list[dict]:
    out = []
    for year in MATCH_YEARS:
        as_of = window_as_of(year)
        (latest,) = con.execute("select max(fifa_update_date) from ea_players where fifa_update_date < ?", [as_of]).fetchone()
        latest = pd.Timestamp(latest) if latest is not None else None
        df = with_ea(con, build_cohort(con, as_of, cache=True), as_of)
        u22 = df[df["y_growth"].notna() & (df["age"] < U22)]
        out.append(dict(as_of=as_of.isoformat(), edition_update=latest.date().isoformat() if latest is not None else None,
                        pool=shares(df, latest), valued_under_22=shares(u22, latest)))  # fmt: skip
        log(out[-1])
    return out


def main() -> None:
    t_all = time.perf_counter()
    con = open_duck()
    dv = data_version_of(con)
    rates = match_rates(con)
    rows: list[dict] = []
    sizes: dict = {}
    for year in range(TUNE_YEARS[0], TUNE_YEARS[1] + 1):
        as_of = window_as_of(year)
        train_dates, _ = cohort_dates(as_of)
        train = pd.concat(
            [with_ea(con, build_cohort(con, d, outcome_before=as_of, cache=True), d) for d in train_dates],
            ignore_index=True,
        )
        test = with_ea(con, build_cohort(con, as_of, cache=True), as_of)
        cats = category_lists(train)
        g_tr = train[train["y_growth"].notna()].reset_index(drop=True)
        g_te = test[test["y_growth"].notna()].reset_index(drop=True)
        u_tr = g_tr[g_tr["age"] < U22]
        u_te = g_te[g_te["age"] < U22]
        sizes[year] = dict(
            train_cohorts=[d.isoformat() for d in train_dates], train_growth_rows=len(g_tr),
            train_rows_with_ea=int((g_tr["ea_match"] == MATCHED).sum()),
            train_under_22_with_ea=int((u_tr["ea_match"] == MATCHED).sum()),
            test_growth_rows=len(g_te), test_under_22=len(u_te),
            test_under_22_with_ea=int((u_te["ea_match"] == MATCHED).sum()),
        )  # fmt: skip
        log(f"{year}: sizes {sizes[year]}")
        evaluate("all rows", ARMS, g_tr, g_te, cats, "base", year, rows)

    u22 = [r for r in rows if r["arm"] == "ea" and r["rows"] == "under_22"]
    point = all(r["delta"] > 0 for r in u22)
    strict = point and all(r["ci_lo"] > 0 for r in u22)
    decision = dict(
        rule="adopt only if the under-22 change is above zero in 2018 and 2019 with both 95% intervals above zero",
        point_estimates_positive_both_years=point, intervals_above_zero_both_years=strict,
        adopted=False, call="adopt (not wired: needs its own change)" if strict else "tested, not adopted",
    )  # fmt: skip
    res = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    log(res.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    out = dict(
        data_version=dv, generated=date.today().isoformat(), bootstrap=B, seed=SEED,
        omp_num_threads=os.environ.get("OMP_NUM_THREADS"), seconds=round(time.perf_counter() - t_all, 1),
        ea_features=EA_FEATURES, match_rates=rates, sizes={str(k): v for k, v in sizes.items()}, results=rows,
        bootstrap_unit="club (as-of club)", decision=decision,
    )  # fmt: skip
    path = settings.reports_dir / "ea.json"
    path.write_text(json.dumps(_nulls(out), indent=1, default=float, allow_nan=False))
    log(f"wrote {path} in {out['seconds']} s")


if __name__ == "__main__":
    sys.exit(main())
