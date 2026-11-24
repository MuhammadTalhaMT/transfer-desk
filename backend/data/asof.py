"""As-of views: what was knowable about a player strictly before `as_of`.

Candidate pool, one row per player, columns exactly `CANDIDATE_COLUMNS`:

- Eligible: latest `player_valuations` row dated before as_of is within the last 365 days and
  has a positive value; `players.sub_position` is in `positions` (all positions when empty);
  `prev_minutes >= min_prev_minutes`.
- name, sub_position, foot, height_cm: from `players`. Assumed stable over a career (accepted;
  a player retrained from winger to full-back carries his present-day sub-position back in time).
- age: years from date_of_birth to as_of (days / 365.25).
- club_id, club_name, league_id, mv_eur: from that latest valuation row. league_id is null for
  clubs outside the covered leagues.
- mv_slope_6m/12m/24m: ln(mv_eur / value of the latest valuation dated before as_of minus
  182, 365, 730 days). NaN when no such valuation exists.
- days_since_valuation: days from that latest valuation to as_of.
- prev_minutes, prev_starts_share, ga_per90, cards_per90: all appearances in all recorded
  competitions dated in the 365 days before as_of (a rolling window, so mid-season dates work).
  A start is an appearance without a substitution event bringing the player on
  (`game_events.type = 'Substitutions'`, `player_in_id`). Only games with at least one
  substitution event count towards prev_starts_share (NaN when none do), so a game with no
  event data is not read as a start. Coverage is 99.95% or more of appearances in every season
  2012 to 2025. cards = yellow + red.
- club_strength, league_strength: mean as-of value (EUR) of all players whose latest valuation
  in the 365 days before as_of places them at that club / in that league. league_strength is
  NaN for players outside the covered leagues.
- price_eur: mv_eur times `fee_value_ratio(con, as_of)` (see price.py).
- adaptation_rate, adaptation_n: shrunk rate of movers from the player's league into
  `league_hint` (see adaptation.py); `league_hint` is the target league, not a filter. NaN and
  0 when `league_hint` is None or the player already plays in it (no move, nothing to adapt to).
"""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd

from backend.data.adaptation import NONE_LEAGUE, adaptation_table, shrunk_lookup
from backend.data.citation import Citation
from backend.data.duck import data_version_of
from backend.data.price import fee_value_ratio, price_eur
from backend.data.schema import CANDIDATE_COLUMNS

RECENT_VALUATION_DAYS = 365
PREV_WINDOW_DAYS = 365


def cite(table: str, key: str, as_of: date, data_version: str) -> Citation:
    return Citation(table=table, key=key, as_of=as_of, data_version=data_version)


_LATEST_SQL = """
select player_id, date as valuation_date, market_value_in_eur as mv_eur, current_club_id as club_id,
       current_club_name as club_name, player_club_domestic_competition_id as league_id
from player_valuations
where date < $as_of {extra}
qualify row_number() over (partition by player_id order by date desc) = 1
"""


def mv_as_of(con: duckdb.DuckDBPyConnection, player_ids: list[int], as_of: date) -> pd.DataFrame:
    """Latest valuation strictly before as_of for each player id (no recency limit)."""
    ids = [int(i) for i in player_ids]
    if not ids:
        return pd.DataFrame(columns=["player_id", "valuation_date", "mv_eur", "club_id", "club_name", "league_id"])
    return con.execute(
        _LATEST_SQL.format(extra="and list_contains($ids, player_id)"), {"as_of": as_of, "ids": ids}
    ).df()


_POOL_SQL = """
with lv as (
    select player_id, date as vdate, market_value_in_eur as mv_eur, current_club_id as club_id,
           current_club_name as club_name, player_club_domestic_competition_id as league_id
    from player_valuations
    where date < $as_of
    qualify row_number() over (partition by player_id order by date desc) = 1
),
cur as (
    select * from lv where vdate >= $as_of - interval {recent} day and mv_eur > 0
),
club_s as (select club_id, avg(mv_eur) as club_strength from cur group by club_id),
league_s as (select league_id, avg(mv_eur) as league_strength from cur where league_id is not null group by league_id),
past as (
    select v.player_id,
           arg_max(v.market_value_in_eur, v.date) filter (where v.date < $as_of - interval 182 day) as mv6,
           arg_max(v.market_value_in_eur, v.date) filter (where v.date < $as_of - interval 365 day) as mv12,
           arg_max(v.market_value_in_eur, v.date) filter (where v.date < $as_of - interval 730 day) as mv24
    from player_valuations v semi join cur using (player_id)
    where v.date < $as_of - interval 182 day
    group by v.player_id
),
sub_ev as (
    select game_id, player_in_id
    from game_events
    where type = 'Substitutions' and date < $as_of and date >= $as_of - interval {window} day
),
covered as (select distinct game_id from sub_ev),
subs_in as (select distinct game_id, player_in_id as player_id from sub_ev where player_in_id is not null),
app as (
    select a.player_id,
           sum(a.minutes_played) as prev_minutes,
           count(cg.game_id) as n_covered,
           count(cg.game_id) filter (where s.player_id is null) as starts,
           sum(a.goals + a.assists) as ga,
           sum(a.yellow_cards + a.red_cards) as cards
    from appearances a
    left join covered cg on cg.game_id = a.game_id
    left join subs_in s on s.game_id = a.game_id and s.player_id = a.player_id
    where a.date < $as_of and a.date >= $as_of - interval {window} day
    group by a.player_id
)
select c.player_id, p.name, p.sub_position, p.foot,
       date_diff('day', p.date_of_birth, $as_of) / 365.25 as age,
       p.height_in_cm as height_cm,
       c.club_id, c.club_name, c.league_id, c.mv_eur,
       ln(c.mv_eur / nullif(pa.mv6, 0)) as mv_slope_6m,
       ln(c.mv_eur / nullif(pa.mv12, 0)) as mv_slope_12m,
       ln(c.mv_eur / nullif(pa.mv24, 0)) as mv_slope_24m,
       date_diff('day', c.vdate, $as_of) as days_since_valuation,
       cast(coalesce(app.prev_minutes, 0) as bigint) as prev_minutes,
       app.starts / nullif(app.n_covered, 0) as prev_starts_share,
       app.ga * 90.0 / nullif(app.prev_minutes, 0) as ga_per90,
       app.cards * 90.0 / nullif(app.prev_minutes, 0) as cards_per90,
       cs.club_strength, ls.league_strength
from cur c
join players p using (player_id)
left join past pa using (player_id)
left join app using (player_id)
left join club_s cs on cs.club_id = c.club_id
left join league_s ls on ls.league_id = c.league_id
where coalesce(app.prev_minutes, 0) >= $min_minutes {pos_filter}
order by c.player_id
"""


def candidate_pool(
    con: duckdb.DuckDBPyConnection,
    as_of: date,
    positions: list[str],
    league_hint: str | None,
    min_prev_minutes: int,
) -> pd.DataFrame:
    """As-of candidate pool with exactly `CANDIDATE_COLUMNS`. See the module docstring for definitions."""
    params: dict = {"as_of": as_of, "min_minutes": int(min_prev_minutes)}
    pos_filter = ""
    if positions:
        pos_filter = "and list_contains($positions, p.sub_position)"
        params["positions"] = list(positions)
    sql = _POOL_SQL.format(recent=RECENT_VALUATION_DAYS, window=PREV_WINDOW_DAYS, pos_filter=pos_filter)
    df = con.execute(sql, params).df()

    df["price_eur"] = price_eur(df["mv_eur"].astype(float), fee_value_ratio(con, as_of))
    df["adaptation_rate"] = np.nan
    df["adaptation_n"] = 0
    if league_hint:
        table, p0 = adaptation_table(con, league_hint, as_of)
        source = df["league_id"].fillna(NONE_LEAGUE)
        movers = source != league_hint
        rates = {src: shrunk_lookup(table, p0, src) for src in source[movers].unique()}
        df.loc[movers, "adaptation_rate"] = source[movers].map(lambda s: rates[s][0]).astype(float)
        df.loc[movers, "adaptation_n"] = source[movers].map(lambda s: rates[s][1]).astype(int)
    df["adaptation_n"] = df["adaptation_n"].astype(int)
    return df[CANDIDATE_COLUMNS].reset_index(drop=True)


def player_history(con: duckdb.DuckDBPyConnection, player_id: int, as_of: date) -> dict:
    """Valuations, appearances and transfers strictly before `as_of`, with the as-of club and citations.

    Keys: player_id, name, sub_position, as_of, data_version, club_id, club_name, league_id,
    mv_eur, valuations, appearances, transfers, citations.
    """
    dv = data_version_of(con)
    pid = int(player_id)
    params = {"pid": pid, "as_of": as_of}
    bio = con.execute("select name, sub_position from players where player_id = $pid", {"pid": pid}).fetchone()
    vals = con.execute(
        """
        select date, market_value_in_eur as mv_eur, current_club_id as club_id, current_club_name as club_name,
               player_club_domestic_competition_id as league_id
        from player_valuations where player_id = $pid and date < $as_of order by date
        """,
        params,
    ).df()
    apps = con.execute(
        """
        select a.date, a.game_id, a.competition_id, a.player_club_id as club_id, a.minutes_played as minutes,
               a.goals, a.assists, a.yellow_cards, a.red_cards
        from appearances a where a.player_id = $pid and a.date < $as_of order by a.date
        """,
        params,
    ).df()
    trs = con.execute(
        """
        select transfer_date as date, from_club_id, from_club_name, to_club_id, to_club_name,
               transfer_fee as fee_eur, market_value_in_eur as mv_at_transfer_eur
        from transfers where player_id = $pid and transfer_date < $as_of order by transfer_date
        """,
        params,
    ).df()

    def plain(v):
        if v is None or (not isinstance(v, str) and pd.isna(v)):
            return None
        if isinstance(v, pd.Timestamp):
            return v.date()
        if isinstance(v, np.generic):
            return v.item()
        return v

    def records(df: pd.DataFrame) -> list[dict]:
        return [{k: plain(v) for k, v in r.items()} for r in df.to_dict("records")]

    valuations, appearances, transfers = records(vals), records(apps), records(trs)
    latest = valuations[-1] if valuations else {}
    citations = [cite("players", f"player_id={pid}", as_of, dv)]
    citations += [cite("player_valuations", f"player_id={pid};date={v['date'].isoformat()}", as_of, dv) for v in valuations]
    if appearances:
        citations.append(cite("appearances", f"player_id={pid};date<{as_of.isoformat()}", as_of, dv))
    if transfers:
        citations.append(cite("transfers", f"player_id={pid};transfer_date<{as_of.isoformat()}", as_of, dv))
    return {
        "player_id": pid,
        "name": bio[0] if bio else None,
        "sub_position": bio[1] if bio else None,
        "as_of": as_of,
        "data_version": dv,
        "club_id": latest.get("club_id"),
        "club_name": latest.get("club_name"),
        "league_id": latest.get("league_id"),
        "mv_eur": latest.get("mv_eur"),
        "valuations": valuations,
        "appearances": appearances,
        "transfers": transfers,
        "citations": citations,
    }
