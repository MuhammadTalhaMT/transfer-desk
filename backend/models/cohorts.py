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
- The season after as_of is Y (as_of.year from 1 July, else the year before).
- Label club and league (fit_club_id, fit_target): where the player actually played. For a player with
  a `movers.summer_movers` row in Y (appearance-detected or transfer-row arrival) whose origin is
  covered (from_league not null, the rows the adaptation rate counts) it is that row's to_club_id and
  to_league. Otherwise it is the club and league of his first season-Y league appearance in
  [as_of, 16 October Y), the mover cutoff, else his 1 July club and as-of league (`club_id`,
  `league_id`). A first game after 15 October (a winter move) does not change the label club.
  A loan made permanent is not a summer move, so it falls in the second case and is labelled at the
  club he played for.
- Mover (moved, adaptation_rate): the label league differs from his as-of league_id, which is what
  makes a candidate a mover at serve time. A June transfer can already put him in the target league on
  1 July: he is then a stayer, as serving sees him.
- fit_minutes: minutes for fit_club_id in games with `games.competition_id = fit_target` and
  `games.season = Y`, dated on or after as_of and before 1 September Y+1 (and before
  `outcome_before`). y_fit = minutes >= 900. Minutes for another club (a January move) do not count,
  because the buying club is the one the decision is for. NaN when the target league is unknown or
  the window is clipped.
- Stayer whose label club leaves the league (fit_club_off_league): a stayer is labelled at his 1 July
  club in its as-of league unless he played a season-Y league game before 16 October. When that club
  has no `domestic_league` game in fit_target in season Y inside the minutes window (relegated in May,
  or a club whose new division is not covered), his minutes are 0 by construction and say only that
  the club changed division. y_fit is NaN for these rows (fit_minutes stays 0), so fit training and
  calibration skip them; `score._sizes` counts them as fit_stayers_dropped_club_off_league. The flag is
  not set when the window is clipped, where every y_fit is NaN anyway. The check reads the same
  games, season and window as fit_minutes, so it is outcome side like the label.
  Movers are not checked: their label league comes from where they played.
- adaptation_rate for movers: `adaptation_table(con, fit_target, as_of)` shrunk rate for the mover's
  source league, so it uses only seasons that finished before the cohort's as_of, exactly as the
  live pool does. Stayers keep NaN, which is what `candidate_pool` gives a candidate already in the
  target league or with no league named. fit_source_league keeps the source used for the lookup:
  for a summer move with a covered origin in another league, its from_league (the league in season
  Y-1 of his last appearance club, or of the transfer's from-club when he has no appearance);
  otherwise his as-of `league_id`, "NONE" when null, as serving reads it. Train/serve difference:
  serving always uses the as-of `league_id`, typically different for a loanee whose last appearance
  was for the loan club but who is back at his parent club on 1 July. Before 2014 the adaptation
  table is empty, so movers there have NaN rates.

Measured figures: snapshot 2026-06-12-c629edba, open cohorts (no `outcome_before`) at 1 July 2016,
2018 and 2020 unless named, on this module as written.
- Rows: 4,010, 3,987 and 3,636. The label club differs from the 1 July club for 748, 801 and 519.
  In 2018, 52 of the 801 come from the first-appearance branch; without the 16 October cap that
  branch gave 138, 86 of them a first game on or after 16 October.
- Movers: 337, 366 and 228, of which 46, 68 and 28 are not adaptation moves. In 2018, 39 of the 68
  have no covered summer move (all 39 already played for the label club in the 12 months before
  1 July: loans made permanent, whose as-of club is the parent) and 29 have a summer move inside the
  destination league. 1 July 2013: 247 movers, all with NaN rates.
- Summer movers whose fit_source_league differs from the as-of league: 16 of 291, 23 of 298 and
  17 of 200.
- Stayers whose label club leaves the league (y_fit NaN): 353, 396, 346, 377, 367, 368, 390, 289 and
  413 at 1 July 2013 to 2021. All of them had y_fit 0 before the rule; no other row changed. Labelled
  fit rows at 1 July 2018 and 2019: 3,581 and 3,573 (3,949 and 3,963 before).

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
from backend.data.adaptation import MIN_MINUTES, NONE_LEAGUE, adaptation_table, shrunk_lookup
from backend.data.asof import candidate_pool, mv_as_of
from backend.data.duck import data_version_of
from backend.data.fetch import pins_digest
from backend.data.movers import summer_movers
from backend.models.beat import beat_label

COHORT_MIN_PREV_MINUTES = 900  # the Spec default pool definition
GROWTH_HORIZON_DAYS = 730  # the default outcome horizon (24 months); `horizon_days` arguments override it per call
GROWTH_WINDOW_DAYS = 90
TRACKED_LOOKBACK_DAYS = 185  # censoring check: valued within ~6 months before the window opens
FIT_SEASON_END = (9, 1)  # month, day in Y+1: exclusive end of the minutes window
MOVER_CUTOFF = (10, 16)  # month, day in Y: `summer_movers` reads only rows dated before it

OUTCOME_COLUMNS = [
    "as_of",
    "mv_24m",
    "mv_24m_date",
    "y_growth",
    "y_left",
    "y_censored",
    "fit_target",
    "fit_club_id",
    "fit_source_league",
    "moved",
    "fit_minutes",
    "fit_last_date",
    "fit_club_off_league",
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
    """Summer moves in season Y among cohort players, one row per player.

    Only rows with a covered origin (from_league not null), as for `adaptation_movers`: an arrival from
    outside the covered leagues is labelled like a stayer. Columns: player_id, move_club_id, move_league
    (the destination: to_club_id, to_league) and source_league (from_league when it is another league
    than the destination, the rows `adaptation_movers` counts; else null).
    """
    y = season_after(as_of)
    cutoff = date(y, *MOVER_CUTOFF)
    if fit_end < cutoff:
        # the mover table for Y reads rows up to 15 October Y; an earlier outcome bound would leak past it
        raise ValueError(f"outcome bound {fit_end} is before the mover cutoff {cutoff} for season {y}")
    m = summer_movers(con, y)
    m = m[m["player_id"].isin(set(pool["player_id"].astype(int))) & m["to_league"].notna() & m["from_league"].notna()]
    adapt = m["from_league"] != m["to_league"]
    return pd.DataFrame(
        {
            "player_id": m["player_id"].astype(int).to_numpy(),
            "move_club_id": m["to_club_id"].astype(int).to_numpy(),
            "move_league": m["to_league"].to_numpy(),
            "source_league": m["from_league"].where(adapt, None).to_numpy(),
        },
        columns=["player_id", "move_club_id", "move_league", "source_league"],
    )


def _rates(con: duckdb.DuckDBPyConnection, df: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Shrunk adaptation rate and n for each moved row: `adaptation_table(fit_target, as_of)` at its source."""
    rates: dict[tuple[str, str], tuple[float, int]] = {}
    for lg in sorted(df["fit_target"].unique()):
        table, p0 = adaptation_table(con, lg, as_of)
        for src in df.loc[df["fit_target"] == lg, "fit_source_league"].unique():
            rates[(lg, src)] = shrunk_lookup(table, p0, src)
    keys = list(zip(df["fit_target"], df["fit_source_league"]))
    return pd.DataFrame(
        {"adaptation_rate": [float(rates[k][0]) for k in keys], "adaptation_n": [int(rates[k][1]) for k in keys]},
        index=df.index,
    )


def _first_league_club(con: duckdb.DuckDBPyConnection, ids: pd.DataFrame, as_of: date, fit_end: date) -> pd.DataFrame:
    """Club and league of each player's first season-Y league appearance in [as_of, fit_end): player_id,
    first_club_id, first_league. Players with none are absent. `_build` passes the mover cutoff
    (16 October Y) as fit_end, so a first game after it (a winter move) is not a label club."""
    cur = con.cursor()  # own cursor: the temp registration never touches the caller's connection state
    cur.register("_fit_ids", ids[["player_id"]])
    try:
        return cur.execute(
            """
            select a.player_id, a.player_club_id as first_club_id, g.competition_id as first_league
            from _fit_ids i
            join appearances a on a.player_id = i.player_id
            join games g on g.game_id = a.game_id
            where g.competition_type = 'domestic_league' and g.season = $season
              and a.date >= $as_of and a.date < $fit_end
            qualify row_number() over (partition by a.player_id order by a.date, a.game_id) = 1
            """,
            {"season": season_after(as_of), "as_of": as_of, "fit_end": fit_end},
        ).df()
    finally:
        cur.close()


def _fit_minutes(con: duckdb.DuckDBPyConnection, targets: pd.DataFrame, as_of: date, fit_end: date) -> pd.DataFrame:
    """Season-Y minutes for the label club (fit_club_id) in the label league (fit_target), dated in [as_of, fit_end)."""
    cur = con.cursor()  # own cursor: the temp registration never touches the caller's connection state
    cur.register("_fit_targets", targets[["player_id", "fit_club_id", "fit_target"]])
    try:
        return cur.execute(
            """
            select t.player_id, sum(a.minutes_played) as fit_minutes, max(a.date) as fit_last_date
            from _fit_targets t
            join appearances a on a.player_id = t.player_id and a.player_club_id = t.fit_club_id
            join games g on g.game_id = a.game_id and g.competition_id = t.fit_target
            where g.season = $season and a.date >= $as_of and a.date < $fit_end
            group by t.player_id
            """,
            {"season": season_after(as_of), "as_of": as_of, "fit_end": fit_end},
        ).df()
    finally:
        cur.close()


def _league_clubs(con: duckdb.DuckDBPyConnection, as_of: date, fit_end: date) -> pd.DataFrame:
    """Clubs with a season-Y domestic-league game dated in [as_of, fit_end), the window `_fit_minutes`
    counts: club_id, league (one row per pair). Outcome side, like the minutes themselves."""
    return con.execute(
        """
        select distinct club_id, competition_id as league from (
            select home_club_id as club_id, competition_id from games
            where competition_type = 'domestic_league' and season = $season and date >= $as_of and date < $fit_end
            union all
            select away_club_id, competition_id from games
            where competition_type = 'domestic_league' and season = $season and date >= $as_of and date < $fit_end
        )
        """,
        {"season": season_after(as_of), "as_of": as_of, "fit_end": fit_end},
    ).df()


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
    # capped at the mover cutoff: a first game after 15 October is a winter move, labelled at the 1 July club
    first = _first_league_club(con, ids, as_of, min(eff_end, date(y, *MOVER_CUTOFF)))
    df = df.merge(first, on="player_id", how="left", validate="one_to_one")
    # label club: the summer destination, else his first season-Y league club, else his 1 July club
    has_move = df["move_club_id"].notna()
    has_first = ~has_move & df["first_club_id"].notna()
    df["fit_club_id"] = df["club_id"].astype("Int64")
    df["fit_target"] = df["league_id"]
    df.loc[has_first, "fit_club_id"] = df.loc[has_first, "first_club_id"].astype("Int64")
    df.loc[has_first, "fit_target"] = df.loc[has_first, "first_league"]
    df.loc[has_move, "fit_club_id"] = df.loc[has_move, "move_club_id"].astype("Int64")
    df.loc[has_move, "fit_target"] = df.loc[has_move, "move_league"]
    # mover: the label league is not his as-of league, which is what makes a candidate a mover at serve
    # time (a June transfer can already put him in the target league on 1 July: a stayer, as serving
    # sees him). The source is the summer move's covered origin league, else his as-of league as the
    # pool would read it ("NONE" when he has none)
    df["moved"] = df["fit_target"].notna() & (df["fit_target"] != df["league_id"])
    src = df["source_league"].where(has_move & df["source_league"].notna(), df["league_id"]).fillna(NONE_LEAGUE)
    df["fit_source_league"] = src.where(df["moved"], None)
    df["adaptation_rate"] = np.nan
    df["adaptation_n"] = 0
    if df["moved"].any():
        r = _rates(con, df[df["moved"]], as_of)
        df.loc[df["moved"], "adaptation_rate"] = r["adaptation_rate"]
        df.loc[df["moved"], "adaptation_n"] = r["adaptation_n"]
    df["adaptation_rate"] = df["adaptation_rate"].astype(float)
    df["adaptation_n"] = df["adaptation_n"].astype(int)
    df = df.drop(columns=["source_league", "move_club_id", "move_league", "first_club_id", "first_league"])

    known = df[df["fit_target"].notna() & df["fit_club_id"].notna()]
    mins = _fit_minutes(con, known, as_of, eff_end)
    df = df.merge(mins, on="player_id", how="left", validate="one_to_one")
    df["fit_minutes"] = df["fit_minutes"].fillna(0.0).where(df["fit_target"].notna() & df["fit_club_id"].notna(), np.nan)
    df["y_fit"] = (df["fit_minutes"] >= MIN_MINUTES).astype(float).where(df["fit_minutes"].notna(), np.nan)
    # a stayer whose label club plays no target-league game in season Y (relegated in May, or its new
    # division is not covered) has 0 minutes by construction: no label, not a 0. Movers are left as is
    lc = _league_clubs(con, as_of, eff_end)
    pairs = set(zip(lc["club_id"].astype("int64").tolist(), lc["league"].tolist()))
    in_league = np.array(
        [pd.notna(c) and (int(c), t) in pairs for c, t in zip(df["fit_club_id"], df["fit_target"])], dtype=bool
    )
    # a clipped window already leaves every y_fit NaN, so nothing is dropped for this reason there
    df["fit_club_off_league"] = ~df["moved"].astype(bool) & df["fit_minutes"].notna() & ~in_league & (not fit_clipped)
    df.loc[df["fit_club_off_league"], "y_fit"] = np.nan
    if fit_clipped:
        df["y_fit"] = np.nan

    df["y_beat"] = beat_label(df)
    df["as_of"] = pd.Timestamp(as_of)
    df["mv_24m_date"] = pd.to_datetime(df["mv_24m_date"])
    df["fit_last_date"] = pd.to_datetime(df["fit_last_date"])
    df["y_left"] = df["y_left"].astype(bool)
    df["y_censored"] = df["y_censored"].astype(bool)
    df["moved"] = df["moved"].astype(bool)
    df["fit_club_off_league"] = df["fit_club_off_league"].astype(bool)
    return df.reset_index(drop=True)


def _source_hash() -> str:
    """Hash of the code, settings and data pins that define a cohort, so a change in any invalidates the cache.

    config.py is included because `settings.data_start` sets the first season `adaptation_movers` counts. The
    manifest's content pins (`fetch.pins_digest`) are included so a re-pin of an external file does too.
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
    h.update(pins_digest(settings.data_dir / "manifest.json").encode())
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
