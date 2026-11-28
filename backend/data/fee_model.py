"""Fee model: a per-player fee/value ratio, fitted on fee-paid transfers dated before as_of.

Training rows: `price.fee_sample(con, as_of)`, every transfer with `transfer_fee > 0` and
`transfer_date < as_of`, each divided by the player's latest valuation dated in the 365 days
before the transfer (the same value basis the proxy multiplies).

Features (`FEATURES`), all knowable at the transfer date:
- age: years from date of birth to the transfer date (days / 365.25), or to as_of when pricing.
- log_mv: ln of that valuation.
- seller_league, buyer_league: the as-of league of the selling and buying club.
- seller_strength, buyer_strength: the as-of club strength (mean value of the club's valued players).
- sub_position: `players.sub_position` (assumed stable over a career, as in the pool).
- contract_years_left: always NaN here; the EA FC contract year (backend/data/ea.py) is not joined onto the
  training rows. The column exists so the model's inputs keep their shape if it is. A feature with fewer than two distinct values in the training rows
  is left out of that fit (`FeeModel.columns`), since it cannot be split on.
League and strength come from `asof.club_strength_as_of`, the pool's own definitions. A training
fee reads them at 1 July of its season (July to June), which is on or before the transfer date
and so before as_of. When pricing at as_of they are read at as_of itself.

Model: HistGradientBoostingRegressor on ln(fee / value) with absolute error loss (the conditional
median), so a few record fees cannot move it. Predicted ratios are clipped to the 1st to 99th
percentile of the training ratios. Leagues and sub-positions unseen in training are treated as
missing. Fewer than `price.MIN_FEE_SAMPLE` usable fees raises ValueError, as the flat ratio does.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date

import duckdb
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from backend.data.duck import data_version_of

NUMERIC_FEATURES = ["age", "log_mv", "seller_strength", "buyer_strength", "contract_years_left"]
CATEGORICAL_FEATURES = ["seller_league", "buyer_league", "sub_position"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES

CLIP_QUANTILES = (0.01, 0.99)
HGB_PARAMS = dict(
    loss="absolute_error",
    max_iter=300,
    learning_rate=0.05,
    min_samples_leaf=40,
    early_stopping=False,
    random_state=0,
)

# Most recent keys kept per cache. A backtest fits at about 12 dates; one fit reads a strength
# snapshot per training season (19 at 2023), and every key is a 1 July, so 32 holds them all.
MODEL_CACHE_SIZE = 16
STRENGTH_CACHE_SIZE = 32

_strength_cache: OrderedDict[tuple[str, str, date], pd.DataFrame] = OrderedDict()
_model_cache: OrderedDict[tuple[str, str, date], "FeeModel"] = OrderedDict()
_lock = threading.Lock()


def cache_key(con: duckdb.DuckDBPyConnection, as_of: date) -> tuple[str, str, date] | None:
    """(database file, data_version, as_of) for a connection on a database file; None for any other.

    An in-memory connection (views over an attached snapshot, as the leak tests build) has no file,
    so it never shares an entry with the snapshot it reads, whatever its meta table says.
    """
    # fetchall, not fetchone: an unfinished result blocks a later con.register on the same connection
    rows = con.execute("select path from duckdb_databases() where database_name = current_database()").fetchall()
    row = rows[0] if rows else None
    if not row or not row[0]:
        return None
    return (row[0], data_version_of(con), as_of)


def _cached(cache: OrderedDict, size: int, key, make):
    """LRU lookup: the value for `key`, made on a miss (outside the lock); past `size` keys the least
    recently used goes. `key` None means no caching: `make()` every time."""
    if key is None:
        return make()
    with _lock:
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
    value = make()
    with _lock:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > size:
            cache.popitem(last=False)
    return value


def season_start(d: pd.Timestamp) -> date:
    """1 July of the season (July to June) that `d` falls in."""
    return date(d.year if d.month >= 7 else d.year - 1, 7, 1)


def club_strength(con: duckdb.DuckDBPyConnection, as_of: date, cache: bool = True) -> pd.DataFrame:
    """`asof.club_strength_as_of`, cached per `cache_key` when `cache`."""
    from backend.data.asof import club_strength_as_of

    key = cache_key(con, as_of) if cache else None
    return _cached(_strength_cache, STRENGTH_CACHE_SIZE, key, lambda: club_strength_as_of(con, as_of))


def player_bio(con: duckdb.DuckDBPyConnection, player_ids) -> pd.DataFrame:
    ids = sorted({int(i) for i in player_ids})
    return con.execute(
        "select player_id, sub_position, date_of_birth from players where list_contains($ids, player_id)",
        {"ids": ids},
    ).df()


def _fee_frame(con: duckdb.DuckDBPyConnection, before: date, since: date | None = None, cache: bool = True) -> pd.DataFrame:
    """Fee-paid transfers dated before `before` (and on or after `since`) with the model features.

    Private: with `since` set it reads fees after a fit's as_of, which only the walk-forward test may do.
    """
    from backend.data.price import fee_sample

    f = fee_sample(con, before)
    if since is not None:
        f = f[f["transfer_date"] >= pd.Timestamp(since)]
    f = f.reset_index(drop=True)
    bio = player_bio(con, f["player_id"])
    f = f.merge(bio, on="player_id", how="left")
    f["age"] = (f["transfer_date"] - pd.to_datetime(f["date_of_birth"])).dt.days / 365.25
    f["log_mv"] = np.log(f["mv_eur"].astype(float))
    f["snapshot_date"] = pd.to_datetime(f["transfer_date"].map(season_start))
    parts = []
    for snap, g in f.groupby("snapshot_date", sort=True):
        cs = club_strength(con, snap.date(), cache).set_index("club_id")
        g = g.copy()
        for side, col in (("seller", "from_club_id"), ("buyer", "to_club_id")):
            ids = g[col]
            g[f"{side}_league"] = ids.map(cs["league_id"]).astype(object)
            g[f"{side}_strength"] = ids.map(cs["club_strength"]).astype(float)
        parts.append(g)
    keys = ["transfer_date", "player_id", "transfer_fee", "from_club_id", "to_club_id"]
    f = pd.concat(parts).sort_values(keys, kind="mergesort").reset_index(drop=True) if parts else f
    f["contract_years_left"] = np.nan
    return f


@dataclass(frozen=True)
class FeeModel:
    as_of: date
    regressor: HistGradientBoostingRegressor
    categories: dict[str, list[str]]
    clip_lo: float
    clip_hi: float
    flat_ratio: float
    n_train: int
    train_max_date: pd.Timestamp
    columns: tuple[str, ...] = tuple(FEATURES)

    def design(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Model inputs: numeric features as float, categoricals as codes of the training categories."""
        x = pd.DataFrame(index=frame.index)
        for c in NUMERIC_FEATURES:
            if c == "log_mv" and c not in frame:
                x[c] = np.log(frame["mv_eur"].astype(float))
            else:
                x[c] = frame[c].astype(float) if c in frame else np.nan
        for c in CATEGORICAL_FEATURES:
            codes = pd.Categorical(frame[c].where(frame[c].notna(), None), categories=self.categories[c]).codes
            x[c] = np.where(codes < 0, np.nan, codes).astype(float)
        return x[list(self.columns)]

    def predict_ratio(self, frame: pd.DataFrame) -> np.ndarray:
        """Fee / value per row, clipped to the training ratios' 1st to 99th percentile."""
        if len(frame) == 0:
            return np.array([], dtype=float)
        pred = np.exp(self.regressor.predict(self.design(frame)))
        return np.clip(pred, self.clip_lo, self.clip_hi)


def _fit(con: duckdb.DuckDBPyConnection, as_of: date, cache: bool) -> FeeModel:
    from backend.data.price import MIN_FEE_SAMPLE

    f = _fee_frame(con, as_of, cache=cache)
    if len(f) < MIN_FEE_SAMPLE:
        raise ValueError(f"only {len(f)} fee-paid transfers with a prior valuation before {as_of}; need {MIN_FEE_SAMPLE}")
    y = np.log(f["ratio"].astype(float).to_numpy())
    categories = {c: sorted(f[c].dropna().astype(str).unique().tolist()) for c in CATEGORICAL_FEATURES}
    shell = FeeModel(as_of, None, categories, 0.0, 0.0, 0.0, len(f), f["transfer_date"].max())  # type: ignore[arg-type]
    x = shell.design(f)
    # a feature with fewer than two values in training (contract_years_left, always NaN) cannot be binned
    x = x[[c for c in x.columns if x[c].nunique() > 1]]
    mask = [c in CATEGORICAL_FEATURES for c in x.columns]
    reg = HistGradientBoostingRegressor(categorical_features=mask, **HGB_PARAMS).fit(x, y)
    lo, hi = np.exp(np.quantile(y, CLIP_QUANTILES))
    return FeeModel(
        as_of=as_of,
        regressor=reg,
        categories=categories,
        clip_lo=float(lo),
        clip_hi=float(hi),
        flat_ratio=float(np.exp(np.median(y))),
        n_train=len(f),
        train_max_date=f["transfer_date"].max(),
        columns=tuple(x.columns),
    )


def fit_fee_model(con: duckdb.DuckDBPyConnection, as_of: date, cache: bool = True) -> FeeModel:
    """Fee model trained on fee-paid transfers dated before `as_of`. Cached per `cache_key`.

    `cache=False` refits from `con` and reads no cached strength, so a leak test sees only `con`. A
    connection with no database file (`cache_key` None) is never cached either.
    """
    key = cache_key(con, as_of) if cache else None
    if key is None:
        return _fit(con, as_of, cache=False)
    return _cached(_model_cache, MODEL_CACHE_SIZE, key, lambda: _fit(con, as_of, cache=True))
