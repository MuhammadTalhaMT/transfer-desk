"""Realised outcomes of a past decision: the tool behind the panel's Reveal.

`realised_outcome(as_of, picks, con=...)` answers, for each pick, the event `p_beat_pool` predicted,
judged exactly as the beat-pool classifier's training and calibration labels are:

- the pool is the training cohort at `as_of` (`models.cohorts.build_cohort`: the candidate pool with
  the default 900-minute floor, every league), not the run's own filtered query pool;
- the outcome value is the cohort's `mv_24m`: the latest positive valuation dated inside the 24-month
  window (`cohorts.growth_window`, plus or minus 90 days), read through `cohorts._growth`;
- `beat_pool` is `models.beat.beat_label`: log growth strictly above the median growth of the cohort's
  valued players at the same sub_position. Players who left (no valuation in the window) have no label,
  the same conditioning `p_beat_pool` carries, so a left pick is reported as `left`, never as a miss.

A pick outside the cohort (a Spec that lowered the minutes floor) gets its growth through the same
`_growth` and is compared with the same cohort median. Minutes: domestic-league minutes in the year
from `as_of`. Display only: nothing here feeds a model or a stored decision.

It reads outcomes after `as_of` by design, so the caller must allow it only when the clock is in the
past and the snapshot covers the window (the panel's reveal gate).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import duckdb
import pandas as pd

from backend.data.asof import mv_as_of
from backend.data.citation import Citation
from backend.models.cohorts import _growth, build_cohort, data_version, growth_window
from backend.tools.registry import ToolResult


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


def _minutes(con: duckdb.DuckDBPyConnection, ids: list[int], as_of: date) -> dict[int, int]:
    cur = con.cursor()
    try:
        df = cur.execute(
            """
            select a.player_id, sum(a.minutes_played) as minutes
            from appearances a join games g on g.game_id = a.game_id
            where g.competition_type = 'domestic_league' and a.date >= $lo and a.date < $hi
              and list_contains($ids, a.player_id)
            group by a.player_id
            """,
            {"lo": as_of, "hi": _add_years(as_of, 1), "ids": ids},
        ).df()
    finally:
        cur.close()
    return {int(r.player_id): int(r.minutes or 0) for r in df.itertuples()}


def realised_outcome(as_of: date, picks: list[dict], *, con: duckdb.DuckDBPyConnection) -> ToolResult:
    """One row per pick: player_id, sub_position, mv_then_eur, mv_24m_eur, mv_24m_date, realised_growth (log),
    left, beat_pool (bool, None when left), pool_median_growth, pool_valued_n, in_cohort, minutes_next_season.

    `picks` items need `player_id` and `sub_position`.
    """
    dv = data_version(con)
    lo, hi_excl, _ = growth_window(as_of, None)
    cohort = build_cohort(con, as_of, cache=True)
    valued = cohort[cohort["y_growth"].notna() & ~cohort["y_left"] & ~cohort["y_censored"]]
    medians = valued.groupby("sub_position")["y_growth"].median()
    counts = valued.groupby("sub_position")["y_growth"].size()
    by_id = cohort.drop_duplicates("player_id").set_index("player_id")

    ids = [int(p["player_id"]) for p in picks]
    outside = [i for i in ids if i not in by_id.index]
    extra = pd.DataFrame(columns=["player_id", "mv_eur", "mv_24m", "mv_24m_date", "y_left", "y_censored"])
    if outside:
        frame = pd.DataFrame({"player_id": pd.Series(outside, dtype="int64")})
        then = mv_as_of(con, outside, as_of)[["player_id", "mv_eur"]]
        extra = frame.merge(then, on="player_id", how="left").merge(_growth(con, frame, as_of, None), on="player_id", how="left")
    extra = extra.set_index("player_id") if len(extra) else extra
    minutes = _minutes(con, ids, as_of)

    rows, cites = [], []
    for p in picks:
        pid = int(p["player_id"])
        in_cohort = pid in by_id.index
        r = by_id.loc[pid] if in_cohort else (extra.loc[pid] if pid in getattr(extra, "index", []) else None)
        pos = str(by_id.loc[pid, "sub_position"]) if in_cohort and pd.notna(by_id.loc[pid, "sub_position"]) else str(p["sub_position"])
        mv_then = float(r["mv_eur"]) if r is not None and pd.notna(r["mv_eur"]) else math.nan
        mv_24m = float(r["mv_24m"]) if r is not None and pd.notna(r["mv_24m"]) else math.nan
        growth = math.log(mv_24m / mv_then) if mv_then > 0 and mv_24m > 0 else math.nan
        left = bool(r is None or math.isnan(growth) or bool(r["y_left"]))
        med = medians.get(pos)
        med = None if med is None or pd.isna(med) else float(med)
        if in_cohort:
            beat = None if pd.isna(by_id.loc[pid, "y_beat"]) else bool(by_id.loc[pid, "y_beat"])
        else:
            beat = None if left or med is None else bool(growth > med)
        vdate = pd.Timestamp(r["mv_24m_date"]).date() if r is not None and pd.notna(r["mv_24m_date"]) else None
        rows.append({
            "player_id": pid, "sub_position": pos, "in_cohort": in_cohort,
            "mv_then_eur": None if math.isnan(mv_then) else mv_then,
            "mv_24m_eur": None if math.isnan(mv_24m) else mv_24m, "mv_24m_date": vdate,
            "realised_growth": None if math.isnan(growth) else growth, "left": left, "beat_pool": beat,
            "pool_median_growth": med, "pool_valued_n": int(counts.get(pos, 0)),
            "minutes_next_season": int(minutes.get(pid, 0)),
        })  # fmt: skip
        last_day = hi_excl - timedelta(days=1)
        cites += [
            Citation(table="player_valuations", key=f"player_id={pid};latest date<{hi_excl.isoformat()}, in window "
                     f"{lo.isoformat()} to {last_day.isoformat()}", as_of=vdate or last_day, data_version=dv),
            Citation(table="player_valuations", key=f"cohort as_of={as_of.isoformat()};sub_position={pos};median log "
                     f"growth over {int(counts.get(pos, 0))} valued players (models.beat.beat_label)",
                     as_of=last_day, data_version=dv),
            Citation(table="appearances", key=f"player_id={pid};domestic_league;date in [{as_of.isoformat()}, "
                     f"{_add_years(as_of, 1).isoformat()})", as_of=_add_years(as_of, 1), data_version=dv),
        ]  # fmt: skip
    return ToolResult(rows, cites, len(rows))

