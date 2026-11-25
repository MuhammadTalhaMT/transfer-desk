"""Backtest windows and the real moves that pose each window's questions.

A window is the summer after `as_of` (1 July). Each question is one real move into a club: it gives
the buying club, a position and, through the price proxy at as_of, a budget. Two question sets:

- "movers" (the default): every summer mover of the window's season (`backend/data/movers.py`
  `summer_movers`: appearance-detected moves plus transfer-row arrivals, 1 June to 30 September
  rows, appearances to 15 October) whose buying club is in the covered leagues at as_of (the same
  notion the harness uses for `buyer_league`: `club_league_map` over the as-of pool) and whose
  sub_position is known. Free transfers, loans and moves without a `transfers` row count: the budget
  is the player's proxied price at as_of, never his fee. transfer_date is the `transfers` row date
  when there is one (`move_date_source` "transfers"), else his first league appearance for the
  buyer ("first_appearance"). A row dated 1 to 30 June is before as_of; the question still only
  fixes buyer, position and budget, and every decision read stays before as_of.
  The set also holds the loans made permanent for a fee that `summer_movers` leaves out as stayers
  (`loans_made_permanent`; question_source "loan_made_permanent", the others "movers"), under the
  same covered-buyer and sub_position filters. movers.py keeps excluding them, for the adaptation
  rate and the fit cohort.
- "fee_paid" (the old definition): fee-paid transfers dated 1 July to 31 August, any buyer.

These rows are read after as_of on purpose. They define the question and nothing the agent decides
with; the harness reads them through `future_con` so the as-of test can tell them apart from
decision reads. The real fee (NaN for a mover without a fee row) is reported beside the proxy as
`fee_check` and never priced with.

Known gap: the 2020 summer window ran to 5 October (COVID). Fee-paid signings after 31 August are
not in the 2020 fee-paid window, which is why it holds fewer signings than its neighbours.
"""

from __future__ import annotations

from datetime import date
from typing import Literal, get_args

import duckdb
import numpy as np
import pandas as pd

from backend.agent.spec import SubPosition
from backend.data.asof import candidate_pool
from backend.data.movers import summer_movers

WINDOW_END = (9, 1)  # exclusive: signings dated up to 31 August
DEFAULT_YEARS = range(2018, 2024)
HEADLINE_YEARS = (2020, 2023)
# the windows before the headline: fixed numbers (weights, pool threshold) are tuned on these only,
# and the headline years are the holdout (see sweep.py)
TUNE_YEARS = (2018, 2019)
SUB_POSITIONS: list[str] = list(get_args(SubPosition))
QuestionSource = Literal["movers", "fee_paid"]
# carried from each question onto its sign_one case (run.py), so the report can split by them
QUESTION_TAGS = ["has_transfer_row", "detected_by", "question_source", "move_date_source"]


def window_as_of(year: int) -> date:
    return date(year, 7, 1)


def window_end(as_of: date) -> date:
    return date(as_of.year, *WINDOW_END)


def real_signings(con: duckdb.DuckDBPyConnection, as_of: date, source: QuestionSource = "movers") -> pd.DataFrame:
    """The window's questions, one row per real move (module docstring for the two sources).

    Columns: player_id, name, sub_position, transfer_date, from_club_id, from_club_name,
    to_club_id, to_club_name, fee_eur, then `QUESTION_TAGS`. Sorted by transfer_date, player_id,
    to_club_id, so a `limit` is deterministic.
    """
    if source == "fee_paid":
        return _fee_paid(con, as_of)
    if source == "movers":
        return _movers(con, as_of)
    raise ValueError(f"unknown question source {source!r}")


def covered_clubs(con: duckdb.DuckDBPyConnection, as_of: date) -> set[int]:
    """Clubs in the covered leagues at as_of: the keys of `club_league_map` over the as-of pool, as run.py reads them."""
    return set(club_league_map(candidate_pool(con, as_of, [], None, 0)))


_LOANS_MADE_PERMANENT_SQL = """
with t_latest as (
    -- the player's latest summer row, picked first and filtered after, with the movers.py tie-break
    select t.player_id, t.from_club_id, t.to_club_id, t.transfer_fee
    from transfers t
    where t.transfer_date >= $start and t.transfer_date < $end
    qualify row_number() over (
        partition by t.player_id order by t.transfer_date desc, t.transfer_fee desc nulls last, t.to_club_id desc
    ) = 1
)
select r.player_id, r.from_club_id, r.to_club_id, cast(r.transfer_fee as double) as fee_eur
from t_latest r
where r.from_club_id <> r.to_club_id
  and r.transfer_fee > 0
  and exists (
    select 1 from games g
    where g.competition_type = 'domestic_league' and g.season = $season and g.date < $league_end
      and (g.home_club_id = r.to_club_id or g.away_club_id = r.to_club_id)
  )
  and exists (
    select 1 from appearances a
    where a.player_id = r.player_id and a.player_club_id = r.to_club_id
      and a.date >= $prev_start and a.date < $as_of
  )
"""


def loans_made_permanent(con: duckdb.DuckDBPyConnection, as_of: date, movers: pd.DataFrame | None = None) -> pd.DataFrame:
    """Fee-paid summer rows into a club the player already appeared for in the 12 months before as_of.

    These are rows `summer_movers` leaves out as stayers: his latest `transfers` row dated 1 June to 30
    September of as_of.year goes from another club to one he appeared for in [as_of - 1 year, as_of),
    carries a fee above 0 (a fee-less row cannot be told apart from a renewed loan), and that club plays league games
    in the new season by 15 October. Players who are summer movers that season (`movers`, default
    `summer_movers`) are not repeated. Columns as `summer_movers`, from_club_id from the row,
    detected_by "transfer_row".
    """
    y = as_of.year
    mv = summer_movers(con, y) if movers is None else movers
    df = con.execute(
        _LOANS_MADE_PERMANENT_SQL,
        {"start": date(y, 6, 1), "end": date(y, 10, 1), "season": y, "league_end": date(y, 10, 16),
         "prev_start": date(y - 1, as_of.month, as_of.day), "as_of": as_of},
    ).df()
    df = df[~df["player_id"].isin(set(mv["player_id"]))].copy()
    df["season"] = y
    df["first_app_date"] = pd.NaT
    df["has_transfer_row"] = True
    df["detected_by"] = "transfer_row"
    return df


def _movers(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """Summer movers of as_of.year, plus loans made permanent, into covered clubs with a known sub_position."""
    y = as_of.year
    all_mv = summer_movers(con, y)
    lmp = loans_made_permanent(con, as_of, all_mv).assign(question_source="loan_made_permanent")
    mv = pd.concat([all_mv.assign(question_source="movers"), lmp], ignore_index=True)
    mv = mv[mv["to_club_id"].isin(covered_clubs(con, as_of))]
    con.register("_tda_q_movers", mv[["player_id", "from_club_id", "to_club_id"]])
    try:
        # the summer row each mover was matched on: the latest row into his buying club dated 1 June to
        # 30 September (same-day ties to the paid row), as in movers.py; names from `clubs`, else the row
        extra = con.execute(
            """
            with r as (
                select t.player_id, t.to_club_id, t.transfer_date, t.from_club_id as row_from,
                       t.from_club_name, t.to_club_name
                from transfers t
                join _tda_q_movers m on m.player_id = t.player_id and m.to_club_id = t.to_club_id
                where t.transfer_date >= $start and t.transfer_date < $end
                qualify row_number() over (
                    partition by t.player_id, t.to_club_id
                    order by t.transfer_date desc, t.transfer_fee desc nulls last
                ) = 1
            )
            select m.player_id, p.name, p.sub_position, r.transfer_date,
                   coalesce(fc.name, case when r.row_from = m.from_club_id then r.from_club_name end) as from_club_name,
                   coalesce(tc.name, r.to_club_name) as to_club_name
            from _tda_q_movers m
            join players p on p.player_id = m.player_id
            left join r on r.player_id = m.player_id and r.to_club_id = m.to_club_id
            left join clubs fc on fc.club_id = m.from_club_id
            left join clubs tc on tc.club_id = m.to_club_id
            """,
            {"start": date(y, 6, 1), "end": date(y, 10, 1)},
        ).df()
    finally:
        con.unregister("_tda_q_movers")
    df = mv.merge(extra, on="player_id", how="inner")
    df = df[df["sub_position"].isin(SUB_POSITIONS)].copy()
    row_date = pd.to_datetime(df["transfer_date"])
    df["move_date_source"] = np.where(df["has_transfer_row"], "transfers", "first_appearance")
    df["transfer_date"] = row_date.where(df["has_transfer_row"], df["first_app_date"])
    df["player_id"] = df["player_id"].astype("int64")
    df["to_club_id"] = df["to_club_id"].astype("int64")
    df["fee_eur"] = df["fee_eur"].astype(float)
    df["has_transfer_row"] = df["has_transfer_row"].astype(bool)
    cols = ["player_id", "name", "sub_position", "transfer_date", "from_club_id", "from_club_name",
            "to_club_id", "to_club_name", "fee_eur"] + QUESTION_TAGS
    return df[cols].sort_values(["transfer_date", "player_id", "to_club_id"]).reset_index(drop=True)


def question_tags(signing: pd.Series) -> dict:
    """The `QUESTION_TAGS` of one question row, for its sign_one case."""
    return {k: signing[k] for k in QUESTION_TAGS if k in signing.index}


def _fee_paid(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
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
    df["has_transfer_row"] = True
    df["detected_by"] = None
    df["question_source"] = "fee_paid"
    df["move_date_source"] = "transfers"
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
