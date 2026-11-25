# Summer movers by how they were detected

Source: `backend/data/movers.py` `summer_movers`, data version 2026-06-12-c629edba (pinned snapshot). Measured 26 November 2026. Regenerate with `python -m backend.data.movers_report`.

A summer mover in season Y is found in one of two ways (one row per player and season):

- `appearance`: his first league game of season Y, played by 15 October, was for a different club from the club of his last appearance in the 12 months before 1 July Y. `both` means the same, plus a `transfers` row into that club dated 1 June to 30 September Y.
- `transfer_row`: no appearance move, but his latest `transfers` row dated 1 June to 30 September Y goes to another club, one with season-Y league games. The latest row is picked first and checked after: if it is a same-club row or goes to a club outside the covered leagues, there is no arrival, and an earlier row into a covered club does not stand in for it. Loans made permanent are left out the same way: if he already played for that club in the 12 months before 1 July, he stays put. Same-day rows go to the paid one, then the higher club id.

The 900-minute rate counts minutes for the destination club in its league, over the whole of season Y.

| Season | appearance | both | transfer_row | Total | Transfer-only share | 900 rate, appearance | 900 rate, both | 900 rate, transfer_row | Covered origin share |
|---|---|---|---|---|---|---|---|---|---|
| 2014 | 745 | 236 | 354 | 1,335 | 0.27 | 0.65 | 0.75 | 0.42 | 0.78 |
| 2015 | 706 | 278 | 423 | 1,407 | 0.30 | 0.63 | 0.78 | 0.42 | 0.78 |
| 2016 | 652 | 338 | 481 | 1,471 | 0.33 | 0.60 | 0.73 | 0.44 | 0.74 |
| 2017 | 601 | 485 | 534 | 1,620 | 0.33 | 0.61 | 0.78 | 0.43 | 0.74 |
| 2018 | 490 | 504 | 646 | 1,640 | 0.39 | 0.60 | 0.73 | 0.39 | 0.70 |
| 2019 | 417 | 630 | 746 | 1,793 | 0.42 | 0.56 | 0.71 | 0.40 | 0.65 |
| 2020 | 260 | 451 | 779 | 1,490 | 0.52 | 0.58 | 0.71 | 0.37 | 0.60 |
| 2021 | 216 | 657 | 931 | 1,804 | 0.52 | 0.53 | 0.74 | 0.40 | 0.63 |
| 2022 | 147 | 840 | 1,304 | 2,291 | 0.57 | 0.42 | 0.66 | 0.42 | 0.56 |
| 2023 | 29 | 1,001 | 1,487 | 2,517 | 0.59 | 0.41 | 0.63 | 0.37 | 0.52 |

Covered origin share: the share of rows whose origin club played league games in a covered league the season before (`from_league` not null). Only those rows feed the adaptation rate and the fit cohort's mover rows.

Transfer-only rows with a covered origin, the part that enters the adaptation rate:

| Season | Rows | 900 rate |
|---|---|---|
| 2014 | 93 | 0.41 |
| 2015 | 126 | 0.55 |
| 2016 | 129 | 0.44 |
| 2017 | 139 | 0.40 |
| 2018 | 170 | 0.41 |
| 2019 | 190 | 0.41 |
| 2020 | 213 | 0.38 |
| 2021 | 296 | 0.42 |
| 2022 | 323 | 0.48 |
| 2023 | 326 | 0.42 |

## How to read it

- **`transfers` looks survivor-filtered in early years.** Early seasons hold far fewer transfer rows, most likely because the history was scraped later and is fuller for players who stayed in scope (not measured here). The appearance movers with a transfer row (`both`) rise from 24% of appearance movers in 2014 to 97% in 2023. The transfer-only count also rises, from 354 to 1,487. A change across seasons in any rate built on the union is partly a change in which rows exist, not in football.
- **Each detection carries a different outcome rate.** Transfer-only arrivals reach 900 minutes about 40% of the time (0.37 to 0.44 every season). Appearance movers reach it 0.41 to 0.78 of the time. An appearance-only rule therefore overstates adaptation: it conditions on having played by 15 October.
- **39% of the transfer-only rows have no league game for the new club by 15 October.** Some are slow starts or injuries (Kieran Tierney, Arsenal 2019). Some are gaps in `appearances`: Nicolas Pépé has no recorded Arsenal appearance in 2019/20.
- **A later move out of the covered leagues is not replaced by an earlier row.** Picking the latest row among clubs with league games would let a loan return to the parent stand in for a later move abroad (Gerson, Fiorentina to Roma on 30 June 2019, then Roma to Flamengo on 12 July). Measured in 2019 before this rule: 193 such transfer-only rows (34 with a covered origin), none reached 900 minutes and 183 played no minutes.
- **The 2020 summer is short of appearance movers** (711 against about 1,000 in other years). The 2019/20 season ran into August 2020, so fewer first league games of 2020/21 fall by 15 October. Transfer rows partly fill the gap.
- **Calendar-year leagues** (MLS1, BRA1 and others) are only in the snapshot from 2024. This table stops at 2023, and the summer framing does not fit those leagues.
