"""As-of views: what was knowable about a player strictly before `as_of`.

Candidate pool, one row per player, columns exactly `CANDIDATE_COLUMNS`:

- Eligible: latest `player_valuations` row dated before as_of is within the last 365 days and
  has a positive value; `players.sub_position` is in `positions` (all positions when empty);
  `prev_minutes >= min_prev_minutes`.
- name, sub_position, foot, height_cm: from `players`. Assumed stable over a career (accepted;
  a player retrained from winger to full-back carries his present-day sub-position back in time).
- age: years from date_of_birth to as_of (days / 365.25).
- mv_eur: from that latest valuation row (only its value and date are read).
- club_id: the as-of club, the club of the latest dated event before as_of among
  `transfers.to_club_id` (`transfer_date < as_of`) and `appearances.player_club_id`
  (`date < as_of`); a transfer wins a same-day tie, and a remaining tie (two clubs, same day, same
  source) goes to the higher club_id, so the result is the same on every run. A loanee is at his
  loan club.
  club_name: `clubs.name`, else the transfer's `to_club_name`.
- league_id: the `games.competition_id` of the club's latest `domestic_league` game dated in
  the 365 days before as_of. Null when the club played none (outside the covered leagues, or
  relegated out of them more than a season ago).
  The club and league columns of `player_valuations` are not used: the club id there is often
  the present-day club written back onto old rows, and its league is that club's static league.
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
- club_strength, league_strength: mean as-of value (EUR) over all players with a valuation in the
  365 days before as_of whose as-of club / league (as defined above) is that club / league.
  league_strength is NaN for players outside the covered leagues.
- price_eur: mv_eur times `ratio_for(con, pool, as_of, buyer_club_id)` (see price.py): the flat
  median ratio, or the fee model's per-player ratio for that buyer when `price.PRICE_MODEL` is
  "fee_model" (the same call `proxy_price` makes for the real signing).
- adaptation_rate, adaptation_n: shrunk rate of movers from the player's league into
  `league_hint` (see adaptation.py); `league_hint` is the target league, not a filter. NaN and
  0 when `league_hint` is None or the player already plays in it (no move, nothing to adapt to).
- citizenship, is_eu: `eu.cap_status(citizenships, as_of, league_hint)` over every recorded citizenship
  (`citizenship.citizenships`: Transfermarkt's `players.country_of_citizenship` plus Wikidata P27, both
  present-day values assumed stable over a career). is_eu is True when the player counts as EU for the
  non-EU cap on the decision date: any EU/EEA/Swiss citizenship (the UK's nations count as EU before
  2021-01-01), or, when `league_hint` is LaLiga (ES1), a Cotonou (ACP) one. citizenship is the one that decides
  it (an Argentine with an Italian passport reads Italy, is_eu True); for a non-EU player it is the first
  recorded (Transfermarkt's when it has one). Both missing (None) when no citizenship is recorded.
- citizenship_source: where the shown citizenship came from, "Transfermarkt" (the player row), "Wikidata"
  (P27, cited by `citizenship.cite`) or "extra"; None when no citizenship is recorded.
  Passthrough for the non-EU cap, not a model feature.
"""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd

from backend.data.adaptation import NONE_LEAGUE, adaptation_table, shrunk_lookup
from backend.data.citation import Citation
from backend.data.duck import data_version_of
from backend.data.citizenship import citizenships
from backend.data.eu import cap_status
from backend.data.price import price_eur, ratio_for
from backend.data.schema import CANDIDATE_COLUMNS

RECENT_VALUATION_DAYS = 365
PREV_WINDOW_DAYS = 365
LEAGUE_WINDOW_DAYS = 365


def cite(table: str, key: str, as_of: date, data_version: str) -> Citation:
    return Citation(table=table, key=key, as_of=as_of, data_version=data_version)


# Shared CTEs: as-of club and club league. `{ev_filter}` narrows the event scan (one player).
_CLUB_CTES = """
club_events as (
    select player_id, transfer_date as date, to_club_id as club_id, to_club_name as event_club_name, 1 as prio,
           -- end of a same-day chain (signed and loaned on in one day): no other row that day leaves this club
           not exists (
               select 1 from transfers t2
               where t2.player_id = transfers.player_id and t2.transfer_date = transfers.transfer_date
                 and t2.from_club_id = transfers.to_club_id and t2.to_club_id is distinct from transfers.to_club_id
           ) as chain_end
    from transfers where transfer_date < $as_of and to_club_id is not null {ev_filter}
    union all
    select player_id, date, player_club_id, null, 0, true
    from appearances where date < $as_of and player_club_id is not null {ev_filter}
),
asof_club as (
    select player_id, club_id, event_club_name, date as club_date from club_events
    qualify row_number() over (partition by player_id order by date desc, prio desc, chain_end desc, club_id desc) = 1
),
dl_games as (
    select home_club_id as club_id, date, competition_id from games
    where competition_type = 'domestic_league' and date < $as_of and date >= $as_of - interval {league_window} day
    union all
    select away_club_id, date, competition_id from games
    where competition_type = 'domestic_league' and date < $as_of and date >= $as_of - interval {league_window} day
),
club_league as (
    select club_id, competition_id as league_id from dl_games
    qualify row_number() over (partition by club_id order by date desc, competition_id) = 1
),
asof_club_full as (
    select ac.player_id, ac.club_id, coalesce(cl.name, ac.event_club_name) as club_name, lg.league_id
    from asof_club ac
    left join clubs cl on cl.club_id = ac.club_id
    left join club_league lg on lg.club_id = ac.club_id
)
"""


def _club_ctes(ev_filter: str = "") -> str:
    return _CLUB_CTES.format(ev_filter=ev_filter, league_window=LEAGUE_WINDOW_DAYS)


_LATEST_SQL = """
with {club_ctes},
lv as (
    select player_id, date as valuation_date, market_value_in_eur as mv_eur
    from player_valuations
    where date < $as_of and list_contains($ids, player_id)
    qualify row_number() over (partition by player_id order by date desc) = 1
)
select lv.player_id, lv.valuation_date, lv.mv_eur, ac.club_id, ac.club_name, ac.league_id
from lv left join asof_club_full ac using (player_id)
order by lv.player_id
"""


def mv_as_of(con: duckdb.DuckDBPyConnection, player_ids: list[int], as_of: date) -> pd.DataFrame:
    """Latest valuation strictly before as_of for each player id (no recency limit), with the as-of club."""
    ids = [int(i) for i in player_ids]
    if not ids:
        return pd.DataFrame(columns=["player_id", "valuation_date", "mv_eur", "club_id", "club_name", "league_id"])
    sql = _LATEST_SQL.format(club_ctes=_club_ctes("and list_contains($ids, player_id)"))
    return con.execute(sql, {"as_of": as_of, "ids": ids}).df()


# Players valued in the 365 days before as_of at their as-of club, and the mean value per club.
# Shared by the pool and `club_strength_as_of`, so both read the same club strength.
_STRENGTH_CTES = """
lv as (
    select player_id, date as vdate, market_value_in_eur as mv_eur
    from player_valuations
    where date < $as_of
    qualify row_number() over (partition by player_id order by date desc) = 1
),
cur as (
    select lv.*, ac.club_id, ac.club_name, ac.league_id
    from lv left join asof_club_full ac using (player_id)
    where lv.vdate >= $as_of - interval {recent} day and lv.mv_eur > 0
),
club_s as (select club_id, avg(mv_eur) as club_strength from cur where club_id is not null group by club_id)
"""


_POOL_SQL = """
with {club_ctes}, {strength_ctes},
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


def _strength_ctes() -> str:
    return _STRENGTH_CTES.format(recent=RECENT_VALUATION_DAYS)


_CLUB_STRENGTH_SQL = """
with {club_ctes}, {strength_ctes}
select club_id, cl.league_id, cs.club_strength
from club_s cs full join club_league cl using (club_id)
order by club_id
"""


def club_strength_as_of(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """Every club with an as-of league or valued players: club_id, league_id, club_strength.

    Same definitions as the pool's `league_id` and `club_strength` (see the module docstring):
    league_id is null for a club with no domestic league game in the 365 days before as_of, and
    club_strength is null for a club with no player valued in that window.
    """
    sql = _CLUB_STRENGTH_SQL.format(club_ctes=_club_ctes(), strength_ctes=_strength_ctes())
    return con.execute(sql, {"as_of": as_of}).df()


def candidate_pool(
    con: duckdb.DuckDBPyConnection,
    as_of: date,
    positions: list[str],
    league_hint: str | None,
    min_prev_minutes: int,
    buyer_club_id: int | None = None,
) -> pd.DataFrame:
    """As-of candidate pool with exactly `CANDIDATE_COLUMNS`. See the module docstring for definitions.

    `buyer_club_id` prices the pool for that buying club (fee model only; the flat ratio ignores it).
    """
    params: dict = {"as_of": as_of, "min_minutes": int(min_prev_minutes)}
    pos_filter = ""
    if positions:
        pos_filter = "and list_contains($positions, p.sub_position)"
        params["positions"] = list(positions)
    sql = _POOL_SQL.format(
        club_ctes=_club_ctes(), strength_ctes=_strength_ctes(), window=PREV_WINDOW_DAYS, pos_filter=pos_filter
    )
    df = con.execute(sql, params).df()

    df["price_eur"] = price_eur(df["mv_eur"].astype(float), ratio_for(con, df, as_of, buyer_club_id))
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
    cz = citizenships(con, df["player_id"].tolist())
    cits = dict(zip(cz["player_id"], zip(cz["citizenships"], cz["sources"])))
    status = [cap_status(cits[int(p)][0], as_of, league_hint) for p in df["player_id"]]
    origin = [
        None if c is None else cits[int(p)][1][cits[int(p)][0].index(c)] for p, (_, c) in zip(df["player_id"], status)
    ]
    df["citizenship"] = pd.Series([c for _, c in status], index=df.index, dtype=object)
    df["is_eu"] = pd.Series([e for e, _ in status], index=df.index, dtype=object)
    df["citizenship_source"] = pd.Series(origin, index=df.index, dtype=object)
    return df[CANDIDATE_COLUMNS].reset_index(drop=True)


def player_history(con: duckdb.DuckDBPyConnection, player_id: int, as_of: date) -> dict:
    """Valuations, appearances and transfers strictly before `as_of`, with the as-of club and citations.

    club_id / club_name / league_id follow the pool's as-of club definition. Each valuation row
    carries the same, evaluated at that row's date.

    Keys: player_id, name, sub_position, as_of, data_version, club_id, club_name, league_id,
    mv_eur, valuations, appearances, transfers, citations.
    """
    dv = data_version_of(con)
    pid = int(player_id)
    params = {"pid": pid, "as_of": as_of}
    bio = con.execute("select name, sub_position from players where player_id = $pid", {"pid": pid}).fetchone()
    # Each valuation row carries the as-of club at its own date (ASOF join on the club events)
    # and that club's league from its latest domestic league game in the prior 365 days.
    vals = con.execute(
        """
        with ev as (
            select date, club_id, event_club_name from (
                select transfer_date as date, to_club_id as club_id, to_club_name as event_club_name, 1 as prio,
                       not exists (
                           select 1 from transfers t2
                           where t2.player_id = transfers.player_id and t2.transfer_date = transfers.transfer_date
                             and t2.from_club_id = transfers.to_club_id
                             and t2.to_club_id is distinct from transfers.to_club_id
                       ) as chain_end
                from transfers where player_id = $pid and transfer_date < $as_of and to_club_id is not null
                union all
                select date, player_club_id, null, 0, true
                from appearances where player_id = $pid and date < $as_of and player_club_id is not null
            )
            qualify row_number() over (partition by date order by prio desc, chain_end desc, club_id desc) = 1
        ),
        dl as (
            select home_club_id as club_id, date, competition_id from games
            where competition_type = 'domestic_league' and date < $as_of
            union all
            select away_club_id, date, competition_id from games
            where competition_type = 'domestic_league' and date < $as_of
        ),
        v as (
            select date, market_value_in_eur as mv_eur
            from player_valuations where player_id = $pid and date < $as_of
        ),
        vc as (
            select v.date, v.mv_eur, ev.club_id, ev.event_club_name
            from v asof left join ev on v.date > ev.date
        )
        select vc.date, vc.mv_eur, vc.club_id, coalesce(cl.name, vc.event_club_name) as club_name,
               case when g.date >= vc.date - interval 365 day then g.competition_id end as league_id
        from vc
        asof left join dl g on g.club_id = vc.club_id and vc.date > g.date
        left join clubs cl on cl.club_id = vc.club_id
        order by vc.date
        """,
        params,
    ).df()
    now = con.execute(
        f"with {_club_ctes('and player_id = $pid')} select club_id, club_name, league_id from asof_club_full",
        params,
    ).fetchone()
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
    if now and now[2]:
        key = f"club_id={plain(now[0])};competition_type=domestic_league;date<{as_of.isoformat()}"
        citations.append(cite("games", key, as_of, dv))
    return {
        "player_id": pid,
        "name": bio[0] if bio else None,
        "sub_position": bio[1] if bio else None,
        "as_of": as_of,
        "data_version": dv,
        "club_id": plain(now[0]) if now else None,
        "club_name": now[1] if now else None,
        "league_id": now[2] if now else None,
        "mv_eur": latest.get("mv_eur"),
        "valuations": valuations,
        "appearances": appearances,
        "transfers": transfers,
        "citations": citations,
    }
