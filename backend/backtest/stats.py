"""Uncertainty and alternative views for the backtest figures.

Intervals: 95% percentile intervals from a cluster bootstrap, 1,000 resamples, numpy seed 0. For
sign_one the cluster is (window, agent pick): one player can answer many questions at his position,
so questions are not independent and a question-level bootstrap is too narrow. A resample draws
clusters with replacement and keeps every question in a drawn cluster. Every strategy, and every
agent-minus-baseline difference, is computed on the same resample. For squad_fill the cluster is the
club-window.

The cluster is the agent's pick for every strategy, so a baseline's own reuse of a player (Youngest
answers the headline with fewer distinct players than the agent) is not resampled as a block: its
intervals are, if anything, too narrow, which makes "tie" verdicts conservative for the agent.

Views:
- valued: picks that left the covered leagues are excluded from growth, beat rate, hit rate and
  regret and counted in the left share (the report's main table).
- leavers_lost: a pick that left counts as a loss: growth -100%, never beats the position median,
  loses to a valued real signing, value created = minus its price (regret on that basis). Questions
  where both players left are dropped from the hit rate.
- distinct: valued basis, each question weighted 1 / (questions the same strategy answered with the
  same player in the same window), so every distinct pick counts once.

Random: point estimates are the per-draw metric averaged over the 1,000 draws. In the bootstrap, its
rates are pooled over all draws, and its medians are averaged over the first 100 draws.

Verdicts compare the agent with a baseline: "ahead" or "behind" only when the 95% interval of the
difference excludes zero, "tie" otherwise. For the hit rate against the real signing the difference is
the agent's hit rate minus 50%.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd

from backend.backtest import baselines as bl

RESAMPLES = 1000
SEED = 0
RANDOM_BOOT_DRAWS = 100
METRICS = ["growth", "beat_rate", "hit_rate", "left_share", "minutes_share", "regret"]
MEDIAN_METRICS = {"growth", "regret"}
HIGHER_IS_BETTER = {"growth": True, "beat_rate": True, "hit_rate": True, "left_share": False, "minutes_share": True, "regret": False}
STRATEGIES = ["agent", "actual_signing", *bl.DETERMINISTIC]
ID_COLS = {"agent": "agent_id", "actual_signing": "player_id", **{r: f"{r}_id" for r in bl.DETERMINISTIC}}
VIEWS = ("valued", "leavers_lost", "distinct")


# ---------------------------------------------------------------- verdicts


def verdict(lo: float, hi: float, higher_is_better: bool = True) -> str:
    """'ahead' / 'behind' only when the 95% interval of agent minus baseline excludes zero; else 'tie'."""
    if lo is None or hi is None or math.isnan(lo) or math.isnan(hi):
        return "n/a"
    if lo > 0:
        return "ahead" if higher_is_better else "behind"
    if hi < 0:
        return "behind" if higher_is_better else "ahead"
    return "tie"


# ---------------------------------------------------------------- weighted statistics


def wmedian(x_sorted: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Weighted median of sorted values for each row of weights `w` (rows x len(x_sorted)).

    With unit weights it equals np.median (the mean of the two middle values for an even count).
    """
    w = np.atleast_2d(w)
    if x_sorted.size == 0:
        return np.full(w.shape[0], np.nan)
    cum = np.cumsum(w, axis=1)
    total = cum[:, -1:]
    half = total / 2
    eps = 1e-9 * np.maximum(total, 1.0)
    k1 = (cum >= half - eps).argmax(axis=1)
    k2 = (cum > half + eps).argmax(axis=1)
    with np.errstate(invalid="ignore"):
        v = (x_sorted[k1] + x_sorted[k2]) / 2
    v = v.astype(float)
    v[total[:, 0] <= 0] = np.nan
    return v


def _stat(x: np.ndarray, w: np.ndarray, M: np.ndarray, median: bool) -> tuple[float, np.ndarray]:
    """Point estimate (weights w) and bootstrap values (weights w x multiplicities M) of one row array."""
    valid = ~np.isnan(x)
    idx = np.where(valid)[0]
    if len(idx) == 0:
        return np.nan, np.full(M.shape[0], np.nan)
    if median:
        idx = idx[np.argsort(x[idx], kind="stable")]
        xs = x[idx]
        point = float(wmedian(xs, w[idx][None, :])[0])
        boot = wmedian(xs, M[:, idx] * w[idx])
        return point, boot
    xv, wv = x[idx], w[idx]
    point = float((wv * xv).sum() / wv.sum())
    den = M[:, idx] @ wv
    with np.errstate(invalid="ignore", divide="ignore"):
        boot = (M[:, idx] @ (wv * xv)) / den
    return point, boot


def _interval(boot: np.ndarray) -> tuple[float, float]:
    b = boot[~np.isnan(boot)]
    if len(b) < max(10, len(boot) // 2):
        return np.nan, np.nan
    lo, hi = np.percentile(b, [2.5, 97.5])
    return float(lo), float(hi)


def _multiplicities(clusters: np.ndarray, resamples: int, seed: int) -> np.ndarray:
    uc, inv = np.unique(clusters, return_inverse=True)
    rng = np.random.default_rng(seed)
    draw = rng.integers(0, len(uc), size=(resamples, len(uc)))
    counts = np.zeros((resamples, len(uc)))
    np.add.at(counts, (np.repeat(np.arange(resamples), len(uc)), draw.ravel()), 1.0)
    return counts[:, inv]


# ---------------------------------------------------------------- row arrays


def _f(s) -> np.ndarray:
    return pd.to_numeric(pd.Series(s), errors="coerce").to_numpy(dtype=float)


def _left(s) -> np.ndarray:
    return pd.Series(s).map(lambda v: np.nan if v is None or (isinstance(v, float) and math.isnan(v)) else float(bool(v))).to_numpy(dtype=float)


def _lost(dlog: np.ndarray, left: np.ndarray) -> np.ndarray:
    out = np.where(left == 1, -np.inf, dlog)
    out[np.isnan(left)] = np.nan
    return out


def _hit(x: np.ndarray, actual: np.ndarray) -> np.ndarray:
    valid = ~np.isnan(x) & ~np.isnan(actual) & ~(np.isneginf(x) & np.isneginf(actual))
    with np.errstate(invalid="ignore"):
        return np.where(valid, (x > actual).astype(float), np.nan)


def sign_one_arrays(df: pd.DataFrame, view: str) -> dict[str, dict[str, np.ndarray]]:
    """strategy -> metric -> one value per question (NaN where the metric has no value)."""
    a_left = _left(df["actual_signing_left"])
    a_dlog = _f(df["actual_signing_dlog"])
    actual = _lost(a_dlog, a_left) if view == "leavers_lost" else a_dlog
    out = {}
    for s in STRATEGIES:
        left = _left(df[f"{s}_left"]) if f"{s}_left" in df else np.full(len(df), np.nan)
        dlog = _f(df[f"{s}_dlog"])
        beat = _f(df[f"{s}_beat"])
        mins = np.where(np.isnan(left), np.nan, _f(df[f"{s}_minutes_share"]))
        if view == "leavers_lost":
            growth = _lost(dlog, left)
            beat = np.where(left == 1, 0.0, beat)
            regret = _f(df[f"{s}_regret_ll"]) if f"{s}_regret_ll" in df else np.full(len(df), np.nan)
        else:
            growth = dlog
            regret = _f(df[f"{s}_regret"])
        hit = _hit(growth, actual) if s != "actual_signing" else np.full(len(df), np.nan)
        out[s] = {"growth": growth, "beat_rate": beat, "hit_rate": hit, "left_share": left, "minutes_share": mins, "regret": regret}
    return out


def sign_one_random(df: pd.DataFrame, rnd: dict, view: str) -> dict[str, np.ndarray]:
    """metric -> (questions x draws) matrix for the random baseline."""
    left = rnd["left"].astype(float)
    dlog = rnd["dlog"].astype(float)
    a_left = _left(df["actual_signing_left"])[:, None]
    a_dlog = _f(df["actual_signing_dlog"])[:, None]
    if view == "leavers_lost":
        growth = np.where(left == 1, -np.inf, dlog)
        growth[np.isnan(left)] = np.nan
        actual = np.where(a_left == 1, -np.inf, a_dlog)
        actual[np.isnan(a_left[:, 0])] = np.nan
        beat = np.where(left == 1, 0.0, rnd["beat"].astype(float))
        regret = rnd["regret_ll"].astype(float) if "regret_ll" in rnd else np.full(dlog.shape, np.nan)
    else:
        growth, actual, beat, regret = dlog, a_dlog, rnd["beat"].astype(float), rnd["regret"].astype(float)
    actual = np.broadcast_to(actual, growth.shape)
    return {"growth": growth, "beat_rate": beat, "hit_rate": _hit(growth, actual), "left_share": left,
            "minutes_share": rnd["minutes_share"].astype(float), "regret": regret}


def squad_arrays(df: pd.DataFrame, view: str) -> dict[str, dict[str, np.ndarray]]:
    sfx = "_ll" if view == "leavers_lost" else ""
    actual = _f(df[f"actual_signing_dlog{sfx}"])
    out = {}
    for s in STRATEGIES:
        growth = _f(df[f"{s}_dlog{sfx}"])
        out[s] = {
            "growth": growth,
            "beat_rate": _f(df[f"{s}_beat{sfx}"]),
            "hit_rate": _hit(growth, actual) if s != "actual_signing" else np.full(len(df), np.nan),
            "left_share": _f(df[f"{s}_left"]),
            "minutes_share": _f(df[f"{s}_minutes_share"]),
            "regret": _f(df[f"{s}_regret{sfx}"]),
        }
    return out


def squad_random(df: pd.DataFrame, rd: dict, view: str) -> dict[str, np.ndarray]:
    sfx = "_ll" if view == "leavers_lost" else ""
    growth = rd[f"dlog{sfx}"].astype(float)
    actual = np.broadcast_to(_f(df[f"actual_signing_dlog{sfx}"])[:, None], growth.shape)
    return {"growth": growth, "beat_rate": rd[f"beat{sfx}"].astype(float), "hit_rate": _hit(growth, actual),
            "left_share": rd["left"].astype(float), "minutes_share": rd["minutes_share"].astype(float), "regret": rd[f"regret{sfx}"].astype(float)}


def distinct_weights(df: pd.DataFrame) -> dict[str, np.ndarray]:
    """1 / (questions answered by the same strategy with the same player in the same window)."""
    out = {}
    for s, col in ID_COLS.items():
        ids = df[col] if col in df else pd.Series(np.nan, index=df.index)
        key = df["as_of"].astype(str) + ":" + ids.astype(str)
        n = key.map(key.value_counts()).to_numpy(dtype=float)
        out[s] = np.where(ids.notna().to_numpy(), 1.0 / n, 0.0)
    return out


# ---------------------------------------------------------------- engine


def _random_point(mats: dict[str, np.ndarray]) -> dict[str, float]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        out = {}
        for m, mat in mats.items():
            if m in MEDIAN_METRICS:
                v = np.nanmedian(mat, axis=0)
                if m == "growth":
                    v = np.expm1(v)
                out[m] = float(np.nanmean(v))
            else:
                out[m] = float(np.nanmean(np.nanmean(mat, axis=0)))
        return out


def _random_boot(mats: dict[str, np.ndarray], M: np.ndarray, draws: int) -> dict[str, np.ndarray]:
    out = {}
    for m, mat in mats.items():
        if m in MEDIAN_METRICS:
            acc = []
            for d in range(min(draws, mat.shape[1])):
                _, b = _stat(mat[:, d], np.ones(mat.shape[0]), M, median=True)
                acc.append(np.expm1(b) if m == "growth" else b)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                out[m] = np.nanmean(np.vstack(acc), axis=0) if acc else np.full(M.shape[0], np.nan)
        else:
            ok = ~np.isnan(mat)
            S = np.where(ok, mat, 0.0).sum(axis=1)
            N = ok.sum(axis=1).astype(float)
            with np.errstate(invalid="ignore", divide="ignore"):
                out[m] = (M @ S) / (M @ N)
    return out


def bootstrap(
    arrays: dict[str, dict[str, np.ndarray]],
    clusters: np.ndarray,
    *,
    weights: dict[str, np.ndarray] | None = None,
    random: dict[str, np.ndarray] | None = None,
    resamples: int = RESAMPLES,
    seed: int = SEED,
    random_draws: int = RANDOM_BOOT_DRAWS,
) -> dict:
    """Point estimates, 95% intervals and agent-minus-baseline verdicts for one set of rows."""
    n = len(clusters)
    out: dict = {"n": int(n), "clusters": int(len(np.unique(clusters))) if n else 0, "resamples": resamples, "seed": seed,
                 "strategies": {}, "diff": {}}
    if n == 0:
        return out
    M = _multiplicities(np.asarray(clusters), resamples, seed)
    boots: dict[str, dict[str, np.ndarray]] = {}
    for s, mets in arrays.items():
        w = weights[s] if weights is not None else np.ones(n)
        out["strategies"][s] = {}
        boots[s] = {}
        for m in METRICS:
            x = mets[m].astype(float).copy()
            x[w <= 0] = np.nan
            point, boot = _stat(x, w, M, median=m in MEDIAN_METRICS)
            if m == "growth":
                point, boot = float(np.expm1(point)), np.expm1(boot)
            lo, hi = _interval(boot)
            out["strategies"][s][m] = {"value": point, "lo": lo, "hi": hi}
            boots[s][m] = boot
    if random is not None:
        pt = _random_point(random)
        rb = _random_boot(random, M, random_draws)
        out["strategies"]["random"] = {m: {"value": pt[m], "lo": _interval(rb[m])[0], "hi": _interval(rb[m])[1]} for m in METRICS}
        boots["random"] = rb
    a = out["strategies"]["agent"]
    for b in [s for s in out["strategies"] if s != "agent"]:
        out["diff"][b] = {}
        for m in METRICS:
            if m == "hit_rate" and b == "actual_signing":
                value, boot = a[m]["value"] - 0.5, boots["agent"][m] - 0.5
            else:
                value, boot = a[m]["value"] - out["strategies"][b][m]["value"], boots["agent"][m] - boots[b][m]
            if m in ("growth", "regret"):
                with np.errstate(invalid="ignore"):
                    boot = np.where(np.isfinite(boot), boot, np.nan)
            lo, hi = _interval(boot)
            out["diff"][b][m] = {"value": float(value) if np.isfinite(value) else np.nan, "lo": lo, "hi": hi,
                                 "verdict": verdict(lo, hi, HIGHER_IS_BETTER[m])}
    return out


# ---------------------------------------------------------------- frames


def sign_one_frame(windows) -> tuple[pd.DataFrame, dict]:
    """Solved sign_one questions of `windows` and their random matrices, rows aligned."""
    frames, rnds = [], []
    for w in windows:
        ok = (w.cases["status"] == "optimal").to_numpy() if len(w.cases) else np.zeros(0, dtype=bool)
        frames.append(w.cases[ok])
        rnds.append({k: v[ok] for k, v in w.random.items()})
    if not frames:
        return pd.DataFrame(), {}
    df = pd.concat(frames, ignore_index=True)
    rnd = {k: np.vstack([r[k] for r in rnds if k in r]) for k in rnds[0]}
    return df, rnd


def squad_frame(windows) -> tuple[pd.DataFrame, dict]:
    frames, rds = [], []
    for w in windows:
        if not len(w.squads):
            continue
        ok = (w.squads["status"] == "optimal").to_numpy()
        frames.append(w.squads[ok])
        if w.squad_random:
            rds.append({k: v[ok] for k, v in w.squad_random.items()})
    if not frames:
        return pd.DataFrame(), {}
    df = pd.concat(frames, ignore_index=True)
    rd = {k: np.vstack([r[k] for r in rds]) for k in rds[0]} if rds else {}
    return df, rd


def sign_one_views(df: pd.DataFrame, rnd: dict, views=VIEWS, **kw) -> dict:
    if df.empty:
        return {v: bootstrap({}, np.zeros(0)) for v in views}
    clusters = (df["as_of"].astype(str) + ":" + df["agent_id"].astype(str)).to_numpy()
    out = {}
    for v in views:
        if v == "distinct":
            out[v] = bootstrap(sign_one_arrays(df, "valued"), clusters, weights=distinct_weights(df), **kw)
        else:
            out[v] = bootstrap(sign_one_arrays(df, v), clusters, random=sign_one_random(df, rnd, v) if rnd else None, **kw)
    return out


def squad_views(df: pd.DataFrame, rd: dict, views=("valued", "leavers_lost"), **kw) -> dict:
    if df.empty:
        return {v: bootstrap({}, np.zeros(0)) for v in views}
    clusters = (df["as_of"].astype(str) + ":" + df["to_club_id"].astype(str)).to_numpy()
    return {v: bootstrap(squad_arrays(df, v), clusters, random=squad_random(df, rd, v) if rd else None, **kw) for v in views}


def concentration(df: pd.DataFrame) -> dict:
    """Per strategy: distinct (window, player) picks, the share of questions the top 10% of them answer, most reuse."""
    out = {}
    for s, col in ID_COLS.items():
        if col not in df or df.empty:
            continue
        ids = df[col].dropna()
        counts = df.loc[ids.index].groupby([df.loc[ids.index, "as_of"].astype(str), ids]).size().sort_values(ascending=False)
        k = max(1, len(counts) // 10)
        out[s] = {
            "questions": int(len(ids)),
            "distinct": int(len(counts)),
            "questions_per_pick": float(len(ids) / len(counts)) if len(counts) else np.nan,
            "top10_picks": int(k),
            "top10_share": float(counts.head(k).sum() / len(ids)) if len(ids) else np.nan,
            "max_reuse": int(counts.iloc[0]) if len(counts) else 0,
        }
    return out


def analyse(report) -> dict:
    """Every interval, view and concentration figure the report and backtest.json show."""
    head = report.headline()
    out: dict = {"method": {"resamples": RESAMPLES, "seed": SEED, "random_boot_draws": RANDOM_BOOT_DRAWS,
                            "cluster_sign_one": "window x agent pick", "cluster_squad_fill": "club-window"}}
    df, rnd = sign_one_frame(head)
    sdf, srd = squad_frame(head)
    inp = df["actual_in_pool"].astype(bool).to_numpy() if len(df) else np.zeros(0, dtype=bool)
    out["headline"] = {
        "sign_one": sign_one_views(df, rnd),
        "like_for_like": sign_one_views(df[inp].reset_index(drop=True), {k: v[inp] for k, v in rnd.items()}, views=("valued", "leavers_lost")) if len(df) else {},
        "squad_fill": squad_views(sdf, srd),
        "concentration": concentration(df),
    }
    adf, arnd = sign_one_frame(report.windows)
    out["all_windows"] = {"sign_one": sign_one_views(adf, arnd, views=("valued", "leavers_lost")), "concentration": concentration(adf)}
    out["windows"] = {}
    for w in report.windows:
        wdf, wrnd = sign_one_frame([w])
        out["windows"][w.as_of.isoformat()] = {"sign_one": sign_one_views(wdf, wrnd, views=("valued", "leavers_lost")), "concentration": concentration(wdf)}
    return out
