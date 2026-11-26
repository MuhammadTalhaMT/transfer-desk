"""Uncertainty and alternative views for the backtest figures.

Intervals: 95% percentile intervals from a bootstrap, 1,000 resamples, numpy seed 0. Rows are not
independent: one player answers many sign_one questions and sits in many squad_fill portfolios, for the
agent and for the baselines (Youngest answers the headline with fewer distinct players than the agent).
Resampling rows as if they were independent makes intervals too narrow, and too-narrow intervals of a
difference exclude zero too often: they manufacture "ahead" and "behind" verdicts, not ties. So:

- sign_one (ClusterResampler): resample connected groups of questions. Questions are linked when they
  read the same (window, player) outcome, counting every player the figure reads: for a strategy's own
  interval its pick and the real signing; for agent minus a baseline the agent's pick, the baseline's
  pick and the real signing. Where the baseline never reuses a player this is the agent-pick cluster.
- squad_fill (MultiwayResampler): linking club-windows by shared players leaves one block per window, so
  club-windows and (window, player) picks are resampled together; see that class.

Each figure is computed on its own resample: a strategy's interval on its groups, agent minus a
baseline on the pair's groups (agent and baseline recomputed together). Random has no fixed pick and
uses the agent's resample for its own interval and for agent minus Random.

Views:
- valued: picks that left the covered leagues are excluded from growth, beat rate, hit rate and
  regret and counted in the left share (the report's main table).
- leavers_lost: a pick that left counts as a loss: growth -100%, never beats the position median,
  loses to a valued real signing, value created = minus its price (regret on that basis). Questions
  where both players left are dropped from the hit rate.
- distinct: valued basis, each question weighted 1 / (questions the same strategy answered with the
  same player in the same window), so every distinct pick counts once.

Random: the point estimate is the bootstrap's own statistic with every question weighted once, on the same
draws as its interval: rates pooled over all 1,000 draws, medians (growth, regret) the per-draw median averaged
over the first 100 draws (RANDOM_BOOT_DRAWS; 1,000 would add about a minute per median figure). The window
metrics in backend/backtest/run.py (`random_metrics`) still average each metric over all 1,000 draws.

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


def components(node_lists: list[list]) -> np.ndarray:
    """Connected-component label per row: rows are linked when their node lists share a node."""
    parent: dict = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for nodes in node_lists:
        for u in nodes[1:]:
            ru, r0 = find(u), find(nodes[0])
            if ru != r0:
                parent[ru] = r0
    labels = np.empty(len(node_lists), dtype=object)
    for i, nodes in enumerate(node_lists):
        labels[i] = find(nodes[0]) if nodes else ("row", i)
    return pd.factorize(pd.Series(labels, dtype=object))[0]


def _nodes(df: pd.DataFrame, cols: list[str]) -> list[list]:
    """Per row, the (window, player) nodes in `cols` (a player id or a list of ids per cell)."""
    win = df["as_of"].astype(str).to_numpy()
    out = [[] for _ in range(len(df))]
    for c in cols:
        if c not in df:
            continue
        for i, v in enumerate(df[c].to_numpy()):
            vals = v if isinstance(v, (list, tuple, np.ndarray)) else [v]
            for x in vals:
                if x is not None and not (isinstance(x, float) and math.isnan(x)):
                    out[i].append((win[i], int(x)))
    return out


class ClusterResampler:
    """sign_one resampling: each figure resamples connected groups of questions.

    Two questions are linked when they read the same player's outcome in the same window, counting every
    player the figure depends on: for one strategy its pick and the real signing (the hit rate compares
    the two); for agent minus a baseline the agent's pick, the baseline's pick and the real signing. A
    player one strategy uses for many questions, or that both strategies pick, is drawn as one block.
    """

    def __init__(self, df: pd.DataFrame, resamples: int, seed: int, id_cols: dict[str, str] | None = None):
        """`id_cols` adds strategies beyond ID_COLS (name -> pick column), e.g. the sweep's beat-floor cells; the
        pair ("pair", name) then links the agent's pick, that column's pick and the real signing, as for a baseline."""
        self.df, self.resamples, self.seed = df, resamples, seed
        self.id_cols = {**ID_COLS, **(id_cols or {})}
        self._m: dict = {}
        self._n: dict = {}

    def _cols(self, key) -> list[str]:
        if isinstance(key, tuple):  # ("pair", baseline)
            return ["agent_id", self.id_cols[key[1]], "player_id"]
        return list(dict.fromkeys([self.id_cols[key], "player_id"]))

    def M(self, key) -> np.ndarray:
        if key not in self._m:
            labels = components(_nodes(self.df, self._cols(key)))
            self._n[key] = int(labels.max() + 1) if len(labels) else 0
            self._m[key] = _multiplicities(labels, self.resamples, self.seed)
        return self._m[key]

    def units(self, key) -> int:
        self.M(key)
        return self._n[key]


class MultiwayResampler:
    """squad_fill resampling: club-windows and (window, player) picks are both resampled.

    A club-window's portfolio shares players with many others (one agent pick sits in up to 58 headline
    club-windows), so club-windows are not independent and linking them leaves one block per window. One
    resample therefore draws club-windows with replacement (multiplicity c) and, independently, every
    (window, player) pick with replacement (multiplicity m, one draw per player, shared by every strategy
    that picked him). A club-window's weight is c times, for each side the figure reads, max(0, 1 + the
    sum over that side's portfolio of (m - 1)): one side for a strategy's own interval, the agent's and
    the baseline's for agent minus a baseline. A player drawn twice raises every portfolio he is in, one
    not drawn lowers them. tests/backtest/test_backtest.py
    (test_squad_multiway_resample_holds_its_size_under_the_null) checks it on seeded synthetic portfolios
    that share players at about the headline's reuse with no true difference: club-window clusters alone
    exclude zero in more than 30% of runs, this resample in at most 5%. It errs wide: a figure that
    depends little on shared players is widened too (agent minus the actual squads, whose players are
    almost never shared, still carries the agent side's factor).
    """

    def __init__(self, df: pd.DataFrame, resamples: int, seed: int):
        self.df, self.resamples, self.seed = df, resamples, seed
        cols = ["agent_ids", "actual_ids", *[f"{r}_ids" for r in bl.DETERMINISTIC]]
        self.nodes = {c: _nodes(df, [c]) for c in cols if c in df}
        allnodes = sorted({n for lists in self.nodes.values() for row in lists for n in row})
        self.index = {n: i for i, n in enumerate(allnodes)}
        R, P = len(df), len(allnodes)
        self.Mc = _multiplicities(np.arange(R), resamples, seed)
        rng = np.random.default_rng(seed + 1)  # players drawn independently of club-windows
        Mp = np.zeros((resamples, P))
        if P:
            draw = rng.integers(0, P, size=(resamples, P))
            np.add.at(Mp, (np.repeat(np.arange(resamples), P), draw.ravel()), 1.0)
        self.Mp = Mp
        self._m: dict = {}

    @staticmethod
    def _col(s: str) -> str:
        return f"{'actual' if s == 'actual_signing' else s}_ids"

    def _sides(self, key) -> list[str]:
        sides = ["agent", key[1]] if isinstance(key, tuple) else [key]
        return [self._col(x) for x in sides if self._col(x) in self.nodes]

    def _side(self, col: str) -> np.ndarray:
        S = np.zeros((len(self.df), len(self.index)))
        for r, row in enumerate(self.nodes[col]):
            for n in row:
                S[r, self.index[n]] += 1.0
        return np.clip(1.0 + self.Mp @ S.T - S.sum(axis=1), 0.0, None)

    def M(self, key) -> np.ndarray:
        if key not in self._m:
            W = self.Mc.copy()
            for col in self._sides(key):
                W *= self._side(col)
            self._m[key] = W
        return self._m[key]

    def units(self, key) -> dict:
        players = {n for col in self._sides(key) for row in self.nodes[col] for n in row}
        return {"club_windows": int(len(self.df)), "players": int(len(players))}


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
        if f"{s}_dlog" not in df:  # a strategy added after these results were computed (an older checkpoint)
            continue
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
        if f"{s}_dlog{sfx}" not in df:  # a strategy added after these results were computed (an older checkpoint)
            continue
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


def _random_point(mats: dict[str, np.ndarray], draws: int = RANDOM_BOOT_DRAWS) -> dict[str, float]:
    """Random's point estimate: `_random_boot` with every question weighted once (one row of ones), so the point
    and its interval come from the same draws and the same statistic (rates pooled over all draws, medians averaged
    over the first `draws` draws)."""
    n = next(iter(mats.values())).shape[0] if mats else 0
    ones = np.ones((1, n))
    return {m: float(v[0]) for m, v in _random_boot(mats, ones, draws).items()}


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
    resampler,
    *,
    weights: dict[str, np.ndarray] | None = None,
    random: dict[str, np.ndarray] | None = None,
    resamples: int = RESAMPLES,
    seed: int = SEED,
    random_draws: int = RANDOM_BOOT_DRAWS,
) -> dict:
    """Point estimates, 95% intervals and agent-minus-baseline verdicts for one set of rows.

    `resampler.M(key)` gives the (resamples x rows) weights: key = strategy for that strategy's own
    interval, ("pair", baseline) for agent minus that baseline. The agent and the baseline are recomputed
    on the pair's resample, so the difference allows for both sides' reuse of a player. Random has no
    fixed pick: it uses the agent's resample, for its own interval and for agent minus Random.
    """
    n = len(next(iter(arrays.values()))["growth"]) if arrays else 0
    out: dict = {"n": int(n), "clusters": 0, "resamples": resamples, "seed": seed, "strategies": {}, "diff": {}, "units": {}}
    if n == 0:
        return out

    def stat(s, m, M):
        w = weights[s] if weights is not None else np.ones(n)
        x = arrays[s][m].astype(float).copy()
        x[w <= 0] = np.nan
        point, boot = _stat(x, w, M, median=m in MEDIAN_METRICS)
        if m == "growth":
            point, boot = float(np.expm1(point)), np.expm1(boot)
        return point, boot

    agent_boot: dict[str, np.ndarray] = {}
    for s in arrays:
        M = resampler.M(s)
        out["strategies"][s] = {}
        for m in METRICS:
            point, boot = stat(s, m, M)
            lo, hi = _interval(boot)
            out["strategies"][s][m] = {"value": point, "lo": lo, "hi": hi}
            if s == "agent":
                agent_boot[m] = boot
    out["units"] = {s: resampler.units(s) for s in arrays}
    u = out["units"].get("agent", 0)
    out["clusters"] = u["club_windows"] if isinstance(u, dict) else u  # squad_fill: club-windows; the players are in units
    rb = None
    if random is not None:
        pt = _random_point(random, random_draws)
        rb = _random_boot(random, resampler.M("agent"), random_draws)
        out["strategies"]["random"] = {m: {"value": pt[m], "lo": _interval(rb[m])[0], "hi": _interval(rb[m])[1]} for m in METRICS}
    a = out["strategies"]["agent"]
    pair_units = {}
    for b in [s for s in out["strategies"] if s != "agent"]:
        out["diff"][b] = {}
        if b == "random":
            a_boot, b_boot = agent_boot, rb
        else:
            M = resampler.M(("pair", b))
            pair_units[b] = resampler.units(("pair", b))
            a_boot = {m: stat("agent", m, M)[1] for m in METRICS}
            b_boot = {m: stat(b, m, M)[1] for m in METRICS}
        for m in METRICS:
            if m == "hit_rate" and b == "actual_signing":
                value, boot = a[m]["value"] - 0.5, a_boot[m] - 0.5
            else:
                value, boot = a[m]["value"] - out["strategies"][b][m]["value"], a_boot[m] - b_boot[m]
            if m in ("growth", "regret"):
                with np.errstate(invalid="ignore"):
                    boot = np.where(np.isfinite(boot), boot, np.nan)
            lo, hi = _interval(boot)
            out["diff"][b][m] = {"value": float(value) if np.isfinite(value) else np.nan, "lo": lo, "hi": hi,
                                 "verdict": verdict(lo, hi, HIGHER_IS_BETTER[m])}
    out["units"]["pairs"] = pair_units
    return out


def bootstrap_old_clusters(arrays, clusters: np.ndarray, **kw) -> dict:
    """The round 1 and 2 method (one cluster label per row shared by every strategy and difference).

    Kept for tests that show where it is too narrow; the report does not use it.
    """
    class _Fixed:
        def __init__(self):
            self._M = _multiplicities(np.asarray(clusters), kw.get("resamples", RESAMPLES), kw.get("seed", SEED))
            self._n = int(len(np.unique(clusters)))

        def M(self, key):
            return self._M

        def units(self, key):
            return self._n

    return bootstrap(arrays, _Fixed(), **kw)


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
        return {v: bootstrap({}, None) for v in views}
    rs = ClusterResampler(df, kw.get("resamples", RESAMPLES), kw.get("seed", SEED))
    out = {}
    for v in views:
        if v == "distinct":
            out[v] = bootstrap(sign_one_arrays(df, "valued"), rs, weights=distinct_weights(df), **kw)
        else:
            out[v] = bootstrap(sign_one_arrays(df, v), rs, random=sign_one_random(df, rnd, v) if rnd else None, **kw)
    return out


def squad_views(df: pd.DataFrame, rd: dict, views=("valued", "leavers_lost"), **kw) -> dict:
    if df.empty:
        return {v: bootstrap({}, None) for v in views}
    rs = MultiwayResampler(df, kw.get("resamples", RESAMPLES), kw.get("seed", SEED))
    return {v: bootstrap(squad_arrays(df, v), rs, random=squad_random(df, rd, v) if rd else None, **kw) for v in views}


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


def squad_concentration(df: pd.DataFrame) -> dict:
    """squad_fill per strategy: slots, distinct (window, player) picks, share of slots the top 10% fill, most club-windows for one player."""
    out = {}
    if df.empty:
        return out
    for s in ["agent", "actual_signing", *bl.DETERMINISTIC]:
        col = f"{'actual' if s == 'actual_signing' else s}_ids"
        if col not in df:
            continue
        counts = pd.Series([n for row in _nodes(df, [col]) for n in set(row)]).value_counts()
        slots = int(sum(len(row) for row in _nodes(df, [col])))
        k = max(1, len(counts) // 10)
        out[s] = {"slots": slots, "distinct": int(len(counts)), "slots_per_pick": float(slots / len(counts)) if len(counts) else np.nan,
                  "top10_picks": int(k), "top10_share": float(counts.head(k).sum() / slots) if slots else np.nan,
                  "max_reuse": int(counts.iloc[0]) if len(counts) else 0}
    return out


def analyse(report) -> dict:
    """Every interval, view and concentration figure the report and backtest.json show."""
    head = report.headline()
    out: dict = {"method": {"resamples": RESAMPLES, "seed": SEED, "random_boot_draws": RANDOM_BOOT_DRAWS,
                            "cluster_sign_one": "connected groups of questions sharing a (window, player): the figure's picks and the real signing",
                            "cluster_squad_fill": "club-windows x (window, player) picks, weight c * prod over sides of max(0, 1 + sum(m - 1))"}}
    df, rnd = sign_one_frame(head)
    sdf, srd = squad_frame(head)
    inp = df["actual_in_pool"].astype(bool).to_numpy() if len(df) else np.zeros(0, dtype=bool)
    # in the pool and not already the buyer's own player at as_of, so every strategy could have picked him
    own = df["actual_is_buyers_own"].astype(bool).to_numpy() if "actual_is_buyers_own" in df else np.zeros(len(df), dtype=bool)
    pick = inp & ~own
    # the headline questions whose real signing has a recorded fee above 0 (report: beside the headline table)
    fee = (pd.to_numeric(df["fee_check"], errors="coerce") > 0).to_numpy() if "fee_check" in df else np.zeros(len(df), dtype=bool)
    out["headline"] = {
        "sign_one": sign_one_views(df, rnd),
        "fee_recorded": sign_one_views(df[fee].reset_index(drop=True), {k: v[fee] for k, v in rnd.items()}, views=("valued", "leavers_lost")) if fee.any() else {},
        "like_for_like": sign_one_views(df[inp].reset_index(drop=True), {k: v[inp] for k, v in rnd.items()}, views=("valued", "leavers_lost")) if len(df) else {},
        "like_for_like_pickable": sign_one_views(df[pick].reset_index(drop=True), {k: v[pick] for k, v in rnd.items()}, views=("valued", "leavers_lost")) if pick.any() else {},
        "squad_fill": squad_views(sdf, srd),
        "concentration": concentration(df),
        "squad_concentration": squad_concentration(sdf),
        "squad_by_window": [{"as_of": w.as_of.isoformat(), **{s: (w.squad_metrics.get(s) or {}).get("growth") for s in ("agent", "actual_signing", "youngest")}}
                            for w in head if w.squad_metrics and "agent" in w.squad_metrics],
    }
    adf, arnd = sign_one_frame(report.windows)
    out["all_windows"] = {"sign_one": sign_one_views(adf, arnd, views=("valued", "leavers_lost")), "concentration": concentration(adf)}
    out["windows"] = {}
    for w in report.windows:
        wdf, wrnd = sign_one_frame([w])
        out["windows"][w.as_of.isoformat()] = {"sign_one": sign_one_views(wdf, wrnd, views=("valued", "leavers_lost")), "concentration": concentration(wdf)}
    return out
