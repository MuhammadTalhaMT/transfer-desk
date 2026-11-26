"""Feature selection for the value model on TUNE_YEARS (2018, 2019): does a context family improve
under-22 rank skill?

Run (from the repo root):
    OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python scripts/feature_selection.py

Writes reports/features.json; reports/features.md is written from it by hand.

Training, as `score.train_models` does it for the value model, without touching value.py or score.py:
- test year T, as_of = 1 July T; training cohorts from `cohort_dates(as_of)` (1 July 2013 to
  1 July T-3), built with `build_cohort(..., outcome_before=as_of)`; category lists from them;
- the real `QuantileValueModel` on rows with y_growth, design matrix
  `feature_frame(rows, cats, VALUE_FEATURES + extra)`. `feature_frame` passes extra numeric columns
  through, so the arms add columns without editing value.py;
- the extra columns are joined from `context_features(con, ids, cohort_as_of)` (and, for the
  information row, `club_elo_rel`), each read before that cohort's own as_of.

Metric (no rank metric existed in the repo, so it is defined here): under-22 rank skill is the
Spearman rank correlation between predicted q50 growth and realised 24-month log growth
(`y_growth`) among test-cohort players aged under 22 at as_of who are still valued at 24 months.
The test cohort is `build_cohort(con, as_of)`: the as-of pool with 900+ minutes, the backtest's
pool definition. Pooled across positions. The CQR offset does not move q50, so no calibration
cohort is needed for rank.

Interval: paired, club-clustered bootstrap (B resamples, seed 0, no refit). Each resample draws
clubs with replacement and keeps all their test rows: the as-of club for the value model, the
label club (fit_club_id) for the fit model. Club
features take one value per club, so resampling players would understate their uncertainty. The
change is recomputed on each resample from the same predictions, so the interval reflects which
clubs were sampled, not model refit variance (HGB here is deterministic: no subsampling, no early
stopping).

Family 3 (target club) needs a buyer. For the value model the only rows with a known target club
are summer movers, and the target is read from transfers after as_of (the destination), so whether
a row has one is itself post-as_of information. Both arms are therefore trained on movers only and
scored on test-cohort movers only: same rows, the only difference is the two columns. Mover:
latest transfer dated in [as_of, 1 September) to a real club other than his as-of club.

Selection rule (plan, Task 5): keep a family only if under-22 rank skill improves in both 2018 and
2019 (point estimates; intervals reported beside them).

Fit model section. Label: the existing y_fit (900+ minutes in the target league in season
Y, cohorts.py); training rows `fit_rows(train)` of the same training cohorts, model `CalibratedHGB`
uncalibrated (p_fit ships raw), design matrix `feature_frame(rows, cats, FIT_FEATURES + extra)`.
Evaluated out of time on the test cohort's fit rows that are movers (`moved`), and on all fit rows
for context. Metric: log loss and Brier of the raw probability; paired bootstrap on the change.
Rule (set for this check, not taken from the plan, which states only the value-model rule): keep a
family only if log loss on movers falls in both 2018 and 2019. A family that passes is adopted only
if its movers' interval excludes zero (lies below it) in both years.
- Mover and destination: the cohort's own definitions (`cohorts.py`). A mover is a row whose label
  league (fit_target) differs from his as-of league; the destination is the label club
  (fit_club_id), the club y_fit counts minutes for: his `movers.summer_movers` destination when he
  has a summer move with a covered origin, else his first season-Y league club before 16 October,
  else his 1 July club. `summer_movers` has one row per player and season, so no move date is needed
  to pick among rows. The value-model section's movers are a separate, transfers-based set (any club
  change), because there the target club is the point. Where each mover's label club comes from is
  counted and reported (`destination_check`).
- Club context is measured at the label club, for movers and stayers (`club_context_for`).
  Trajectory is his own. Target club is the label club for movers, NaN for stayers. Stayers' NaN adds
  no mover flag: FIT_FEATURES already carries one (adaptation_rate is NaN exactly for stayers), so
  both arms see the same mover signal.
- elo_rel of the next-season club is reported as information for rung 4.
- Diagnostics (not the rule): constant forecasts on movers, and all-rows changes split by whether a
  stayer's label club plays its fit_target league in season Y (an evaluation-side read of later
  games). The split reads the label club. Since the label fix in cohorts.py (fit_club_off_league), a
  stayer whose label club plays no fit_target game in season Y has y_fit NaN and is not a fit row, so
  the "not in target league" group is empty: it is recorded as 0 rows with a note, not evaluated.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date

import numpy as np
import pandas as pd
from scipy.stats import rankdata

from backend.backtest.windows import TUNE_YEARS, window_as_of, window_end
from backend.config import settings
from backend.data.context_features import (
    FAMILIES,
    NON_CLUBS,
    club_context_for,
    context_features,
    target_club_features,
)
from backend.data.duck import data_version_of, open_duck
from backend.data.elo import club_elo_rel
from backend.data.movers import summer_movers
from backend.models.cohorts import build_cohort, season_after
from backend.models.fit import CalibratedHGB, fit_rows
from backend.models.score import cohort_dates
from backend.models.value import FIT_FEATURES, VALUE_FEATURES, QuantileValueModel, category_lists, feature_frame

B = 1000
SEED = 0
U22 = 22.0
ARMS: dict[str, list[str]] = {
    "base": [],
    "club_context": FAMILIES["club_context"],
    "trajectory": FAMILIES["trajectory"],
    "club_context+trajectory": FAMILIES["club_context"] + FAMILIES["trajectory"],
    "elo_rel (rung 4, information)": ["elo_rel"],
}
MOVER_ARMS: dict[str, list[str]] = {"movers base": [], "target_club": FAMILIES["target_club"]}


def log(*a) -> None:
    print(*a, flush=True)


def movers(con, cohort: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """player_id, target_club_id: the destination of each cohort player's latest summer transfer."""
    t = con.execute(
        """
        select player_id, to_club_id as target_club_id from transfers
        where transfer_date >= $start and transfer_date < $end and to_club_id is not null
          and not list_contains($non, to_club_id)
        qualify row_number() over (partition by player_id order by transfer_date desc, to_club_id desc) = 1
        """,
        {"start": as_of, "end": window_end(as_of), "non": list(NON_CLUBS)},
    ).df()
    t = t.astype({"player_id": "int64", "target_club_id": "int64"})
    c = cohort[["player_id", "club_id"]].astype({"player_id": "int64"})
    m = c.merge(t, on="player_id", how="inner")
    m = m[m["target_club_id"] != pd.to_numeric(m["club_id"], errors="coerce")]
    return m[["player_id", "target_club_id"]].reset_index(drop=True)


_extra_cache: dict[date, pd.DataFrame] = {}


def extras(con, cohort: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Context features (no target), elo_rel, and target-club features for movers, per player."""
    if as_of in _extra_cache:
        return _extra_cache[as_of]
    ids = cohort["player_id"].astype("int64").tolist()
    cf = context_features(con, ids, as_of).drop(columns=FAMILIES["target_club"])
    elo = club_elo_rel(con, as_of).set_index("club_id")["elo_rel"]
    club = pd.to_numeric(cohort.set_index(cohort["player_id"].astype("int64"))["club_id"], errors="coerce")
    club = club.where(~club.isin(NON_CLUBS))
    cf["elo_rel"] = cf["player_id"].map(club.map(elo)).astype(float)
    mv = movers(con, cohort, as_of)
    tf = target_club_features(con, mv, as_of)
    tf["target_club_id"] = tf["player_id"].map(mv.set_index("player_id")["target_club_id"])
    out = cf.merge(tf, on="player_id", how="left")
    out["mover"] = out["target_club_id"].notna()
    _extra_cache[as_of] = out
    return out


def with_extras(con, cohort: pd.DataFrame, as_of: date) -> pd.DataFrame:
    df = cohort.copy()
    df["player_id"] = df["player_id"].astype("int64")
    return df.merge(extras(con, cohort, as_of), on="player_id", how="left", validate="one_to_one")


def spearman(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 3:
        return float("nan")
    return float(np.corrcoef(rankdata(a), rankdata(b))[0, 1])


def cluster_resamples(clubs, seed: int = SEED) -> list[np.ndarray]:
    """B club-clustered bootstrap resamples: draw clubs with replacement, keep all their rows.

    A row with no club is its own cluster.
    """
    c = pd.to_numeric(pd.Series(clubs), errors="coerce").to_numpy(dtype=float)
    keys = np.where(np.isnan(c), -1.0 - np.arange(len(c)), c)
    _, inv = np.unique(keys, return_inverse=True)
    groups = [np.flatnonzero(inv == g) for g in range(inv.max() + 1)] if len(c) else []
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(B):
        pick = rng.integers(0, len(groups), len(groups))
        out.append(np.concatenate([groups[g] for g in pick]))
    return out


def boot_delta(pred_arm: np.ndarray, pred_base: np.ndarray, y: np.ndarray, idx: list[np.ndarray]) -> tuple:
    d = np.array([spearman(pred_arm[i], y[i]) - spearman(pred_base[i], y[i]) for i in idx])
    return float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))


def fit_predict(train: pd.DataFrame, test: pd.DataFrame, cats: dict, cols: list[str]) -> np.ndarray:
    m = QuantileValueModel().fit(feature_frame(train, cats, cols), train["y_growth"].to_numpy())
    return m.predict(feature_frame(test, cats, cols))[:, 1]


def evaluate(name, arms, train, test, cats, base_key, year, rows) -> None:
    preds = {}
    for arm, extra in arms.items():
        t0 = time.perf_counter()
        preds[arm] = fit_predict(train, test, cats, VALUE_FEATURES + extra)
        log(f"  {year} {name} {arm}: fit {time.perf_counter() - t0:.1f} s")
    y = test["y_growth"].to_numpy()
    age = test["age"].to_numpy(dtype=float)
    clubs = pd.to_numeric(test["club_id"], errors="coerce").to_numpy(dtype=float)
    masks = {"under_22": age < U22, "all_ages": np.ones(len(y), bool), "under_23": age < 23.0}
    for arm in arms:
        for mname, mk in masks.items():
            rho = spearman(preds[arm][mk], y[mk])
            base = spearman(preds[base_key][mk], y[mk])
            lo = hi = float("nan")
            if arm != base_key and mname != "under_23":
                lo, hi = boot_delta(preds[arm][mk], preds[base_key][mk], y[mk], cluster_resamples(clubs[mk]))
            rows.append(
                dict(year=year, group=name, arm=arm, rows=mname, n=int(mk.sum()), spearman=rho,
                     base_spearman=base, delta=rho - base, ci_lo=lo, ci_hi=hi)
            )


def _nulls(o):
    """NaN to null, so the file is strict JSON."""
    if isinstance(o, dict):
        return {k: _nulls(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_nulls(v) for v in o]
    if isinstance(o, float) and not np.isfinite(o):
        return None
    return o


FIT_ARMS: dict[str, list[str]] = {
    "base": [],
    "target_club": FAMILIES["target_club"],
    "club_context (next-season club)": FAMILIES["club_context"],
    "trajectory": FAMILIES["trajectory"],
    "elo_rel (rung 4, information)": ["elo_rel"],
}


def destination_check(con, df: pd.DataFrame, as_of: date) -> dict:
    """Where each mover's label club (fit_club_id) comes from: a `summer_movers` row of season Y into
    that club (by detected_by), or the cohort's first-appearance branch. Also counts movers labelled at
    their own as-of club (a relegated or promoted club: he sits on his own target roster)."""
    moved = df["moved"].astype(bool)
    mv = df.loc[moved, ["player_id", "fit_club_id", "club_id"]].copy()
    sm = summer_movers(con, season_after(as_of))[["player_id", "to_club_id", "detected_by"]]
    mv = mv.merge(sm, on="player_id", how="left", validate="one_to_one")
    same = mv["to_club_id"].notna() & (mv["to_club_id"].astype("Int64") == mv["fit_club_id"].astype("Int64"))
    by = mv.loc[same, "detected_by"].value_counts().to_dict()
    own = pd.to_numeric(mv["club_id"], errors="coerce").astype("Int64") == mv["fit_club_id"].astype("Int64")
    return dict(movers=int(moved.sum()), with_label_club=int(mv["fit_club_id"].notna().sum()),
                summer_move_into_label_club={k: int(v) for k, v in sorted(by.items())},
                other_label_club=int((~same).sum()), label_club_is_as_of_club=int(own.fillna(False).sum()))


_fit_cache: dict[tuple, tuple[pd.DataFrame, dict]] = {}


def fit_frame(con, cohort: pd.DataFrame, as_of: date, outcome_before: date | None) -> tuple[pd.DataFrame, dict]:
    """The cohort with fit-section features joined, and a destination-agreement check.

    Cached per (as_of, outcome_before), the key of the cohort itself, so labels are never reused
    across cohorts built with a different outcome cutoff.
    """
    key = (as_of, outcome_before)
    if key in _fit_cache:
        return _fit_cache[key]
    df = cohort.copy()
    df["player_id"] = df["player_id"].astype("int64")
    check = destination_check(con, df, as_of)
    moved = df["moved"].astype(bool)
    # next-season club: the cohort's label club, the club y_fit counts minutes for (movers and stayers)
    df["next_club_id"] = pd.to_numeric(df["fit_club_id"], errors="coerce").astype(float)
    cc = club_context_for(con, df[["player_id"]].assign(club_id=df["next_club_id"]), as_of)
    traj = context_features(con, df["player_id"].tolist(), as_of)[["player_id"] + FAMILIES["trajectory"]]
    mv = df.loc[moved & df["next_club_id"].notna(), ["player_id", "next_club_id"]]
    mv = mv.rename(columns={"next_club_id": "target_club_id"}).astype({"target_club_id": "int64"})
    tf = target_club_features(con, mv, as_of)
    elo = club_elo_rel(con, as_of).set_index("club_id")["elo_rel"]
    nxt = df["next_club_id"].where(~df["next_club_id"].isin(NON_CLUBS))
    df["elo_rel"] = nxt.map(elo).astype(float)
    df = df.merge(cc, on="player_id", how="left").merge(traj, on="player_id", how="left").merge(tf, on="player_id", how="left")
    _fit_cache[key] = (df, check)
    return df, check


def _log_loss(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(p, 1e-12, 1 - 1e-12)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((p - y) ** 2))


def club_in_target_season(con, test: pd.DataFrame, as_of: date) -> np.ndarray:
    """Evaluation-side read (games after as_of): does his label club (fit_club_id) play fit_target league games in season Y?"""
    y = season_after(as_of)
    g = con.execute(
        """
        select distinct club_id, competition_id from (
            select home_club_id as club_id, competition_id from games
            where competition_type = 'domestic_league' and season = $y
            union all
            select away_club_id, competition_id from games
            where competition_type = 'domestic_league' and season = $y)
        """,
        {"y": y},
    ).df()
    pairs = set(zip(g["club_id"].astype("int64"), g["competition_id"]))
    club = pd.to_numeric(test["fit_club_id"], errors="coerce")
    return np.array([(int(c), t) in pairs if pd.notna(c) else False for c, t in zip(club, test["fit_target"])])


EMPTY_GROUP_NOTE = (
    "0 rows (stayers whose club leaves the target league are excluded from fit training since the label fix)"
)


def evaluate_fit(train: pd.DataFrame, test: pd.DataFrame, cats: dict, year: int, rows: list, in_target: np.ndarray) -> None:
    preds = {}
    for arm, extra in FIT_ARMS.items():
        t0 = time.perf_counter()
        m = CalibratedHGB().fit(feature_frame(train, cats, FIT_FEATURES + extra), train["y_fit"].to_numpy())
        preds[arm] = m.predict_proba(feature_frame(test, cats, FIT_FEATURES + extra))
        log(f"  {year} fit {arm}: {time.perf_counter() - t0:.1f} s")
    y = test["y_fit"].to_numpy(dtype=float)
    moved = test["moved"].to_numpy(dtype=bool)
    # constant forecasts on movers: the training movers' rate (no hindsight) and the test movers' own rate
    tr_rate = float(train.loc[train["moved"], "y_fit"].mean())
    preds["constant (training movers' rate)"] = np.full(len(y), tr_rate)
    preds["constant (test movers' rate, hindsight)"] = np.full(len(y), float(y[moved].mean()))
    masks = {
        "movers": moved,
        "all_fit_rows": np.ones(len(y), bool),
        "stayers, club in target league in season Y": ~moved & in_target,
        "stayers, club not in target league in season Y": ~moved & ~in_target,
    }
    arms = list(preds)
    clubs = pd.to_numeric(test["next_club_id"], errors="coerce").to_numpy(dtype=float)
    for mname, mk in masks.items():
        if not mk.any():
            rows.append(dict(year=year, group="fit", arm="base", rows=mname, n=0, note=EMPTY_GROUP_NOTE))
            log(f"  {year} fit {mname}: {EMPTY_GROUP_NOTE}")
            continue
        yy = y[mk]
        idx = cluster_resamples(clubs[mk])
        for arm in arms:
            if arm.startswith("constant") and mname != "movers":
                continue
            p, pb = preds[arm][mk], preds["base"][mk]
            r = dict(year=year, group="fit", arm=arm, rows=mname, n=int(mk.sum()), base_rate=float(yy.mean()),
                     log_loss=_log_loss(p, yy), base_log_loss=_log_loss(pb, yy),
                     brier=_brier(p, yy), base_brier=_brier(pb, yy))
            r["delta_log_loss"] = r["log_loss"] - r["base_log_loss"]
            r["delta_brier"] = r["brier"] - r["base_brier"]
            if arm != "base":
                dl = np.array([_log_loss(p[i], yy[i]) - _log_loss(pb[i], yy[i]) for i in idx])
                db = np.array([_brier(p[i], yy[i]) - _brier(pb[i], yy[i]) for i in idx])
                r.update(ll_lo=float(np.quantile(dl, 0.025)), ll_hi=float(np.quantile(dl, 0.975)),
                         br_lo=float(np.quantile(db, 0.025)), br_hi=float(np.quantile(db, 0.975)))
            rows.append(r)


# Recorded calls: no family is adopted into either model. `rule` is derived from the results in main().
VALUE_FAMILY_ARMS = {"club_context": ("all rows", "club_context"), "trajectory": ("all rows", "trajectory"),
                     "target_club": ("movers", "target_club")}
FIT_FAMILY_ARMS = {"target_club": "target_club", "club_context": "club_context (next-season club)",
                   "trajectory": "trajectory"}
REASONS = {
    ("value_model", "target_club"): "movers-only model; needs per-buyer scoring; tested, not adopted",
}


def _interval_words(lo: float, hi: float) -> str:
    return "below zero" if hi < 0 else "above zero" if lo > 0 else "includes zero"


def decisions(rows: list[dict], fit_rows_out: list[dict]) -> dict:
    """Rule outcome per family from the point estimates; adoption is false for every family."""
    def rule(deltas: list[float], better) -> str:
        return "pass on point estimates" if all(better(d) for d in deltas) else "fail"
    out: dict = {"value_model": {}, "fit_model": {}}
    for fam, (group, arm) in VALUE_FAMILY_ARMS.items():
        d = [r["delta"] for r in rows if r["group"] == group and r["arm"] == arm and r["rows"] == "under_22"]
        out["value_model"][fam] = {"rule": rule(d, lambda v: v > 0), "adopted": False}
    for fam, arm in FIT_FAMILY_ARMS.items():
        mv = [r for r in fit_rows_out if r["arm"] == arm and r["rows"] == "movers"]
        out["fit_model"][fam] = {"rule": rule([r["delta_log_loss"] for r in mv], lambda v: v < 0), "adopted": False}
        if out["fit_model"][fam]["rule"] != "fail":
            # the interval words are read from the results; whether the bar is met is read from them too
            words = [_interval_words(r["ll_lo"], r["ll_hi"]) for r in mv]
            ivs = ", ".join(f"{r['year']} {w}" for r, w in zip(mv, words))
            if all(w == "below zero" for w in words):
                why = f"movers' log-loss interval {ivs}: meets the interval bar; adoption is recorded in features.md"
            else:
                why = (f"tested, not adopted: movers' log-loss interval {ivs}; adoption needs an interval below "
                       "zero in both years (fragility of this call: features.md)")
            out["fit_model"][fam]["reason"] = why
    for (model, fam), why in REASONS.items():
        out[model][fam]["reason"] = why
    return out


def main() -> None:
    t_all = time.perf_counter()
    con = open_duck()
    dv = data_version_of(con)
    rows: list[dict] = []
    sizes: dict = {}
    fit_rows_out: list[dict] = []
    fit_sizes: dict = {}
    for year in range(TUNE_YEARS[0], TUNE_YEARS[1] + 1):
        as_of = window_as_of(year)
        train_dates, _ = cohort_dates(as_of)
        t0 = time.perf_counter()
        parts, fit_parts, checks = [], [], {}
        for d in train_dates:
            c = build_cohort(con, d, outcome_before=as_of, cache=True)
            parts.append(with_extras(con, c, d))
            f, checks[d.isoformat()] = fit_frame(con, c, d, as_of)
            fit_parts.append(f)
        train = pd.concat(parts, ignore_index=True)
        raw_test = build_cohort(con, as_of, cache=True)
        test = with_extras(con, raw_test, as_of)
        fit_test, checks[as_of.isoformat()] = fit_frame(con, raw_test, as_of, None)
        fit_train = pd.concat(fit_parts, ignore_index=True)
        log(f"{year}: cohorts and features {time.perf_counter() - t0:.1f} s")
        cats = category_lists(train)
        g_tr = train[train["y_growth"].notna()].reset_index(drop=True)
        g_te = test[test["y_growth"].notna()].reset_index(drop=True)
        mv_tr = g_tr[g_tr["mover"]].reset_index(drop=True)
        mv_te = g_te[g_te["mover"]].reset_index(drop=True)
        sizes[year] = dict(
            train_cohorts=[d.isoformat() for d in train_dates],
            train_growth_rows=len(g_tr), test_growth_rows=len(g_te),
            test_under_22=int((g_te["age"] < U22).sum()),
            train_mover_rows=len(mv_tr), test_mover_rows=len(mv_te),
            test_mover_under_22=int((mv_te["age"] < U22).sum()),
            coverage={c: float(g_te[c].notna().mean()) for c in sum(FAMILIES.values(), []) + ["elo_rel"]},
            mover_coverage={c: float(mv_te[c].notna().mean()) for c in FAMILIES["target_club"]},
        )
        log(f"{year}: sizes {sizes[year]}")
        evaluate("all rows", ARMS, g_tr, g_te, cats, "base", year, rows)
        evaluate("movers", MOVER_ARMS, mv_tr, mv_te, cats, "movers base", year, rows)

        f_tr = fit_train[fit_rows(fit_train)].reset_index(drop=True)
        f_te = fit_test[fit_rows(fit_test)].reset_index(drop=True)
        fmv = f_te[f_te["moved"]]
        fit_sizes[year] = dict(
            train_fit_rows=len(f_tr), train_fit_movers=int(f_tr["moved"].sum()),
            test_fit_rows=len(f_te), test_fit_movers=len(fmv),
            test_mover_base_rate=float(fmv["y_fit"].mean()),
            destination_check=checks,
            mover_coverage={c: float(fmv[c].notna().mean()) for c in sum(FAMILIES.values(), []) + ["elo_rel"]},
        )
        log(f"{year}: fit sizes {fit_sizes[year]}")
        in_target = club_in_target_season(con, f_te, as_of)
        fit_sizes[year]["stayers_club_in_target"] = int((~f_te["moved"] & in_target).sum())
        fit_sizes[year]["stayers_club_not_in_target"] = int((~f_te["moved"] & ~in_target).sum())
        evaluate_fit(f_tr, f_te, cats, year, fit_rows_out, in_target)

    res = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    log(res.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    log(pd.DataFrame(fit_rows_out).to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    out = dict(
        data_version=dv, generated=date.today().isoformat(), bootstrap=B, seed=SEED,
        omp_num_threads=os.environ.get("OMP_NUM_THREADS"), seconds=round(time.perf_counter() - t_all, 1),
        sizes={str(k): v for k, v in sizes.items()}, results=rows,
        fit_sizes={str(k): v for k, v in fit_sizes.items()}, fit_results=fit_rows_out,
        bootstrap_unit="club (value model: as-of club; fit model: next-season club)",
        decisions=decisions(rows, fit_rows_out),
    )
    path = settings.reports_dir / "features.json"
    path.write_text(json.dumps(_nulls(out), indent=1, default=float, allow_nan=False))
    log(f"wrote {path} in {out['seconds']} s")


if __name__ == "__main__":
    sys.exit(main())
