"""Backtest windows and the real signings that pose each window's questions.

A window is the summer after `as_of` (1 July). Its questions are the real fee-paid signings dated
from 1 July to 31 August: each gives a position and, through the price proxy, a budget. These rows
are read after as_of on purpose. They define the question and nothing the agent decides with; the
harness reads them through `future_con` so the as-of test can tell them apart from decision reads.

What is taken from a signing: player_id, sub_position (from `players`), the buying club
(`transfers.to_club_id`), the transfer date and the real fee. The fee is reported beside the proxy
as `fee_check` and never priced with.

Known gap: the 2020 summer window ran to 5 October (COVID). Signings after 31 August are not in
the 2020 window, which is why it holds fewer signings than its neighbours.
"""

from __future__ import annotations

from datetime import date
from typing import get_args

import duckdb
import pandas as pd

from backend.agent.spec import SubPosition

WINDOW_END = (9, 1)  # exclusive: signings dated up to 31 August
DEFAULT_YEARS = range(2018, 2024)
HEADLINE_YEARS = (2020, 2023)
# the windows before the headline: fixed numbers (weights, pool threshold) are tuned on these only,
# and the headline years are the holdout (see sweep.py)
TUNE_YEARS = (2018, 2019)
SUB_POSITIONS: list[str] = list(get_args(SubPosition))


def window_as_of(year: int) -> date:
    return date(year, 7, 1)


def window_end(as_of: date) -> date:
    return date(as_of.year, *WINDOW_END)


def real_signings(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """Fee-paid transfers dated in [as_of, 1 September of that year), one row per signing.

    Columns: player_id, name, sub_position, transfer_date, from_club_id, from_club_name,
    to_club_id, to_club_name, fee_eur. Rows without a known sub_position or buying club are
    dropped. Exact duplicate rows (same player, date, clubs and fee) count once. Sorted by
    transfer_date, player_id, to_club_id, so a `limit` is deterministic.
    """
    df = con.execute(
        """
        select distinct t.player_id, p.name, p.sub_position, t.transfer_date,
               t.from_club_id, t.from_club_name, t.to_club_id, t.to_club_name,
               cast(t.transfer_fee as double) as fee_eur
        from transfers t join players p using (player_id)
        where t.transfer_fee > 0 and t.transfer_date >= $start and t.transfer_date < $end
          and t.to_club_id is not null
        order by t.transfer_date, t.player_id, t.to_club_id
        """,
        {"start": as_of, "end": window_end(as_of)},
    ).df()
    df = df[df["sub_position"].isin(SUB_POSITIONS)].reset_index(drop=True)
    df["player_id"] = df["player_id"].astype("int64")
    df["to_club_id"] = df["to_club_id"].astype("int64")
    df["transfer_date"] = pd.to_datetime(df["transfer_date"])
    return df


def club_league_map(pool: pd.DataFrame) -> dict[int, str]:
    """As-of league of each club, read off an as-of candidate pool (`club_id`, `league_id`).

    The pool's league_id is the club's latest domestic league competition in the 365 days before
    as_of (see asof.py), so every player at a club carries the same value; the mode guards against
    nothing more than missing rows. Clubs outside the covered leagues are absent.
    """
    known = pool.dropna(subset=["club_id", "league_id"])
    if known.empty:
        return {}
    m = known.groupby(known["club_id"].astype("int64"))["league_id"].agg(lambda s: s.mode().iloc[0])
    return {int(k): str(v) for k, v in m.items()}
