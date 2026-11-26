"""Sweep of the backtest's fixed numbers: tune on 2018 and 2019, report once on 2020 to 2023.

The fixed numbers and what is tried:
- objective weights (lam, kappa), hand-set prior (1.0, 0.5): the solver's own 4 x 3 grid, lam in
  {0, 0.5, 1, 2} and kappa in {0, 0.5, 1}. `solve` re-solves every sign_one question at each cell, so
  the default backtest already holds every cell's pick (`run.cell_key`); this part only pools them.
- pool threshold min_prev_minutes, default 900: 450, 900, 1350, 1800. Only the pool the agent picks
  from changes. The questions, the baselines and the beat benchmark (the median of the same
  sub_position in the window's 900-minute pool) stay fixed, so every value is scored against the same
  bar. A pick outside the 900-minute pool is valued like an actual signing outside it.
- outcome horizon, default 24 months: 12, 24, 36. This is the success definition, not a tuning knob.
  At each horizon the bundle is retrained on that horizon's labels (calibration cohort at least
  max(2, horizon) years back) and the agent and the actual signings are scored at that horizon.
  Reported as a robustness check on the tune years; nothing is chosen.

- beat-probability floor theta (part "floor", tune windows only): the test in
  docs/superpowers/specs/2026-11-26-beat-floor-design.md, written into FLOOR_RULE and `floor_part` below. The
  decision rule was committed in dccde4f; the per-year guard readings in the spec's Addendum (47c7df7) came after
  an implementation smoke check had run Step 1 on the 2021 holdout window (relabelled as tune years) and seen its
  verdict. The tests use 2021 golden data (tests/backtest/fixtures/golden_flat_2021.json holds 2021 floor
  outcomes); the end-to-end part test runs on synthetic outcomes. No 2018 or 2019 floor outcome had been read when
  the rule and the readings were fixed. The backtest stores each question's pick at theta in run.FLOOR_THETAS
  (lam 0.5, kappa 0), so this part only reads the default window checkpoints, as the weights part does.
- pricing the chance of leaving, `Weights.price_left` (part "left", tune windows 2018 and 2019 only, and only
  when asked for by name: a bare `tda sweep` does not run it): the test in
  docs/superpowers/specs/2026-11-26-left-and-calibration-design.md (Change 2), written into LEFT_RULE and
  `left_part` below before any outcome was read with the option. Step 0 is written to reports/left_step0.json
  before Step 1 loads any outcome column. The backtest stores each question's pick with price_left on (lam 0.5,
  kappa 0, theta 0) as `run.LEFT_KEY`; the tests use synthetic outcomes only.

Rules: the chosen weights and threshold are the highest pooled beat rate on the tune years (sum of
beats over sum of valued picks); ties go to the default. Holdout beat rates are reported for every
weight cell, never used to choose.

Weights: prior and adopted. The weight rule measures every cell against PRIOR_WEIGHTS, the hand-set
value it was tuned from, so the record of the choice never moves. Under fee-model prices the rule chose
lam 0.5, kappa 0 (reports/sweep.md; under the older flat price it chose lam 0.5, kappa 0.5), and that cell is
the `Weights()` default in spec.py, so the backtest, and the default rows of the minutes and horizon parts, run
at ADOPTED_WEIGHTS; `check_defaults_agree` compares those rows with the adopted cell.

Leakage. Decisions in every variant read only rows dated before the window's as_of, through the same
`decide_window`. The choice itself reads 2018 and 2019 outcomes, realised up to 2021-09-29 (as_of +
820 days). That is after the 2020 and 2021 as_of dates, so if a chosen value differs from the
default, the 2020 and 2021 holdout windows are not strictly out of time for it; 2022 and 2023 are.

Parallel processes. Each part (and each value of a part) writes its own partial file under
state/sweep/parts/<data_version>-<code hash incl. this file>-<price model>/, and each variant window its own
checkpoint under state/sweep/windows/<data_version>-<window code hash>-<price model>/, named by every parameter
(a wording change here never orphans a computed window). Nothing here writes state/backtest/ except through `run_backtest`, which writes
the default checkpoints exactly as `tda backtest` would (no reports). Run `tda backtest` first, then
the parts in parallel, then `--assemble`.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import joblib
import numpy as np

from backend.backtest import stats as st
from backend.backtest.run import (
    FLOOR_THETAS,
    FLOOR_WEIGHTS,
    LEFT_KEY,
    LEFT_WEIGHTS,
    POOL_MIN_MINUTES,
    WindowResult,
    checkpoint_source,
    checkpoint_tag,
    dump_atomic,
    floor_key,
    run_backtest,
    run_window,
    weight_grid_rates,
)
from backend.agent.spec import Weights
from backend.backtest.windows import HEADLINE_YEARS, TUNE_YEARS, window_as_of
from backend.config import settings
from backend.data import price
from backend.models.cohorts import GROWTH_HORIZON_DAYS, data_version, horizon_days_of

TUNE = list(range(TUNE_YEARS[0], TUNE_YEARS[1] + 1))
HOLDOUT = list(range(HEADLINE_YEARS[0], HEADLINE_YEARS[1] + 1))
PRIOR_WEIGHTS = (1.0, 0.5)  # hand-set before the sweep; the weight rule measures every cell against it
ADOPTED_WEIGHTS = (float(Weights().lam), float(Weights().kappa))  # what the backtest and every live run use
MINUTES_GRID = (450, 900, 1350, 1800)
DEFAULT_MINUTES = POOL_MIN_MINUTES
HORIZON_GRID = (12, 24, 36)
DEFAULT_HORIZON = 24
PARTS = ("weights", "minutes", "horizon", "floor")  # what a bare `tda sweep` runs
ON_REQUEST = ("left",)  # parts that run only when named (`tda sweep --part left`): a pre-registered one-off test
TIE_TOL = 1e-12

LEFT_MARGIN = 0.02  # a cell may lose at most 2 percentage points more of its tune picks to leaving than the default
WEIGHTS_RULE = (
    "Among cells whose tune left share is no higher than the default's tune left share plus 2 percentage points, "
    "pick the highest pooled tune beat. Ties, and the case where no cell qualifies, go to the default; other ties go to grid order."
)
MINUTES_RULE = "highest pooled beat rate on the tune years, benchmark fixed at the 900-minute pool"

# Beat-probability floor (docs/superpowers/specs/2026-11-26-beat-floor-design.md). The decision rule was committed
# in dccde4f; the guard readings (per tune year, below) in the spec's Addendum, 47c7df7, after an implementation
# smoke check had run Step 1 on the 2021 holdout window relabelled as tune years and printed "not adopted". Both
# were fixed before any 2018 or 2019 floor outcome was read. Comparator: lam 0.5, kappa 0, theta 0 (the agent's own
# pick, `floor_comparator_weights`), same questions, pools and prices.
FLOOR_PRIMARY, FLOOR_FALLBACK, FLOOR_MIN_CHANGED = 0.90, 0.95, 0.30
FLOOR_LEFT_MARGIN = 0.02  # left share guard: candidate minus comparator, point estimate, per tune year
FLOOR_RULE = (
    "Step 0 (reads no outcomes): primary theta 0.90; if it changes fewer than 30% of tune picks, the primary is 0.95. "
    "Step 0 is written to its own file before Step 1 loads any outcome column. "
    "Step 1, that theta only: sign_one beat rate with leavers counted as losses, candidate minus comparator on the same "
    "questions, paired linked-pick cluster bootstrap (1,000 resamples, seed 0), per tune year. Adopt as the default only "
    "if the 95% interval is above zero in 2018 and in 2019 separately and every guard holds in 2018 and in 2019 "
    "separately: left share no more than 2 points above the comparator's (point estimate of the difference); value per "
    "budget EUR not behind and minutes share not behind (for each, the 95% interval of candidate minus comparator not "
    "entirely below zero). A breach in either year blocks adoption. If both point estimates are positive and the guards "
    "hold but an interval includes zero: not adopted as default; the floor ships as a user-set option. Other theta "
    "values are a sensitivity table only. Comparator: lam 0.5, kappa 0, theta 0."
)
# Columns Step 0 may read: ids, the decision-time pool's figures and prices. No outcome column is among them.
# agent_feasible is the comparator's feasible-set size: `milp.floor_picks` at theta 0, the floor cells' definition.
FLOOR_EX_ANTE = ("as_of", "agent_id", "agent_age", "agent_w", "agent_price_eur", "agent_feasible", "youngest_id",
                 "budget_eur", "floor_W")  # fmt: skip
FLOOR_EX_ANTE_CELL = ("id", "feasible", "age", "ask_eur", "w")
HORIZON_ROLE = "robustness: the success definition, not tuned"

# Pricing the chance of leaving (docs/superpowers/specs/2026-11-26-left-and-calibration-design.md, Change 2). Fixed
# in commit 69d93d6 before the option was coded or any outcome was read with it. Comparator: lam 0.5, kappa 0,
# theta 0, price_left off (the agent's own pick, `left_comparator_weights`); candidate: the same with price_left on.
LEFT_YEARS = (2018, 2019)  # the only windows this test may read; any other is refused
LEFT_RULE = (
    "Step 0 (reads no outcomes): share of tune picks that change, mean p_left, age and price / budget of the picks "
    "in each arm; written to its own file before Step 1 loads any outcome column. "
    "Step 1: sign_one beat rate with leavers counted as losses, candidate (price_left on) minus comparator on the "
    "same questions, paired linked-pick cluster bootstrap (1,000 resamples, seed 0), per tune year. Adopt as the "
    "default only if the 95% interval is above zero in 2018 and in 2019 separately and every guard holds in 2018 "
    "and in 2019 separately: value per budget EUR not behind and minutes share not behind (for each, the 95% "
    "interval of candidate minus comparator not entirely below zero). A breach in either year blocks adoption. Left "
    "share difference reported, not a guard. If both point estimates are positive and the guards hold but an "
    "interval includes zero: not the default; it ships as a user-set option and the tune result is shown beside "
    "it. No later window (2020 to 2023) is read before the decision. Comparator: lam 0.5, kappa 0, theta 0, "
    "price_left false."
)
# Columns the left test's Step 0 may read: ids, the decision-time pool's figures and prices. No outcome column.
LEFT_EX_ANTE = ("as_of", "agent_id", "agent_age", "agent_price_eur", "agent_p_left", "budget_eur")
LEFT_EX_ANTE_CELL = ("id", "age", "ask_eur", "p_left")

# Measured compute per default window on the pinned snapshot (reports/backtest.json generated 2026-11-25): the
# sign_one question loop plus squad_fill and evaluation. A variant skips squad_fill (about 15% of it).
# measured before the price_left cell, which adds one `_prepare` and MILP per sign_one question in 2018 and 2019
WINDOW_SECONDS = {2018: 264.0, 2019: 307.0, 2020: 89.0, 2021: 300.0, 2022: 418.0, 2023: 483.0}
VARIANT_SHARE = 0.85
BUNDLE_SECONDS = 20.0  # retrain one bundle at a new horizon (cohorts take under a second each)

assert int(round(HORIZON_GRID[1] * 365 / 12)) == GROWTH_HORIZON_DAYS  # 24 months is the default horizon


# ---------------------------------------------------------------- paths


def source_tag() -> str:
    """What the sweep's results depend on: the window checkpoint hash, this file and `price.PRICE_MODEL`."""
    h = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:6]
    return f"{checkpoint_source()}{h}-{price.PRICE_MODEL}"


def sweep_dir(con: duckdb.DuckDBPyConnection) -> Path:
    """Partial results: keyed on the data and on every file that shapes them, this one included."""
    return settings.state_dir / "sweep" / "parts" / f"{data_version(con)}-{source_tag()}"


def variant_checkpoint_path(con: duckdb.DuckDBPyConnection, as_of: date, *, min_minutes: int, horizon_months: int) -> Path:
    """One window of one variant, keyed like the backtest's checkpoints (data and window code) plus every
    parameter in the name, so no variant can load another's result or the default's."""
    return (
        settings.state_dir / "sweep" / "windows" / checkpoint_tag(con)
        / f"{as_of.isoformat()}__m{int(min_minutes)}__h{int(horizon_months)}.joblib"
    )  # fmt: skip


def part_path(con: duckdb.DuckDBPyConnection, part: str, value: int | None = None) -> Path:
    if part not in PARTS + ON_REQUEST:
        raise ValueError(f"unknown sweep part {part!r}; expected one of {PARTS + ON_REQUEST}")
    name = part if value is None else f"{part}-{int(value)}"
    return sweep_dir(con) / f"{name}.json"


# ---------------------------------------------------------------- windows


def default_windows(con: duckdb.DuckDBPyConnection, years, log=print) -> list[WindowResult]:
    """The default backtest's windows from its checkpoints (computed and checkpointed if missing)."""
    return run_backtest(list(years), con=con, resume=True, log=log).windows


def variant_window(
    con: duckdb.DuckDBPyConnection,
    year: int,
    *,
    min_minutes: int = DEFAULT_MINUTES,
    horizon_months: int = DEFAULT_HORIZON,
    resume: bool = True,
    log=print,
) -> WindowResult:
    """One window with a non-default pool threshold or horizon; squad_fill is skipped (not swept)."""
    if min_minutes == DEFAULT_MINUTES and horizon_months == DEFAULT_HORIZON:
        raise ValueError("the default variant comes from the backtest's own checkpoints (default_windows)")
    as_of = window_as_of(year)
    path = variant_checkpoint_path(con, as_of, min_minutes=min_minutes, horizon_months=horizon_months)
    if resume and path.exists():
        # joblib unpickles: these checkpoints are written by this module only (state/sweep/), never downloaded
        return joblib.load(path)
    w = run_window(con, as_of, squad_limit=0, agent_min_minutes=int(min_minutes), horizon_days=horizon_days_of(horizon_months))
    dump_atomic(w, path)
    log(f"{as_of} min_minutes={min_minutes} horizon={horizon_months}m: {w.counts.get('optimal', 0)} sign_one, {w.seconds:.0f}s")
    return w


# ---------------------------------------------------------------- metrics


def beat_counts(windows: list[WindowResult], strategy: str = "agent") -> dict:
    """Pooled beat over optimal sign_one questions: beats, n (labelled picks), rate = beats / n.

    The same rows and rule as `strategy_metrics(...)["beat_rate"]`: a pick that left has no label.
    """
    beats = n = answered = questions = left = 0
    for w in windows:
        c = w.cases
        questions += int(len(c))
        if not len(c) or f"{strategy}_beat" not in c:
            continue
        sel = c[c["status"] == "optimal"]
        answered += int(len(sel))
        b = sel[f"{strategy}_beat"].to_numpy(dtype=float)
        beats += int(np.nansum(b == 1.0))
        n += int((~np.isnan(b)).sum())
        if f"{strategy}_left" in sel:
            left += int((sel[f"{strategy}_left"].astype(float) == 1.0).sum())
    return {"beats": beats, "n": n, "rate": (beats / n) if n else float("nan"), "answered": answered, "questions": questions, "left": left}


def _num(v) -> float | None:
    """A finite float, or None for None or NaN (a NaN becomes None after the JSON round trip)."""
    if v is None:
        return None
    v = float(v)
    return None if math.isnan(v) or math.isinf(v) else v


def left_share(left, picks) -> float | None:
    return (int(left) / int(picks)) if picks else None


def choose_weights(rows: list[dict]) -> tuple[float, float]:
    """WEIGHTS_RULE. Rows need lam, kappa, tune_beat, tune_left, tune_picks.

    Beat rate drops picks that left the covered leagues, so a cell that loses many picks could win on its
    survivors alone; the left-share cap keeps such a cell out of the choice.
    """
    by_key = {(float(r["lam"]), float(r["kappa"])): r for r in rows}
    d = by_key.get(PRIOR_WEIGHTS)
    d_share = left_share(d.get("tune_left", 0), d.get("tune_picks", 0)) if d else None
    if d_share is None:
        return PRIOR_WEIGHTS
    qualified = []
    for r in rows:
        share = left_share(r.get("tune_left", 0), r.get("tune_picks", 0))
        if share is not None and share <= d_share + LEFT_MARGIN + TIE_TOL:
            qualified.append(r | {"key": (float(r["lam"]), float(r["kappa"]))})
    if not qualified:
        return PRIOR_WEIGHTS
    return choose(qualified, "key", PRIOR_WEIGHTS, "tune_beat")


def choose(rows: list[dict], key: str, default, score: str) -> object:
    """The row key with the highest `score`; ties within TIE_TOL go to `default`, else to the first in grid order."""
    valid = [r for r in rows if _num(r.get(score)) is not None]
    if not valid:
        return default
    best = max(_num(r[score]) for r in valid)
    tied = [r[key] for r in valid if abs(_num(r[score]) - best) <= TIE_TOL]
    return default if default in tied else tied[0]


# ---------------------------------------------------------------- parts


def weights_part(con: duckdb.DuckDBPyConnection, log=print) -> dict:
    windows = default_windows(con, TUNE + HOLDOUT, log)
    tune = [w for w in windows if w.as_of.year in TUNE]
    hold = [w for w in windows if w.as_of.year in HOLDOUT]
    t_rates, h_rates = weight_grid_rates(tune), weight_grid_rates(hold)
    if not any(r["n"] for r in t_rates):
        raise RuntimeError("the backtest windows hold no weight-grid picks: their checkpoints predate the grid; rerun `tda backtest --fresh`")
    rows = []
    for t, h in zip(t_rates, h_rates):
        rows.append(
            {
                "lam": t["lam"], "kappa": t["kappa"],
                "tune_beat": t["beat_rate"], "tune_n": t["n"],
                "holdout_beat": h["beat_rate"], "holdout_n": h["n"],
                "tune_left": t["left"], "tune_picks": t["picks"], "holdout_left": h["left"], "holdout_picks": h["picks"],
            }
        )  # fmt: skip
    agent_tune, agent_hold = beat_counts(tune), beat_counts(hold)
    by_year = {
        str(w.as_of.year): [{k: r[k] for k in ("lam", "kappa", "beats", "n", "left", "picks")} for r in w.weight_grid] for w in windows
    }
    return {"part": "weights", "rows": rows, "agent_tune": agent_tune, "agent_holdout": agent_hold, "by_year": by_year}


def minutes_part(con: duckdb.DuckDBPyConnection, value: int, log=print) -> dict:
    if value == DEFAULT_MINUTES:
        windows = default_windows(con, TUNE, log)
    else:
        windows = [variant_window(con, y, min_minutes=value, log=log) for y in TUNE]
    b = beat_counts(windows)
    sizes = [w.counts.get("agent_pool_size", w.counts.get("pool_size")) for w in windows]
    row = {
        "value": int(value),
        "tune_beat": b["rate"],
        "tune_n": b["n"],
        "pool_size_mean": float(np.mean(sizes)),
        "answered": b["answered"],
        "questions": b["questions"],
        "left": b["left"],
        "by_year": {str(w.as_of.year): beat_counts([w]) | {"pool_size": w.counts.get("agent_pool_size", w.counts.get("pool_size"))} for w in windows},
    }
    return {"part": "minutes", "value": int(value), "rows": [row]}


def horizon_part(con: duckdb.DuckDBPyConnection, value: int, log=print) -> dict:
    if value == DEFAULT_HORIZON:
        windows = default_windows(con, TUNE, log)
    else:
        windows = [variant_window(con, y, horizon_months=value, log=log) for y in TUNE]
    a, s = beat_counts(windows, "agent"), beat_counts(windows, "actual_signing")
    row = {
        "value": int(value),
        "agent_beat": a["rate"],
        "actual_beat": s["rate"],
        "n": a["n"],
        "actual_n": s["n"],
        "answered": a["answered"],
        "bundles": {str(w.as_of.year): {"train_as_ofs": w.bundle_info.get("train_as_ofs"), "calibration_as_of": w.bundle_info.get("calibration_as_of")} for w in windows},
    }
    return {"part": "horizon", "value": int(value), "rows": [row]}


# ---------------------------------------------------------------- beat floor (pre-registered, see FLOOR_RULE)


def _theta_name(theta: float) -> str:
    return f"{float(theta):g}"


def floor_ex_ante_frame(df):
    """Only the Step 0 columns of `df`: the ids and decision-time figures, never an outcome."""
    cols = [c for c in FLOOR_EX_ANTE if c in df] + [f"{floor_key(t)}_{x}" for t in FLOOR_THETAS for x in FLOOR_EX_ANTE_CELL
                                                    if f"{floor_key(t)}_{x}" in df]  # fmt: skip
    return df[cols].copy()


def floor_step0(ex) -> dict:
    """Step 0 on an ex-ante frame (`floor_ex_ante_frame`) of solved sign_one questions: per theta, the share of
    picks that change against the comparator, the feasible-set size, the new pick's age and price / budget, the
    share equal to Youngest's pick, distinct (window, player) picks, and the picks' w."""
    import pandas as pd

    def mean(x):
        x = pd.to_numeric(pd.Series(x), errors="coerce")
        return float(x.mean()) if x.notna().any() else None

    a = ex["agent_id"].astype(float)
    comp = {
        "questions": int(len(ex)),
        "distinct": int(len(set(zip(ex["as_of"].astype(str), a)))) if len(ex) else 0,
        "age_mean": mean(ex.get("agent_age")),
        "price_budget_mean": mean(ex["agent_price_eur"].astype(float) / ex["budget_eur"].astype(float)) if len(ex) else None,
        "w_mean": mean(ex.get("agent_w")),
        "equals_youngest": mean((a == ex["youngest_id"].astype(float)).astype(float)) if len(ex) else None,
        "feasible_mean": mean(ex.get("agent_feasible")),
        "feasible_median": float(ex["agent_feasible"].median()) if "agent_feasible" in ex and ex["agent_feasible"].notna().any() else None,
        "W_mean": mean(ex.get("floor_W")),
    }
    rows = []
    for t in FLOOR_THETAS:
        k = floor_key(t)
        if f"{k}_id" not in ex:
            continue
        ids = ex[f"{k}_id"].astype(float)
        has = ids.notna()
        changed = has & (ids != a)
        pb = ex[f"{k}_ask_eur"].astype(float) / ex["budget_eur"].astype(float)
        rows.append({
            "theta": float(t),
            "questions": int(has.sum()),
            "changed": int(changed.sum()),
            "changed_share": float(changed.sum() / has.sum()) if has.any() else None,
            "feasible_mean": mean(ex.loc[has, f"{k}_feasible"]),
            "feasible_median": float(ex.loc[has, f"{k}_feasible"].median()) if has.any() else None,
            "age_mean": mean(ex.loc[has, f"{k}_age"]),
            "new_pick_age_mean": mean(ex.loc[changed, f"{k}_age"]),
            "comparator_age_on_changed": mean(ex.loc[changed, "agent_age"]),
            "price_budget_mean": mean(pb[has]),
            "new_pick_price_budget_mean": mean(pb[changed]),
            "comparator_price_budget_on_changed": mean((ex["agent_price_eur"].astype(float) / ex["budget_eur"].astype(float))[changed]),
            "equals_youngest": mean((ids[has] == ex.loc[has, "youngest_id"].astype(float)).astype(float)),
            "distinct": int(len(set(zip(ex.loc[has, "as_of"].astype(str), ids[has])))),
            "w_mean": mean(ex.loc[has, f"{k}_w"]),
        })  # fmt: skip
    return {"comparator": comp, "rows": rows}


def choose_primary_theta(step0_pooled: dict) -> float:
    """FLOOR_RULE, Step 0: 0.90, or 0.95 if 0.90 changes fewer than 30% of the tune picks. Reads Step 0 only."""
    r = next((r for r in step0_pooled["rows"] if math.isclose(r["theta"], FLOOR_PRIMARY)), None)
    if r is None or r["changed_share"] is None:
        raise ValueError("Step 0 has no row for the primary theta 0.90")
    return FLOOR_FALLBACK if r["changed_share"] < FLOOR_MIN_CHANGED - TIE_TOL else FLOOR_PRIMARY


def _vc_ll(df, prefix: str, id_col: str) -> np.ndarray:
    """Value created with a leaver worth 0 at 24 months (minus his price); 0 when there is no pick
    (report.value_created_ll, for any pick prefix)."""
    vc, price, left = st._f(df[f"{prefix}_value_created"]), st._f(df[f"{prefix}_price_eur"]), st._left(df[f"{prefix}_left"]) == 1
    out = np.where(left, -price, vc)
    return np.where(np.isnan(st._f(df[id_col])), 0.0, out).astype(float)


def _floor_arrays(df, prefix: str, id_col: str) -> dict:
    left = st._left(df[f"{prefix}_left"])
    beat = st._f(df[f"{prefix}_beat"])
    return {
        "beat_ll": np.where(np.isnan(left), np.nan, np.where(left == 1, 0.0, beat)),
        "left_share": left,
        "minutes_share": np.where(np.isnan(left), np.nan, st._f(df[f"{prefix}_minutes_share"])),
        "value_per_budget": _vc_ll(df, prefix, id_col),
    }


def floor_compare(df, theta: float, resamples: int = st.RESAMPLES, seed: int = st.SEED) -> dict:
    """Candidate (the floor at `theta`) minus the comparator (the agent's pick), `paired_compare`."""
    return {"theta": float(theta)} | paired_compare(df, floor_key(theta), resamples, seed)


def paired_compare(df, k: str, resamples: int = st.RESAMPLES, seed: int = st.SEED) -> dict:
    """Candidate (the stored cell with column prefix `k`) minus the comparator (the agent's pick) on the questions
    where both picked, paired linked-pick cluster bootstrap (stats.ClusterResampler, the pair's groups: agent's
    pick, candidate's pick and the real signing). Beat rate counts leavers as losses; value per budget EUR is the
    sum of value created (a leaver worth 0) over the sum of budgets."""
    both = df["agent_id"].notna() & df[f"{k}_id"].notna()
    d = df[both].reset_index(drop=True)
    out = {"n": int(len(d))}
    if not len(d):
        return out | {"metrics": {}, "groups": 0}
    rs = st.ClusterResampler(d, resamples, seed, id_cols={k: f"{k}_id"})
    M = rs.M(("pair", k))
    a, c = _floor_arrays(d, "agent", "agent_id"), _floor_arrays(d, k, f"{k}_id")
    budget = st._f(d["budget_eur"])
    ones = np.ones(len(d))
    metrics = {}
    for m in ("beat_ll", "left_share", "minutes_share", "value_per_budget"):
        # paired: only questions where both picks have a figure (a pick whose stay is unknown has none)
        ok = ~np.isnan(a[m]) & ~np.isnan(c[m])
        xa, xc = np.where(ok, a[m], np.nan), np.where(ok, c[m], np.nan)
        if not ok.any():
            metrics[m] = {"n": 0}
            continue
        if m == "value_per_budget":
            b = np.where(ok, budget, 0.0)
            xa0, xc0 = np.where(ok, xa, 0.0), np.where(ok, xc, 0.0)
            with np.errstate(invalid="ignore", divide="ignore"):
                pa, pc = float(xa0.sum() / b.sum()), float(xc0.sum() / b.sum())
                ba, bc = (M @ xa0) / (M @ b), (M @ xc0) / (M @ b)
        else:
            pa, ba = st._stat(xa, ones, M, median=False)
            pc, bc = st._stat(xc, ones, M, median=False)
        lo, hi = st._interval(bc - ba)
        metrics[m] = {"n": int(ok.sum()), "comparator": pa, "candidate": pc, "diff": pc - pa, "lo": lo, "hi": hi}
    return out | {"metrics": metrics, "groups": rs.units(("pair", k))}


def floor_guards_year(comp: dict) -> dict:
    """The guards of FLOOR_RULE on one tune year's comparison (`floor_compare`): left share, candidate minus
    comparator point estimate, no more than FLOOR_LEFT_MARGIN; value per budget EUR and minutes share not behind,
    each meaning the 95% interval of candidate minus comparator is not entirely below zero. A metric with no
    figure fails its guard."""
    m = comp.get("metrics") or {}

    def not_behind(x):
        return bool(x) and _num(x.get("hi")) is not None and not (x["hi"] < 0)

    left = m.get("left_share")
    return {
        "left": bool(left) and _num(left.get("diff")) is not None and left["diff"] <= FLOOR_LEFT_MARGIN + TIE_TOL,
        "value_per_budget": not_behind(m.get("value_per_budget")),
        "minutes_share": not_behind(m.get("minutes_share")),
    }


def floor_guards(by_year: dict) -> dict:
    """The guards per tune year (spec Addendum): {"2018": {guard: holds}, "2019": {...}}. A tune year with no
    comparison has every guard failed."""
    return {str(y): floor_guards_year(by_year.get(str(y)) or {}) for y in TUNE}


def floor_guards_hold(guards: dict) -> bool:
    """Every guard holds in every tune year: a breach in either year blocks adoption and the option."""
    return all(str(y) in guards and all(guards[str(y)].values()) for y in TUNE)


def floor_decision(by_year: dict, guards: dict) -> str:
    """FLOOR_RULE, Step 1: "adopted", "option" (tested, not adopted as default; ships as a user-set option) or
    "not_adopted". `guards` is `floor_guards(by_year)`, per tune year."""
    beats = [((by_year.get(str(y)) or {}).get("metrics") or {}).get("beat_ll") for y in TUNE]
    if any(b is None or _num(b.get("lo")) is None for b in beats):
        return "not_adopted"
    ok = floor_guards_hold(guards)
    if ok and all(b["lo"] > 0 for b in beats):
        return "adopted"
    if ok and all(b["diff"] > 0 for b in beats):
        return "option"
    return "not_adopted"


def floor_step0b(df) -> dict:
    """Step 0b, diagnostic only (never used to choose): the pure ratio pick's beat rate (valued, and leavers as
    losses), left share, age and share equal to Youngest's pick."""
    if "ratio_id" not in df or not len(df):
        return {"n": 0}
    has = df["ratio_id"].notna()
    d = df[has]
    left = st._left(d["ratio_left"])
    beat = st._f(d["ratio_beat"])
    ll = np.where(np.isnan(left), np.nan, np.where(left == 1, 0.0, beat))
    a_left = st._left(d["agent_left"])
    a_ll = np.where(np.isnan(a_left), np.nan, np.where(a_left == 1, 0.0, st._f(d["agent_beat"])))

    def m(x):
        return float(np.nanmean(x)) if (~np.isnan(x)).any() else None

    return {
        "n": int(len(d)),
        "beat_valued": m(beat), "beat_ll": m(ll), "left_share": m(left),
        "age_mean": m(st._f(d["ratio_age"])),
        "equals_youngest": float((d["ratio_id"].astype(float) == d["youngest_id"].astype(float)).mean()),
        "equals_agent": float((d["ratio_id"].astype(float) == d["agent_id"].astype(float)).mean()),
        "agent_beat_ll": m(a_ll),
    }  # fmt: skip


def floor_comparator_weights() -> tuple[float, float, float]:
    """The comparator is the agent's own pick, made at the `Weights()` default. The rule fixes it at lam 0.5,
    kappa 0, theta 0 (the floor cells' lam and kappa, no floor) and price_left false (the cells pin it); raise if the
    default has moved, so Step 1 never compares the floor with an agent at other weights."""
    w = Weights()
    got = (float(w.lam), float(w.kappa), float(w.theta))
    want = (float(FLOOR_WEIGHTS[0]), float(FLOOR_WEIGHTS[1]), 0.0)
    if w.price_left:  # the floor cells pin price_left False; an agent that prices leaving is another comparator
        raise RuntimeError("the floor test's comparator has price_left false, but Weights() prices leaving: the "
                           "agent's stored pick is not the comparator the rule names")  # fmt: skip
    if got != want:
        raise RuntimeError(f"the floor test's comparator is lam, kappa, theta = {want}, but Weights() is {got}: the "
                           "agent's stored pick is not the comparator the rule names")  # fmt: skip
    return got


def floor_step0_path(con: duckdb.DuckDBPyConnection) -> Path:
    """Step 0's own file, next to the floor part's: written before Step 1 loads any outcome column."""
    return sweep_dir(con) / "floor-step0.json"


def floor_step0_part(ex_by_year: dict) -> dict:
    """Step 0 on ex-ante frames only (`floor_ex_ante_frame` per tune year): per theta and year, and pooled, and
    the primary theta the rule fixes from the pooled row."""
    import pandas as pd

    pooled = floor_step0(pd.concat(ex_by_year.values(), ignore_index=True))
    return {"pooled": pooled, "by_year": {y: floor_step0(f) for y, f in ex_by_year.items()},
            "primary_theta": choose_primary_theta(pooled)}  # fmt: skip


def floor_part(con: duckdb.DuckDBPyConnection, log=print) -> dict:
    """The floor test (FLOOR_RULE) on the 2018 and 2019 windows only, from the default checkpoints.

    Order, as the rule fixes it: (1) the comparator weights are checked; (2) the windows are loaded (stale
    checkpoints are recomputed by `run_backtest`, outcomes included, but nothing below reads them yet); (3) Step 0
    runs on the ex-ante projection alone and is written to `floor_step0_path`; (4) only then are the full frames,
    with outcome columns, built for Step 0b and Step 1, and Step 1 takes the primary theta from the file."""
    import pandas as pd

    floor_comparator_weights()
    windows = [w for w in default_windows(con, TUNE, log) if w.as_of.year in TUNE]
    if sorted(w.as_of.year for w in windows) != list(TUNE):
        raise RuntimeError(f"the floor test needs one default window per tune year {TUNE}")
    # Step 0: ex-ante columns only
    ex = {str(w.as_of.year): floor_ex_ante_frame(st.sign_one_frame([w])[0]) for w in windows}
    if any(f"{floor_key(FLOOR_PRIMARY)}_id" not in f or "agent_feasible" not in f for f in ex.values()):
        raise RuntimeError("the backtest windows hold no beat-floor picks: their checkpoints predate the floor; rerun `tda backtest`")
    step0 = floor_step0_part(ex)
    path = floor_step0_path(con)
    _write_json(path, step0 | {"rule": FLOOR_RULE, "data_version": data_version(con), "source": source_tag(), "generated": _now()})
    log(f"wrote {_rel(path)} (Step 0, primary theta {step0['primary_theta']:g})")
    primary = float(json.loads(path.read_text())["primary_theta"])
    del ex
    # Step 0b (diagnostic) and Step 1: outcome columns are read from here on
    frames = {str(w.as_of.year): st.sign_one_frame([w])[0] for w in windows}
    pooled_df = pd.concat(frames.values(), ignore_index=True)
    step0b = {"pooled": floor_step0b(pooled_df), "by_year": {y: floor_step0b(f) for y, f in frames.items()}}
    tests = {}
    for t in FLOOR_THETAS:
        by_year = {y: floor_compare(f, t) for y, f in frames.items()}
        tests[_theta_name(t)] = {"by_year": by_year, "pooled": floor_compare(pooled_df, t), "guards": floor_guards(by_year)}
    # the rule applies to the primary theta only; the others stay a sensitivity table with no verdict
    decision = floor_decision(tests[_theta_name(primary)]["by_year"], tests[_theta_name(primary)]["guards"])
    return {
        "part": "floor", "rule": FLOOR_RULE, "weights": {"lam": FLOOR_WEIGHTS[0], "kappa": FLOOR_WEIGHTS[1], "theta": 0.0},
        "thetas": [float(t) for t in FLOOR_THETAS], "tune_years": TUNE,
        "step0": {"pooled": step0["pooled"], "by_year": step0["by_year"]}, "step0_file": path.name,
        "primary_theta": primary, "step0b": step0b, "tests": tests,
        "decision": decision,
        "resamples": st.RESAMPLES, "seed": st.SEED,
    }  # fmt: skip


# ---------------------------------------------------------------- pricing the chance of leaving (see LEFT_RULE)


def left_ex_ante_frame(df):
    """Only the left test's Step 0 columns of `df`: the ids and decision-time figures, never an outcome."""
    cols = [c for c in LEFT_EX_ANTE if c in df] + [f"{LEFT_KEY}_{x}" for x in LEFT_EX_ANTE_CELL if f"{LEFT_KEY}_{x}" in df]
    return df[cols].copy()


def left_step0(ex) -> dict:
    """Step 0 on an ex-ante frame (`left_ex_ante_frame`) of solved sign_one questions, both arms: questions, the
    share of picks that change, and the mean p_left, age and price / budget of the picks (all of them, and on the
    changed questions only). A missing p_left is left out of the means and counted (`p_left_missing`)."""
    import pandas as pd

    def mean(x):
        x = pd.to_numeric(pd.Series(x), errors="coerce")
        return float(x.mean()) if x.notna().any() else None

    a = ex["agent_id"].astype(float)
    c = ex[f"{LEFT_KEY}_id"].astype(float)
    has = a.notna() & c.notna()
    changed = has & (c != a)
    budget = ex["budget_eur"].astype(float)
    arms = {
        "comparator": {"p_left": ex["agent_p_left"], "age": ex["agent_age"], "pb": ex["agent_price_eur"].astype(float) / budget,
                       "ids": a},
        "candidate": {"p_left": ex[f"{LEFT_KEY}_p_left"], "age": ex[f"{LEFT_KEY}_age"],
                      "pb": ex[f"{LEFT_KEY}_ask_eur"].astype(float) / budget, "ids": c},
    }  # fmt: skip
    out = {
        "questions": int(has.sum()),
        "changed": int(changed.sum()),
        "changed_share": float(changed.sum() / has.sum()) if has.any() else None,
    }
    for arm, x in arms.items():
        out[arm] = {
            "p_left_mean": mean(x["p_left"][has]), "age_mean": mean(x["age"][has]), "price_budget_mean": mean(x["pb"][has]),
            "p_left_mean_changed": mean(x["p_left"][changed]), "age_mean_changed": mean(x["age"][changed]),
            "price_budget_mean_changed": mean(x["pb"][changed]),
            "distinct": int(len(set(zip(ex.loc[has, "as_of"].astype(str), x["ids"][has])))),
            # the means skip a missing p_left; the objective reads it as 0 (a certain stayer)
            "p_left_missing": int(pd.to_numeric(x["p_left"][has], errors="coerce").isna().sum()),
        }  # fmt: skip
    return out


def left_step0_part(ex_by_year: dict) -> dict:
    """Step 0 per tune year and pooled, on ex-ante frames only."""
    import pandas as pd

    return {"pooled": left_step0(pd.concat(ex_by_year.values(), ignore_index=True)),
            "by_year": {y: left_step0(f) for y, f in ex_by_year.items()}}  # fmt: skip


def left_step0_path() -> Path:
    """Step 0's own file, written before Step 1 loads any outcome column (the design names reports/left_step0.json)."""
    return settings.reports_dir / "left_step0.json"


def left_comparator_weights() -> tuple[float, float, float, bool]:
    """The comparator is the agent's own pick, made at the `Weights()` default. The rule fixes it at lam 0.5,
    kappa 0, theta 0, price_left false; raise if the default has moved, so Step 1 never compares the candidate with
    an agent at other weights (or one that already prices leaving)."""
    w = Weights()
    got = (float(w.lam), float(w.kappa), float(w.theta), bool(w.price_left))
    want = (float(LEFT_WEIGHTS[0]), float(LEFT_WEIGHTS[1]), 0.0, False)
    if got != want:
        raise RuntimeError(f"the left test's comparator is lam, kappa, theta, price_left = {want}, but Weights() is {got}: "
                           "the agent's stored pick is not the comparator the rule names")  # fmt: skip
    return got


def _left_years_only(frames: dict) -> None:
    """Refuse any frame holding a question outside the tune windows 2018 and 2019 (LEFT_YEARS)."""
    import pandas as pd

    for y, f in frames.items():
        years = set(pd.to_datetime(f["as_of"].astype(str)).dt.year) if len(f) else set()
        if int(y) not in LEFT_YEARS or not years <= {int(y)}:
            raise RuntimeError(f"the left test reads the {LEFT_YEARS} windows only; got {y} holding {sorted(years)}")


def left_compare(df, resamples: int = st.RESAMPLES, seed: int = st.SEED) -> dict:
    """Candidate (price_left on) minus the comparator (the agent's pick), `paired_compare`."""
    return paired_compare(df, LEFT_KEY, resamples, seed)


def left_guards_year(comp: dict) -> dict:
    """The guards of LEFT_RULE on one tune year's comparison: value per budget EUR and minutes share not behind,
    each meaning the 95% interval of candidate minus comparator is not entirely below zero. A metric with no figure
    fails its guard. (The left share difference is reported, not a guard.)"""
    m = comp.get("metrics") or {}

    def not_behind(x):
        return bool(x) and _num(x.get("hi")) is not None and not (x["hi"] < 0)

    return {"value_per_budget": not_behind(m.get("value_per_budget")), "minutes_share": not_behind(m.get("minutes_share"))}


def left_guards(by_year: dict) -> dict:
    """The guards per tune year; a tune year with no comparison has every guard failed."""
    return {str(y): left_guards_year(by_year.get(str(y)) or {}) for y in LEFT_YEARS}


def left_decision(by_year: dict, guards: dict) -> str:
    """LEFT_RULE, Step 1: "adopted", "option" (not the default; ships as a user-set option) or "not_adopted"."""
    beats = [((by_year.get(str(y)) or {}).get("metrics") or {}).get("beat_ll") for y in LEFT_YEARS]
    if any(b is None or _num(b.get("lo")) is None for b in beats):
        return "not_adopted"
    ok = all(str(y) in guards and all(guards[str(y)].values()) for y in LEFT_YEARS)
    if ok and all(b["lo"] > 0 for b in beats):
        return "adopted"
    if ok and all(b["diff"] > 0 for b in beats):
        return "option"
    return "not_adopted"


def _keep_other_step0(path: Path, dv: str, src: str, log=print) -> None:
    """A Step 0 file written from other data or code is kept beside the new one, as
    left_step0-<its data_version>-<its source>.json, never overwritten. The same data and code give the same Step 0
    (it is deterministic), so that file is rewritten in place."""
    if not path.exists():
        return
    try:
        old = json.loads(path.read_text())
    except (OSError, ValueError):
        old = {}
    odv, osrc = str(old.get("data_version", "unknown")), str(old.get("source", "unknown"))
    if (odv, osrc) == (dv, src):
        return
    kept = path.with_name(f"{path.stem}-{odv}-{osrc}{path.suffix}")
    path.replace(kept)
    log(f"kept the earlier Step 0 (data {odv}, source {osrc}) as {_rel(kept)}")


def left_part(con: duckdb.DuckDBPyConnection, log=print) -> dict:
    """The left test (LEFT_RULE) on the 2018 and 2019 windows only, from the default checkpoints.

    Order, as the rule fixes it: (1) the comparator weights are checked; (2) the windows are loaded (stale
    checkpoints are recomputed by `run_backtest`, outcomes included, but nothing below reads them yet) and any
    window other than 2018 and 2019 is refused; (3) Step 0 runs on the ex-ante projection alone and is written to
    `left_step0_path`; (4) only then are the full frames, with outcome columns, built for Step 1."""
    import pandas as pd

    left_comparator_weights()
    if tuple(TUNE) != LEFT_YEARS:
        raise RuntimeError(f"the left test is fixed on the {LEFT_YEARS} windows; the tune years are now {TUNE}")
    windows = default_windows(con, list(LEFT_YEARS), log)
    if sorted(w.as_of.year for w in windows) != list(LEFT_YEARS):
        raise RuntimeError(f"the left test reads one default window per year in {LEFT_YEARS} and no other; got "
                           f"{sorted(w.as_of.year for w in windows)}")  # fmt: skip
    # Step 0: ex-ante columns only
    ex = {str(w.as_of.year): left_ex_ante_frame(st.sign_one_frame([w])[0]) for w in windows}
    _left_years_only(ex)
    if any(f"{LEFT_KEY}_id" not in f or "agent_p_left" not in f for f in ex.values()):
        raise RuntimeError("the 2018 and 2019 windows hold no price_left picks: their checkpoints predate the option. "
                           "`tda sweep --part left` recomputes a stale window itself; do not run `tda backtest` "
                           "(2018 to 2023, holdout included) before the decision")  # fmt: skip
    step0 = left_step0_part(ex)
    path = left_step0_path()
    dv, src = data_version(con), source_tag()
    _keep_other_step0(path, dv, src, log)
    _write_json(path, step0 | {"rule": LEFT_RULE, "data_version": dv, "source": src, "generated": _now()})
    log(f"wrote {_rel(path)} (Step 0 of the left test, before any outcome is read)")
    del ex
    # Step 1: outcome columns are read from here on
    frames = {str(w.as_of.year): st.sign_one_frame([w])[0] for w in windows}
    _left_years_only(frames)
    by_year = {y: left_compare(f) for y, f in frames.items()}
    pooled = left_compare(pd.concat(frames.values(), ignore_index=True))
    guards = left_guards(by_year)
    return {
        "part": "left", "rule": LEFT_RULE,
        "comparator": {"lam": LEFT_WEIGHTS[0], "kappa": LEFT_WEIGHTS[1], "theta": 0.0, "price_left": False},
        "candidate": {"lam": LEFT_WEIGHTS[0], "kappa": LEFT_WEIGHTS[1], "theta": 0.0, "price_left": True},
        "tune_years": list(LEFT_YEARS), "step0": step0, "step0_file": _rel(path).as_posix(),
        "by_year": by_year, "pooled": pooled, "guards": guards, "decision": left_decision(by_year, guards),
        "resamples": st.RESAMPLES, "seed": st.SEED,
    }  # fmt: skip


def grid_of(part: str) -> tuple:
    return {"minutes": MINUTES_GRID, "horizon": HORIZON_GRID}.get(part, ())


def run_part(part: str, value: int | None = None, *, con: duckdb.DuckDBPyConnection | None = None, log=print) -> list[Path]:
    """Run one part (all its values, or one `value`) and write each partial file. Returns the paths."""
    from backend.data.duck import open_duck

    own = con is None
    con = con or open_duck()
    try:
        if part == "weights":
            if value is not None:
                raise ValueError("the weights part has no --value: one backtest run holds every cell")
            jobs = [(None, lambda: weights_part(con, log))]
        elif part == "floor":
            if value is not None:
                raise ValueError("the floor part has no --value: one backtest run holds every theta")
            jobs = [(None, lambda: floor_part(con, log))]
        elif part == "left":
            if value is not None:
                raise ValueError("the left part has no --value: one backtest run holds both arms")
            jobs = [(None, lambda: left_part(con, log))]
        elif part in ("minutes", "horizon"):
            values = grid_of(part) if value is None else (int(value),)
            bad = [v for v in values if v not in grid_of(part)]
            if bad:
                raise ValueError(f"{part} values {bad} are not on the grid {grid_of(part)}")
            fn = minutes_part if part == "minutes" else horizon_part
            jobs = [(v, (lambda v=v: fn(con, v, log))) for v in values]
        else:
            raise ValueError(f"unknown sweep part {part!r}; expected one of {PARTS + ON_REQUEST}")
        paths = []
        for v, job in jobs:
            res = job() | {"data_version": data_version(con), "source": source_tag(), "generated": _now()}
            path = part_path(con, part, v)
            _write_json(path, res)
            log(f"wrote {_rel(path)}")
            paths.append(path)
        return paths
    finally:
        if own:
            con.close()


# ---------------------------------------------------------------- assemble


def _rel(path: Path) -> Path:
    return path.relative_to(settings.root) if path.is_relative_to(settings.root) else path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, obj) -> None:
    from backend.backtest.report import _clean

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")  # pid: parallel processes may write the same part
    tmp.write_text(json.dumps(_clean(obj), allow_nan=False, indent=2))
    os.replace(tmp, path)


def load_parts(con: duckdb.DuckDBPyConnection) -> tuple[dict, list[str]]:
    """{'weights': partial, 'minutes': {value: partial}, 'horizon': {value: partial}} and the missing commands."""
    parts: dict = {"minutes": {}, "horizon": {}}
    missing = []
    p = part_path(con, "weights")
    if p.exists():
        parts["weights"] = json.loads(p.read_text())
    else:
        missing.append("uv run tda sweep --part weights")
    for part in ("minutes", "horizon"):
        for v in grid_of(part):
            p = part_path(con, part, v)
            if p.exists():
                parts[part][v] = json.loads(p.read_text())
            else:
                missing.append(f"uv run tda sweep --part {part} --value {v}")
    # optional: the floor test is reported when its part exists; sweep.md says how to run it otherwise
    p = part_path(con, "floor")
    if p.exists():
        parts["floor"] = json.loads(p.read_text())
    # optional, run on request only: the left test's section appears once its part exists
    p = part_path(con, "left")
    if p.exists():
        parts["left"] = json.loads(p.read_text())
    return parts, missing


def assemble_payload(parts: dict, data_version_: str, generated: str | None = None) -> dict:
    """sweep.json in the contract schema (Shared interface 2), from the partial results."""
    w = parts["weights"]
    keys = ("lam", "kappa", "tune_beat", "tune_n", "holdout_beat", "holdout_n", "tune_left", "holdout_left")
    grid = [{k: r.get(k) for k in keys} for r in w["rows"]]
    chosen_w = choose_weights(w["rows"])
    mrows = [parts["minutes"][v]["rows"][0] for v in MINUTES_GRID]
    mgrid = [{k: r[k] for k in ("value", "tune_beat", "tune_n", "pool_size_mean")} for r in mrows]
    hrows = [parts["horizon"][v]["rows"][0] for v in HORIZON_GRID]
    hgrid = [{k: r[k] for k in ("value", "agent_beat", "actual_beat", "n")} for r in hrows]
    check_defaults_agree(grid, mgrid, hgrid)
    return {
        "generated": generated or _now(),
        "data_version": data_version_,
        "tune_years": TUNE,
        "holdout_years": HOLDOUT,
        "weights": {
            "default": {"lam": PRIOR_WEIGHTS[0], "kappa": PRIOR_WEIGHTS[1]},
            "chosen": {"lam": chosen_w[0], "kappa": chosen_w[1]},
            "adopted": {"lam": ADOPTED_WEIGHTS[0], "kappa": ADOPTED_WEIGHTS[1]},
            "rule": WEIGHTS_RULE,
            "grid": grid,
        },
        "min_minutes": {
            "default": DEFAULT_MINUTES,
            "chosen": choose(mgrid, "value", DEFAULT_MINUTES, "tune_beat"),
            "rule": MINUTES_RULE,
            "grid": mgrid,
        },
        "horizon_months": {"default": DEFAULT_HORIZON, "role": HORIZON_ROLE, "grid": hgrid},
    } | ({"beat_floor": floor_payload(parts["floor"])} if parts.get("floor") else {}) | (
        {"price_left": left_payload(parts["left"])} if parts.get("left") else {})


def floor_payload(f: dict) -> dict:
    """The floor part's figures for sweep.json: the rule, Step 0, the primary theta, Step 1 per tune year, the
    guards and the decision, and the other thetas as sensitivity rows."""
    return {k: f.get(k) for k in ("rule", "weights", "thetas", "tune_years", "step0", "step0_file", "primary_theta", "step0b",
                                   "tests", "decision", "resamples", "seed")}  # fmt: skip


def left_payload(f: dict) -> dict:
    """The left part's figures for sweep.json: the rule, both arms, Step 0, Step 1 per tune year and pooled, the
    guards and the decision."""
    return {k: f.get(k) for k in ("rule", "comparator", "candidate", "tune_years", "step0", "step0_file", "by_year", "pooled",
                                   "guards", "decision", "resamples", "seed")}  # fmt: skip


def check_defaults_agree(wgrid: list[dict], mgrid: list[dict], hgrid: list[dict]) -> None:
    """The default row of each part is the same agent on the same windows: same beat rate and n. The weight
    grid's row for it is the adopted cell, since the backtest and the other parts run at `Weights()`."""
    wd = next(r for r in wgrid if (r["lam"], r["kappa"]) == ADOPTED_WEIGHTS)
    md = next(r for r in mgrid if r["value"] == DEFAULT_MINUTES)
    hd = next(r for r in hgrid if r["value"] == DEFAULT_HORIZON)
    got = {"weights": (wd["tune_beat"], wd["tune_n"]), "minutes": (md["tune_beat"], md["tune_n"]), "horizon": (hd["agent_beat"], hd["n"])}
    if any(_num(b) is None or not n for b, n in got.values()):
        raise ValueError(f"a default row has no labelled picks, so the sweep has nothing to compare: {got}")
    if len({(round(_num(b), 12), int(n)) for b, n in got.values()}) != 1:
        raise ValueError(f"the default rows disagree (partials from different runs?): {got}")


def assemble(con: duckdb.DuckDBPyConnection | None = None, *, out_dir: Path | None = None, log=print) -> tuple[Path, Path]:
    from backend.data.duck import open_duck

    own = con is None
    con = con or open_duck()
    try:
        parts, missing = load_parts(con)
        if missing:
            raise FileNotFoundError("sweep parts missing for this data and code version; run:\n  " + "\n  ".join(missing))
        dv = data_version(con)
        payload = assemble_payload(parts, dv)
        out_dir = out_dir or settings.reports_dir
        js = out_dir / "sweep.json"
        _write_json(js, payload)
        md = out_dir / "sweep.md"
        text = render_markdown(payload, parts)
        if "\u2014" in text:
            raise ValueError("sweep text contains an em dash")
        md.write_text(text)
        log(f"wrote {_rel(js)}, {_rel(md)}")
        return js, md
    finally:
        if own:
            con.close()


# ---------------------------------------------------------------- markdown


def _pct(v, digits: int = 1) -> str:
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{100 * v:.{digits}f}%"


def _se(p, n) -> float:
    return math.sqrt(p * (1 - p) / n) if n and p is not None and 0 <= p <= 1 else float("nan")


def _int(v) -> str:
    """A count or mean as a whole number with thousands separators; n/a for None or NaN."""
    v = _num(v)
    return "n/a" if v is None else f"{v:,.0f}"


def render_markdown(payload: dict, parts: dict, model: str | None = None) -> str:
    """sweep.md. `model` is the price model the parts were computed with; default `price.PRICE_MODEL`,
    which is right for `assemble`: it loads parts from the directory keyed by that model (`source_tag`)."""
    from backend.backtest.report import price_definition

    model = model or price.PRICE_MODEL
    dv, tune, hold = payload["data_version"], payload["tune_years"], payload["holdout_years"]
    W, M, H = payload["weights"], payload["min_minutes"], payload["horizon_months"]
    src = f"Source: transfermarkt-datasets snapshot {dv}, summer windows as of 1 July {tune[0]} and {tune[-1]} (tune) and {hold[0]} to {hold[-1]} (holdout), generated {payload['generated']}."
    L = ["# Sweep of the fixed numbers", "", src, "", f"Price (`PRICE_MODEL = \"{model}\"`): {price_definition(model)}.", ""]
    L += [
        "Each fixed number in the backtest was tried against alternatives on the 2018 and 2019 windows, the best taken by a rule set "
        "before looking, and the headline years 2020 to 2023 kept as the holdout. Beat rate throughout is the headline metric: share "
        "of sign_one picks still valued at the horizon whose log value growth beats the median of the same sub_position in the "
        "window's 900-minute pool. Picks that left the covered leagues carry no label and are reported separately in reports/backtest.md.",
        "",
    ]

    # weights
    d = next(r for r in W["grid"] if (r["lam"], r["kappa"]) == (W["default"]["lam"], W["default"]["kappa"]))
    c = next(r for r in W["grid"] if (r["lam"], r["kappa"]) == (W["chosen"]["lam"], W["chosen"]["kappa"]))
    L += ["## Objective weights lam and kappa", ""]
    L += [
        "lam prices the fit probability (lam = 1 values a certain fit at the fee), kappa prices the downside (q50 minus q10 value). "
        "Hand-set prior lam 1.0, kappa 0.5 (the default the rule measures from). Tried: the solver's 4 x 3 grid, lam in {0, 0.5, 1, 2}, kappa in {0, 0.5, 1}. Every cell is a "
        "re-solve of the same questions over the same as-of pool, scored with the agent's own outcome rules.",
        "",
        "Beat rate drops picks that left the covered leagues, so a cell that loses many picks could win on its survivors alone. "
        f"The rule therefore caps the left share: {W['rule']}",
        "",
        "| lam | kappa | tune beat | tune n | tune left | holdout beat | holdout n | holdout left |",
        "|---|---|---|---|---|---|---|---|",
    ]
    picks = {(float(r["lam"]), float(r["kappa"])): r for r in parts["weights"]["rows"]}
    d_full = picks.get((float(d["lam"]), float(d["kappa"])), {})
    d_share = left_share(d_full.get("tune_left", 0), d_full.get("tune_picks", 0))
    capped = []
    for r in W["grid"]:
        full = picks.get((float(r["lam"]), float(r["kappa"])), {})
        t_share = left_share(full.get("tune_left", 0), full.get("tune_picks", 0))
        h_share = left_share(full.get("holdout_left", 0), full.get("holdout_picks", 0))
        if d_share is not None and t_share is not None and t_share > d_share + LEFT_MARGIN + TIE_TOL:
            capped.append(r)
        mark = " (prior)" if r is d else ""
        L.append(
            f"| {r['lam']:g}{mark} | {r['kappa']:g} | {_pct(r['tune_beat'])} | {_int(r['tune_n'])} | {_int(r.get('tune_left'))} ({_pct(t_share)}) "
            f"| {_pct(r['holdout_beat'])} | {_int(r['holdout_n'])} | {_int(r.get('holdout_left'))} ({_pct(h_share)}) |"
        )
    se = _se(_num(d["tune_beat"]), d["tune_n"])
    gap = (_num(c["tune_beat"]) or 0.0) - (_num(d["tune_beat"]) or 0.0)
    L += [""]
    if capped:
        L.append(
            f"Excluded by the left-share cap ({len(capped)} of {len(W['grid'])} cells, more than {100 * LEFT_MARGIN:.0f} points above the prior's "
            f"{_pct(d_share)}): " + ", ".join(f"({r['lam']:g}, {r['kappa']:g}) at {_pct(r['tune_beat'])}" for r in capped) + "."
        )
        L.append("")
    if c is d:
        L.append(f"Choice: keep lam {d['lam']:g}, kappa {d['kappa']:g}. Among the cells inside the left-share cap it has the highest tune beat rate ({_pct(d['tune_beat'])}) or ties for it, so the rule keeps the default.")
    else:
        L.append(
            f"Choice by the rule: lam {c['lam']:g}, kappa {c['kappa']:g} ({_pct(c['tune_beat'])} on tune against {_pct(d['tune_beat'])} for the prior, "
            f"a gap of {100 * gap:.1f} points; one standard error of the prior's rate is about {100 * se:.1f} points). "
            "Its holdout rate is in the table for honesty and played no part in the choice. The 2020 and 2021 holdout windows "
            "are not strictly out of time for it (see Leakage)."
        )
    a = W.get("adopted")
    if a:
        if (a["lam"], a["kappa"]) == (W["chosen"]["lam"], W["chosen"]["kappa"]):
            adopted_note = (f"Adopted: lam {a['lam']:g}, kappa {a['kappa']:g} is the `Weights()` default in backend/agent/spec.py, so the backtest "
                            "headline and the default rows of the two parts below use it.")
            if c is not d:
                adopted_note += " Of its holdout years, 2022 and 2023 are strictly out of time for this choice; 2020 and 2021 are not (see Leakage)."
            L += ["", adopted_note]
        else:
            L += ["", f"Not adopted: the `Weights()` default in backend/agent/spec.py is lam {a['lam']:g}, kappa {a['kappa']:g}, which the backtest and the parts below use."]
    L.append("")

    # minutes
    L += ["## Pool threshold min_prev_minutes", ""]
    L += [
        "A candidate needs this many league minutes in the 365 days before the decision date. Default 900. Tried 450, 900, 1350 and 1800. "
        "Only the agent's candidate pool changes: the questions, the baselines and the beat benchmark stay on the 900-minute pool, so "
        "every value faces the same bar. A threshold above 900 can leave a question with no affordable candidate, so n falls.",
        "",
        "Beat rate counts valued picks only, so the left column matters: a looser pool can raise the rate by picking players who then "
        "leave the covered leagues.",
        "",
        "| min minutes | tune beat | tune n | questions answered | picks that left | mean agent pool |",
        "|---|---|---|---|---|---|",
    ]
    for r in M["grid"]:
        full = parts["minutes"][r["value"]]["rows"][0]
        mark = " (default)" if r["value"] == M["default"] else ""
        L.append(
            f"| {r['value']}{mark} | {_pct(r['tune_beat'])} | {r['tune_n']} | {full.get('answered', 'n/a')} of {full.get('questions', 'n/a')} "
            f"| {full.get('left', 'n/a')} | {_int(r['pool_size_mean'])} |"
        )
    L += [""]
    if M["chosen"] == M["default"]:
        L.append(f"Choice: keep {M['default']}. It has the highest tune beat rate or ties for it, so the rule keeps the default.")
    else:
        L.append(f"Choice by the rule: {M['chosen']}. Before adopting it, compare the answered counts: a stricter pool can raise the rate by answering fewer questions.")
    L.append("")

    # horizon
    L += ["## Outcome horizon", ""]
    L += [
        "The horizon defines success (value growth to 24 months), so it is not tuned. As a robustness check, the whole method was rerun at "
        "12 and 36 months: models retrained on that horizon's labels (calibration cohort at least max(2, horizon) years before the "
        "decision), picks and real signings scored at that horizon.",
        "",
        "| horizon | agent beat | actual signing beat | agent n |",
        "|---|---|---|---|",
    ]
    for r in H["grid"]:
        mark = " (default)" if r["value"] == H["default"] else ""
        L.append(f"| {r['value']} months{mark} | {_pct(r['agent_beat'])} | {_pct(r['actual_beat'])} | {r['n']} |")
    ahead = [r for r in H["grid"] if r["agent_beat"] is not None and r["actual_beat"] is not None and r["agent_beat"] > r["actual_beat"]]
    L += ["", f"The agent's beat rate is above the actual signings' at {len(ahead)} of {len(H['grid'])} horizons on the tune years.", ""]

    L += ["Bundles per horizon (training cohorts; calibration cohort):", ""]
    for r in H["grid"]:
        for y, b in sorted((parts["horizon"][r["value"]]["rows"][0].get("bundles") or {}).items()):
            L.append(f"- {r['value']} months, {y}: {', '.join(b.get('train_as_ofs') or [])}; {b.get('calibration_as_of')}")
    L.append("")

    L += render_floor(parts.get("floor"))
    L += render_left(parts.get("left"))

    m_def = parts["minutes"][M["default"]]["rows"][0]
    L += [
        "## Leakage and limits",
        "",
        "- Every variant decides through the same `decide_window`, which reads only rows dated before each window's as_of; outcomes are read through the evaluation connection only.",
        "- The choices read 2018 and 2019 outcomes, realised up to 29 September 2021 at 24 months. A chosen value that differs from the prior is therefore not strictly out of time for the 2020 and 2021 holdout windows; 2022 and 2023 are clean. Keeping the prior would have had no such issue: it was fixed before the sweep.",
        "- The trainer needs at least two training cohorts; the bundle list above shows how many each horizon had.",
        "- The 36-month row changes more than the horizon: its calibration cohort must sit 3 years back, so it also trains on fewer and older cohorts (for 2018, 2013 and 2014 against 2013 to 2015 at 24 months). Read a gap between the 24 and 36-month rows as the two effects together.",
        f"- The tune years hold {m_def.get('questions', 'n/a')} priced questions and {_int(d['tune_n'])} labelled prior picks: one standard error of the prior's beat rate is about {100 * se:.1f} points, so gaps of that size between cells are noise.",
        "- Each non-default weight cell takes the solver's raw optimum; the lowest-player_id tie-break the agent's own pick gets is not applied to it. Exact objective ties were measured at zero in the 2021 pool.",
        "- Squad_fill is not swept.",
        "",
    ]
    return "\n".join(L)


FLOOR_DECISION_TEXT = {
    "adopted": "the 95% interval of the difference is above zero in 2018 and in 2019 and every guard holds in each year, so the floor becomes the default. Step 2 (the holdout rerun) comes next.",
    "option": "both point estimates are positive and every guard holds in each tune year, but an interval includes zero, so the floor is not the default and ships as a user-set option.",
    "not_adopted": "the rule's conditions are not met. The default stays theta 0, so every run solves without the floor, and nothing in the panel or the parser sets theta for a user.",
}


def _pts(v) -> str:
    v = _num(v)
    return "n/a" if v is None else f"{100 * v:+.1f}"


def _diff_cell(m: dict | None, scale: float = 100.0, unit: str = " pts") -> str:
    if not m or _num(m.get("diff")) is None:
        return "n/a"
    lo, hi = _num(m.get("lo")), _num(m.get("hi"))
    ci = "" if lo is None or hi is None else f" ({scale * lo:+.1f} to {scale * hi:+.1f})"
    return f"{scale * m['diff']:+.1f}{unit}{ci}"


def render_floor(f: dict | None) -> list[str]:
    """The beat-floor section of sweep.md (the test in FLOOR_RULE, with when its parts were fixed)."""
    L = ["## Beat-probability floor theta", ""]
    if not f:
        return L + ["Not run yet: `uv run tda sweep --part floor` (needs `uv run tda backtest` first), then `uv run tda sweep --assemble`.", ""]
    s0 = f["step0"]["pooled"]
    comp = s0["comparator"]
    L += [
        "The floor adds one row to the MILP: the chosen signings' summed w = (1 - p_left) x p_beat_pool must reach theta "
        "times the best w on offer at each pick's position, among candidates that pass every filter and fit the budget. "
        "Comparator: lam 0.5, kappa 0, theta 0 (the agent's own pick), same questions, pools and prices. Tune windows only.",
        "",
        f"Rule: {f['rule']}",
        "",
        "When it was fixed: the decision rule in commit dccde4f, the per-year guard readings in the spec's Addendum (commit 47c7df7). "
        "Both came before any 2018 or 2019 floor outcome was read, but the guard readings came after an implementation smoke check "
        "had run Step 1 on the 2021 holdout window (relabelled as tune years) and printed \"not adopted\" on 8 questions. "
        "The test fixtures also hold 2021 floor outcomes (tests/backtest/fixtures/golden_flat_2021.json). 2021 is a holdout year, "
        "so its rows in any Step 2 rerun are not an untouched check.",
        "",
        "### Step 0: what the floor does to the picks (no outcomes read)",
        "",
        f"Comparator: {comp['questions']} picks, {comp['distinct']} distinct (window, player), feasible set mean {_fmt(comp['feasible_mean'])} "
        f"(median {_fmt(comp.get('feasible_median'))}), mean age {_fmt(comp['age_mean'])}, "
        f"mean price / budget {_pct(comp['price_budget_mean'])}, mean w {_fmt(comp['w_mean'], 3)} against a mean best on offer of "
        f"{_fmt(comp['W_mean'], 3)}, same pick as Youngest {_pct(comp['equals_youngest'])}. "
        f"Written to {f.get('step0_file') or 'its own file'} before Step 1 loaded any outcome column.",
        "",
        "| theta | picks changed | feasible set, mean (median) | new pick age (comparator's) | new pick price / budget (comparator's) | same as Youngest | distinct picks |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in s0["rows"]:
        L.append(
            f"| {r['theta']:g} | {_pct(r['changed_share'])} ({r['changed']} of {r['questions']}) | {_fmt(r['feasible_mean'])} ({_fmt(r['feasible_median'])}) "
            f"| {_fmt(r['new_pick_age_mean'])} ({_fmt(r['comparator_age_on_changed'])}) "
            f"| {_pct(r['new_pick_price_budget_mean'])} ({_pct(r['comparator_price_budget_on_changed'])}) | {_pct(r['equals_youngest'])} | {r['distinct']} |"
        )
    L += ["", f"Primary theta by the Step 0 rule: **{f['primary_theta']:g}**.", ""]
    b = f["step0b"]["pooled"]
    if b.get("n"):
        L += [
            "### Step 0b: the ratio pick (diagnostic, never used to choose)",
            "",
            f"Argmax of growth_q50 - ln(price / market value) over the affordable pool: {b['n']} picks, beat rate {_pct(b['beat_valued'])} "
            f"among those still valued, {_pct(b['beat_ll'])} with leavers as losses (comparator {_pct(b['agent_beat_ll'])}), left {_pct(b['left_share'])}, "
            f"mean age {_fmt(b['age_mean'])}, same pick as Youngest {_pct(b['equals_youngest'])}, same as the agent {_pct(b['equals_agent'])}.",
            "",
        ]
    t = f["tests"][f"{f['primary_theta']:g}"]
    L += [
        f"### Step 1: theta {f['primary_theta']:g} against the comparator",
        "",
        "Candidate minus comparator on the questions where both picked, 95% interval from a paired linked-pick cluster bootstrap "
        f"({f['resamples']:,} resamples, seed {f['seed']}). Beat rate counts leavers as losses.",
        "",
        "| | beat rate, leavers lost | left share | minutes share | value per budget EUR |",
        "|---|---|---|---|---|",
    ]
    for y in [str(y) for y in f["tune_years"]] + ["pooled"]:
        c = t["pooled"] if y == "pooled" else t["by_year"].get(y, {})
        m = c.get("metrics") or {}
        L.append(f"| {y} (n {c.get('n', 0)}) | {_diff_cell(m.get('beat_ll'))} | {_diff_cell(m.get('left_share'))} "
                 f"| {_diff_cell(m.get('minutes_share'))} | {_diff_cell(m.get('value_per_budget'), 100.0, ' cents')} |")  # fmt: skip
    g = t["guards"]
    yes = {True: "holds", False: "fails"}
    L += ["", "Guards, per tune year (a breach in either year blocks adoption and the option):", ""]
    for y in [str(y) for y in f["tune_years"]]:
        gy = g.get(y) or {}
        L.append(f"- {y}: left share no more than 2 points above the comparator's {yes[bool(gy.get('left'))]}; value per budget not behind "
                 f"{yes[bool(gy.get('value_per_budget'))]}; minutes share not behind {yes[bool(gy.get('minutes_share'))]}.")  # fmt: skip
    L += [
        "",
        f"Decision ({f['decision'].replace('_', ' ')}): {FLOOR_DECISION_TEXT[f['decision']]}",
        "",
        "Sensitivity (other thetas: differences only, never used to decide or to adopt):",
        "",
        "| theta | beat rate, leavers lost, 2018 | 2019 | left share, pooled | minutes share, pooled | value per budget, pooled |",
        "|---|---|---|---|---|---|",
    ]
    ys = [str(y) for y in f["tune_years"]]
    for name, c in f["tests"].items():
        if math.isclose(float(name), f["primary_theta"]):
            continue
        by = [(c["by_year"].get(y, {}).get("metrics") or {}).get("beat_ll") for y in ys]
        pm = c["pooled"].get("metrics") or {}
        L.append(f"| {name} | {_diff_cell(by[0])} | {_diff_cell(by[1] if len(by) > 1 else None)} | {_diff_cell(pm.get('left_share'))} "
                 f"| {_diff_cell(pm.get('minutes_share'))} | {_diff_cell(pm.get('value_per_budget'), 100.0, ' cents')} |")  # fmt: skip
    L += [
        "",
        "Limits: p_left under-predicts leaving in 2022 and 2023 (reports/backtest.md), so w ranks candidates but its level is not a "
        "calibrated probability. The headline test and every guard are read per tune year; the pooled row is shown, never used to decide. "
        "The holdout is not read here.",
        "",
    ]
    return L


LEFT_DECISION_TEXT = {
    "adopted": "the 95% interval of the difference is above zero in 2018 and in 2019 and both guards hold in each year, so pricing the chance of leaving becomes the default (`Weights.price_left = True`). The holdout 2020 to 2023 runs once with it next, reported whatever it says.",
    "option": "both point estimates are positive and both guards hold in each tune year, but an interval includes zero, so it is not the default. It ships as a user-set option (\"count the chance he leaves the covered leagues\"), with this tune result shown beside it.",
    "not_adopted": "the rule's conditions are not met. The default stays `price_left = False`: the objective counts ev whatever the chance of leaving.",
}


def render_left(f: dict | None) -> list[str]:
    """The price_left section of sweep.md (the test in LEFT_RULE). Nothing until the part has run."""
    if not f:
        return []
    s0 = f["step0"]["pooled"]
    L = [
        "## Pricing the chance of leaving (price_left)",
        "",
        "With price_left on, the objective counts a signing's expected value only for the models' chance that he is still valued in a "
        "covered league at the horizon: c = (1 - p_left) x ev - price + lam x p_fit x price - kappa x downside, so a leaver is worth 0, as "
        "the headline scores him. Comparator: lam 0.5, kappa 0, theta 0, price_left off (the agent's own pick); candidate: the same with "
        "price_left on. Same questions, pools, prices and budgets. Tune windows 2018 and 2019 only. Design: "
        "docs/superpowers/specs/2026-11-26-left-and-calibration-design.md (Change 2), committed before the option was coded.",
        "",
        f"Rule: {f['rule']}",
        "",
        "### Step 0: what the option does to the picks (no outcomes read)",
        "",
        f"Written to {f.get('step0_file') or 'its own file'} before Step 1 loaded any outcome column.",
        "",
        "| | questions | picks changed | mean p_left (comparator, candidate) | mean age | mean price / budget | on changed picks: p_left | age | price / budget |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for y in [str(y) for y in f["tune_years"]] + ["pooled"]:
        r = s0 if y == "pooled" else f["step0"]["by_year"].get(y, {})
        if not r:
            continue
        c, d = r["comparator"], r["candidate"]
        L.append(
            f"| {y} | {r['questions']} | {_pct(r['changed_share'])} ({r['changed']}) | {_fmt(c['p_left_mean'], 3)}, {_fmt(d['p_left_mean'], 3)} "
            f"| {_fmt(c['age_mean'])}, {_fmt(d['age_mean'])} | {_pct(c['price_budget_mean'])}, {_pct(d['price_budget_mean'])} "
            f"| {_fmt(c['p_left_mean_changed'], 3)}, {_fmt(d['p_left_mean_changed'], 3)} | {_fmt(c['age_mean_changed'])}, {_fmt(d['age_mean_changed'])} "
            f"| {_pct(c['price_budget_mean_changed'])}, {_pct(d['price_budget_mean_changed'])} |"
        )
    L += [
        "",
        "### Step 1: price_left on against the comparator",
        "",
        "Candidate minus comparator on the questions where both picked, 95% interval from a paired linked-pick cluster bootstrap "
        f"({f['resamples']:,} resamples, seed {f['seed']}). Beat rate counts leavers as losses.",
        "",
        "| | beat rate, leavers lost | left share (reported) | minutes share | value per budget EUR |",
        "|---|---|---|---|---|",
    ]
    for y in [str(y) for y in f["tune_years"]] + ["pooled"]:
        c = f["pooled"] if y == "pooled" else f["by_year"].get(y, {})
        m = c.get("metrics") or {}
        L.append(f"| {y} (n {c.get('n', 0)}) | {_diff_cell(m.get('beat_ll'))} | {_diff_cell(m.get('left_share'))} "
                 f"| {_diff_cell(m.get('minutes_share'))} | {_diff_cell(m.get('value_per_budget'), 100.0, ' cents')} |")  # fmt: skip
    yes = {True: "holds", False: "fails"}
    L += ["", "Guards, per tune year (a breach in either year blocks adoption and the option):", ""]
    for y in [str(y) for y in f["tune_years"]]:
        gy = f["guards"].get(y) or {}
        L.append(f"- {y}: value per budget not behind {yes[bool(gy.get('value_per_budget'))]}; minutes share not behind "
                 f"{yes[bool(gy.get('minutes_share'))]}.")  # fmt: skip
    L += [
        "",
        f"Decision ({f['decision'].replace('_', ' ')}): {LEFT_DECISION_TEXT[f['decision']]}",
        "",
        "Limits: p_left under-predicts leaving in 2022 and 2023 (reports/backtest.md), and this option uses its level, not only its "
        "ranking, so a mis-calibrated p_left misprices leavers there. Valuing a leaver at zero is conservative and favours players "
        "already in big leagues. The pooled row is shown, never used to decide. The holdout is not read here.",
        "",
    ]
    return L


def _fmt(v, digits: int = 1) -> str:
    v = _num(v)
    return "n/a" if v is None else f"{v:.{digits}f}"


# ---------------------------------------------------------------- estimate


def estimate_seconds() -> dict:
    """Rough wall time per part from the measured window timings, assuming the default checkpoints exist."""
    tune = sum(WINDOW_SECONDS[y] for y in TUNE)
    variant = tune * VARIANT_SHARE
    est = {
        "weights": 10.0,  # loads six checkpoints; about sum(WINDOW_SECONDS) if `tda backtest` has not run
        "weights_without_checkpoints": sum(WINDOW_SECONDS.values()),
    }
    for v in MINUTES_GRID:
        est[f"minutes {v}"] = 5.0 if v == DEFAULT_MINUTES else variant
    for v in HORIZON_GRID:
        est[f"horizon {v}"] = 5.0 if v == DEFAULT_HORIZON else variant + BUNDLE_SECONDS * len(TUNE)
    est["floor"] = 15.0  # loads the 2018 and 2019 checkpoints; five 1,000-draw bootstraps per year and pooled
    est["left (on request)"] = 10.0  # the same two checkpoints; one 1,000-draw bootstrap per year and pooled
    return est


def estimate_text() -> str:
    est = estimate_seconds()
    lines = ["Estimated wall time per process (measured per-window timings; +-30%; a 450-minute pool is larger and slower):"]
    for k, s in est.items():
        lines.append(f"  {k}: {s / 60:.1f} min")
    return "\n".join(lines)
