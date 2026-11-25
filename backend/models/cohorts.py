"""Training cohorts: the as-of candidate pool on a date, joined to outcomes realised after it.

One row per player in `candidate_pool(con, as_of, [], None, COHORT_MIN_PREV_MINUTES)`. Features are
the pool's columns, read strictly before as_of. Outcomes are read on or after as_of and, when
`outcome_before` is given, strictly before it. Nothing else in this module looks at later rows.

Growth (value model, CQR):
- mv_24m: the latest `player_valuations` value dated in [as_of + 640, as_of + 820] days (24 months
  plus or minus 90 days), read through the data layer's `mv_as_of` at the window's end. mv_24m_date is its date. y_growth = ln(mv_24m / mv_eur).
- `outcome_before` clips the window to dates strictly before it. `train_models` passes the test
  as_of, which only bites the calibration cohort (as_of = test minus 2 years; its window would end
  about 90 days after the test date). The valuation cycle has a June peak, so the clipped window
  still holds the late-June update for most players.
- y_left: no positive valuation in the window (the player left the covered leagues or stopped being
  valued). Growth is undefined, so left players are not regression rows. They are their own outcome.
- y_censored: only possible when the window is clipped. No valuation in the clipped window, but a
  valuation in [as_of + 455, cutoff), so the player was still being valued and his 24-month value
  may sit after the cutoff. Censored rows carry no growth or beat label and are never called left.

Fit (minutes classifier):
- The season after as_of is Y (as_of.year from 1 July, else the year before). The target league is
  where the player actually went: a summer mover into league L in season Y, as defined by
  `adaptation_movers` (latest qualifying transfer if several), otherwise his as-of league
  (`league_id` from the pool). He counts as a mover only when L differs from his as-of league_id
  (10 to 16% of summer movers already sit at the target club on 1 July after a June transfer).
  This matches the score-time convention: a candidate outside the target league is a mover, inside
  it (or with no league named) a stayer.
- fit_minutes: minutes in games with `games.competition_id = target` and `games.season = Y`, dated
  on or after as_of and before 1 September Y+1 (and before `outcome_before`). y_fit = minutes >= 900.
  NaN when the target league is unknown (stayer with no as-of league) or the window is clipped.
- adaptation_rate for movers: `adaptation_table(con, target, as_of)` shrunk rate for the mover's
  source league, so it uses only seasons that finished before the cohort's as_of, exactly as the
  live pool does. Stayers keep NaN, which is what `candidate_pool` gives a candidate already in the
  target league or with no league named. fit_source_league keeps the source used for the lookup.
  Train/serve difference: training takes the source from `adaptation_movers` (the from-club's
  league in season Y-1), serving from the pool's as-of `league_id` (the club's latest domestic
  game in the past 365 days). They disagree on 4 of 266 movers in the 2018 cohort.

Beat pool: see `beat.beat_label`.
"""

from __future__ import annotations

import hashlib
import os
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from backend.config import settings
from backend.data.adaptation import MIN_MINUTES, adaptation_movers, adaptation_table, shrunk_lookup
from backend.data.asof import candidate_pool, mv_as_of
from backend.data.duck import data_version_of
from backend.models.beat import beat_label

COHORT_MIN_PREV_MINUTES = 900  # the Spec default pool definition
GROWTH_HORIZON_DAYS = 730  # the default outcome horizon (24 months); `horizon_days` arguments override it per call
GROWTH_WINDOW_DAYS = 90
TRACKED_LOOKBACK_DAYS = 185  # censoring check: valued within ~6 months before the window opens
FIT_SEASON_END = (9, 1)  # month, day in Y+1: exclusive end of the minutes window

OUTCOME_COLUMNS = [
    "as_of",
    "mv_24m",
    "mv_24m_date",
    "y_growth",
    "y_left",
    "y_censored",
    "fit_target",
    "fit_source_league",
    "moved",
    "fit_minutes",
    "fit_last_date",
    "y_fit",
    "y_beat",
]


def season_after(as_of: date) -> int:
    return as_of.year if as_of.month >= 7 else as_of.year - 1


def horizon_days_of(months: int) -> int:
    """Outcome horizon in days for a horizon in months: 12 -> 365, 24 -> 730, 36 -> 1095."""
    return int(round(months * 365 / 12))


def growth_window(
    as_of: date, outcome_before: date | None, horizon_days: int = GROWTH_HORIZON_DAYS
) -> tuple[date, date, bool]:
    """[lo, hi_excl) for the horizon value (mv_24m at the default horizon), and whether `outcome_before` clipped it."""
    lo = as_of + timedelta(days=horizon_days - GROWTH_WINDOW_DAYS)
    hi_excl = as_of + timedelta(days=horizon_days + GROWTH_WINDOW_DAYS + 1)
    clipped = outcome_before is not None and outcome_before < hi_excl
    if clipped:
        if outcome_before <= lo:
            raise ValueError(f"outcome_before {outcome_before} leaves no growth window for cohort {as_of}")
        hi_excl = outcome_before
    return lo, hi_excl, clipped


def _growth(
    con: duckdb.DuckDBPyConnection,
    ids: pd.DataFrame,
    as_of: date,
    outcome_before: date | None,
    horizon_days: int = GROWTH_HORIZON_DAYS,
) -> pd.DataFrame:
    """mv_24m through the data layer's `mv_as_of`: the latest valuation strictly before the window's end.

    It is the window's value when dated on or after the window's start. A non-positive latest value
    counts as no value. With a non-default `horizon_days` the columns keep their names (mv_24m,
    mv_24m_date) but hold the value at that horizon.
    """
    lo, hi_excl, clipped = growth_window(as_of, outcome_before, horizon_days)
    track_lo = lo - timedelta(days=TRACKED_LOOKBACK_DAYS)
    latest = mv_as_of(con, ids["player_id"].tolist(), hi_excl)[["player_id", "valuation_date", "mv_eur"]]
    df = ids.merge(latest, on="player_id", how="left", validate="one_to_one")
    vdate = pd.to_datetime(df["valuation_date"])
    positive = df["mv_eur"].astype(float) > 0
    has = positive & (vdate >= pd.Timestamp(lo))
    tracked = positive & (vdate >= pd.Timestamp(track_lo))
    out = pd.DataFrame({"player_id": df["player_id"]})
    out["mv_24m"] = df["mv_eur"].astype(float).where(has)
    out["mv_24m_date"] = vdate.where(has)
    out["y_censored"] = clipped & ~has & tracked
    out["y_left"] = ~has & ~out["y_censored"]
    return out


def _movers(con: duckdb.DuckDBPyConnection, pool: pd.DataFrame, as_of: date, fit_end: date) -> pd.DataFrame:
    """Summer movers in season Y among cohort players: player_id, fit_target, source_league, adaptation_rate."""
    y = season_after(as_of)
    cur = con.cursor()
    leagues = [
        r[0]
        for r in cur.execute(
            "select distinct competition_id from games where competition_type = 'domestic_league' and date < $end order by 1",
            {"end": fit_end},
        ).fetchall()
    ]
    cur.close()
    ids = set(pool["player_id"].astype(int))
    frames = []
    for lg in leagues:
        m = adaptation_movers(con, lg, fit_end)
        m = m[(m["season"] == y) & m["player_id"].isin(ids)]
        if m.empty:
            continue
        table, p0 = adaptation_table(con, lg, as_of)
        rates = {src: shrunk_lookup(table, p0, src)[0] for src in m["source_league"].unique()}
        ns = {src: shrunk_lookup(table, p0, src)[1] for src in m["source_league"].unique()}
        frames.append(
            pd.DataFrame(
                {
                    "player_id": m["player_id"].astype(int).to_numpy(),
                    "transfer_date": pd.to_datetime(m["transfer_date"]).to_numpy(),
                    "fit_target": lg,
                    "source_league": m["source_league"].to_numpy(),
                    "mover_rate": m["source_league"].map(rates).astype(float).to_numpy(),
                    "mover_n": m["source_league"].map(ns).astype(int).to_numpy(),
                }
            )
        )
    if not frames:
        return pd.DataFrame(columns=["player_id", "fit_target", "source_league", "mover_rate", "mover_n"])
    out = pd.concat(frames, ignore_index=True)
    out = out.sort_values(["player_id", "transfer_date", "fit_target"]).groupby("player_id").tail(1)
    return out.drop(columns="transfer_date")


def _fit_minutes(con: duckdb.DuckDBPyConnection, targets: pd.DataFrame, as_of: date, fit_end: date) -> pd.DataFrame:
    cur = con.cursor()  # own cursor: the temp registration never touches the caller's connection state
    cur.register("_fit_targets", targets[["player_id", "fit_target"]])
    try:
        return cur.execute(
            """
            select t.player_id, sum(a.minutes_played) as fit_minutes, max(a.date) as fit_last_date
            from _fit_targets t
            join appearances a on a.player_id = t.player_id
            join games g on g.game_id = a.game_id and g.competition_id = t.fit_target
            where g.season = $season and a.date >= $as_of and a.date < $fit_end
            group by t.player_id
            """,
            {"season": season_after(as_of), "as_of": as_of, "fit_end": fit_end},
        ).df()
    finally:
        cur.close()


def _build(
    con: duckdb.DuckDBPyConnection, as_of: date, outcome_before: date | None, horizon_days: int = GROWTH_HORIZON_DAYS
) -> pd.DataFrame:
    pool = candidate_pool(con, as_of, [], None, COHORT_MIN_PREV_MINUTES)
    ids = pool[["player_id"]].astype({"player_id": "int64"})

    g = _growth(con, ids, as_of, outcome_before, horizon_days)
    df = pool.merge(g, on="player_id", how="left", validate="one_to_one")
    df["y_growth"] = np.log(df["mv_24m"] / df["mv_eur"])

    y = season_after(as_of)
    fit_end = date(y + 1, *FIT_SEASON_END)
    fit_clipped = outcome_before is not None and outcome_before < fit_end
    eff_end = min(fit_end, outcome_before) if outcome_before else fit_end
    movers = _movers(con, pool, as_of, eff_end)
    df = df.merge(movers, on="player_id", how="left", validate="one_to_one")
    # a June transfer can already put the player at the target club before as_of; the live pool then
    # treats him as in the target league (no rate), so he is a stayer here too
    df["moved"] = df["fit_target"].notna() & (df["fit_target"] != df["league_id"])
    df["fit_target"] = df["fit_target"].where(df["moved"], df["league_id"])
    df["adaptation_rate"] = df["mover_rate"].where(df["moved"], np.nan).astype(float)
    df["adaptation_n"] = df["mover_n"].where(df["moved"], 0).fillna(0).astype(int)
    df["fit_source_league"] = df["source_league"].where(df["moved"], None)
    df = df.drop(columns=["mover_rate", "mover_n", "source_league"])

    known = df[df["fit_target"].notna()]
    mins = _fit_minutes(con, known, as_of, eff_end)
    df = df.merge(mins, on="player_id", how="left", validate="one_to_one")
    df["fit_minutes"] = df["fit_minutes"].fillna(0.0).where(df["fit_target"].notna(), np.nan)
    df["y_fit"] = (df["fit_minutes"] >= MIN_MINUTES).astype(float).where(df["fit_minutes"].notna(), np.nan)
    if fit_clipped:
        df["y_fit"] = np.nan

    df["y_beat"] = beat_label(df)
    df["as_of"] = pd.Timestamp(as_of)
    df["mv_24m_date"] = pd.to_datetime(df["mv_24m_date"])
    df["fit_last_date"] = pd.to_datetime(df["fit_last_date"])
    df["y_left"] = df["y_left"].astype(bool)
    df["y_censored"] = df["y_censored"].astype(bool)
    df["moved"] = df["moved"].astype(bool)
    return df.reset_index(drop=True)


def _source_hash() -> str:
    """Hash of the code and settings that define a cohort, so a change in either invalidates the cache.

    config.py is included because `settings.data_start` sets the first season `adaptation_movers` counts.
    """
    h = hashlib.sha256()
    root = settings.root / "backend"
    files = sorted((root / "data").glob("*.py")) + [
        root / "config.py",
        root / "models" / "cohorts.py",
        root / "models" / "beat.py",
    ]
    h.update(f"data_start={settings.data_start}".encode())
    for p in files:
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def data_version(con: duckdb.DuckDBPyConnection) -> str:
    """`data_version_of` on a throwaway cursor, so no pending result is left on the caller's connection."""
    cur = con.cursor()
    try:
        return data_version_of(cur)
    finally:
        cur.close()


def cohort_cache_dir(con: duckdb.DuckDBPyConnection) -> Path:
    return settings.state_dir / "models" / "cohorts" / f"{data_version(con)}-{_source_hash()}"


def cohort_cache_path(
    con: duckdb.DuckDBPyConnection, as_of: date, outcome_before: date | None, horizon_days: int = GROWTH_HORIZON_DAYS
) -> Path:
    """Cache file of one cohort. The default horizon keeps the historical name; any other adds `__h<days>`."""
    tag = outcome_before.isoformat() if outcome_before else "open"
    suffix = "" if horizon_days == GROWTH_HORIZON_DAYS else f"__h{int(horizon_days)}"
    return cohort_cache_dir(con) / f"{as_of.isoformat()}__{tag}{suffix}.parquet"


def build_cohort(
    con: duckdb.DuckDBPyConnection,
    as_of: date,
    *,
    outcome_before: date | None = None,
    cache: bool = False,
    horizon_days: int = GROWTH_HORIZON_DAYS,
) -> pd.DataFrame:
    """Candidate rows at `as_of` (`CANDIDATE_COLUMNS`) plus `OUTCOME_COLUMNS`. See the module docstring.

    `horizon_days` moves the growth window (default 730, the 24-month definition); the fit label is
    season Y whatever the horizon. `cache=True` stores the frame under
    `state/models/cohorts/<data_version>-<source hash>/` (`cohort_cache_path`). A poisoned or modified
    connection that reports the same data_version must use `cache=False`.
    """
    path = None
    if cache:
        path = cohort_cache_path(con, as_of, outcome_before, horizon_days)
        if path.exists():
            return pd.read_parquet(path)
    df = _build(con, as_of, outcome_before, horizon_days)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
        df.to_parquet(tmp, index=False)
        os.replace(tmp, path)
        df = pd.read_parquet(path)
    return df
