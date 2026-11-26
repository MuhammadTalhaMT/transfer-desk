"""Summer movers, one row per player and season: appearance-detected moves plus transfer-row arrivals.

Rule for season Y (the design's question set, as amended on 25 November):

- Appearance move. The player's first `domestic_league` appearance in a season-Y game, dated before
  16 October Y (so by 15 October Y), is for a club other than the club of his latest appearance in
  any competition dated in [1 July Y-1, 1 July Y). to_club_id is the first-appearance club and
  from_club_id the latest-appearance club. Date ties go to the lower game_id for the first
  appearance and to the higher game_id for the latest one.
- Transfer-row arrival. Otherwise, the player's latest `transfers` row dated 1 June to 30 September
  Y (same-day ties: higher fee, then higher to_club_id, as the as-of club tie-break). The row is
  picked first and filtered afterwards. It is dropped when from_club_id equals to_club_id (an
  earlier row never stands in for a same-club row), when its club plays no season-Y league games
  (he left the covered leagues, so an earlier row into a covered club, such as a loan return, never
  stands in for that move), and when he already appeared for its club in [1 July Y-1, 1 July Y) (a
  loan made permanent is a stayer, and a 30 June loan-return row never stands in for it). to_club_id comes from
  the row; from_club_id is his latest-appearance club in the window, else the row's from_club_id;
  first_app_date is his first league appearance for to_club_id in season Y before 16 October Y,
  else NaT.
- detected_by: "appearance", "both" (an appearance move with a `transfers` row into the same club
  dated 1 June to 30 September Y) or "transfer_row". When a player has an appearance move and a
  transfer row to a different club, the appearance move is kept.
- Leagues. A club's league in a season is the most frequent `games.competition_id` over its
  `domestic_league` games of that season (ties alphabetical). to_league reads season-Y games and
  from_league season Y-1 games, both dated before 16 October Y. A club with no such games has no
  league (null): an origin outside the covered leagues. No static club league column is read.
- Fee. fee_eur is the transfer_fee of the matched row (for an appearance move, the latest row into
  to_club_id dated 1 June to 30 September Y). It is NaN when the row has no fee or there is no row;
  has_transfer_row says whether one exists.
- A move inside one league counts. Callers that want a change of league, or a covered origin,
  filter on the league columns.
- As-of. Everything read for season Y is dated before 16 October Y, so the table for Y is
  knowable on that date. `tests/data/test_movers.py` rewrites and deletes every row from that date
  and checks the frame does not change.

Measured on the pinned snapshot (2026-06-12-c629edba), 2019: 1,793 movers, of which 1,047 are
appearance moves (417 "appearance", 630 "both"; transfer-row share 0.602, the research figures
from the research notes' appearance-mover count, not published) and 746 are transfer-row arrivals.
Summers 2014 to 2023: 17,368 rows (4,263 appearance, 5,420 both, 7,685 transfer_row). The
appearance subset alone is 9,683; research's 9,665 cut at 14 October (strictly before 15 October),
which accounts for the 18. Per-season counts, outcome rates and the survivor caveat on
`transfers` are in reports/movers.md (`python -m backend.data.movers_report` regenerates it).

Known limits: the 2020 summer has few appearance moves (711) because the 2019/20 season ran into
August 2020. The calendar-year leagues in the snapshot (MLS1, BRA1 and others) only have seasons
from 2024, where the summer framing does not fit them.
"""

from __future__ import annotations

import duckdb
import pandas as pd

MOVER_COLUMNS = [
    "player_id",
    "season",
    "from_club_id",
    "from_league",
    "to_club_id",
    "to_league",
    "first_app_date",
    "fee_eur",
    "has_transfer_row",
    "detected_by",
]

_SQL = """
with first_app as (
    -- first league appearance of season Y, any club
    select g.season, a.player_id, a.player_club_id as club, a.date as first_app_date
    from appearances a
    join games g on g.game_id = a.game_id
    where g.competition_type = 'domestic_league'
      and g.season between $first and $last
      and a.date < make_date(g.season, 10, 16)
    qualify row_number() over (partition by g.season, a.player_id order by a.date, a.game_id) = 1
),
dl as (
    select home_club_id as club, season, competition_id as lg, date from games
    where competition_type = 'domestic_league' and season between $first - 1 and $last
    union all
    select away_club_id, season, competition_id, date from games
    where competition_type = 'domestic_league' and season between $first - 1 and $last
),
to_lg as (
    select club, season, lg from (
        select club, season, lg, count(*) as n from dl where date < make_date(season, 10, 16) group by all
    )
    qualify row_number() over (partition by club, season order by n desc, lg) = 1
),
from_lg as (
    select club, season, lg from (
        select club, season, lg, count(*) as n from dl where date < make_date(season + 1, 10, 16) group by all
    )
    qualify row_number() over (partition by club, season order by n desc, lg) = 1
),
t_latest as (
    -- the latest summer transfers row per player, whatever it says; same-day ties go to the paid
    -- row, then the higher to_club_id (the as-of club tie-break is club_id desc too)
    select year(t.transfer_date) as season, t.player_id, t.from_club_id, t.to_club_id, t.transfer_fee
    from transfers t
    where year(t.transfer_date) between $first and $last
      and month(t.transfer_date) between 6 and 9
    qualify row_number() over (
        partition by year(t.transfer_date), t.player_id
        order by t.transfer_date desc, t.transfer_fee desc nulls last, t.to_club_id desc
    ) = 1
),
t_arr as (
    -- picked first, filtered after: a same-club row is no move, the destination must play season-Y
    -- league games (a later move out of the covered leagues is no arrival, and an earlier row into a
    -- covered club must not stand in for it), and a player who already appeared for it in the 12
    -- months before 1 July stays put (a loan made permanent): not a move
    select r.* from t_latest r
    where r.from_club_id <> r.to_club_id
      and exists (select 1 from to_lg l where l.club = r.to_club_id and l.season = r.season)
      and not exists (
        select 1 from appearances a
        where a.player_id = r.player_id and a.player_club_id = r.to_club_id
          and a.date >= make_date(r.season - 1, 7, 1) and a.date < make_date(r.season, 7, 1)
    )
),
keys as (
    select season, player_id from first_app
    union
    select season, player_id from t_arr
),
prev as (
    select k.season, k.player_id, a.player_club_id as club
    from keys k
    join appearances a
      on a.player_id = k.player_id
     and a.date >= make_date(k.season - 1, 7, 1)
     and a.date < make_date(k.season, 7, 1)
    qualify row_number() over (partition by k.season, k.player_id order by a.date desc, a.game_id desc) = 1
),
app as (
    select f.season, f.player_id, p.club as from_club_id, f.club as to_club_id, f.first_app_date
    from first_app f
    join prev p using (season, player_id)
    where p.club <> f.club
),
app_tr as (
    -- research rule: a transfers row into the appearance destination dated 1 June to 30 September Y
    select m.season, m.player_id, t.transfer_fee
    from app m
    join transfers t
      on t.player_id = m.player_id
     and t.to_club_id = m.to_club_id
     and t.transfer_date >= make_date(m.season, 6, 1)
     and t.transfer_date <= make_date(m.season, 9, 30)
    qualify row_number() over (
        partition by m.season, m.player_id order by t.transfer_date desc, t.transfer_fee desc nulls last
    ) = 1
),
tr_only as (
    select r.season, r.player_id, coalesce(p.club, r.from_club_id) as from_club_id, r.to_club_id,
           r.transfer_fee
    from t_arr r
    left join prev p using (season, player_id)
    where not exists (select 1 from app m where m.season = r.season and m.player_id = r.player_id)
),
tr_only_app as (
    select r.season, r.player_id, min(a.date) as first_app_date
    from tr_only r
    join appearances a on a.player_id = r.player_id and a.player_club_id = r.to_club_id
    join games g on g.game_id = a.game_id and g.season = r.season and g.competition_type = 'domestic_league'
    where a.date < make_date(r.season, 10, 16)
    group by all
),
mv as (
    select m.season, m.player_id, m.from_club_id, m.to_club_id, m.first_app_date,
           tr.transfer_fee, tr.player_id is not null as has_transfer_row,
           case when tr.player_id is null then 'appearance' else 'both' end as detected_by
    from app m
    left join app_tr tr using (season, player_id)
    union all
    select r.season, r.player_id, r.from_club_id, r.to_club_id, fa.first_app_date,
           r.transfer_fee, true, 'transfer_row'
    from tr_only r
    left join tr_only_app fa using (season, player_id)
)
select m.player_id, m.season, m.from_club_id, fl.lg as from_league, m.to_club_id, tl.lg as to_league,
       m.first_app_date, cast(m.transfer_fee as double) as fee_eur, m.has_transfer_row, m.detected_by
from mv m
left join to_lg tl on tl.club = m.to_club_id and tl.season = m.season
left join from_lg fl on fl.club = m.from_club_id and fl.season = m.season - 1
order by m.season, m.player_id
"""


def summer_movers_between(con: duckdb.DuckDBPyConnection, first_season: int, final_season: int) -> pd.DataFrame:
    """`summer_movers` for every season in [first_season, final_season], in one query.

    Each season's rows are exactly what `summer_movers(con, season)` returns: every cutoff is per season.
    """
    # on the caller's connection, fully fetched: this also clears any result the caller left pending
    # (settle.py reads the data version first), which a fresh cursor would not
    df = con.execute(_SQL, {"first": int(first_season), "last": int(final_season)}).df()
    df["first_app_date"] = pd.to_datetime(df["first_app_date"])
    df["has_transfer_row"] = df["has_transfer_row"].astype(bool)
    df["fee_eur"] = df["fee_eur"].astype(float)
    return df[MOVER_COLUMNS].reset_index(drop=True)


def summer_movers(con: duckdb.DuckDBPyConnection, season: int) -> pd.DataFrame:
    """Players who moved club in the summer of `season`: appearance moves plus transfer-row arrivals (module docstring).

    Columns `MOVER_COLUMNS`. Reads only rows dated before 16 October `season`.
    """
    return summer_movers_between(con, season, season)
