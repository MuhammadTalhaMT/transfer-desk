"""Pre-registered tactical fit test on the 2018 and 2019 tune windows (design:
docs/superpowers/specs/2026-11-26-tactical-fit-design.md and its addendum of 26 Nov 2026, both committed before
any outcome was read with these features).

Run (from the repo root), once, after review:
    OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY -u API_FOOTBALL_KEY uv run python scripts/tactical_test.py

Single-run discipline (review I6): the test always reads 2018 and 2019 together (anything else is refused before
data is opened); it refuses to run when reports/tactical.json already exists; a later real run needs
`--post-hoc "REASON"`, which writes reports/tactical-post-hoc-<UTC time>.json with the reason recorded, never
over the first result; `--out` is refused in test mode. The base arm must reproduce reports/features.json
(movers n exact, movers log loss within 1e-9) before any other arm is fitted, else the script stops with a
non-zero exit.

Two other modes, neither reads a real outcome, both need `--out` (not a reports/tactical*.json path):
- `--coverage-only`: share of movers (and all rows) with each part and each arm's columns filled per cohort,
  API page status and match rates. Labels are never touched: the cohort is cut to player_id, moved and the
  label club before anything is counted.
- `--dry-run`: the whole test on seeded random labels (each known y_fit replaced by a Bernoulli(0.5) draw
  that does not depend on it, so the missing-label mask is unchanged), to prove the code runs end to end. The
  frame check compares n only.

Frame, as the fit-model checks in reports/features.md (`scripts/feature_selection.py`), reused, not copied:
- test year T, as_of = 1 July T; training cohorts `cohort_dates(as_of)`, each built with
  `build_cohort(..., outcome_before=as_of)` and joined by `fit_frame` (which also joins the club context
  family and incumbent_minutes_share at the label club); the test cohort is the open cohort at as_of; rows are
  `fit_rows`; category lists from the training cohorts;
- the buyer of each row is its label club (`next_club_id` from `fit_frame`, the club y_fit counts minutes
  for), for movers and stayers; the tactical features of a cohort are read as of that cohort's own as_of
  (`backend.data.tactics.features.tactical_features`), with the API pages usable at that as_of only; the page
  digest used at each as_of is recorded (`api_pages`), and one page set is read for the whole run;
- model `CalibratedHGB` (backend/models/fit.py) uncalibrated, design matrix `feature_frame(rows, cats,
  FIT_FEATURES + arm)`;
- scored out of time on the test cohort's movers (`moved`); all fit rows reported for context;
- club-clustered paired bootstrap on the label club (`cluster_resamples`, B = 1,000, seed 0, no refit).

Arms (design addendum): deciding: base plus parts 1 to 3 (system, role, manager familiarity) plus the club
context family (rel_club_mv, club_ppg, club_euro_games at the label club). Reference: base plus club context,
with the deciding arm's increment over it and its interval. Information only: base plus parts 1 to 3; base plus
part 4; base plus all four parts plus club context; base plus incumbent_minutes_share.
Rule (unchanged from the fit-model checks): the deciding arm passes if movers' log loss falls against base in
both 2018 and 2019 (point estimates); it is adopted only if the movers' interval of the change lies below zero
in both years. Also reported: Brier change with interval, AUC on movers, the constant forecast (training
movers' rate) and each arm's change against it with an interval, the hindsight constant.

No feature definition may change after the first read of 2018 or 2019 results; any change made afterwards is
reported as post hoc, with both results (design).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.backtest.windows import window_as_of  # noqa: E402
from backend.config import settings  # noqa: E402
from backend.data.context_features import FAMILIES, club_context_for, target_club_features  # noqa: E402
from backend.data.duck import data_version_of, open_duck  # noqa: E402
from backend.data.tactics import apif  # noqa: E402
from backend.data.tactics import features as tac  # noqa: E402
from backend.data.tactics.features import (  # noqa: E402
    DESCRIPTION_ONLY,
    PART_FLAGS,
    TAC_FEATURES,
    TAC_PARTS,
    api_at,
    api_digest,
    load_data,
    tactical_features,
)
from backend.data.tactics.match import match_rates, tm_frames  # noqa: E402
from backend.models.cohorts import build_cohort  # noqa: E402
from backend.models.fit import CalibratedHGB, fit_rows  # noqa: E402
from backend.models.score import cohort_dates  # noqa: E402
from backend.models.value import FIT_FEATURES, category_lists, feature_frame  # noqa: E402
from scripts.feature_selection import B, SEED, _brier, _log_loss, _nulls, cluster_resamples, fit_frame, log  # noqa: E402

ALLOWED_YEARS = (2018, 2019)
PARTS_1_TO_3 = TAC_PARTS["system"] + TAC_PARTS["role"] + TAC_PARTS["manager"]
CLUB_CONTEXT = FAMILIES["club_context"]
BASE = "base"
CLUB = "base + club context (reference)"
DECIDING = "base + parts 1 to 3 + club context"
ARMS: dict[str, list[str]] = {
    BASE: [],
    CLUB: CLUB_CONTEXT,
    DECIDING: PARTS_1_TO_3 + CLUB_CONTEXT,
    "base + parts 1 to 3 (information)": PARTS_1_TO_3,
    "base + part 4 (information)": TAC_PARTS["style"],
    "base + all four parts + club context (information)": TAC_FEATURES + CLUB_CONTEXT,
    "base + incumbent_minutes_share (information)": ["incumbent_minutes_share"],
}
INCREMENTS = {DECIDING: CLUB}  # the deciding arm's increment over the club context arm, with its interval
CONSTANT = "constant (training movers' rate)"
HINDSIGHT = "constant (test movers' rate, hindsight)"
REPORT = settings.reports_dir / "tactical.json"
DRY_SEED = 20261126
FRAME_TOLERANCE = 1e-9


def check_years(years: list[int]) -> list[int]:
    """The test reads 2018 and 2019 together, nothing else; refused before any data is read."""
    if sorted(set(years)) != list(ALLOWED_YEARS):
        raise SystemExit(f"tactical_test reads the 2018 and 2019 tune windows together only; refused: {sorted(set(years))}")
    return list(ALLOWED_YEARS)


def output_path(mode: str, out: str | None, post_hoc: str | None, now: datetime | None = None) -> Path:
    """Where this run may write, or SystemExit (review I6)."""
    if mode == "test":
        if out:
            raise SystemExit("--out is refused in test mode: the result goes to reports/tactical.json")
        if post_hoc:
            if not REPORT.exists():
                raise SystemExit(f"--post-hoc refused: {REPORT} does not exist, so no pre-registered result has "
                                 "been recorded yet. Run without --post-hoc.")  # fmt: skip
            stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
            return REPORT.parent / f"tactical-post-hoc-{stamp}.json"
        if REPORT.exists():
            raise SystemExit(f"{REPORT} exists: the pre-registered test has run. A later run is post hoc: "
                             "pass --post-hoc \"REASON\" (written to a separate file with the reason).")  # fmt: skip
        return REPORT
    if post_hoc:
        raise SystemExit("--post-hoc applies to the test mode only")
    if not out:
        raise SystemExit(f"--{mode} needs --out (not reports/tactical*.json)")
    path = Path(out)
    if path.name.lower().startswith("tactical") and path.resolve().parent == REPORT.parent.resolve():
        raise SystemExit("--out may not be a reports/tactical*.json path")
    return path


def tactics_code_hash() -> str:
    from backend.data.tactics.cache import code_hash

    return code_hash()


def git_head() -> str | None:
    """The commit the run's code came from, and whether the tree had changes (review r1 m3)."""
    import subprocess

    root = Path(__file__).resolve().parents[1]
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True)
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return head.stdout.strip() + (" (uncommitted changes)" if dirty.stdout.strip() else "")


def frame_check(year: int, n: int, log_loss: float, dry: bool, reference: dict | None = None) -> dict:
    """The base arm's movers against reports/features.json: n exact, log loss within FRAME_TOLERANCE (n only
    on random labels). SystemExit on a mismatch, before any other arm is fitted."""
    ref = (features_json_base() if reference is None else reference).get(str(year))
    if ref is None:
        raise SystemExit(f"frame check: reports/features.json has no base movers row for {year}")
    out = dict(year=year, n=n, features_json_n=ref["n"], log_loss=None if dry else log_loss,
               features_json_log_loss=ref["log_loss"], compared="n only (random labels)" if dry else "n and log loss")
    if n != ref["n"] or (not dry and abs(log_loss - ref["log_loss"]) > FRAME_TOLERANCE):
        raise SystemExit(f"frame check failed, stopping before any tactical arm: {out}")
    return out


def with_tactics(con, df: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """The fit frame with the tactical columns joined, the buyer being the label club (next_club_id)."""
    rows = df[["player_id", "next_club_id"]]
    tac = tactical_features(con, rows, as_of, club_col="next_club_id")
    out = df.copy()
    for c in [*TAC_FEATURES, *DESCRIPTION_ONLY, *PART_FLAGS.values()]:
        out[c] = tac[c].to_numpy()
    return out


def randomise_labels(df: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Dry run: each known y_fit becomes an independent Bernoulli(0.5) draw; NaN stays NaN."""
    out = df.copy()
    known = out["y_fit"].notna().to_numpy()
    draw = np.random.default_rng(seed).integers(0, 2, len(out)).astype(float)
    out["y_fit"] = np.where(known, draw, np.nan)
    return out


def _auc(p: np.ndarray, y: np.ndarray) -> float:
    return float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else float("nan")


def _interval(d: np.ndarray) -> tuple[float, float]:
    return float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))


def evaluate(train: pd.DataFrame, test: pd.DataFrame, cats: dict, year: int, arms: dict[str, list[str]],
             check=None) -> list[dict]:  # fmt: skip
    """Fit each arm on the training rows, score the test rows; rows for movers and all fit rows. `check`
    (year, n, log_loss) runs on the base arm's movers before any other arm is fitted."""
    y = test["y_fit"].to_numpy(dtype=float)
    moved = test["moved"].to_numpy(dtype=bool)
    preds = {}
    for arm, extra in arms.items():
        t0 = time.perf_counter()
        m = CalibratedHGB().fit(feature_frame(train, cats, FIT_FEATURES + extra), train["y_fit"].to_numpy())
        preds[arm] = m.predict_proba(feature_frame(test, cats, FIT_FEATURES + extra))
        log(f"  {year} {arm}: {time.perf_counter() - t0:.1f} s")
        if arm == BASE and check is not None:
            check(year, int(moved.sum()), _log_loss(preds[BASE][moved], y[moved]))
    preds[CONSTANT] = np.full(len(y), float(train.loc[train["moved"].astype(bool), "y_fit"].mean()))
    preds[HINDSIGHT] = np.full(len(y), float(y[moved].mean()) if moved.any() else np.nan)
    clubs = pd.to_numeric(test["next_club_id"], errors="coerce").to_numpy(dtype=float)
    out = []
    for rows_name, mk in {"movers": moved, "all_fit_rows": np.ones(len(y), bool)}.items():
        if not mk.any():
            continue
        yy = y[mk]
        idx = cluster_resamples(clubs[mk])
        pb, pc = preds["base"][mk], preds[CONSTANT][mk]
        for arm, p_all in preds.items():
            if arm == HINDSIGHT and rows_name != "movers":
                continue
            p = p_all[mk]
            r = dict(year=year, arm=arm, rows=rows_name, n=int(mk.sum()), base_rate=float(yy.mean()),
                     log_loss=_log_loss(p, yy), brier=_brier(p, yy), auc=_auc(p, yy),
                     base_log_loss=_log_loss(pb, yy), base_brier=_brier(pb, yy),
                     constant_log_loss=_log_loss(pc, yy))  # fmt: skip
            r["delta_log_loss"] = r["log_loss"] - r["base_log_loss"]
            r["delta_brier"] = r["brier"] - r["base_brier"]
            r["delta_log_loss_vs_constant"] = r["log_loss"] - r["constant_log_loss"]
            if arm in arms and arm != "base":
                dl = np.array([_log_loss(p[i], yy[i]) - _log_loss(pb[i], yy[i]) for i in idx])
                db = np.array([_brier(p[i], yy[i]) - _brier(pb[i], yy[i]) for i in idx])
                (r["ll_lo"], r["ll_hi"]), (r["br_lo"], r["br_hi"]) = _interval(dl), _interval(db)
            if arm in arms and rows_name == "movers":
                dc = np.array([_log_loss(p[i], yy[i]) - _log_loss(pc[i], yy[i]) for i in idx])
                r["vs_constant_lo"], r["vs_constant_hi"] = _interval(dc)
            if arm in INCREMENTS and INCREMENTS[arm] in preds:
                ref = INCREMENTS[arm]
                pr = preds[ref][mk]
                dl = np.array([_log_loss(p[i], yy[i]) - _log_loss(pr[i], yy[i]) for i in idx])
                db = np.array([_brier(p[i], yy[i]) - _brier(pr[i], yy[i]) for i in idx])
                inc = dict(reference=ref, delta_log_loss=_log_loss(p, yy) - _log_loss(pr, yy),
                           delta_brier=_brier(p, yy) - _brier(pr, yy))
                (inc["ll_lo"], inc["ll_hi"]), (inc["br_lo"], inc["br_hi"]) = _interval(dl), _interval(db)
                r["increment"] = inc
            out.append(r)
    return out


def decision(results: list[dict], years: list[int]) -> dict:
    """The pre-registered rule on the deciding arm's movers rows."""
    mv = [r for r in results if r["arm"] == DECIDING and r["rows"] == "movers"]
    by_year = {r["year"]: r for r in mv}
    if set(by_year) != set(ALLOWED_YEARS) or set(years) != set(ALLOWED_YEARS):
        return dict(rule="incomplete: needs both 2018 and 2019", adopted=False)
    falls = all(by_year[y]["delta_log_loss"] < 0 for y in ALLOWED_YEARS)
    below = all(by_year[y]["ll_hi"] < 0 for y in ALLOWED_YEARS)
    words = {y: ("below zero" if by_year[y]["ll_hi"] < 0 else "above zero" if by_year[y]["ll_lo"] > 0
                 else "includes zero") for y in ALLOWED_YEARS}  # fmt: skip
    inc = {str(y): by_year[y].get("increment") for y in ALLOWED_YEARS}
    return dict(rule="pass on point estimates" if falls else "fail", adopted=bool(falls and below),
                movers_interval={str(y): w for y, w in words.items()}, increment_over_club_context=inc,
                reason=("adopted: movers' log loss falls in both years and both intervals lie below zero" if falls and below
                        else "not adopted: " + ("intervals " + ", ".join(f"{y} {w}" for y, w in words.items())
                                                if falls else "movers' log loss does not fall in both years")))  # fmt: skip


def features_json_base() -> dict:
    """The base arm's movers log loss in reports/features.json, for the frame check."""
    path = settings.reports_dir / "features.json"
    if not path.exists():
        return {}
    d = json.loads(path.read_text())
    return {str(r["year"]): dict(n=r["n"], log_loss=r["log_loss"]) for r in d.get("fit_results", [])
            if r.get("arm") == "base" and r.get("rows") == "movers" and "log_loss" in r}  # fmt: skip


# ---------------------------------------------------------------- coverage (reads no outcomes)


def _label_free(c: pd.DataFrame) -> pd.DataFrame:
    """player_id, next_club_id, moved only: every outcome column is dropped before anything is counted."""
    out = pd.DataFrame({"player_id": c["player_id"].astype("int64"),
                        "next_club_id": pd.to_numeric(c["fit_club_id"], errors="coerce").astype(float),
                        "moved": c["moved"].astype(bool)})  # fmt: skip
    return out


ARM_COLUMNS = {arm: cols for arm, cols in ARMS.items() if cols}


def _arm_cover(df: pd.DataFrame, mask: np.ndarray) -> dict:
    """Per arm: share of the rows with every column of the arm filled, and with at least one."""
    out = {}
    for arm, cols in ARM_COLUMNS.items():
        nn = df.loc[mask, cols].notna()
        out[arm] = dict(all=float(nn.all(axis=1).mean()) if mask.any() else None,
                        any=float(nn.any(axis=1).mean()) if mask.any() else None)  # fmt: skip
    return out


def cohort_coverage(con, as_of: date, outcome_before: date | None) -> dict:
    c = _label_free(build_cohort(con, as_of, outcome_before=outcome_before, cache=True))
    c = c[c["next_club_id"].notna()].reset_index(drop=True)
    tac = tactical_features(con, c[["player_id", "next_club_id"]], as_of, club_col="next_club_id")
    # club context and incumbent_minutes_share at the label club, by the same functions fit_frame uses
    cc = club_context_for(con, c[["player_id"]].assign(club_id=c["next_club_id"]), as_of)
    mv = c.loc[c["moved"], ["player_id", "next_club_id"]].rename(columns={"next_club_id": "target_club_id"})
    tf = target_club_features(con, mv.astype({"target_club_id": "int64"}), as_of)
    ext = c[["player_id"]].merge(cc, on="player_id", how="left").merge(
        tf[["player_id", "incumbent_minutes_share"]], on="player_id", how="left")
    for col in [*CLUB_CONTEXT, "incumbent_minutes_share"]:
        tac[col] = ext[col].to_numpy()
    flags = list(PART_FLAGS.values())
    mvm = c["moved"].to_numpy()
    tac["parts_1_to_3"] = tac[["has_system", "has_role", "has_manager"]].all(axis=1)
    tac["all_four"] = tac[flags].all(axis=1)
    cols = [*flags, "parts_1_to_3", "all_four"]
    every = np.ones(len(tac), bool)
    return dict(as_of=as_of.isoformat(), rows_with_label_club=len(c), movers=int(mvm.sum()),
                api_pages=api_digest(con, as_of),
                movers_filled={k: float(tac.loc[mvm, k].mean()) if mvm.any() else None for k in cols},
                all_filled={k: float(tac[k].mean()) for k in cols},
                movers_arm_columns=_arm_cover(tac, mvm), all_arm_columns=_arm_cover(tac, every),
                feature_non_null_movers={k: float(tac.loc[mvm, k].notna().mean()) if mvm.any() else None
                                         for k in [*TAC_FEATURES, *DESCRIPTION_ONLY, *CLUB_CONTEXT,
                                                   "incumbent_minutes_share"]})  # fmt: skip


def api_coverage(con, as_of: date) -> dict:
    """Page status of everything on disk, and match rates of the pages usable at as_of (the latest cohort)."""
    d = load_data(con)
    a = api_at(con, d, as_of)
    st = d.status.copy()
    lm = apif.league_map().set_index("api_league_id")["competition_id"]
    st["competition_id"] = st["api_league_id"].map(lm)
    out = dict(page_digest=d.digest, scanned=date.today().isoformat(), match_as_of=as_of.isoformat(),
               match_digest=a.digest, match_league_seasons=int(len(a.seasons)),
               league_seasons_on_disk=int(len(st)), complete=int(st["complete"].sum()) if len(st) else 0,
               pages_on_disk=int(st["pages_on_disk"].sum()) if len(st) else 0,
               status=st.to_dict(orient="records"))  # fmt: skip
    if len(a.players):
        _, clubs = tm_frames(con)
        ent = d.entries.merge(a.seasons[["api_league_id", "api_season"]], on=["api_league_id", "api_season"])
        mr = match_rates(ent, a.players, d.keys, clubs)
        mr = mr[mr["api_900"].notna()]
        mr["competition_id"] = mr["api_league_id"].map(lm)
        out["match_rates"] = mr.to_dict(orient="records")
        out["match_methods"] = a.players["method"].value_counts().to_dict()
        out["team_methods"] = a.teams["team_method"].value_counts().to_dict() if len(a.teams) else {}
        out["ready_rules"] = a.seasons["ready_rule"].value_counts().to_dict()
    return out


def coverage(con, years: list[int]) -> dict:
    out: dict = {"api": api_coverage(con, window_as_of(max(years))), "years": {}}
    for year in years:
        as_of = window_as_of(year)
        train_dates, _ = cohort_dates(as_of)
        out["years"][str(year)] = dict(
            test=cohort_coverage(con, as_of, None),
            train=[cohort_coverage(con, d, as_of) for d in train_dates],
        )
        log(f"{year}: coverage {json.dumps(out['years'][str(year)]['test']['movers_filled'])}")
    return out


# ---------------------------------------------------------------- main


def run_test(con, years: list[int], dry: bool, check=None) -> tuple[list[dict], dict]:
    results: list[dict] = []
    sizes: dict = {}
    for year in years:
        as_of = window_as_of(year)
        train_dates, _ = cohort_dates(as_of)
        t0 = time.perf_counter()
        parts = []
        for d in train_dates:
            c = build_cohort(con, d, outcome_before=as_of, cache=True)
            f, _ = fit_frame(con, c, d, as_of)
            parts.append(with_tactics(con, f, d))
        raw_test = build_cohort(con, as_of, cache=True)
        f_test, _ = fit_frame(con, raw_test, as_of, None)
        test = with_tactics(con, f_test, as_of)
        train = pd.concat(parts, ignore_index=True)
        if dry:
            train = randomise_labels(train, DRY_SEED + year)
            test = randomise_labels(test, DRY_SEED + 10_000 + year)
        log(f"{year}: cohorts and features {time.perf_counter() - t0:.1f} s")
        cats = category_lists(train)
        f_tr = train[fit_rows(train)].reset_index(drop=True)
        f_te = test[fit_rows(test)].reset_index(drop=True)
        mv_tr, mv_te = f_tr[f_tr["moved"]], f_te[f_te["moved"]]
        sizes[str(year)] = dict(
            train_cohorts=[d.isoformat() for d in train_dates], train_fit_rows=len(f_tr), train_fit_movers=len(mv_tr),
            test_fit_rows=len(f_te), test_fit_movers=len(mv_te),
            api_pages=[api_digest(con, d) for d in [*train_dates, as_of]],
            test_movers_filled={k: float(mv_te[k].mean()) for k in PART_FLAGS.values()},
            train_movers_filled={k: float(mv_tr[k].mean()) for k in PART_FLAGS.values()},
            train_rows_filled={k: float(f_tr[k].mean()) for k in PART_FLAGS.values()},
            test_movers_arm_columns=_arm_cover(f_te, f_te["moved"].to_numpy(dtype=bool)),
            train_movers_arm_columns=_arm_cover(f_tr, f_tr["moved"].to_numpy(dtype=bool)),
        )  # fmt: skip
        results += evaluate(f_tr, f_te, cats, year, ARMS, check=check)
    return results, sizes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--years", default="2018,2019")
    ap.add_argument("--coverage-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--post-hoc", default=None, metavar="REASON")
    a = ap.parse_args(argv)
    years = check_years([int(y) for y in a.years.split(",") if y.strip()])
    if a.coverage_only and a.dry_run:
        raise SystemExit("--coverage-only and --dry-run are separate modes")
    mode = "coverage-only" if a.coverage_only else "dry-run" if a.dry_run else "test"
    if a.post_hoc is not None and not a.post_hoc.strip():
        raise SystemExit("--post-hoc needs a reason")
    out_path = output_path(mode, a.out, a.post_hoc)
    t_all = time.perf_counter()
    tac.RESCAN_SECONDS = None  # one API page set for the whole run
    con = open_duck()
    out: dict = dict(data_version=data_version_of(con), generated=datetime.now(UTC).isoformat(timespec="seconds"),
                     mode="dry-run (random labels)" if a.dry_run else mode, post_hoc=a.post_hoc,
                     design="docs/superpowers/specs/2026-11-26-tactical-fit-design.md (with the 26 Nov addendum)",
                     years=years, bootstrap=B, seed=SEED, omp_num_threads=os.environ.get("OMP_NUM_THREADS"),
                     arms=ARMS, deciding_arm=DECIDING, increments=INCREMENTS,
                     tactics_code_hash=tactics_code_hash(), git_head=git_head())  # fmt: skip
    out["coverage"] = coverage(con, years)
    if mode != "coverage-only":
        checks: list[dict] = []
        reference = features_json_base()

        def check(year: int, n: int, ll: float) -> None:
            checks.append(frame_check(year, n, ll, a.dry_run, reference))

        results, sizes = run_test(con, years, a.dry_run, check=check)
        out.update(sizes=sizes, results=results, decision=decision(results, years), frame_check=checks)
    out["seconds"] = round(time.perf_counter() - t_all, 1)
    # Review r1 N1: the full record is serialised and written before any result is shown. In test mode (and
    # post hoc) the file is created exclusively, so an existing file, or a second run racing this one, fails here.
    write_record(out_path, json.dumps(_nulls(out), indent=1, default=_json_default, allow_nan=False),
                 exclusive=mode == "test")
    log(f"wrote {out_path} in {out['seconds']} s")
    if mode != "coverage-only":
        pd.set_option("display.width", 240)
        cols = ["year", "arm", "rows", "n", "log_loss", "delta_log_loss", "ll_lo", "ll_hi", "delta_brier", "auc",
                "delta_log_loss_vs_constant"]  # fmt: skip
        log(pd.DataFrame(out["results"]).reindex(columns=cols).to_string(index=False,
                                                                         float_format=lambda v: f"{v:.4f}"))
        log(json.dumps(out["decision"]))
    return 0


def write_record(path: Path, text: str, exclusive: bool) -> None:
    """Write the run's JSON. exclusive: create the file with mode "x", so it fails if the file exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x" if exclusive else "w") as f:
        f.write(text)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp, date)):
        return str(o)
    if o is pd.NA or o is pd.NaT:
        return None
    return str(o)


if __name__ == "__main__":
    sys.exit(main())
