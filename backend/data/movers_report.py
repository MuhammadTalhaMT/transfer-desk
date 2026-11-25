"""Writes reports/movers.md: summer movers by how they were detected, with first-season outcomes.

Run: `python -m backend.data.movers_report` (reads the snapshot read-only, writes only the report).

The 900-minute rate here counts the destination club's league minutes over the whole of season Y. That
is an outcome read after the mover cutoff, so it belongs in this report and never in a feature.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from backend.data.duck import data_version_of, open_duck
from backend.data.movers import summer_movers_between

REPORT_PATH = Path(__file__).resolve().parents[2] / "reports" / "movers.md"
FIRST_SEASON, FINAL_SEASON = 2014, 2023
MIN_MINUTES = 900

_MINUTES_SQL = """
select m.season, m.player_id, sum(a.minutes_played) as minutes
from _report_mv m
join appearances a on a.player_id = m.player_id and a.player_club_id = m.to_club_id
join games g on g.game_id = a.game_id and g.season = m.season and g.competition_id = m.to_league
group by all
"""

_KINDS = ["appearance", "both", "transfer_row"]


def _movers_with_outcome(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    m = summer_movers_between(con, FIRST_SEASON, FINAL_SEASON)
    cur = con.cursor()  # own cursor: the temp registration never touches the caller's connection state
    cur.register("_report_mv", m[["season", "player_id", "to_club_id", "to_league"]])
    try:
        mins = cur.execute(_MINUTES_SQL).df()
    finally:
        cur.close()
    m = m.merge(mins, on=["season", "player_id"], how="left", validate="one_to_one")
    m["hit"] = m["minutes"].fillna(0) >= MIN_MINUTES
    return m


def report_markdown(con: duckdb.DuckDBPyConnection, measured: date) -> str:
    m = _movers_with_outcome(con)
    n = m.pivot_table(index="season", columns="detected_by", values="player_id", aggfunc="size")
    n = n.reindex(columns=_KINDS).fillna(0).astype(int)
    r = m.pivot_table(index="season", columns="detected_by", values="hit", aggfunc="mean").reindex(columns=_KINDS)
    covered = m.groupby("season")["from_league"].apply(lambda s: s.notna().mean())
    tr = m[m["detected_by"] == "transfer_row"]
    tr_cov = tr[tr["from_league"].notna()].groupby("season")["hit"].agg(["size", "mean"])

    rows = []
    for y in n.index:
        tot = int(n.loc[y].sum())
        rates = " | ".join(f"{r.loc[y, k]:.2f}" for k in _KINDS)
        rows.append(
            f"| {y} | {n.loc[y, 'appearance']:,} | {n.loc[y, 'both']:,} | {n.loc[y, 'transfer_row']:,} | {tot:,} "
            f"| {n.loc[y, 'transfer_row'] / tot:.2f} | {rates} | {covered[y]:.2f} |"
        )
    cov_rows = [f"| {y} | {int(rw['size']):,} | {rw['mean']:.2f} |" for y, rw in tr_cov.iterrows()]

    app_n = n["appearance"] + n["both"]
    both_share = n["both"] / app_n
    first, final = n.index.min(), n.index.max()
    app_rates = r[["appearance", "both"]]
    others = app_n.drop(index=2020, errors="ignore")
    typical = int(round(others.median(), -2))
    no_game = tr["first_app_date"].isna().mean()

    return f"""# Summer movers by how they were detected

Source: `backend/data/movers.py` `summer_movers`, data version {data_version_of(con)} (pinned snapshot). Measured {measured.day} {measured:%B %Y}. Regenerate with `python -m backend.data.movers_report`.

A summer mover in season Y is found in one of two ways (one row per player and season):

- `appearance`: his first league game of season Y, played by 15 October, was for a different club from the club of his last appearance in the 12 months before 1 July Y. `both` means the same, plus a `transfers` row into that club dated 1 June to 30 September Y.
- `transfer_row`: no appearance move, but his latest `transfers` row dated 1 June to 30 September Y goes to another club, one with season-Y league games. The latest row is picked first and checked after: if it is a same-club row or goes to a club outside the covered leagues, there is no arrival, and an earlier row into a covered club does not stand in for it. Loans made permanent are left out the same way: if he already played for that club in the 12 months before 1 July, he stays put. Same-day rows go to the paid one, then the higher club id.

The 900-minute rate counts minutes for the destination club in its league, over the whole of season Y.

| Season | appearance | both | transfer_row | Total | Transfer-only share | 900 rate, appearance | 900 rate, both | 900 rate, transfer_row | Covered origin share |
|---|---|---|---|---|---|---|---|---|---|
{chr(10).join(rows)}

Covered origin share: the share of rows whose origin club played league games in a covered league the season before (`from_league` not null). Only those rows feed the adaptation rate and the fit cohort's mover rows.

Transfer-only rows with a covered origin, the part that enters the adaptation rate:

| Season | Rows | 900 rate |
|---|---|---|
{chr(10).join(cov_rows)}

## How to read it

- **`transfers` looks survivor-filtered in early years.** Early seasons hold far fewer transfer rows, most likely because the history was scraped later and is fuller for players who stayed in scope (not measured here). The appearance movers with a transfer row (`both`) rise from {both_share[first]:.0%} of appearance movers in {first} to {both_share[final]:.0%} in {final}. The transfer-only count also rises, from {n.loc[first, 'transfer_row']:,} to {n.loc[final, 'transfer_row']:,}. A change across seasons in any rate built on the union is partly a change in which rows exist, not in football.
- **Each detection carries a different outcome rate.** Transfer-only arrivals reach 900 minutes about {tr['hit'].mean():.0%} of the time ({r['transfer_row'].min():.2f} to {r['transfer_row'].max():.2f} every season). Appearance movers reach it {app_rates.min().min():.2f} to {app_rates.max().max():.2f} of the time. An appearance-only rule therefore overstates adaptation: it conditions on having played by 15 October.
- **{no_game:.0%} of the transfer-only rows have no league game for the new club by 15 October.** Some are slow starts or injuries (Kieran Tierney, Arsenal 2019). Some are gaps in `appearances`: Nicolas Pépé has no recorded Arsenal appearance in 2019/20.
- **A later move out of the covered leagues is not replaced by an earlier row.** Picking the latest row among clubs with league games would let a loan return to the parent stand in for a later move abroad (Gerson, Fiorentina to Roma on 30 June 2019, then Roma to Flamengo on 12 July). Measured in 2019 before this rule: 193 such transfer-only rows (34 with a covered origin), none reached 900 minutes and 183 played no minutes.
- **The 2020 summer is short of appearance movers** ({app_n.get(2020, 0):,} against about {typical:,} in other years). The 2019/20 season ran into August 2020, so fewer first league games of 2020/21 fall by 15 October. Transfer rows partly fill the gap.
- **Calendar-year leagues** (MLS1, BRA1 and others) are only in the snapshot from 2024. This table stops at {final}, and the summer framing does not fit those leagues.
"""


def main() -> None:
    con = open_duck()
    try:
        REPORT_PATH.write_text(report_markdown(con, date.today()))
    finally:
        con.close()
    print(f"wrote {REPORT_PATH}")


if __name__ == "__main__":
    main()
