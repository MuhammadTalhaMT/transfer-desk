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

Rules: the chosen weights and threshold are the highest pooled beat rate on the tune years (sum of
beats over sum of valued picks); ties go to the default. Holdout beat rates are reported for every
weight cell, never used to choose.

Weights: prior and adopted. The weight rule measures every cell against PRIOR_WEIGHTS, the hand-set
value it was tuned from, so the record of the choice never moves. The chosen cell (0.5, 0.5) was then
adopted as the `Weights()` default in spec.py, so the backtest, and the default rows of the minutes and
horizon parts, run at ADOPTED_WEIGHTS; `check_defaults_agree` compares those rows with the adopted cell.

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

from backend.backtest.run import (
    POOL_MIN_MINUTES,
    WindowResult,
    checkpoint_source,
    checkpoint_tag,
    dump_atomic,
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
PARTS = ("weights", "minutes", "horizon")
TIE_TOL = 1e-12

LEFT_MARGIN = 0.02  # a cell may lose at most 2 percentage points more of its tune picks to leaving than the default
WEIGHTS_RULE = (
    "Among cells whose tune left share is no higher than the default's tune left share plus 2 percentage points, "
    "pick the highest pooled tune beat. Ties, and the case where no cell qualifies, go to the default; other ties go to grid order."
)
MINUTES_RULE = "highest pooled beat rate on the tune years, benchmark fixed at the 900-minute pool"
HORIZON_ROLE = "robustness: the success definition, not tuned"

# Measured compute per default window on the pinned snapshot (reports/backtest.json generated 2026-11-25): the
# sign_one question loop plus squad_fill and evaluation. A variant skips squad_fill (about 15% of it).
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
    if part not in PARTS:
        raise ValueError(f"unknown sweep part {part!r}; expected one of {PARTS}")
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
        elif part in ("minutes", "horizon"):
            values = grid_of(part) if value is None else (int(value),)
            bad = [v for v in values if v not in grid_of(part)]
            if bad:
                raise ValueError(f"{part} values {bad} are not on the grid {grid_of(part)}")
            fn = minutes_part if part == "minutes" else horizon_part
            jobs = [(v, (lambda v=v: fn(con, v, log))) for v in values]
        else:
            raise ValueError(f"unknown sweep part {part!r}; expected one of {PARTS}")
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
    }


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
    return est


def estimate_text() -> str:
    est = estimate_seconds()
    lines = ["Estimated wall time per process (measured per-window timings; +-30%; a 450-minute pool is larger and slower):"]
    for k, s in est.items():
        lines.append(f"  {k}: {s / 60:.1f} min")
    return "\n".join(lines)
