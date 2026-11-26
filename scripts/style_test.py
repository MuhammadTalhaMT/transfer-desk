"""Style test on TUNE_YEARS (2018, 2019): when a club replaces a departed starter, does the newcomer's style
similarity to him predict the newcomer's 900+ league minutes, controlling for EA overall and log value?

Run (from the repo root):
    OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python scripts/style_test.py

Writes reports/style.json; reports/style.md is written from it by hand.

Definitions, fixed before the first run. For each year Y in TUNE_YEARS, as_of = 1 July Y (`window_as_of`):
- Starter: at club C and Transfermarkt sub_position P, the player with the most league minutes for C in
  season Y-1 (`domestic_league` games with `games.season = Y-1`), at least 900 of them. Ties go to the lower
  player_id. sub_position is the `players` column the pool uses (assumed stable over a career).
- Departed: that starter has a `summer_movers` row for season Y out of C (from_club_id = C, to_club_id other
  than C), or a `transfers` row dated 1 June to 30 September Y out of C to another club. A starter who left
  for a league outside the snapshot with no transfer row, or retired, is missed.
- Newcomer: a `summer_movers` row for season Y into C, for a player in the open cohort at as_of
  (`build_cohort`: the as-of pool with 900+ minutes in the 365 days before, the backtest pool) whose label
  club (fit_club_id) is C and whose label (y_fit: 900+ league minutes for C in season Y) is known.
- Replacement move: a newcomer into C at sub_position P where C's starter at P departed. One pair per move.
- Similarity: `backend.models.style`, both players' EA rows as of as_of (`ea_as_of`), standardised against
  `population_frame(con, as_of)`. Pairs where either player has no vector are dropped (counted).
- Model: unpenalised logistic regression (C = inf) of y_fit on similarity, the newcomer's ea_overall and ln(mv_eur)
  (his as-of value), with a 2019 indicator, both years pooled. Interval: club-clustered bootstrap on the
  destination club (`scripts.feature_selection.cluster_resamples`, B = 1000, seed 0), refitting each draw;
  95% percentile interval of the similarity coefficient. Per-year fits and a model with no controls are
  reported as information.
- Threshold grid: 0.0 to 0.7 in steps of 0.1. For each value: replacement moves at or above it and below it
  with their 900+ rates, and how much of a reference's same-sub_position population (the 900+ pool) the
  filter keeps, median over the departed starters as references.
- Rule. If the coefficient's interval lies above zero, STYLE_THRESHOLD is the grid value with the largest
  900+ rate gap (at or above minus below) among values with at least 30 moves on each side. Otherwise
  similarity is shown to describe a profile only, and STYLE_THRESHOLD is the highest grid value at which the
  median reference still keeps at least 10% of its same-position population: "closer than nine in ten
  players at his position", loose enough that budget and age limits usually leave a choice.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.backtest.windows import TUNE_YEARS, window_as_of  # noqa: E402
from backend.config import settings  # noqa: E402
from backend.data.duck import data_version_of, open_duck  # noqa: E402
from backend.data.ea import MATCHED, ea_as_of  # noqa: E402
from backend.data.movers import summer_movers  # noqa: E402
from backend.models.cohorts import build_cohort  # noqa: E402
from backend.models.style import STYLE_COLUMNS, player_positions, population_frame, similarity, style_vectors  # noqa: E402
from scripts.feature_selection import B, SEED, _nulls, cluster_resamples, log  # noqa: E402

STARTER_MIN_MINUTES = 900
GRID = [round(0.1 * k, 1) for k in range(8)]
MIN_SIDE = 30
MIN_KEEP_SHARE = 0.10
FEATURES = ["similarity", "ea_overall", "log_mv", "y2019"]

_STARTERS_SQL = """
with m as (
    select a.player_club_id as club_id, a.player_id, p.sub_position, sum(a.minutes_played) as minutes
    from appearances a
    join games g on g.game_id = a.game_id
    join players p on p.player_id = a.player_id
    where g.competition_type = 'domestic_league' and g.season = $prev and p.sub_position is not null
    group by a.player_club_id, a.player_id, p.sub_position
)
select * from m
where minutes >= $min_minutes
qualify row_number() over (partition by club_id, sub_position order by minutes desc, player_id) = 1
"""

_LEFT_BY_TRANSFER_SQL = """
select distinct player_id, from_club_id as club_id from transfers
where transfer_date >= $start and transfer_date < $end and from_club_id is not null
  and to_club_id is not null and to_club_id <> from_club_id
"""


def departed_starters(con, year: int) -> pd.DataFrame:
    """club_id, sub_position, starter_id, starter_minutes: season Y-1 starters who left their club in summer Y."""
    st = con.execute(_STARTERS_SQL, {"prev": year - 1, "min_minutes": STARTER_MIN_MINUTES}).df()
    mv = summer_movers(con, year)
    out_mv = mv.loc[mv["from_club_id"].notna() & (mv["from_club_id"] != mv["to_club_id"]), ["player_id", "from_club_id"]]
    out_mv = out_mv.rename(columns={"from_club_id": "club_id"})
    out_tr = con.execute(_LEFT_BY_TRANSFER_SQL, {"start": date(year, 6, 1), "end": date(year, 10, 1)}).df()
    left = pd.concat([out_mv, out_tr]).astype({"player_id": "int64", "club_id": "int64"}).drop_duplicates()
    st = st.astype({"player_id": "int64", "club_id": "int64"})
    dep = st.merge(left, on=["player_id", "club_id"], how="inner")
    return dep.rename(columns={"player_id": "starter_id", "minutes": "starter_minutes"})[
        ["club_id", "sub_position", "starter_id", "starter_minutes"]
    ]


def replacement_moves(con, year: int, counts: dict) -> pd.DataFrame:
    as_of = window_as_of(year)
    cohort = build_cohort(con, as_of, cache=True)
    mv = summer_movers(con, year)[["player_id", "to_club_id", "detected_by"]].astype({"player_id": "int64"})
    counts["summer_movers"] = len(mv)
    df = mv.merge(cohort, on="player_id", how="inner")
    counts["in_cohort"] = len(df)
    df = df[(pd.to_numeric(df["fit_club_id"], errors="coerce") == df["to_club_id"]) & df["y_fit"].notna()]
    counts["labelled_at_destination"] = len(df)
    dep = departed_starters(con, year)
    counts["departed_starters"] = len(dep)
    df = df.astype({"to_club_id": "int64"}).merge(
        dep, left_on=["to_club_id", "sub_position"], right_on=["club_id", "sub_position"], how="inner",
        suffixes=("", "_dep"),
    )  # fmt: skip
    df = df[df["player_id"] != df["starter_id"]]
    counts["replacement_moves"] = len(df)
    df["year"] = year
    df["as_of"] = as_of
    return df[["year", "as_of", "player_id", "name", "sub_position", "to_club_id", "starter_id", "starter_minutes",
               "mv_eur", "y_fit", "fit_minutes"]].reset_index(drop=True)  # fmt: skip


def add_similarity(con, df: pd.DataFrame, as_of: date, counts: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Similarity of each newcomer to his departed starter, his ea_overall, and the frames for the grid."""
    pop = population_frame(con, as_of)
    ids = sorted(set(df["player_id"]) | set(df["starter_id"]))
    ea = ea_as_of(con, ids, as_of)
    frame = player_positions(con, ids).merge(ea, on="player_id", how="right", validate="one_to_one")
    frame.loc[frame["ea_match"] != MATCHED, STYLE_COLUMNS] = np.nan
    vec = style_vectors(pd.concat([frame, pop[~pop["player_id"].isin(ids)]], ignore_index=True), population=pop)
    plain = style_vectors(pd.concat([frame, pop[~pop["player_id"].isin(ids)]], ignore_index=True), population=pop,
                          remove_level=False)  # robustness row only  # fmt: skip
    sims, sims_plain = [], []
    for new, ref in zip(df["player_id"], df["starter_id"]):
        s = similarity(vec[vec["player_id"].isin([new, ref])], ref)
        sims.append(float(s.get(new, np.nan)))
        s = similarity(plain[plain["player_id"].isin([new, ref])], ref)
        sims_plain.append(float(s.get(new, np.nan)))
    out = df.copy()
    out["similarity"] = sims
    out["similarity_plain"] = sims_plain
    out["ea_overall"] = out["player_id"].map(ea.set_index("player_id")["ea_overall"])
    out["log_mv"] = np.log(out["mv_eur"].astype(float))
    counts["with_both_vectors"] = int(out["similarity"].notna().sum())
    return out[out["similarity"].notna() & out["ea_overall"].notna()].reset_index(drop=True), vec, pop


def keep_shares(vec: pd.DataFrame, pop: pd.DataFrame, refs: pd.DataFrame) -> pd.DataFrame:
    """For each departed starter (reference), the share of his same-sub_position population at or above each
    grid value."""
    pos = pop.set_index("player_id")["sub_position"]
    rows = []
    for ref, p in zip(refs["starter_id"], refs["sub_position"]):
        same = pos.index[(pos == p) & (pos.index != ref)]
        s = similarity(vec[vec["player_id"].isin([ref, *same])], ref).reindex(same).dropna()
        if len(s) == 0 or np.isnan(similarity(vec[vec["player_id"] == ref], ref).get(ref, np.nan)):
            continue
        rows.append({"starter_id": ref, "n_same_position": len(s), **{f"keep_{t}": float((s >= t).mean()) for t in GRID}})
    return pd.DataFrame(rows)


def fit_coef(df: pd.DataFrame, cols: list[str]) -> float:
    """Unpenalised logistic coefficient of similarity. The controls are centred and scaled (for the solver
    only: it does not change the similarity coefficient)."""
    x = df.assign(y2019=(df["year"] == 2019).astype(float))[cols].to_numpy(dtype=float)
    for j, c in enumerate(cols):
        if c in ("ea_overall", "log_mv"):
            sd = x[:, j].std()
            x[:, j] = (x[:, j] - x[:, j].mean()) / (sd if sd > 0 else 1.0)
    y = df["y_fit"].astype(float).to_numpy()
    if len(np.unique(y)) < 2:
        return float("nan")
    m = LogisticRegression(C=np.inf, max_iter=5000).fit(x, y)  # C = inf: no penalty (the sklearn 1.8+ spelling)
    return float(m.coef_[0][cols.index("similarity")])


def coef_with_interval(df: pd.DataFrame, cols: list[str]) -> dict:
    point = fit_coef(df, cols)
    draws = np.array([fit_coef(df.iloc[i], cols) for i in cluster_resamples(df["to_club_id"].to_numpy(), seed=SEED)])
    draws = draws[np.isfinite(draws)]
    lo, hi = (float(np.quantile(draws, 0.025)), float(np.quantile(draws, 0.975))) if len(draws) else (np.nan, np.nan)
    return dict(n=len(df), clubs=int(df["to_club_id"].nunique()), coef=point, ci_lo=lo, ci_hi=hi,
                odds_ratio_per_0_1=float(np.exp(0.1 * point)), draws=int(len(draws)))  # fmt: skip


def grid_rows(df: pd.DataFrame, shares: pd.DataFrame) -> list[dict]:
    rows = []
    for t in GRID:
        up = df[df["similarity"] >= t]
        down = df[df["similarity"] < t]
        rows.append(dict(
            threshold=t, n_at_or_above=len(up), n_below=len(down),
            rate_at_or_above=float(up["y_fit"].mean()) if len(up) else None,
            rate_below=float(down["y_fit"].mean()) if len(down) else None,
            median_share_kept=float(shares[f"keep_{t}"].median()),
            median_kept=float((shares[f"keep_{t}"] * shares["n_same_position"]).median()),
        ))  # fmt: skip
    return rows


def choose(result: dict, grid: list[dict]) -> dict:
    if result["ci_lo"] > 0:
        ok = [g for g in grid if g["n_at_or_above"] >= MIN_SIDE and g["n_below"] >= MIN_SIDE]
        best = max(ok, key=lambda g: g["rate_at_or_above"] - g["rate_below"])
        return dict(rule="evidence: largest 900+ rate gap with 30+ moves each side", threshold=best["threshold"])
    ok = [g for g in grid if g["median_share_kept"] >= MIN_KEEP_SHARE]
    return dict(rule="no evidence: highest grid value keeping 10%+ of the median reference's position",
                threshold=max(g["threshold"] for g in ok))  # fmt: skip


def main() -> None:
    t0 = time.perf_counter()
    con = open_duck()
    frames, shares, attrition = [], [], {}
    for year in TUNE_YEARS:
        counts: dict = {}
        as_of = window_as_of(year)
        df = replacement_moves(con, year, counts)
        df, vec, pop = add_similarity(con, df, as_of, counts)
        counts["modelled"] = len(df)
        refs = df[["starter_id", "sub_position"]].drop_duplicates()
        shares.append(keep_shares(vec, pop, refs).assign(year=year))
        frames.append(df)
        attrition[str(year)] = counts
        log(year, counts)
    data = pd.concat(frames, ignore_index=True)
    share = pd.concat(shares, ignore_index=True)
    main_fit = coef_with_interval(data, FEATURES)
    log("pooled", main_fit)
    no_controls = coef_with_interval(data, ["similarity", "y2019"])
    # Information only, never read by `choose`: the same model on plain within-group z-score cosine (no level
    # removal), so the verdict is shown not to hinge on that choice.
    plain_fit = coef_with_interval(data.assign(similarity=data["similarity_plain"]).dropna(subset=["similarity"]), FEATURES)
    log("plain z-score", plain_fit)
    per_year = {str(y): coef_with_interval(data[data["year"] == y], ["similarity", "ea_overall", "log_mv"]) for y in TUNE_YEARS}
    grid = grid_rows(data, share)
    decision = choose(main_fit, grid)
    log(decision)
    q = data["similarity"].quantile([0.1, 0.25, 0.5, 0.75, 0.9])
    out = dict(
        generated=date.today().isoformat(),
        data_version=data_version_of(con),
        years=list(TUNE_YEARS),
        definitions=dict(starter_min_minutes=STARTER_MIN_MINUTES, grid=GRID, min_side=MIN_SIDE,
                         min_keep_share=MIN_KEEP_SHARE, bootstrap=B, seed=SEED, features=FEATURES),  # fmt: skip
        attrition=attrition,
        outcome_rate=float(data["y_fit"].mean()),
        similarity_quantiles={str(k): float(v) for k, v in q.items()},
        result=main_fit,
        no_controls=no_controls,
        plain_zscore=plain_fit,
        per_year=per_year,
        grid=grid,
        references=dict(n=len(share), median_same_position=float(share["n_same_position"].median())),
        decision=decision,
        examples=data.sort_values("similarity", ascending=False)[["year", "name", "sub_position", "starter_id", "similarity", "y_fit"]]
        .head(5).to_dict(orient="records"),
        seconds=round(time.perf_counter() - t0, 1),
    )
    path = settings.reports_dir / "style.json"
    path.write_text(json.dumps(_nulls(out), indent=2, default=str) + "\n")
    log(f"wrote {path} in {out['seconds']} s")


if __name__ == "__main__":
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    main()
