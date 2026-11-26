# Walk-forward backtest

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Windows as of 1 July 2018 to 2023; questions are real summer moves into clubs in the covered leagues at as_of (`summer_movers`: appearance-detected moves plus `transfers` rows dated 1 June to 30 September, appearances to 15 October; free transfers, loans and moves without a fee included), plus loans made permanent into those clubs (see backend/backtest/windows.py); squad_fill questions are the fee-paid signings dated 1 July to 31 August throughout; outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). Generated 2026-11-26 by `uv run tda backtest`; window compute time 51.1 minutes in total.

Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee model prediction at as_of for the question's buying club: HistGradientBoosting median on log(fee/value) trained on fee-paid transfers before as_of). Baselines choose from the same affordable pool. Models are retrained per window on outcomes dated before its as_of. squad_fill is posed by the fee-paid signings (1 July to 31 August) whatever the sign_one question set. Definitions are at the end.

Selection on the outcome: an "appearance" or "appearance and transfers row" question exists only because the real signing played a league game for the buyer by 15 October, and a player bought and moved on in the same summer is dropped. Agent and baseline picks carry no such condition. This favours the Actual signing on minutes share and left share, and through them on agent minus actual and hit rate. The "Detected by" rows of the subsets table show the size of the gap; the fee-paid table has no such condition.

## What the agent is and is not better at (2020 to 2023)

Read from the 95% intervals below (bootstrap that resamples a reused player as one block on both sides of each comparison, 1,000 resamples, seed 0). A difference counts as a lead only when its interval excludes zero; otherwise it is a tie. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2020 to 2023; outcomes 24 months later.

- Against the clubs' real signings the agent leads them on median growth: +53.8% against +33.3% (+20.5 pp, 95% interval +5.6 to +33.3). Counting picks that left as losses it is tied with them: +33.3% against +25.0% (+8.3 pp, 95% interval +0.0 to +25.0).
- Question by question the margin is thin. The agent's pick grew more than the real signing in 50.8% (48.4 to 53.1) of questions where both were still valued (no more often than a coin flip), and in 49.3% (47.0 to 51.7) when a pick that left counts as a loss (no more often than a coin flip). Its picks leave the covered leagues more often than the real signings (11.3% against 8.6%; +2.7 pp, 95% interval +0.5 to +5.2).
- Against the one-line rule "sign the youngest affordable player" the agent is behind on growth, beat rate and hit rate in both views. Leavers excluded: tie on none; ahead on none; behind on median growth (-33.7 pp, 95% interval -73.4 to -8.4); share beating the position median (-11.9 pp, 95% interval -17.7 to -5.1); share beating the actual signing (-9.7 pp, 95% interval -15.0 to -5.5). Leavers as losses: tie on none; ahead on none; behind on median growth (-33.3 pp, 95% interval -54.2 to -1.7); share beating the position median (-7.0 pp, 95% interval -13.2 to -0.1); share beating the actual signing (-5.6 pp, 95% interval -10.8 to -1.1).
- Counted once per distinct pick, Youngest's median growth is +77.8% against the agent's +35.0% (agent minus Youngest -42.8 pp, 95% interval -54.2 to -20.9, behind).
- Where the intervals support a real edge over Youngest: share leaving the covered leagues (-4.3 pp, 95% interval -9.1 to -0.2); minutes share (+8.0 pp, 95% interval +3.4 to +12.0); median regret (-0.47x, 95% interval -0.79 to -0.07). Ties: none. Behind: none. Regret with leavers as losses: ahead (-0.52x, 95% interval -0.84 to -0.19). Weighted once per distinct pick: ahead on share leaving the covered leagues (-9.8 pp, 95% interval -13.2 to -6.6); minutes share (+12.5 pp, 95% interval +9.8 to +15.0); tie on none; behind on median regret (+0.87x, 95% interval +0.54 to +1.20).
- Against the other baselines: Age curve: not clearly ahead on median growth, share beating the position median, share beating the actual signing; Highest MV: ahead on growth, beat rate and hit rate in both views; Most minutes: ahead on growth, beat rate and hit rate in both views; Random (1,000 draws): ahead on growth, beat rate and hit rate in both views.
- squad_fill (771 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: the agent is tied with the clubs' actual squads (+34.3 pp, 95% interval -19.4 to +88.9) and tied with Youngest (-3.4 pp, 95% interval -85.2 to +53.5). Agent squads lose a larger share of members than the actual squads (16.1% against 2.7%; +13.5 pp, 95% interval +8.8 to +20.0) and about the same share of members as Youngest, a tie (16.1% against 14.8%; +1.3 pp, 95% interval -4.8 to +9.0).
- squad_fill against Youngest, valued members: -15.5 pp, 95% interval -86.7 to +50.6 (tie). The interval resamples players shared across club-windows (one agent pick sits in up to 51 portfolios). By window, the agent's median squad growth is above Youngest's in 1 of 4 headline windows; too few windows to test, so this is not evidence of a lead.
- The agent reuses players: 6,511 questions are answered by 1,929 distinct (window, player) picks; the top 10% of picks (192) answer 38.3% of questions, one player up to 45. Youngest reuses more than the agent (12.7 questions per pick against 3.4). Every interval resamples a reused player as one block, on both sides of a comparison, so this reuse widens the intervals instead of counting as independent evidence.

## Headline (2020 to 2023)

The objective weights (lam 0.5, kappa 0) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not. They were tuned on the same question set as this report (2,716 tune questions), with fee-model prices, and are kept fixed here.

sign_one, 6,511 questions pooled over the windows as of 1 July 2020 to 2023, 1,705 resampled groups for the agent (questions linked by a shared agent pick or real signing); agent minus Actual signing 1,705, Highest MV 432, Youngest 180, Age curve 141, Most minutes 134 groups. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Each cell: point estimate, then its 95% interval in brackets (percent, or multiples of the budget for regret).

### Valued picks (picks that left are excluded and counted in the left share)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +53.8% (+39.5 to +66.7) | 71.4% (68.2 to 74.7) | 50.8% (48.4 to 53.1) | 11.3% (9.1 to 13.8) | 39.3% (36.9 to 41.5) | 2.74x (2.49 to 3.01) |
| Actual signing | +33.3% (+33.3 to +40.6) | 64.0% (62.7 to 65.2) | n/a | 8.6% (7.9 to 9.3) | 38.7% (38.0 to 39.4) | 3.19x (3.09 to 3.31) |
| Highest MV | -37.5% (-40.0 to -33.3) | 19.6% (17.3 to 21.9) | 18.3% (17.0 to 19.7) | 20.6% (18.5 to 22.9) | 41.2% (39.5 to 43.0) | 3.73x (3.52 to 3.91) |
| Youngest | +87.5% (+66.7 to +134.7) | 83.3% (75.6 to 90.0) | 60.4% (55.6 to 65.4) | 15.6% (9.9 to 21.6) | 31.3% (26.0 to 36.2) | 3.21x (2.76 to 3.59) |
| Age curve | +100.0% (+68.7 to +166.7) | 83.5% (75.5 to 91.2) | 61.9% (56.4 to 67.4) | 17.3% (10.6 to 24.6) | 29.7% (23.8 to 35.7) | 3.20x (2.73 to 3.58) |
| Most minutes | -20.0% (-33.3 to -11.1) | 31.8% (24.6 to 40.7) | 27.7% (23.9 to 31.2) | 17.9% (12.9 to 23.6) | 53.5% (47.9 to 59.0) | 3.89x (3.39 to 4.39) |
| Random (1,000 draws) | +1.0% (+0.6 to +2.3) | 50.0% (49.6 to 50.5) | 39.8% (38.9 to 40.8) | 29.9% (28.6 to 31.3) | 31.5% (31.0 to 31.9) | 3.63x (3.39 to 3.89) |

Valued picks per strategy: Agent 5,778, Actual signing 5,952, Highest MV 5,169, Youngest 5,498, Age curve 5,378, Most minutes 5,347, Random (1,000 draws) 4,562 of 6,511. Random: the bracket on its point estimate is the bootstrap interval, not the spread across draws (that spread, 5th to 95th percentile of the per-draw median growth, is +0.0% to +3.7%).

### Leavers counted as losses

A pick that left the covered leagues counts as growth -100%, never beats the position median, loses to a still-valued real signing, and creates minus its price in value (regret on that basis). Questions where both players left are dropped from the hit rate.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +33.3% (+31.3 to +50.0) | 63.4% (59.9 to 66.8) | 49.3% (47.0 to 51.7) | 11.3% (9.1 to 13.8) | 39.3% (36.9 to 41.5) | 2.88x (2.64 to 3.13) |
| Actual signing | +25.0% (+20.0 to +33.3) | 58.5% (57.3 to 59.7) | n/a | 8.6% (7.9 to 9.3) | 38.7% (38.0 to 39.4) | 3.33x (3.21 to 3.41) |
| Highest MV | -46.7% (-50.0 to -44.4) | 15.5% (13.7 to 17.4) | 19.1% (17.9 to 20.4) | 20.6% (18.5 to 22.9) | 41.2% (39.5 to 43.0) | 3.91x (3.74 to 4.13) |
| Youngest | +66.7% (+44.3 to +100.0) | 70.4% (62.3 to 77.9) | 54.8% (49.4 to 60.0) | 15.6% (9.9 to 21.6) | 31.3% (26.0 to 36.2) | 3.39x (2.98 to 3.78) |
| Age curve | +66.7% (+43.6 to +100.0) | 69.1% (60.3 to 77.6) | 54.9% (48.8 to 60.7) | 17.3% (10.6 to 24.6) | 29.7% (23.8 to 35.7) | 3.36x (2.93 to 3.76) |
| Most minutes | -33.3% (-45.8 to -25.0) | 26.1% (19.9 to 33.3) | 27.9% (24.6 to 31.1) | 17.9% (12.9 to 23.6) | 53.5% (47.9 to 59.0) | 3.90x (3.45 to 4.33) |
| Random (1,000 draws) | -31.7% (-33.0 to -28.3) | 35.1% (34.2 to 35.9) | 31.8% (31.0 to 32.6) | 29.9% (28.6 to 31.3) | 31.5% (31.0 to 31.9) | 3.79x (3.57 to 4.06) |

### Headline questions whose real signing paid a fee (2,046 of 6,511)

The same questions, picks and bootstrap as the two tables above, restricted to those whose real signing has a fee above 0 in its `transfers` row (`fee_check`); free moves, loans, undisclosed fees and moves with no `transfers` row are left out. Not the "Fee-paid questions only" section below, which is a separate question set (fee-paid signings by any buyer, 1 July to 31 August).

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +60.0% (+48.1 to +75.0) | 71.2% (67.4 to 74.8) | 46.7% (43.6 to 49.9) | 7.0% (5.1 to 8.9) | 43.3% (40.8 to 46.1) | 2.63x (2.40 to 2.90) |
| Actual signing | +55.6% (+50.0 to +64.1) | 69.0% (67.0 to 71.0) | n/a | 2.7% (2.1 to 3.5) | 46.1% (44.9 to 47.3) | 2.83x (2.69 to 2.98) |
| Highest MV | -41.7% (-44.4 to -39.4) | 16.9% (14.2 to 20.1) | 13.4% (11.7 to 15.4) | 12.9% (10.8 to 15.3) | 46.6% (44.4 to 48.9) | 3.45x (3.19 to 3.69) |
| Youngest | +102.5% (+66.7 to +166.7) | 83.3% (73.6 to 90.8) | 58.4% (51.2 to 64.8) | 11.6% (5.9 to 18.8) | 35.0% (28.3 to 41.4) | 3.04x (2.63 to 3.41) |
| Age curve | +111.1% (+77.8 to +166.7) | 83.4% (72.2 to 92.2) | 59.4% (51.6 to 66.8) | 12.7% (6.2 to 20.7) | 30.9% (23.6 to 37.9) | 3.06x (2.67 to 3.40) |
| Most minutes | -25.0% (-36.8 to -16.7) | 26.9% (18.8 to 35.6) | 21.8% (17.6 to 25.9) | 14.1% (8.3 to 20.9) | 58.1% (52.3 to 63.1) | 3.49x (2.95 to 4.06) |
| Random (1,000 draws) | +1.3% (+0.7 to +2.3) | 49.7% (49.4 to 50.0) | 35.9% (34.5 to 37.2) | 25.6% (24.5 to 26.8) | 33.8% (33.3 to 34.2) | 3.25x (2.98 to 3.50) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +4.4 pp, 95% interval -12.4 to +22.2 | tie, +2.2 pp, 95% interval -1.9 to +6.4 | behind, -3.3 pp, 95% interval -6.4 to -0.1 | behind, +4.3 pp, 95% interval +2.4 to +6.1 | behind, -2.8 pp, 95% interval -5.5 to -0.0 | ahead, -0.20x, 95% interval -0.40 to -0.01 |
| Highest MV | ahead, +101.7 pp, 95% interval +90.0 to +114.2 | ahead, +54.2 pp, 95% interval +49.8 to +58.4 | ahead, +33.2 pp, 95% interval +30.3 to +36.1 | ahead, -5.9 pp, 95% interval -8.7 to -3.3 | behind, -3.2 pp, 95% interval -6.0 to -0.3 | ahead, -0.81x, 95% interval -1.05 to -0.61 |
| Youngest | behind, -42.5 pp, 95% interval -100.0 to -9.4 | behind, -12.1 pp, 95% interval -20.3 to -1.9 | behind, -11.7 pp, 95% interval -17.6 to -5.5 | tie, -4.6 pp, 95% interval -10.1 to +0.5 | ahead, +8.3 pp, 95% interval +3.2 to +13.4 | ahead, -0.40x, 95% interval -0.66 to -0.12 |
| Age curve | behind, -51.1 pp, 95% interval -115.2 to -12.5 | behind, -12.3 pp, 95% interval -21.4 to -1.8 | behind, -12.7 pp, 95% interval -19.8 to -6.0 | ahead, -5.7 pp, 95% interval -12.2 to -0.1 | ahead, +12.5 pp, 95% interval +5.9 to +18.2 | ahead, -0.43x, 95% interval -0.74 to -0.09 |
| Most minutes | ahead, +85.0 pp, 95% interval +63.3 to +105.0 | ahead, +44.2 pp, 95% interval +32.8 to +53.7 | ahead, +24.9 pp, 95% interval +18.8 to +30.6 | ahead, -7.1 pp, 95% interval -12.8 to -2.6 | behind, -14.7 pp, 95% interval -19.7 to -9.5 | ahead, -0.86x, 95% interval -1.17 to -0.55 |
| Random (1,000 draws) | ahead, +58.7 pp, 95% interval +46.8 to +73.7 | ahead, +21.5 pp, 95% interval +17.7 to +25.1 | ahead, +10.8 pp, 95% interval +7.9 to +13.8 | ahead, -18.6 pp, 95% interval -20.6 to -16.7 | ahead, +9.5 pp, 95% interval +7.1 to +12.1 | ahead, -0.61x, 95% interval -0.82 to -0.44 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +50.0% (+33.3 to +60.6) | 66.2% (62.5 to 69.8) | 44.8% (41.8 to 48.1) | 7.0% (5.1 to 8.9) | 43.3% (40.8 to 46.1) | 2.75x (2.50 to 3.00) |
| Actual signing | +50.0% (+44.4 to +60.0) | 67.1% (65.1 to 69.1) | n/a | 2.7% (2.1 to 3.5) | 46.1% (44.9 to 47.3) | 2.87x (2.73 to 3.04) |
| Highest MV | -46.7% (-50.0 to -44.4) | 14.8% (12.3 to 17.6) | 13.5% (11.8 to 15.3) | 12.9% (10.8 to 15.3) | 46.6% (44.4 to 48.9) | 3.67x (3.42 to 3.88) |
| Youngest | +86.7% (+50.0 to +143.8) | 73.6% (63.4 to 82.2) | 52.8% (45.3 to 59.5) | 11.6% (5.9 to 18.8) | 35.0% (28.3 to 41.4) | 3.31x (2.88 to 3.68) |
| Age curve | +87.5% (+50.0 to +154.3) | 72.8% (60.3 to 82.7) | 53.0% (44.9 to 60.6) | 12.7% (6.2 to 20.7) | 30.9% (23.6 to 37.9) | 3.27x (2.85 to 3.64) |
| Most minutes | -33.3% (-46.7 to -20.0) | 23.1% (16.5 to 30.9) | 20.5% (17.0 to 24.5) | 14.1% (8.3 to 20.9) | 58.1% (52.3 to 63.1) | 3.58x (3.11 to 4.07) |
| Random (1,000 draws) | -26.0% (-28.1 to -24.0) | 37.0% (36.3 to 37.6) | 28.0% (26.9 to 29.1) | 25.6% (24.5 to 26.8) | 33.8% (33.3 to 34.2) | 3.47x (3.23 to 3.74) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +0.0 pp, 95% interval -21.4 to +14.8 | tie, -0.9 pp, 95% interval -5.1 to +3.4 | behind, -5.2 pp, 95% interval -8.2 to -1.9 | behind, +4.3 pp, 95% interval +2.4 to +6.1 | behind, -2.8 pp, 95% interval -5.5 to -0.0 | tie, -0.12x, 95% interval -0.33 to +0.07 |
| Highest MV | ahead, +96.7 pp, 95% interval +80.0 to +109.6 | ahead, +51.4 pp, 95% interval +46.9 to +55.7 | ahead, +31.3 pp, 95% interval +28.6 to +34.0 | ahead, -5.9 pp, 95% interval -8.7 to -3.3 | behind, -3.2 pp, 95% interval -6.0 to -0.3 | ahead, -0.92x, 95% interval -1.14 to -0.71 |
| Youngest | tie, -36.7 pp, 95% interval -74.1 to +0.0 | tie, -7.4 pp, 95% interval -16.2 to +1.9 | behind, -8.0 pp, 95% interval -13.8 to -2.4 | tie, -4.6 pp, 95% interval -10.1 to +0.5 | ahead, +8.3 pp, 95% interval +3.2 to +13.4 | ahead, -0.55x, 95% interval -0.79 to -0.24 |
| Age curve | tie, -37.5 pp, 95% interval -106.7 to +1.5 | tie, -6.6 pp, 95% interval -16.2 to +3.9 | behind, -8.2 pp, 95% interval -14.7 to -1.2 | ahead, -5.7 pp, 95% interval -12.2 to -0.1 | ahead, +12.5 pp, 95% interval +5.9 to +18.2 | ahead, -0.52x, 95% interval -0.80 to -0.22 |
| Most minutes | ahead, +83.3 pp, 95% interval +59.2 to +100.0 | ahead, +43.1 pp, 95% interval +33.3 to +51.7 | ahead, +24.3 pp, 95% interval +18.7 to +29.4 | ahead, -7.1 pp, 95% interval -12.8 to -2.6 | behind, -14.7 pp, 95% interval -19.7 to -9.5 | ahead, -0.83x, 95% interval -1.04 to -0.54 |
| Random (1,000 draws) | ahead, +76.0 pp, 95% interval +58.4 to +89.4 | ahead, +29.2 pp, 95% interval +25.5 to +33.0 | ahead, +16.8 pp, 95% interval +13.9 to +20.0 | ahead, -18.6 pp, 95% interval -20.6 to -16.7 | ahead, +9.5 pp, 95% interval +7.1 to +12.1 | ahead, -0.71x, 95% interval -0.92 to -0.53 |

### Once per distinct pick

Valued basis; each question weighted 1 / (questions the same strategy answered with the same player in the same window), so every distinct pick counts once. Random has no fixed picks and is left out.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +35.0% (+33.3 to +50.0) | 66.7% (64.3 to 69.0) | 45.7% (43.7 to 47.8) | 11.8% (10.3 to 13.4) | 41.6% (40.2 to 43.0) | 2.39x (2.25 to 2.53) |
| Actual signing | +33.3% (+33.3 to +40.6) | 64.0% (62.7 to 65.2) | n/a | 8.6% (7.9 to 9.3) | 38.7% (38.0 to 39.4) | 3.19x (3.09 to 3.31) |
| Highest MV | -33.3% (-36.0 to -33.3) | 23.6% (21.7 to 25.6) | 18.2% (16.8 to 19.7) | 19.9% (18.5 to 21.5) | 41.5% (40.3 to 42.8) | 3.44x (3.25 to 3.65) |
| Youngest | +77.8% (+65.4 to +87.5) | 79.2% (75.0 to 82.9) | 50.3% (46.5 to 53.9) | 21.6% (18.2 to 25.1) | 29.1% (26.6 to 31.6) | 1.52x (1.29 to 1.79) |
| Age curve | +71.4% (+55.6 to +83.8) | 77.4% (72.3 to 82.0) | 49.9% (45.3 to 54.4) | 25.3% (21.2 to 29.7) | 28.1% (25.2 to 31.1) | 1.51x (1.23 to 1.82) |
| Most minutes | -13.3% (-20.0 to -6.2) | 40.7% (35.8 to 45.5) | 28.2% (24.9 to 31.5) | 23.9% (20.2 to 27.7) | 47.8% (44.9 to 51.1) | 2.32x (2.06 to 2.65) |

### Agent minus each baseline, valued picks

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +20.5 pp, 95% interval +5.6 to +33.3 | ahead, +7.4 pp, 95% interval +4.1 to +10.8 | tie, +0.8 pp, 95% interval -1.6 to +3.1 | behind, +2.7 pp, 95% interval +0.5 to +5.2 | tie, +0.6 pp, 95% interval -1.7 to +2.8 | ahead, -0.46x, 95% interval -0.66 to -0.27 |
| Highest MV | ahead, +91.3 pp, 95% interval +73.3 to +106.7 | ahead, +51.9 pp, 95% interval +47.4 to +55.6 | ahead, +32.4 pp, 95% interval +29.1 to +35.7 | ahead, -9.4 pp, 95% interval -13.4 to -5.5 | tie, -1.9 pp, 95% interval -4.8 to +1.1 | ahead, -0.99x, 95% interval -1.25 to -0.72 |
| Youngest | behind, -33.7 pp, 95% interval -73.4 to -8.4 | behind, -11.9 pp, 95% interval -17.7 to -5.1 | behind, -9.7 pp, 95% interval -15.0 to -5.5 | ahead, -4.3 pp, 95% interval -9.1 to -0.2 | ahead, +8.0 pp, 95% interval +3.4 to +12.0 | ahead, -0.47x, 95% interval -0.79 to -0.07 |
| Age curve | behind, -46.2 pp, 95% interval -105.1 to -2.7 | behind, -12.1 pp, 95% interval -19.7 to -3.6 | behind, -11.2 pp, 95% interval -16.3 to -5.9 | ahead, -6.0 pp, 95% interval -11.3 to -1.4 | ahead, +9.7 pp, 95% interval +5.0 to +14.0 | ahead, -0.47x, 95% interval -0.84 to -0.02 |
| Most minutes | ahead, +73.8 pp, 95% interval +57.5 to +94.5 | ahead, +39.6 pp, 95% interval +31.1 to +47.8 | ahead, +23.1 pp, 95% interval +18.3 to +27.9 | ahead, -6.6 pp, 95% interval -11.3 to -2.2 | behind, -14.2 pp, 95% interval -19.0 to -9.4 | ahead, -1.15x, 95% interval -1.38 to -0.87 |
| Random (1,000 draws) | ahead, +52.8 pp, 95% interval +38.2 to +65.7 | ahead, +21.4 pp, 95% interval +18.1 to +24.5 | ahead, +11.0 pp, 95% interval +8.7 to +13.3 | ahead, -18.7 pp, 95% interval -20.8 to -16.4 | ahead, +7.8 pp, 95% interval +5.6 to +9.8 | ahead, -0.89x, 95% interval -1.10 to -0.70 |

### Agent minus each baseline, leavers counted as losses

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +8.3 pp, 95% interval +0.0 to +25.0 | ahead, +4.9 pp, 95% interval +1.5 to +8.3 | tie, -0.7 pp, 95% interval -3.0 to +1.7 | behind, +2.7 pp, 95% interval +0.5 to +5.2 | tie, +0.6 pp, 95% interval -1.7 to +2.8 | ahead, -0.45x, 95% interval -0.62 to -0.27 |
| Highest MV | ahead, +80.0 pp, 95% interval +71.2 to +100.0 | ahead, +47.9 pp, 95% interval +43.2 to +51.9 | ahead, +30.2 pp, 95% interval +27.0 to +33.6 | ahead, -9.4 pp, 95% interval -13.4 to -5.5 | tie, -1.9 pp, 95% interval -4.8 to +1.1 | ahead, -1.03x, 95% interval -1.28 to -0.83 |
| Youngest | behind, -33.3 pp, 95% interval -54.2 to -1.7 | behind, -7.0 pp, 95% interval -13.2 to -0.1 | behind, -5.6 pp, 95% interval -10.8 to -1.1 | ahead, -4.3 pp, 95% interval -9.1 to -0.2 | ahead, +8.0 pp, 95% interval +3.4 to +12.0 | ahead, -0.52x, 95% interval -0.84 to -0.19 |
| Age curve | tie, -33.3 pp, 95% interval -66.7 to +0.0 | tie, -5.7 pp, 95% interval -13.3 to +2.3 | behind, -5.7 pp, 95% interval -11.0 to -0.0 | ahead, -6.0 pp, 95% interval -11.3 to -1.4 | ahead, +9.7 pp, 95% interval +5.0 to +14.0 | ahead, -0.48x, 95% interval -0.83 to -0.14 |
| Most minutes | ahead, +66.7 pp, 95% interval +54.5 to +87.8 | ahead, +37.3 pp, 95% interval +29.6 to +44.2 | ahead, +21.4 pp, 95% interval +17.5 to +25.2 | ahead, -6.6 pp, 95% interval -11.3 to -2.2 | behind, -14.2 pp, 95% interval -19.0 to -9.4 | ahead, -1.02x, 95% interval -1.26 to -0.80 |
| Random (1,000 draws) | ahead, +65.1 pp, 95% interval +61.1 to +81.3 | ahead, +28.3 pp, 95% interval +24.9 to +31.6 | ahead, +17.5 pp, 95% interval +15.2 to +19.8 | ahead, -18.7 pp, 95% interval -20.8 to -16.4 | ahead, +7.8 pp, 95% interval +5.6 to +9.8 | ahead, -0.92x, 95% interval -1.12 to -0.75 |

### Agent minus each baseline, once per distinct pick

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +1.7 pp, 95% interval -6.6 to +16.7 | ahead, +2.7 pp, 95% interval +0.3 to +5.4 | behind, -4.3 pp, 95% interval -6.3 to -2.2 | behind, +3.2 pp, 95% interval +1.5 to +4.8 | ahead, +2.9 pp, 95% interval +1.4 to +4.3 | ahead, -0.81x, 95% interval -1.01 to -0.62 |
| Highest MV | ahead, +68.3 pp, 95% interval +66.7 to +83.3 | ahead, +43.1 pp, 95% interval +39.6 to +45.8 | ahead, +27.5 pp, 95% interval +24.8 to +29.9 | ahead, -8.2 pp, 95% interval -10.5 to -5.8 | tie, +0.0 pp, 95% interval -1.7 to +1.8 | ahead, -1.06x, 95% interval -1.38 to -0.69 |
| Youngest | behind, -42.8 pp, 95% interval -54.2 to -20.9 | behind, -12.4 pp, 95% interval -15.7 to -8.5 | behind, -4.6 pp, 95% interval -8.4 to -0.5 | ahead, -9.8 pp, 95% interval -13.2 to -6.6 | ahead, +12.5 pp, 95% interval +9.8 to +15.0 | behind, +0.87x, 95% interval +0.54 to +1.20 |
| Age curve | behind, -36.4 pp, 95% interval -46.7 to -15.0 | behind, -10.7 pp, 95% interval -15.4 to -6.1 | tie, -4.2 pp, 95% interval -8.5 to +0.3 | ahead, -13.5 pp, 95% interval -17.6 to -9.7 | ahead, +13.4 pp, 95% interval +10.6 to +16.4 | behind, +0.87x, 95% interval +0.54 to +1.29 |
| Most minutes | ahead, +48.3 pp, 95% interval +41.3 to +65.4 | ahead, +26.0 pp, 95% interval +21.1 to +30.9 | ahead, +17.5 pp, 95% interval +13.4 to +21.7 | ahead, -12.1 pp, 95% interval -16.0 to -8.1 | behind, -6.2 pp, 95% interval -9.3 to -3.1 | tie, +0.06x, 95% interval -0.22 to +0.38 |

### Agent against each baseline, pooled and by window

- Pooled 2020 to 2023, median growth, valued picks: ahead of Actual signing (+20.5 pp, 95% interval +5.6 to +33.3); Highest MV (+91.3 pp, 95% interval +73.3 to +106.7); Most minutes (+73.8 pp, 95% interval +57.5 to +94.5); Random (1,000 draws) (+52.8 pp, 95% interval +38.2 to +65.7), behind Youngest (-33.7 pp, 95% interval -73.4 to -8.4); Age curve (-46.2 pp, 95% interval -105.1 to -2.7).
- Pooled 2020 to 2023, median growth, leavers as losses: ahead of Highest MV (+80.0 pp, 95% interval +71.2 to +100.0); Most minutes (+66.7 pp, 95% interval +54.5 to +87.8); Random (1,000 draws) (+65.1 pp, 95% interval +61.1 to +81.3), tie with Actual signing (+8.3 pp, 95% interval +0.0 to +25.0); Age curve (-33.3 pp, 95% interval -66.7 to +0.0), behind Youngest (-33.3 pp, 95% interval -54.2 to -1.7).
- Pooled 2020 to 2023, share beating the position median, valued picks: ahead of Actual signing (+7.4 pp, 95% interval +4.1 to +10.8); Highest MV (+51.9 pp, 95% interval +47.4 to +55.6); Most minutes (+39.6 pp, 95% interval +31.1 to +47.8); Random (1,000 draws) (+21.4 pp, 95% interval +18.1 to +24.5), behind Youngest (-11.9 pp, 95% interval -17.7 to -5.1); Age curve (-12.1 pp, 95% interval -19.7 to -3.6).
- Pooled 2020 to 2023, share beating the position median, leavers as losses: ahead of Actual signing (+4.9 pp, 95% interval +1.5 to +8.3); Highest MV (+47.9 pp, 95% interval +43.2 to +51.9); Most minutes (+37.3 pp, 95% interval +29.6 to +44.2); Random (1,000 draws) (+28.3 pp, 95% interval +24.9 to +31.6), tie with Age curve (-5.7 pp, 95% interval -13.3 to +2.3), behind Youngest (-7.0 pp, 95% interval -13.2 to -0.1).
- Pooled 2020 to 2023, share beating the actual signing, valued picks: ahead of Highest MV (+32.4 pp, 95% interval +29.1 to +35.7); Most minutes (+23.1 pp, 95% interval +18.3 to +27.9); Random (1,000 draws) (+11.0 pp, 95% interval +8.7 to +13.3), tie with a coin flip (50%) (+0.8 pp, 95% interval -1.6 to +3.1), behind Youngest (-9.7 pp, 95% interval -15.0 to -5.5); Age curve (-11.2 pp, 95% interval -16.3 to -5.9).
- Pooled 2020 to 2023, share beating the actual signing, leavers as losses: ahead of Highest MV (+30.2 pp, 95% interval +27.0 to +33.6); Most minutes (+21.4 pp, 95% interval +17.5 to +25.2); Random (1,000 draws) (+17.5 pp, 95% interval +15.2 to +19.8), tie with a coin flip (50%) (-0.7 pp, 95% interval -3.0 to +1.7), behind Youngest (-5.6 pp, 95% interval -10.8 to -1.1); Age curve (-5.7 pp, 95% interval -11.0 to -0.0).

Agent minus baseline by window, median growth, valued picks:

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | ahead, +28.1 pp, 95% interval +8.4 to +66.7 | ahead, +110.1 pp, 95% interval +79.9 to +154.5 | behind, -151.6 pp, 95% interval -284.4 to -5.8 | tie, -151.6 pp, 95% interval -502.6 to +12.8 | ahead, +43.4 pp, 95% interval +26.6 to +80.2 | ahead, +57.2 pp, 95% interval +40.8 to +90.7 |
| 2021-07-01 | tie, +2.8 pp, 95% interval -2.2 to +37.0 | ahead, +87.5 pp, 95% interval +75.0 to +120.0 | tie, +0.0 pp, 95% interval -37.5 to +30.0 | tie, +0.0 pp, 95% interval -37.5 to +30.0 | ahead, +75.0 pp, 95% interval +63.5 to +105.0 | ahead, +48.7 pp, 95% interval +36.9 to +78.8 |
| 2022-07-01 | tie, +33.3 pp, 95% interval +0.0 to +66.7 | ahead, +100.0 pp, 95% interval +66.7 to +137.5 | behind, -66.7 pp, 95% interval -222.2 to -5.1 | tie, -166.7 pp, 95% interval -847.2 to +11.9 | ahead, +84.6 pp, 95% interval +46.7 to +133.3 | ahead, +66.3 pp, 95% interval +33.4 to +99.9 |
| 2023-07-01 | tie, +0.0 pp, 95% interval -26.2 to +19.0 | ahead, +70.2 pp, 95% interval +52.6 to +80.0 | tie, -39.2 pp, 95% interval -133.3 to +22.2 | behind, -57.1 pp, 95% interval -146.7 to -13.3 | ahead, +66.7 pp, 95% interval +40.0 to +85.7 | ahead, +34.0 pp, 95% interval +12.5 to +53.9 |

Agent minus baseline by window, share beating the position median, valued picks:

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | ahead, +10.7 pp, 95% interval +3.7 to +17.2 | ahead, +54.0 pp, 95% interval +44.1 to +64.1 | tie, -3.8 pp, 95% interval -13.4 to +5.4 | tie, -11.6 pp, 95% interval -23.9 to +2.0 | ahead, +16.1 pp, 95% interval +2.7 to +28.9 | ahead, +22.8 pp, 95% interval +16.0 to +29.2 |
| 2021-07-01 | ahead, +9.3 pp, 95% interval +2.1 to +15.3 | ahead, +53.9 pp, 95% interval +43.9 to +61.3 | behind, -11.9 pp, 95% interval -19.0 to -5.1 | tie, -7.4 pp, 95% interval -19.2 to +5.0 | ahead, +43.6 pp, 95% interval +24.7 to +62.5 | ahead, +23.8 pp, 95% interval +17.2 to +29.3 |
| 2022-07-01 | ahead, +11.5 pp, 95% interval +5.3 to +17.2 | ahead, +52.2 pp, 95% interval +42.5 to +58.8 | behind, -17.9 pp, 95% interval -25.0 to -10.3 | tie, -11.1 pp, 95% interval -23.8 to +9.1 | ahead, +51.2 pp, 95% interval +35.6 to +62.4 | ahead, +24.2 pp, 95% interval +18.6 to +29.5 |
| 2023-07-01 | tie, -0.6 pp, 95% interval -6.9 to +5.7 | ahead, +48.5 pp, 95% interval +42.2 to +53.0 | tie, -12.2 pp, 95% interval -29.9 to +10.2 | tie, -17.8 pp, 95% interval -33.6 to +2.4 | ahead, +41.5 pp, 95% interval +29.4 to +53.8 | ahead, +16.2 pp, 95% interval +9.9 to +22.4 |

Agent minus baseline by window, share beating the actual signing, valued picks (the Actual signing column is the agent's hit rate minus 50%):

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, +4.8 pp, 95% interval -0.6 to +10.4 | ahead, +37.0 pp, 95% interval +27.7 to +46.8 | tie, -10.6 pp, 95% interval -25.1 to +3.0 | behind, -14.8 pp, 95% interval -30.6 to -1.3 | ahead, +15.9 pp, 95% interval +5.5 to +24.6 | ahead, +13.7 pp, 95% interval +8.3 to +19.2 |
| 2021-07-01 | tie, -1.3 pp, 95% interval -5.5 to +2.6 | ahead, +32.0 pp, 95% interval +26.2 to +36.0 | tie, -3.7 pp, 95% interval -11.7 to +1.8 | tie, -3.2 pp, 95% interval -10.9 to +3.0 | ahead, +23.8 pp, 95% interval +18.3 to +29.2 | ahead, +11.4 pp, 95% interval +7.4 to +15.1 |
| 2022-07-01 | tie, +3.6 pp, 95% interval -0.7 to +7.9 | ahead, +32.1 pp, 95% interval +25.4 to +37.1 | behind, -15.3 pp, 95% interval -21.8 to -9.4 | behind, -16.8 pp, 95% interval -25.1 to -6.0 | ahead, +26.2 pp, 95% interval +11.7 to +36.9 | ahead, +11.9 pp, 95% interval +7.6 to +16.0 |
| 2023-07-01 | tie, -3.7 pp, 95% interval -8.2 to +0.9 | ahead, +29.3 pp, 95% interval +24.5 to +33.5 | tie, -10.0 pp, 95% interval -19.9 to +1.1 | behind, -11.8 pp, 95% interval -22.2 to -1.5 | ahead, +24.6 pp, 95% interval +15.4 to +32.2 | ahead, +6.9 pp, 95% interval +2.5 to +11.3 |

### Pick concentration

Distinct picks are (window, player) pairs. Top 10% share: the share of questions answered by the most reused tenth of a strategy's distinct picks. Pooled 2020 to 2023. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| Strategy | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 6,511 | 1,929 | 3.4 | 38.3% | 45 |
| Actual signing | 6,511 | 6,511 | 1.0 | 10.0% | 1 |
| Highest MV | 6,511 | 2,346 | 2.8 | 31.6% | 29 |
| Youngest | 6,511 | 514 | 12.7 | 53.3% | 157 |
| Age curve | 6,502 | 403 | 16.1 | 55.0% | 188 |
| Most minutes | 6,511 | 481 | 13.5 | 46.2% | 152 |

Agent picks by window:

| As of | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 1,287 | 374 | 3.4 | 36.8% | 31 |
| 2019-07-01 | 1,429 | 439 | 3.3 | 38.7% | 37 |
| 2020-07-01 | 1,199 | 357 | 3.4 | 39.8% | 33 |
| 2021-07-01 | 1,495 | 476 | 3.1 | 38.9% | 44 |
| 2022-07-01 | 1,840 | 517 | 3.6 | 37.1% | 39 |
| 2023-07-01 | 1,977 | 579 | 3.4 | 37.1% | 45 |

squad_fill, pooled 2020 to 2023: slots filled per strategy, distinct (window, player) picks, and the most club-windows one player sits in. Shared players tie portfolios together, which is why the squad_fill intervals resample players as well as club-windows.

| Strategy | Slots | Distinct picks | Slots per pick | Top 10% share of slots | Most club-windows for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 2,681 | 810 | 3.3 | 45.2% | 51 |
| Actual signing | 2,681 | 2,663 | 1.0 | 10.6% | 2 |
| Highest MV | 2,681 | 1,183 | 2.3 | 42.6% | 51 |
| Youngest | 2,681 | 391 | 6.9 | 53.5% | 90 |
| Age curve | 2,676 | 279 | 9.6 | 54.3% | 107 |
| Most minutes | 2,681 | 452 | 5.9 | 42.9% | 63 |

### Coverage

80% interval coverage, whole pool, pooled: 80.3% (target 80%); on the agent's picks: 78.7%.

## Fee-paid questions only

The old sign_one question set, run as its own backtest on the same windows, models and pools: real fee-paid signings dated 1 July to 31 August, any buyer (clubs outside the covered leagues included), one question per signing. Same pricing, solver and baselines as the headline. This table covers sign_one only: squad_fill is posed by the fee-paid signings in both runs, so the Squad fill section is already on this set. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| As of | Signings | Priced | Solved | Buyer in covered league | Also a movers question | Runtime |
|---|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 773 | 708 | 708 | 65.1% | 406 | 122s |
| 2019-07-01 | 905 | 837 | 833 | 60.6% | 438 | 145s |
| 2020-07-01 | 376 | 343 | 340 | 58.0% | 177 | 54s |
| 2021-07-01 | 812 | 780 | 776 | 63.6% | 439 | 138s |
| 2022-07-01 | 1,079 | 1,029 | 1,019 | 58.3% | 529 | 164s |
| 2023-07-01 | 1,273 | 1,234 | 1,230 | 56.2% | 622 | 206s |

Also a movers question: evaluated fee-paid questions whose (player, buying club) is an evaluated sign_one question of the headline set in the same window.

### Fee-paid questions only, 2020 to 2023, valued picks (3,365 questions)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +63.6% (+50.0 to +80.0) | 72.8% (69.3 to 76.0) | 47.0% (43.9 to 49.9) | 10.7% (8.3 to 13.6) | 40.4% (37.9 to 43.1) | 2.89x (2.63 to 3.16) |
| Actual signing | +66.7% (+60.0 to +69.7) | 71.4% (69.8 to 72.9) | n/a | 3.1% (2.5 to 3.6) | 28.9% (27.9 to 29.9) | 3.21x (3.06 to 3.40) |
| Highest MV | -37.9% (-40.7 to -33.3) | 18.4% (15.9 to 21.0) | 14.2% (12.5 to 15.7) | 19.8% (17.3 to 22.5) | 42.4% (40.4 to 44.5) | 3.92x (3.67 to 4.28) |
| Youngest | +100.0% (+66.7 to +166.7) | 83.9% (74.6 to 91.1) | 55.8% (48.9 to 62.1) | 16.8% (8.7 to 26.2) | 31.5% (25.4 to 38.0) | 3.36x (2.86 to 3.77) |
| Age curve | +102.5% (+55.6 to +166.7) | 83.8% (73.7 to 92.7) | 56.8% (49.4 to 63.8) | 17.2% (9.5 to 27.6) | 30.1% (23.2 to 37.6) | 3.41x (2.91 to 3.86) |
| Most minutes | -25.0% (-33.3 to -16.7) | 27.4% (19.8 to 36.4) | 20.6% (16.8 to 24.6) | 15.8% (10.2 to 21.5) | 53.7% (47.1 to 60.2) | 4.07x (3.43 to 4.72) |
| Random (1,000 draws) | +2.0% (+1.2 to +3.3) | 50.4% (50.0 to 50.9) | 34.4% (33.1 to 35.6) | 30.5% (29.2 to 31.9) | 31.7% (31.2 to 32.2) | 3.82x (3.53 to 4.11) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, -3.0 pp, 95% interval -16.7 to +19.5 | tie, +1.4 pp, 95% interval -2.5 to +5.2 | behind, -3.0 pp, 95% interval -6.1 to -0.1 | behind, +7.6 pp, 95% interval +5.4 to +10.1 | ahead, +11.6 pp, 95% interval +8.9 to +14.4 | ahead, -0.32x, 95% interval -0.58 to -0.10 |
| Highest MV | ahead, +101.6 pp, 95% interval +84.4 to +120.0 | ahead, +54.4 pp, 95% interval +50.0 to +58.3 | ahead, +32.9 pp, 95% interval +30.0 to +35.2 | ahead, -9.2 pp, 95% interval -13.3 to -5.3 | tie, -2.0 pp, 95% interval -4.8 to +0.9 | ahead, -1.04x, 95% interval -1.39 to -0.75 |
| Youngest | tie, -36.4 pp, 95% interval -83.3 to +3.7 | behind, -11.1 pp, 95% interval -18.2 to -3.0 | behind, -8.8 pp, 95% interval -14.2 to -3.4 | tie, -6.2 pp, 95% interval -13.4 to +0.3 | ahead, +8.9 pp, 95% interval +5.1 to +12.8 | ahead, -0.47x, 95% interval -0.79 to -0.02 |
| Age curve | tie, -38.9 pp, 95% interval -106.7 to +3.9 | tie, -11.0 pp, 95% interval -19.0 to +0.1 | behind, -9.8 pp, 95% interval -17.0 to -2.7 | tie, -6.5 pp, 95% interval -14.6 to +0.7 | ahead, +10.3 pp, 95% interval +5.6 to +15.2 | ahead, -0.52x, 95% interval -0.94 to -0.05 |
| Most minutes | ahead, +88.6 pp, 95% interval +64.0 to +111.1 | ahead, +45.4 pp, 95% interval +34.7 to +54.4 | ahead, +26.4 pp, 95% interval +20.1 to +31.9 | ahead, -5.1 pp, 95% interval -10.9 to -0.4 | behind, -13.3 pp, 95% interval -20.2 to -7.1 | ahead, -1.18x, 95% interval -1.54 to -0.76 |
| Random (1,000 draws) | ahead, +61.6 pp, 95% interval +47.0 to +78.8 | ahead, +22.4 pp, 95% interval +18.9 to +25.5 | ahead, +12.7 pp, 95% interval +9.9 to +15.0 | ahead, -19.9 pp, 95% interval -22.3 to -17.3 | ahead, +8.7 pp, 95% interval +6.3 to +11.3 | ahead, -0.93x, 95% interval -1.17 to -0.71 |

### Fee-paid questions only, 2020 to 2023, leavers counted as losses (3,365 questions)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +38.5% (+33.3 to +56.9) | 65.1% (61.3 to 68.8) | 43.6% (40.5 to 46.4) | 10.7% (8.3 to 13.6) | 40.4% (37.9 to 43.1) | 3.03x (2.77 to 3.29) |
| Actual signing | +60.0% (+51.9 to +66.7) | 69.2% (67.7 to 70.8) | n/a | 3.1% (2.5 to 3.6) | 28.9% (27.9 to 29.9) | 3.29x (3.13 to 3.45) |
| Highest MV | -46.7% (-50.5 to -44.4) | 14.7% (12.7 to 16.8) | 13.3% (11.9 to 14.7) | 19.8% (17.3 to 22.5) | 42.4% (40.4 to 44.5) | 4.26x (3.94 to 4.50) |
| Youngest | +66.7% (+35.0 to +105.1) | 69.8% (59.4 to 79.3) | 47.8% (40.5 to 54.7) | 16.8% (8.7 to 26.2) | 31.5% (25.4 to 38.0) | 3.68x (3.23 to 4.22) |
| Age curve | +77.8% (+35.0 to +133.3) | 69.4% (57.9 to 79.9) | 48.4% (40.3 to 56.2) | 17.2% (9.5 to 27.6) | 30.1% (23.2 to 37.6) | 3.66x (3.28 to 4.25) |
| Most minutes | -33.3% (-46.7 to -20.0) | 23.1% (16.7 to 30.5) | 19.5% (16.2 to 22.9) | 15.8% (10.2 to 21.5) | 53.7% (47.1 to 60.2) | 4.09x (3.57 to 4.65) |
| Random (1,000 draws) | -32.2% (-33.4 to -29.5) | 35.0% (34.2 to 35.8) | 25.3% (24.3 to 26.3) | 30.5% (29.2 to 31.9) | 31.7% (31.2 to 32.2) | 4.05x (3.75 to 4.35) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, -21.5 pp, 95% interval -33.3 to +0.0 | behind, -4.2 pp, 95% interval -8.1 to -0.2 | behind, -6.4 pp, 95% interval -9.5 to -3.6 | behind, +7.6 pp, 95% interval +5.4 to +10.1 | ahead, +11.6 pp, 95% interval +8.9 to +14.4 | ahead, -0.26x, 95% interval -0.50 to -0.04 |
| Highest MV | ahead, +85.1 pp, 95% interval +79.3 to +105.6 | ahead, +50.3 pp, 95% interval +46.3 to +54.1 | ahead, +30.2 pp, 95% interval +27.5 to +32.5 | ahead, -9.2 pp, 95% interval -13.3 to -5.3 | tie, -2.0 pp, 95% interval -4.8 to +0.9 | ahead, -1.23x, 95% interval -1.46 to -0.89 |
| Youngest | tie, -28.2 pp, 95% interval -57.1 to +3.5 | tie, -4.7 pp, 95% interval -12.7 to +2.9 | tie, -4.3 pp, 95% interval -10.6 to +0.9 | tie, -6.2 pp, 95% interval -13.4 to +0.3 | ahead, +8.9 pp, 95% interval +5.1 to +12.8 | ahead, -0.66x, 95% interval -1.08 to -0.20 |
| Age curve | tie, -39.3 pp, 95% interval -91.7 to +10.0 | tie, -4.3 pp, 95% interval -14.5 to +5.9 | tie, -4.8 pp, 95% interval -12.4 to +2.5 | tie, -6.5 pp, 95% interval -14.6 to +0.7 | ahead, +10.3 pp, 95% interval +5.6 to +15.2 | ahead, -0.63x, 95% interval -1.09 to -0.16 |
| Most minutes | ahead, +71.8 pp, 95% interval +58.3 to +97.4 | ahead, +41.9 pp, 95% interval +32.8 to +49.7 | ahead, +24.1 pp, 95% interval +18.6 to +29.0 | ahead, -5.1 pp, 95% interval -10.9 to -0.4 | behind, -13.3 pp, 95% interval -20.2 to -7.1 | ahead, -1.06x, 95% interval -1.35 to -0.74 |
| Random (1,000 draws) | ahead, +70.7 pp, 95% interval +63.4 to +89.6 | ahead, +30.0 pp, 95% interval +26.3 to +33.7 | ahead, +18.2 pp, 95% interval +15.4 to +20.8 | ahead, -19.9 pp, 95% interval -22.3 to -17.3 | ahead, +8.7 pp, 95% interval +6.3 to +11.3 | ahead, -1.03x, 95% interval -1.26 to -0.80 |

## Value per budget euro, growth above the age curve, pick reuse (2020 to 2023)

sign_one, 6,511 solved questions, windows as of 1 July 2020 to 2023, outcomes 24 months later. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). 95% intervals: bootstrap, 1,000 resamples, numpy seed 0, agent minus a baseline recomputed on the same draw. Method: the main interval resamples the same linked-pick groups as every other sign_one interval in this report; the (window, buying club) interval (834 clusters) is shown beside it for reference and is narrower because it ignores one player answering several clubs' questions. Definitions are at the end.

Value created per budget euro (a pick that left is worth 0 at 24 months):

| Strategy | Value per budget EUR (linked-pick interval) | (window, club) interval | Agent minus this strategy, linked-pick groups | Agent minus this strategy, (window, club) clusters |
|---|---:|---:|---:|---:|
| Agent | 0.384 (0.300 to 0.473) | 0.330 to 0.442 |  |  |
| Actual signing | 0.121 (0.082 to 0.162) | 0.069 to 0.177 | ahead, +0.263 (+0.180 to +0.352), 1,705 groups | ahead, +0.263 (+0.211 to +0.324) |
| Highest MV | -0.305 (-0.336 to -0.273) | -0.327 to -0.282 | ahead, +0.689 (+0.569 to +0.796), 432 groups | ahead, +0.689 (+0.634 to +0.747) |
| Youngest | 0.082 (-0.021 to 0.215) | 0.052 to 0.117 | ahead, +0.302 (+0.162 to +0.415), 180 groups | ahead, +0.302 (+0.257 to +0.356) |
| Age curve | 0.085 (-0.032 to 0.218) | 0.058 to 0.116 | ahead, +0.299 (+0.128 to +0.443), 141 groups | ahead, +0.299 (+0.254 to +0.350) |
| Most minutes | -0.142 (-0.197 to -0.082) | -0.160 to -0.122 | ahead, +0.526 (+0.418 to +0.627), 134 groups | ahead, +0.526 (+0.473 to +0.583) |

Growth above the age curve (mean log growth over valued picks with a curve value; the real signing only when it was in the 900-minute pool, so agent minus actual signing is computed on the questions where both have a value, and its row gives how many):

| Strategy | Mean log growth above the age curve (linked-pick interval) | (window, club) interval | Picks | Agent minus this strategy, linked-pick groups | Agent minus this strategy, (window, club) clusters |
|---|---:|---:|---:|---:|---:|
| Agent | +0.190 (+0.124 to +0.256) | +0.167 to +0.214 | 5,764 |  |  |
| Actual signing | +0.005 (-0.022 to +0.033) | -0.027 to +0.036 | 2,631 | ahead, +0.138 (+0.068 to +0.209), 1,705 groups, paired on 2,501 questions (38.4% of 6,511; groups counted over all questions) | ahead, +0.138 (+0.099 to +0.182), paired on 2,501 questions (38.4% of 6,511; groups counted over all questions) |
| Highest MV | -0.039 (-0.072 to -0.005) | -0.057 to -0.019 | 5,132 | ahead, +0.229 (+0.142 to +0.317), 432 groups | ahead, +0.229 (+0.202 to +0.255) |
| Youngest | -0.030 (-0.219 to +0.186) | -0.069 to +0.009 | 5,267 | tie, +0.220 (-0.001 to +0.406), 180 groups | ahead, +0.220 (+0.186 to +0.256) |
| Age curve | +0.022 (-0.216 to +0.275) | -0.022 to +0.065 | 5,378 | tie, +0.169 (-0.109 to +0.407), 141 groups | ahead, +0.169 (+0.133 to +0.207) |
| Most minutes | +0.201 (+0.113 to +0.285) | +0.184 to +0.220 | 4,988 | tie, -0.011 (-0.118 to +0.093), 134 groups | tie, -0.011 (-0.037 to +0.014) |

Age curve cells: share of each window's pool on the age-only fallback (its position group and age have fewer than 30 growth rows), and with no curve value at all (the age is thin at every position, or no birth date):

| As of | Pool | Age-only fallback | No curve value |
|---|---:|---:|---:|
| 2018-07-01 | 3,987 | 2.8% | 1.7% |
| 2019-07-01 | 4,006 | 2.1% | 1.4% |
| 2020-07-01 | 3,636 | 2.0% | 1.1% |
| 2021-07-01 | 4,141 | 3.0% | 0.7% |
| 2022-07-01 | 3,872 | 2.1% | 0.7% |
| 2023-07-01 | 3,999 | 2.0% | 0.7% |

The age curve value is a median (of ln growth per position group and age over the training cohorts), not a mean, so one breakout player does not move it. Per window, the table gives the training rows behind the age-18 and age-19 values (a position group's own cell when it has 30 growth rows, else every position at that age) and the mean residual, realised 24-month log growth minus the curve value, of that window's valued pool players at those ages; negative means the curve over-predicted them. The mean residual is negative at 18 in 5 of 6 windows and at 19 in 5 of 6. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2018 to 2023, pool outcomes 24 months later; each curve reads only outcomes dated before its window's as_of (the latest is in the second column).

| As of | Curve outcomes up to | Curve growth rows | Age 18 value (training rows) | Age 19 value (training rows) | Pool mean residual at 18 (players) | Pool mean residual at 19 (players) |
|---|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 2017-09-26 | 9,520 | n/a | +0.394 to +0.836 (42 to 135 rows; own cell 3 of 4 groups) | n/a (0) | +0.225 (37) |
| 2019-07-01 | 2018-09-25 | 13,042 | +0.770 (34 rows; own cell 0 of 4 groups) | +0.445 to +0.842 (58 to 184 rows; own cell 3 of 4 groups) | -0.000 (10) | -0.257 (42) |
| 2020-07-01 | 2019-09-27 | 16,702 | +1.030 (51 rows; own cell 0 of 4 groups) | +0.511 to +0.821 (75 to 242 rows; own cell 3 of 4 groups) | -0.443 (9) | -0.187 (42) |
| 2021-07-01 | 2020-09-20 | 20,271 | +0.909 (62 rows; own cell 0 of 4 groups) | +0.511 to +0.847 (90 to 279 rows; own cell 3 of 4 groups) | -0.831 (20) | -0.709 (47) |
| 2022-07-01 | 2021-09-27 | 23,808 | +0.909 (72 rows; own cell 0 of 4 groups) | +0.511 to +0.829 (101 to 321 rows; own cell 3 of 4 groups) | -0.427 (6) | -0.199 (46) |
| 2023-07-01 | 2022-09-29 | 27,218 | +0.847 (81 rows; own cell 0 of 4 groups) | +0.486 to +0.771 (112 to 363 rows; own cell 3 of 4 groups) | -0.457 (17) | -0.132 (39) |

Agent pick reuse by window, all windows (2018 to 2023):

| As of | Questions | Distinct picks | Most questions for one pick |
|---|---:|---:|---:|
| 2018-07-01 | 1,287 | 374 | 31 |
| 2019-07-01 | 1,429 | 439 | 37 |
| 2020-07-01 | 1,199 | 357 | 33 |
| 2021-07-01 | 1,495 | 476 | 44 |
| 2022-07-01 | 1,840 | 517 | 39 |
| 2023-07-01 | 1,977 | 579 | 45 |
| Headline 2020 to 2023 | 6,511 | 1,929 (1,654 players) | 45 (45 for one player across windows) |
| All windows | 9,227 | 2,742 (2,254 players) | 45 (53 for one player across windows) |

Distinct picks by strategy, headline 2020 to 2023 (the same solved questions; fewer distinct picks means one player answers more questions):

| Strategy | Questions with a pick | Distinct (window, player) picks | Distinct players |
|---|---:|---:|---:|
| Agent | 6,511 | 1,929 | 1,654 |
| Highest MV | 6,511 | 2,346 | 1,623 |
| Youngest | 6,511 | 514 | 474 |
| Age curve | 6,502 | 403 | 374 |
| Most minutes | 6,511 | 481 | 417 |

## Windows

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); training sizes from the window's model bundle (`train_models(con, as_of)`).

| As of | Signings | Priced | Solved | Empty pool | Distinct agent picks | Buyer in covered league | Signing in 900-min pool | Pool | Pool left | Signing valued over 365 days before | Train rows | Calibration rows | Runtime |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 1,389 | 1,294 | 1,287 | 7 | 374 | 100.0% | 53.6% | 3,987 | 10.4% | 1.7% | 6,236 | 3,307 | 461s |
| 2019-07-01 | 1,550 | 1,431 | 1,429 | 2 | 439 | 100.0% | 50.7% | 4,006 | 11.6% | 1.6% | 9,543 | 3,527 | 476s |
| 2020-07-01 | 1,358 | 1,209 | 1,199 | 10 | 357 | 100.0% | 42.8% | 3,636 | 6.2% | 3.1% | 13,070 | 3,665 | 207s |
| 2021-07-01 | 1,621 | 1,509 | 1,495 | 14 | 476 | 100.0% | 47.1% | 4,141 | 5.9% | 1.7% | 16,735 | 3,573 | 374s |
| 2022-07-01 | 2,045 | 1,874 | 1,840 | 34 | 517 | 100.0% | 42.8% | 3,872 | 18.7% | 2.0% | 20,308 | 3,541 | 790s |
| 2023-07-01 | 2,166 | 2,001 | 1,977 | 24 | 579 | 100.0% | 39.1% | 3,999 | 24.1% | 1.7% | 23,849 | 3,410 | 757s |

Signings: summer movers and loans made permanent into a club in the covered leagues at as_of, with a known sub_position (fee-paid, free, loan, undisclosed or no transfers row). Priced: the player has a valuation before as_of. Empty pool: no candidate at that position within budget. Pool left: pool players with no valuation 24 months on. Signing valued over 365 days before: the real signing's latest valuation is older than the pool's recency limit; it is still priced from it.

## Baselines

Agent against 6 baselines, sign_one, per window. Each figure: questions solved in that window, outcomes 24 months after its as_of. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### As of 2018-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +71.4% | 71.2% | 50.8% | 5.8% | 46.2% | 2.93x | 1212 |
| Actual signing | +42.9% | 66.8% | n/a | 5.2% | 42.1% | 3.53x | 1220 |
| Highest MV | -28.6% | 24.5% | 20.6% | 13.2% | 44.3% | 3.97x | 1117 |
| Youngest | +114.3% | 91.3% | 59.7% | 19.3% | 21.4% | 3.81x | 1038 |
| Age curve | +83.7% | 78.4% | 57.1% | 16.4% | 26.5% | 3.77x | 1072 |
| Most minutes | +3.9% | 51.2% | 39.2% | 17.6% | 49.9% | 3.70x | 1061 |
| Random (1,000 draws) | +2.1% (-4.8% to +7.1%) | 51.0% | 37.2% | 25.4% | 32.3% | 3.95x | 960 |

### As of 2019-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +76.8% | 74.3% | 53.6% | 10.9% | 46.0% | 2.45x | 1273 |
| Actual signing | +59.1% | 67.3% | n/a | 6.4% | 42.0% | 3.01x | 1338 |
| Highest MV | -36.4% | 23.3% | 16.5% | 17.5% | 45.4% | 3.30x | 1179 |
| Youngest | +397.2% | 94.4% | 76.7% | 22.7% | 28.6% | 2.10x | 1105 |
| Age curve | +258.0% | 86.3% | 73.1% | 23.4% | 23.1% | 2.12x | 1093 |
| Most minutes | +27.3% | 61.1% | 43.3% | 27.4% | 65.6% | 2.67x | 1037 |
| Random (1,000 draws) | +6.0% (+2.3% to +10.4%) | 51.7% | 38.9% | 24.1% | 32.1% | 3.16x | 1085 |

### As of 2020-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +68.4% | 76.1% | 54.8% | 6.8% | 40.6% | 3.29x | 1117 |
| Actual signing | +40.4% | 65.4% | n/a | 1.7% | 40.0% | 3.99x | 1179 |
| Highest MV | -41.7% | 22.1% | 17.8% | 9.0% | 42.0% | 4.61x | 1091 |
| Youngest | +220.0% | 79.9% | 65.4% | 3.3% | 40.7% | 3.60x | 1159 |
| Age curve | +220.0% | 87.7% | 69.6% | 4.5% | 42.3% | 3.50x | 1140 |
| Most minutes | +25.0% | 60.0% | 38.9% | 13.2% | 54.5% | 4.89x | 1041 |
| Random (1,000 draws) | +10.6% (+2.6% to +16.7%) | 53.3% | 41.1% | 13.6% | 35.8% | 4.38x | 1036 |

### As of 2021-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +50.0% | 73.2% | 48.7% | 2.7% | 39.1% | 2.58x | 1454 |
| Actual signing | +47.2% | 64.0% | n/a | 1.3% | 40.0% | 2.99x | 1476 |
| Highest MV | -37.5% | 19.3% | 16.7% | 9.6% | 41.9% | 3.68x | 1351 |
| Youngest | +50.0% | 85.2% | 52.4% | 1.7% | 22.6% | 3.37x | 1469 |
| Age curve | +50.0% | 80.6% | 51.9% | 4.8% | 19.9% | 3.30x | 1423 |
| Most minutes | -25.0% | 29.7% | 24.9% | 4.3% | 49.2% | 3.60x | 1430 |
| Random (1,000 draws) | +0.9% (+0.0% to +7.1%) | 49.5% | 37.3% | 14.5% | 28.9% | 3.43x | 1278 |

### As of 2022-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +66.7% | 73.9% | 53.6% | 13.5% | 40.7% | 2.90x | 1591 |
| Actual signing | +33.3% | 62.4% | n/a | 5.9% | 39.2% | 3.41x | 1732 |
| Highest MV | -33.3% | 21.7% | 21.6% | 26.5% | 42.9% | 3.58x | 1352 |
| Youngest | +133.3% | 91.8% | 69.0% | 25.8% | 31.6% | 3.06x | 1366 |
| Age curve | +233.3% | 84.9% | 70.4% | 30.3% | 28.4% | 2.89x | 1282 |
| Most minutes | -17.9% | 22.7% | 27.4% | 26.6% | 52.6% | 4.42x | 1350 |
| Random (1,000 draws) | +0.2% (-3.7% to +4.0%) | 49.6% | 41.7% | 36.6% | 32.9% | 3.79x | 1167 |

### As of 2023-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +33.3% | 64.2% | 46.3% | 18.3% | 37.4% | 2.45x | 1616 |
| Actual signing | +33.3% | 64.8% | n/a | 20.8% | 36.4% | 2.69x | 1565 |
| Highest MV | -36.8% | 15.7% | 17.0% | 30.5% | 38.8% | 3.36x | 1375 |
| Youngest | +72.5% | 76.5% | 56.3% | 23.9% | 32.0% | 2.97x | 1504 |
| Age curve | +90.5% | 82.0% | 58.1% | 22.3% | 30.5% | 3.15x | 1533 |
| Most minutes | -33.3% | 22.7% | 21.7% | 22.8% | 56.9% | 3.28x | 1526 |
| Random (1,000 draws) | -1.0% (-4.8% to +0.0%) | 48.0% | 39.4% | 45.4% | 29.5% | 3.22x | 1080 |

### Pooled, all windows (2018 to 2023)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +60.0% | 71.9% | 51.2% | 10.4% | 41.3% | 2.71x | 8263 |
| Actual signing | +40.4% | 64.9% | n/a | 7.8% | 39.7% | 3.21x | 8510 |
| Highest MV | -36.0% | 20.9% | 18.4% | 19.1% | 42.3% | 3.69x | 7465 |
| Youngest | +110.0% | 86.0% | 62.7% | 17.2% | 29.5% | 3.14x | 7641 |
| Age curve | +116.7% | 83.2% | 62.8% | 18.1% | 28.2% | 3.09x | 7543 |
| Most minutes | -16.7% | 38.7% | 31.6% | 19.3% | 54.9% | 3.65x | 7445 |
| Random (1,000 draws) | +1.7% (+0.0% to +6.1%) | 50.4% | 39.2% | 28.4% | 31.7% | 3.59x | 6606 |

### Subsets (2020 to 2023)

Median growth, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,511 | +53.8% | +33.3% | -37.5% | +87.5% | +100.0% | -20.0% | +1.0% |
| Buyer in a covered league | 6,511 | +53.8% | +33.3% | -37.5% | +87.5% | +100.0% | -20.0% | +1.0% |
| Actual signing in the 900-minute pool | 2,813 | +60.0% | +7.1% | -40.0% | +100.0% | +100.0% | -25.0% | +1.3% |
| Actual signing in the pool and not already at the buyer | 2,520 | +60.0% | +6.7% | -40.0% | +100.0% | +100.0% | -25.0% | +1.1% |
| Actual signing outside the pool | 3,698 | +50.0% | +75.0% | -33.3% | +86.7% | +100.0% | -20.0% | +1.4% |
| Detected by appearance only | 497 | +63.6% | -16.7% | -35.7% | +93.9% | +100.0% | -15.0% | +5.7% |
| Detected by appearance and transfers row | 2,538 | +55.6% | +17.3% | -39.4% | +100.0% | +100.0% | -25.0% | +1.2% |
| Detected by transfers row only | 3,476 | +51.9% | +69.7% | -35.7% | +87.5% | +100.0% | -20.0% | +1.0% |
| Loan made permanent | 353 | +77.8% | +33.3% | -43.8% | +110.5% | +125.0% | -16.7% | +2.4% |
| Fee paid (fee above 0) | 2,046 | +60.0% | +55.6% | -41.7% | +102.5% | +111.1% | -25.0% | +1.3% |
| No fee (free, loan, undisclosed or no transfers row) | 4,465 | +50.0% | +33.3% | -33.3% | +86.7% | +93.9% | -20.0% | +1.3% |
| Move dated in June, before as_of | 608 | +40.4% | +44.1% | -40.0% | +86.7% | +90.5% | -25.0% | +1.8% |
| Real signing already at the buyer at as_of | 293 | +66.7% | +18.5% | -43.3% | +100.0% | +111.6% | -25.0% | +2.3% |

Share beating the position median, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,511 | 71.4% | 64.0% | 19.6% | 83.3% | 83.5% | 31.8% | 50.0% |
| Buyer in a covered league | 6,511 | 71.4% | 64.0% | 19.6% | 83.3% | 83.5% | 31.8% | 50.0% |
| Actual signing in the 900-minute pool | 2,813 | 71.9% | 53.9% | 17.1% | 83.6% | 83.1% | 29.9% | 49.7% |
| Actual signing in the pool and not already at the buyer | 2,520 | 71.9% | 53.5% | 17.2% | 83.9% | 83.3% | 29.4% | 49.8% |
| Actual signing outside the pool | 3,698 | 71.1% | 72.0% | 21.7% | 83.1% | 83.9% | 33.4% | 50.3% |
| Detected by appearance only | 497 | 74.3% | 37.7% | 22.0% | 85.1% | 84.9% | 41.3% | 51.8% |
| Detected by appearance and transfers row | 2,538 | 70.3% | 57.6% | 18.1% | 81.7% | 81.0% | 28.9% | 49.8% |
| Detected by transfers row only | 3,476 | 71.9% | 71.9% | 20.4% | 84.3% | 85.3% | 32.7% | 49.9% |
| Loan made permanent | 353 | 73.6% | 62.7% | 16.6% | 80.1% | 82.5% | 32.7% | 49.8% |
| Fee paid (fee above 0) | 2,046 | 71.2% | 69.0% | 16.9% | 83.3% | 83.4% | 26.9% | 49.7% |
| No fee (free, loan, undisclosed or no transfers row) | 4,465 | 71.6% | 61.5% | 20.9% | 83.3% | 83.6% | 34.2% | 50.2% |
| Move dated in June, before as_of | 608 | 66.4% | 67.3% | 20.0% | 82.2% | 81.6% | 31.4% | 49.4% |
| Real signing already at the buyer at as_of | 293 | 71.1% | 57.5% | 16.7% | 81.7% | 81.6% | 34.3% | 49.4% |

Share beating the actual signing, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,511 | 50.8% | n/a | 18.3% | 60.4% | 61.9% | 27.7% | 39.8% |
| Buyer in a covered league | 6,511 | 50.8% | n/a | 18.3% | 60.4% | 61.9% | 27.7% | 39.8% |
| Actual signing in the 900-minute pool | 2,813 | 56.6% | n/a | 19.6% | 68.2% | 69.2% | 32.9% | 47.1% |
| Actual signing in the pool and not already at the buyer | 2,520 | 56.6% | n/a | 19.5% | 68.7% | 69.6% | 33.0% | 47.7% |
| Actual signing outside the pool | 3,698 | 45.6% | n/a | 17.2% | 53.4% | 55.4% | 23.2% | 33.2% |
| Detected by appearance only | 497 | 72.1% | n/a | 31.0% | 78.3% | 79.1% | 53.4% | 61.3% |
| Detected by appearance and transfers row | 2,538 | 53.8% | n/a | 20.5% | 64.6% | 65.5% | 29.2% | 43.8% |
| Detected by transfers row only | 3,476 | 45.7% | n/a | 14.9% | 54.6% | 56.7% | 23.1% | 33.5% |
| Loan made permanent | 353 | 53.4% | n/a | 12.1% | 64.6% | 65.3% | 28.9% | 40.0% |
| Fee paid (fee above 0) | 2,046 | 46.7% | n/a | 13.4% | 58.4% | 59.4% | 21.8% | 35.9% |
| No fee (free, loan, undisclosed or no transfers row) | 4,465 | 52.9% | n/a | 21.0% | 61.5% | 63.3% | 30.8% | 41.9% |
| Move dated in June, before as_of | 608 | 48.8% | n/a | 20.7% | 58.7% | 60.6% | 24.3% | 36.9% |
| Real signing already at the buyer at as_of | 293 | 57.0% | n/a | 20.2% | 64.4% | 66.2% | 32.5% | 42.5% |

Share leaving the covered leagues, every pick, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,511 | 11.3% | 8.6% | 20.6% | 15.6% | 17.3% | 17.9% | 29.9% |
| Buyer in a covered league | 6,511 | 11.3% | 8.6% | 20.6% | 15.6% | 17.3% | 17.9% | 29.9% |
| Actual signing in the 900-minute pool | 2,813 | 6.0% | 6.3% | 13.8% | 10.1% | 11.6% | 14.4% | 24.5% |
| Actual signing in the pool and not already at the buyer | 2,520 | 6.1% | 6.7% | 13.8% | 10.5% | 11.9% | 14.5% | 24.8% |
| Actual signing outside the pool | 3,698 | 15.2% | 10.4% | 25.8% | 19.7% | 21.6% | 20.5% | 34.1% |
| Detected by appearance only | 497 | 11.7% | 23.7% | 22.3% | 10.9% | 14.3% | 14.7% | 24.2% |
| Detected by appearance and transfers row | 2,538 | 7.4% | 5.5% | 16.2% | 12.6% | 13.8% | 14.5% | 27.2% |
| Detected by transfers row only | 3,476 | 14.0% | 8.7% | 23.6% | 18.4% | 20.2% | 20.8% | 32.7% |
| Loan made permanent | 353 | 6.5% | 2.8% | 11.0% | 9.1% | 10.8% | 15.0% | 23.1% |
| Fee paid (fee above 0) | 2,046 | 7.0% | 2.7% | 12.9% | 11.6% | 12.7% | 14.1% | 25.6% |
| No fee (free, loan, undisclosed or no transfers row) | 4,465 | 13.2% | 11.3% | 24.1% | 17.4% | 19.4% | 19.6% | 31.9% |
| Move dated in June, before as_of | 608 | 12.0% | 10.5% | 21.7% | 15.0% | 17.8% | 18.3% | 30.1% |
| Real signing already at the buyer at as_of | 293 | 5.5% | 2.7% | 14.0% | 6.8% | 8.9% | 13.3% | 21.4% |

Minutes share, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,511 | 39.3% | 38.7% | 41.2% | 31.3% | 29.7% | 53.5% | 31.5% |
| Buyer in a covered league | 6,511 | 39.3% | 38.7% | 41.2% | 31.3% | 29.7% | 53.5% | 31.5% |
| Actual signing in the 900-minute pool | 2,813 | 43.3% | 46.4% | 45.5% | 34.6% | 30.6% | 57.7% | 33.8% |
| Actual signing in the pool and not already at the buyer | 2,520 | 42.9% | 47.6% | 45.5% | 34.6% | 30.5% | 57.4% | 33.7% |
| Actual signing outside the pool | 3,698 | 36.3% | 32.8% | 38.0% | 28.8% | 29.0% | 50.3% | 29.7% |
| Detected by appearance only | 497 | 35.7% | 36.9% | 37.0% | 27.4% | 28.2% | 45.6% | 30.6% |
| Detected by appearance and transfers row | 2,538 | 42.2% | 46.7% | 44.2% | 33.5% | 29.9% | 55.9% | 32.9% |
| Detected by transfers row only | 3,476 | 37.7% | 33.1% | 39.7% | 30.3% | 29.7% | 52.8% | 30.6% |
| Loan made permanent | 353 | 45.2% | 53.4% | 47.4% | 37.3% | 32.2% | 58.2% | 35.1% |
| Fee paid (fee above 0) | 2,046 | 43.3% | 46.1% | 46.6% | 35.0% | 30.9% | 58.1% | 33.8% |
| No fee (free, loan, undisclosed or no transfers row) | 4,465 | 37.5% | 35.3% | 38.8% | 29.6% | 29.1% | 51.4% | 30.4% |
| Move dated in June, before as_of | 608 | 39.7% | 24.9% | 40.6% | 31.4% | 29.1% | 54.7% | 31.4% |
| Real signing already at the buyer at as_of | 293 | 46.9% | 35.9% | 45.3% | 34.7% | 31.1% | 59.7% | 34.9% |

The agent chooses only from the 900-minute pool; most real signings come from outside it. The row "Actual signing in the pool and not already at the buyer" compares like with like: every strategy could pick the same players.

Movers questions only have buyers in the covered leagues, so there is no "outside" row. Detected by: the first league appearance for a new club (appearance), the same plus a `transfers` row into that club (appearance and transfers row), or a `transfers` row alone. Fee: the `transfers` row's fee; free, loan, undisclosed and no-row moves have none. A move dated in June sits before as_of, so the player is usually already at the buyer in the as-of data: when he is in the 900-minute pool he counts as the buyer's own player and is excluded from every strategy's pool for that question (row "Real signing already at the buyer at as_of"). So "Actual signing in the 900-minute pool" does not mean every strategy could have picked him; the row "Actual signing in the pool and not already at the buyer" does. A loan made permanent (his latest summer row goes to a club he played for in the 12 months before 1 July) counts as transfers row only.

#### Like for like with intervals (2,813 questions whose real signing was in the pool)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +60.0% (+50.0 to +76.4) | 71.9% (68.6 to 75.3) | 56.6% (54.1 to 59.1) | 6.0% (4.4 to 7.8) | 43.3% (40.8 to 45.6) | 2.67x (2.42 to 2.96) |
| Actual signing | +7.1% (+5.0 to +11.1) | 53.9% (52.1 to 55.9) | n/a | 6.3% (5.3 to 7.1) | 46.4% (45.5 to 47.4) | 3.22x (3.05 to 3.36) |
| Highest MV | -40.0% (-42.9 to -36.8) | 17.1% (14.5 to 19.7) | 19.6% (17.7 to 21.5) | 13.8% (11.8 to 16.2) | 45.5% (43.7 to 47.5) | 3.60x (3.38 to 3.82) |
| Youngest | +100.0% (+66.7 to +166.7) | 83.6% (75.2 to 90.6) | 68.2% (63.0 to 73.5) | 10.1% (5.1 to 16.2) | 34.6% (28.2 to 40.9) | 3.23x (2.79 to 3.62) |
| Age curve | +100.0% (+70.4 to +166.7) | 83.1% (72.9 to 91.4) | 69.2% (63.0 to 75.1) | 11.6% (5.6 to 18.9) | 30.6% (23.9 to 37.0) | 3.19x (2.74 to 3.56) |
| Most minutes | -25.0% (-33.3 to -13.3) | 29.9% (22.3 to 38.6) | 32.9% (28.4 to 37.2) | 14.4% (8.8 to 20.9) | 57.7% (52.3 to 62.8) | 3.64x (3.17 to 4.21) |
| Random (1,000 draws) | +1.3% (+0.8 to +2.3) | 49.7% (49.4 to 50.1) | 47.1% (45.9 to 48.3) | 24.5% (23.4 to 25.6) | 33.8% (33.4 to 34.3) | 3.45x (3.19 to 3.74) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +52.9 pp, 95% interval +38.9 to +67.8 | ahead, +17.9 pp, 95% interval +14.3 to +21.6 | ahead, +6.6 pp, 95% interval +4.1 to +9.1 | tie, -0.2 pp, 95% interval -1.8 to +1.4 | behind, -3.1 pp, 95% interval -5.5 to -0.9 | ahead, -0.55x, 95% interval -0.73 to -0.35 |
| Highest MV | ahead, +100.0 pp, 95% interval +89.4 to +115.5 | ahead, +54.7 pp, 95% interval +50.7 to +58.4 | ahead, +37.1 pp, 95% interval +34.1 to +39.7 | ahead, -7.8 pp, 95% interval -10.6 to -4.9 | tie, -2.2 pp, 95% interval -5.5 to +1.1 | ahead, -0.92x, 95% interval -1.17 to -0.68 |
| Youngest | behind, -40.0 pp, 95% interval -93.8 to -9.1 | behind, -11.8 pp, 95% interval -18.0 to -3.3 | behind, -11.6 pp, 95% interval -16.9 to -6.0 | tie, -4.1 pp, 95% interval -8.9 to +0.2 | ahead, +8.6 pp, 95% interval +3.0 to +13.9 | ahead, -0.55x, 95% interval -0.82 to -0.24 |
| Age curve | behind, -40.0 pp, 95% interval -103.3 to -2.3 | behind, -11.2 pp, 95% interval -19.5 to -2.2 | behind, -12.6 pp, 95% interval -18.7 to -6.1 | ahead, -5.6 pp, 95% interval -11.5 to -0.4 | ahead, +12.7 pp, 95% interval +7.0 to +18.3 | ahead, -0.51x, 95% interval -0.81 to -0.11 |
| Most minutes | ahead, +85.0 pp, 95% interval +66.7 to +104.1 | ahead, +41.9 pp, 95% interval +32.1 to +51.7 | ahead, +23.7 pp, 95% interval +18.9 to +29.0 | ahead, -8.4 pp, 95% interval -14.4 to -3.1 | behind, -14.4 pp, 95% interval -19.2 to -9.2 | ahead, -0.97x, 95% interval -1.30 to -0.70 |
| Random (1,000 draws) | ahead, +58.7 pp, 95% interval +47.8 to +75.6 | ahead, +22.1 pp, 95% interval +18.8 to +25.6 | ahead, +9.5 pp, 95% interval +7.0 to +12.1 | ahead, -18.4 pp, 95% interval -20.1 to -16.6 | ahead, +9.4 pp, 95% interval +7.3 to +11.5 | ahead, -0.78x, 95% interval -0.99 to -0.58 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +50.0% (+34.1 to +63.6) | 67.5% (64.2 to 71.0) | 56.1% (53.5 to 58.6) | 6.0% (4.4 to 7.8) | 43.3% (40.8 to 45.6) | 2.82x (2.57 to 3.07) |
| Actual signing | +0.0% (+0.0 to +6.7) | 50.6% (48.7 to 52.5) | n/a | 6.3% (5.3 to 7.1) | 46.4% (45.5 to 47.4) | 3.35x (3.19 to 3.47) |
| Highest MV | -46.7% (-50.0 to -43.7) | 14.8% (12.5 to 16.9) | 20.1% (18.3 to 21.9) | 13.8% (11.8 to 16.2) | 45.5% (43.7 to 47.5) | 3.84x (3.64 to 4.05) |
| Youngest | +86.7% (+50.0 to +133.3) | 75.2% (66.4 to 83.4) | 64.0% (57.4 to 69.7) | 10.1% (5.1 to 16.2) | 34.6% (28.2 to 40.9) | 3.40x (2.96 to 3.85) |
| Age curve | +77.8% (+50.0 to +150.0) | 73.4% (63.3 to 82.2) | 63.7% (56.9 to 70.2) | 11.6% (5.6 to 18.9) | 30.6% (23.9 to 37.0) | 3.33x (2.95 to 3.78) |
| Most minutes | -33.3% (-45.8 to -20.0) | 25.6% (18.8 to 33.5) | 31.9% (27.7 to 36.0) | 14.4% (8.8 to 20.9) | 57.7% (52.3 to 62.8) | 3.75x (3.33 to 4.29) |
| Random (1,000 draws) | -24.1% (-25.7 to -22.4) | 37.6% (37.0 to 38.2) | 38.5% (37.5 to 39.5) | 24.5% (23.4 to 25.6) | 33.8% (33.4 to 34.3) | 3.69x (3.41 to 3.98) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +50.0 pp, 95% interval +33.3 to +60.6 | ahead, +17.0 pp, 95% interval +13.5 to +20.6 | ahead, +6.1 pp, 95% interval +3.5 to +8.6 | tie, -0.2 pp, 95% interval -1.8 to +1.4 | behind, -3.1 pp, 95% interval -5.5 to -0.9 | ahead, -0.54x, 95% interval -0.71 to -0.34 |
| Highest MV | ahead, +96.7 pp, 95% interval +80.0 to +110.8 | ahead, +52.8 pp, 95% interval +48.6 to +56.7 | ahead, +36.0 pp, 95% interval +33.0 to +38.7 | ahead, -7.8 pp, 95% interval -10.6 to -4.9 | tie, -2.2 pp, 95% interval -5.5 to +1.1 | ahead, -1.02x, 95% interval -1.28 to -0.79 |
| Youngest | tie, -36.7 pp, 95% interval -69.7 to +0.0 | tie, -7.7 pp, 95% interval -14.5 to +0.7 | behind, -7.9 pp, 95% interval -13.2 to -2.0 | tie, -4.1 pp, 95% interval -8.9 to +0.2 | ahead, +8.6 pp, 95% interval +3.0 to +13.9 | ahead, -0.59x, 95% interval -0.86 to -0.30 |
| Age curve | tie, -27.8 pp, 95% interval -90.0 to +7.6 | tie, -5.9 pp, 95% interval -15.2 to +2.7 | behind, -7.6 pp, 95% interval -14.4 to -0.8 | ahead, -5.6 pp, 95% interval -11.5 to -0.4 | ahead, +12.7 pp, 95% interval +7.0 to +18.3 | ahead, -0.52x, 95% interval -0.85 to -0.18 |
| Most minutes | ahead, +83.3 pp, 95% interval +65.6 to +100.0 | ahead, +41.9 pp, 95% interval +33.0 to +50.3 | ahead, +24.3 pp, 95% interval +19.5 to +29.2 | ahead, -8.4 pp, 95% interval -14.4 to -3.1 | behind, -14.4 pp, 95% interval -19.2 to -9.2 | ahead, -0.93x, 95% interval -1.21 to -0.70 |
| Random (1,000 draws) | ahead, +74.1 pp, 95% interval +58.2 to +87.2 | ahead, +29.9 pp, 95% interval +26.6 to +33.4 | ahead, +17.6 pp, 95% interval +15.1 to +20.0 | ahead, -18.4 pp, 95% interval -20.1 to -16.6 | ahead, +9.4 pp, 95% interval +7.3 to +11.5 | ahead, -0.87x, 95% interval -1.07 to -0.68 |

#### Like for like with intervals (2,520 questions whose real signing was in the pool and not already the buyer's own player, so every strategy could pick him)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +60.0% (+50.0 to +73.0) | 71.9% (68.2 to 75.3) | 56.6% (53.6 to 59.3) | 6.1% (4.4 to 7.9) | 42.9% (40.4 to 45.3) | 2.71x (2.46 to 3.00) |
| Actual signing | +6.7% (+3.7 to +11.1) | 53.5% (51.5 to 55.5) | n/a | 6.7% (5.8 to 7.5) | 47.6% (46.6 to 48.6) | 3.30x (3.14 to 3.41) |
| Highest MV | -40.0% (-42.9 to -37.2) | 17.2% (14.9 to 19.8) | 19.5% (17.6 to 21.4) | 13.8% (11.7 to 16.0) | 45.5% (43.5 to 47.5) | 3.68x (3.44 to 3.90) |
| Youngest | +100.0% (+66.7 to +150.0) | 83.9% (74.4 to 90.5) | 68.7% (62.8 to 73.5) | 10.5% (5.2 to 16.9) | 34.6% (28.5 to 40.3) | 3.26x (2.81 to 3.66) |
| Age curve | +100.0% (+68.8 to +166.7) | 83.3% (74.0 to 92.1) | 69.6% (63.6 to 75.7) | 11.9% (6.0 to 20.0) | 30.5% (23.9 to 37.4) | 3.23x (2.79 to 3.63) |
| Most minutes | -25.0% (-33.3 to -14.3) | 29.4% (21.5 to 37.9) | 33.0% (28.4 to 37.6) | 14.5% (9.1 to 20.5) | 57.4% (52.2 to 62.4) | 3.73x (3.24 to 4.42) |
| Random (1,000 draws) | +1.1% (+0.7 to +2.4) | 49.8% (49.4 to 50.1) | 47.7% (46.4 to 48.9) | 24.8% (23.8 to 26.0) | 33.7% (33.3 to 34.2) | 3.54x (3.25 to 3.85) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +53.3 pp, 95% interval +39.6 to +66.3 | ahead, +18.4 pp, 95% interval +14.8 to +22.1 | ahead, +6.6 pp, 95% interval +3.6 to +9.3 | tie, -0.6 pp, 95% interval -2.2 to +1.2 | behind, -4.7 pp, 95% interval -7.1 to -2.2 | ahead, -0.59x, 95% interval -0.78 to -0.37 |
| Highest MV | ahead, +100.0 pp, 95% interval +89.0 to +110.0 | ahead, +54.8 pp, 95% interval +50.8 to +58.5 | ahead, +37.1 pp, 95% interval +34.4 to +39.7 | ahead, -7.7 pp, 95% interval -10.4 to -5.1 | tie, -2.6 pp, 95% interval -5.8 to +0.5 | ahead, -0.97x, 95% interval -1.19 to -0.72 |
| Youngest | behind, -40.0 pp, 95% interval -100.0 to -9.6 | behind, -11.9 pp, 95% interval -18.1 to -4.3 | behind, -12.1 pp, 95% interval -17.4 to -7.0 | ahead, -4.4 pp, 95% interval -9.4 to -0.1 | ahead, +8.2 pp, 95% interval +3.1 to +13.0 | ahead, -0.55x, 95% interval -0.81 to -0.22 |
| Age curve | behind, -40.0 pp, 95% interval -105.0 to -7.5 | behind, -11.3 pp, 95% interval -19.6 to -2.2 | behind, -13.0 pp, 95% interval -18.9 to -7.2 | ahead, -5.8 pp, 95% interval -11.9 to -0.6 | ahead, +12.4 pp, 95% interval +6.5 to +18.1 | ahead, -0.52x, 95% interval -0.89 to -0.14 |
| Most minutes | ahead, +85.0 pp, 95% interval +63.5 to +100.0 | ahead, +42.5 pp, 95% interval +31.0 to +51.5 | ahead, +23.6 pp, 95% interval +18.0 to +28.5 | ahead, -8.4 pp, 95% interval -14.2 to -2.7 | behind, -14.5 pp, 95% interval -19.5 to -10.1 | ahead, -1.01x, 95% interval -1.37 to -0.71 |
| Random (1,000 draws) | ahead, +58.9 pp, 95% interval +47.6 to +71.6 | ahead, +22.2 pp, 95% interval +18.6 to +25.4 | ahead, +8.9 pp, 95% interval +5.9 to +11.4 | ahead, -18.7 pp, 95% interval -20.5 to -16.9 | ahead, +9.1 pp, 95% interval +6.8 to +11.5 | ahead, -0.83x, 95% interval -1.05 to -0.63 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +50.0% (+33.3 to +62.3) | 67.5% (63.8 to 71.0) | 56.2% (53.4 to 59.0) | 6.1% (4.4 to 7.9) | 42.9% (40.4 to 45.3) | 2.87x (2.59 to 3.16) |
| Actual signing | +0.0% (-2.2 to +5.0) | 49.9% (48.0 to 51.9) | n/a | 6.7% (5.8 to 7.5) | 47.6% (46.6 to 48.6) | 3.41x (3.28 to 3.57) |
| Highest MV | -46.7% (-48.1 to -42.9) | 14.8% (12.8 to 17.1) | 20.3% (18.6 to 22.2) | 13.8% (11.7 to 16.0) | 45.5% (43.5 to 47.5) | 3.92x (3.71 to 4.19) |
| Youngest | +86.7% (+50.0 to +113.4) | 75.1% (65.7 to 82.5) | 64.3% (57.3 to 69.8) | 10.5% (5.2 to 16.9) | 34.6% (28.5 to 40.3) | 3.46x (3.04 to 3.93) |
| Age curve | +77.8% (+50.0 to +150.0) | 73.3% (63.5 to 82.7) | 64.0% (56.6 to 70.8) | 11.9% (6.0 to 20.0) | 30.5% (23.9 to 37.4) | 3.42x (3.01 to 3.89) |
| Most minutes | -33.3% (-45.8 to -20.0) | 25.1% (18.4 to 32.0) | 32.1% (27.9 to 36.6) | 14.5% (9.1 to 20.5) | 57.4% (52.2 to 62.4) | 3.84x (3.37 to 4.44) |
| Random (1,000 draws) | -24.4% (-26.2 to -23.0) | 37.4% (36.8 to 38.0) | 38.9% (38.0 to 40.0) | 24.8% (23.8 to 26.0) | 33.7% (33.3 to 34.2) | 3.79x (3.49 to 4.09) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +50.0 pp, 95% interval +33.3 to +60.5 | ahead, +17.6 pp, 95% interval +13.8 to +21.6 | ahead, +6.2 pp, 95% interval +3.4 to +9.0 | tie, -0.6 pp, 95% interval -2.2 to +1.2 | behind, -4.7 pp, 95% interval -7.1 to -2.2 | ahead, -0.54x, 95% interval -0.75 to -0.37 |
| Highest MV | ahead, +96.7 pp, 95% interval +80.0 to +106.7 | ahead, +52.7 pp, 95% interval +48.4 to +56.5 | ahead, +35.9 pp, 95% interval +33.0 to +38.5 | ahead, -7.7 pp, 95% interval -10.4 to -5.1 | tie, -2.6 pp, 95% interval -5.8 to +0.5 | ahead, -1.05x, 95% interval -1.31 to -0.85 |
| Youngest | tie, -36.7 pp, 95% interval -66.7 to +0.0 | tie, -7.5 pp, 95% interval -14.6 to +0.4 | behind, -8.1 pp, 95% interval -13.2 to -2.3 | ahead, -4.4 pp, 95% interval -9.4 to -0.1 | ahead, +8.2 pp, 95% interval +3.1 to +13.0 | ahead, -0.59x, 95% interval -0.89 to -0.32 |
| Age curve | tie, -27.8 pp, 95% interval -85.2 to +5.6 | tie, -5.8 pp, 95% interval -14.5 to +3.7 | behind, -7.7 pp, 95% interval -14.3 to -1.1 | ahead, -5.8 pp, 95% interval -11.9 to -0.6 | ahead, +12.4 pp, 95% interval +6.5 to +18.1 | ahead, -0.56x, 95% interval -0.93 to -0.22 |
| Most minutes | ahead, +83.3 pp, 95% interval +63.5 to +100.0 | ahead, +42.4 pp, 95% interval +32.3 to +50.4 | ahead, +24.1 pp, 95% interval +18.7 to +28.4 | ahead, -8.4 pp, 95% interval -14.2 to -2.7 | behind, -14.5 pp, 95% interval -19.5 to -10.1 | ahead, -0.97x, 95% interval -1.27 to -0.69 |
| Random (1,000 draws) | ahead, +74.4 pp, 95% interval +58.0 to +86.7 | ahead, +30.1 pp, 95% interval +26.3 to +33.4 | ahead, +17.3 pp, 95% interval +14.4 to +19.8 | ahead, -18.7 pp, 95% interval -20.5 to -16.9 | ahead, +9.1 pp, 95% interval +6.8 to +11.5 | ahead, -0.92x, 95% interval -1.14 to -0.73 |

## Squad fill

One question per club with 2 or more priced fee-paid signings dated 1 July to 31 August (the same set whatever the sign_one questions): slots are their positions, the budget their total proxied price. Every strategy works to that one shared budget: the agent solves the MILP; each baseline fills the slots in signing order, taking its rule's best candidate (Random: a uniform draw) among those whose price still leaves enough budget to fill the remaining slots with the cheapest players at their positions; no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. Intervals: club-windows share players (see Pick concentration), so the bootstrap resamples club-windows and (window, player) picks together, 1,000 resamples, seed 0; see Definitions. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### Pooled (2020 to 2023), 771 club-windows

Valued members only (members that left are dropped from growth and beat rate; regret only where no member left):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +116.3% (+91.9 to +148.6) | 74.5% (69.3 to 79.3) | 58.3% (50.7 to 66.6) | 16.1% (13.2 to 20.0) | 37.2% (34.1 to 40.6) | 5.55x (4.03 to 6.80) |
| Actual signing | +76.7% (+63.3 to +101.4) | 71.8% (67.5 to 75.0) | n/a | 2.7% (1.5 to 4.4) | 30.2% (27.7 to 34.4) | 6.28x (5.66 to 6.97) |
| Highest MV | -33.3% (-39.0 to -25.9) | 21.5% (17.3 to 26.6) | 11.1% (7.1 to 16.8) | 36.3% (32.3 to 41.2) | 34.8% (31.5 to 37.8) | 5.98x (4.54 to 7.78) |
| Youngest | +131.8% (+99.3 to +172.7) | 83.0% (77.4 to 87.6) | 63.0% (54.6 to 71.2) | 14.8% (9.9 to 20.7) | 31.6% (28.1 to 36.1) | 6.01x (4.62 to 7.21) |
| Age curve | +125.2% (+90.5 to +179.3) | 81.9% (75.3 to 87.3) | 61.1% (50.8 to 71.3) | 14.3% (8.0 to 21.2) | 29.0% (24.9 to 33.6) | 6.29x (4.83 to 7.36) |
| Most minutes | -19.2% (-28.7 to -10.9) | 28.3% (21.9 to 35.7) | 15.4% (10.4 to 21.2) | 18.2% (13.9 to 24.2) | 53.8% (49.0 to 58.1) | 6.98x (5.58 to 8.37) |
| Random (1,000 draws) | +9.5% (+8.2 to +11.8) | 49.7% (49.0 to 50.2) | 29.0% (25.6 to 32.7) | 26.1% (22.8 to 29.1) | 34.0% (33.3 to 35.2) | 6.44x (5.46 to 7.32) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +39.6 pp, 95% interval -13.5 to +92.2 | tie, +2.8 pp, 95% interval -6.3 to +12.3 | tie, +8.3 pp, 95% interval -3.0 to +21.3 | behind, +13.5 pp, 95% interval +8.8 to +20.0 | tie, +7.0 pp, 95% interval -0.3 to +12.8 | tie, -0.73x, 95% interval -2.48 to +0.96 |
| Highest MV | ahead, +149.7 pp, 95% interval +114.7 to +195.1 | ahead, +53.0 pp, 95% interval +42.1 to +59.8 | ahead, +47.2 pp, 95% interval +35.6 to +59.8 | ahead, -20.2 pp, 95% interval -27.1 to -13.0 | tie, +2.4 pp, 95% interval -2.6 to +9.3 | tie, -0.43x, 95% interval -3.20 to +1.95 |
| Youngest | tie, -15.5 pp, 95% interval -86.7 to +50.6 | tie, -8.5 pp, 95% interval -15.5 to +0.6 | tie, -4.7 pp, 95% interval -18.5 to +7.9 | tie, +1.3 pp, 95% interval -4.8 to +9.0 | tie, +5.6 pp, 95% interval -0.4 to +11.4 | tie, -0.46x, 95% interval -2.18 to +1.47 |
| Age curve | tie, -8.8 pp, 95% interval -78.7 to +49.4 | tie, -7.4 pp, 95% interval -16.5 to +4.0 | tie, -2.8 pp, 95% interval -17.6 to +11.3 | tie, +1.8 pp, 95% interval -6.4 to +11.1 | ahead, +8.2 pp, 95% interval +1.0 to +14.9 | tie, -0.74x, 95% interval -2.77 to +1.35 |
| Most minutes | ahead, +135.6 pp, 95% interval +100.2 to +186.4 | ahead, +46.2 pp, 95% interval +33.9 to +56.5 | ahead, +42.9 pp, 95% interval +30.3 to +56.7 | tie, -2.0 pp, 95% interval -9.1 to +5.6 | behind, -16.6 pp, 95% interval -21.8 to -9.9 | tie, -1.43x, 95% interval -3.44 to +0.50 |
| Random (1,000 draws) | ahead, +106.8 pp, 95% interval +82.2 to +137.8 | ahead, +24.9 pp, 95% interval +19.9 to +29.8 | ahead, +29.3 pp, 95% interval +23.0 to +36.0 | ahead, -10.0 pp, 95% interval -13.4 to -5.1 | ahead, +3.2 pp, 95% interval +0.3 to +5.9 | tie, -0.90x, 95% interval -2.03 to +0.00 |

Leavers counted as losses (a member that left is worth 0 at 24 months, never beats, creates minus its price):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +107.1% (+84.5 to +136.8) | 62.5% (57.2 to 67.1) | 56.0% (48.8 to 64.7) | 16.1% (13.2 to 20.0) | 37.2% (34.1 to 40.6) | 5.97x (5.01 to 7.07) |
| Actual signing | +72.8% (+57.6 to +99.7) | 69.8% (65.5 to 73.2) | n/a | 2.7% (1.5 to 4.4) | 30.2% (27.7 to 34.4) | 6.40x (5.85 to 7.13) |
| Highest MV | -40.3% (-45.4 to -33.7) | 14.1% (11.0 to 17.4) | 10.0% (6.5 to 15.3) | 36.3% (32.3 to 41.2) | 34.8% (31.5 to 37.8) | 7.61x (6.89 to 8.40) |
| Youngest | +110.5% (+81.8 to +164.0) | 70.8% (64.2 to 77.3) | 59.4% (50.7 to 68.3) | 14.8% (9.9 to 20.7) | 31.6% (28.1 to 36.1) | 7.01x (5.76 to 7.90) |
| Age curve | +109.5% (+80.0 to +154.6) | 69.9% (63.0 to 76.3) | 57.8% (47.8 to 67.9) | 14.3% (8.0 to 21.2) | 29.0% (24.9 to 33.6) | 7.17x (5.86 to 7.97) |
| Most minutes | -29.2% (-35.5 to -17.9) | 23.0% (17.6 to 29.3) | 13.4% (8.3 to 18.4) | 18.2% (13.9 to 24.2) | 53.8% (49.0 to 58.1) | 7.61x (6.37 to 8.51) |
| Random (1,000 draws) | -9.0% (-11.6 to -4.5) | 36.7% (35.2 to 38.3) | 24.4% (21.5 to 27.9) | 26.1% (22.8 to 29.1) | 34.0% (33.3 to 35.2) | 7.42x (6.40 to 8.25) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +34.3 pp, 95% interval -19.4 to +88.9 | tie, -7.3 pp, 95% interval -16.4 to +2.6 | tie, +6.0 pp, 95% interval -5.5 to +19.5 | behind, +13.5 pp, 95% interval +8.8 to +20.0 | tie, +7.0 pp, 95% interval -0.3 to +12.8 | tie, -0.43x, 95% interval -1.48 to +0.37 |
| Highest MV | ahead, +147.4 pp, 95% interval +112.0 to +194.0 | ahead, +48.4 pp, 95% interval +38.9 to +54.5 | ahead, +46.0 pp, 95% interval +34.3 to +58.9 | ahead, -20.2 pp, 95% interval -27.1 to -13.0 | tie, +2.4 pp, 95% interval -2.6 to +9.3 | ahead, -1.64x, 95% interval -2.56 to -0.81 |
| Youngest | tie, -3.4 pp, 95% interval -85.2 to +53.5 | tie, -8.3 pp, 95% interval -17.0 to +0.6 | tie, -3.4 pp, 95% interval -18.3 to +9.7 | tie, +1.3 pp, 95% interval -4.8 to +9.0 | tie, +5.6 pp, 95% interval -0.4 to +11.4 | tie, -1.04x, 95% interval -1.80 to +0.12 |
| Age curve | tie, -2.4 pp, 95% interval -68.5 to +52.6 | tie, -7.3 pp, 95% interval -17.6 to +3.3 | tie, -1.8 pp, 95% interval -17.2 to +13.2 | tie, +1.8 pp, 95% interval -6.4 to +11.1 | ahead, +8.2 pp, 95% interval +1.0 to +14.9 | ahead, -1.20x, 95% interval -1.92 to -0.02 |
| Most minutes | ahead, +136.3 pp, 95% interval +101.3 to +184.1 | ahead, +39.5 pp, 95% interval +28.8 to +47.7 | ahead, +42.7 pp, 95% interval +30.2 to +56.9 | tie, -2.0 pp, 95% interval -9.1 to +5.6 | behind, -16.6 pp, 95% interval -21.8 to -9.9 | ahead, -1.64x, 95% interval -2.39 to -0.59 |
| Random (1,000 draws) | ahead, +116.2 pp, 95% interval +92.7 to +144.3 | ahead, +25.8 pp, 95% interval +20.7 to +30.0 | ahead, +31.7 pp, 95% interval +25.5 to +38.8 | ahead, -10.0 pp, 95% interval -13.4 to -5.1 | ahead, +3.2 pp, 95% interval +0.3 to +5.9 | ahead, -1.45x, 95% interval -1.93 to -0.92 |

Club-windows where a strategy left a slot empty (no feasible candidate under the shared budget): Agent 0, Highest MV 0, Youngest 0, Age curve 5, Most minutes 0.

By window, valued members only (point estimates):

| As of | Club-windows | Agent growth | Actual growth | Youngest growth | Random growth | Agent beats actual | Agent regret | n | Actual regret | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 163 | +139.6% | +141.3% | +154.3% | +10.3% | 51.2% | 5.57x | 116 | 6.04x | 159 |
| 2019-07-01 | 209 | +112.1% | +91.3% | +293.6% | +13.1% | 54.4% | 3.60x | 137 | 4.07x | 190 |
| 2020-07-01 | 77 | +119.3% | +147.2% | +139.4% | +15.2% | 48.1% | 5.96x | 52 | 6.43x | 76 |
| 2021-07-01 | 178 | +95.9% | +93.1% | +98.1% | +9.8% | 54.5% | 4.45x | 117 | 5.25x | 175 |
| 2022-07-01 | 230 | +148.8% | +66.2% | +124.3% | +10.6% | 63.9% | 7.26x | 126 | 7.46x | 228 |
| 2023-07-01 | 286 | +101.6% | +73.1% | +166.7% | +8.2% | 59.0% | 5.18x | 142 | 6.37x | 236 |

Valued-members regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it); the leavers-as-losses table above has no such gap.

## Calibration

p_beat_pool is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months). Players who left the covered leagues have no label; their share is reported beside each table. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets), outcomes 24 months after each window's as_of.

### Agent picks, all windows (2018 to 2023), one row per window and player

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 15.4% | 17.1% | 35 |
| 0.2 to 0.4 | 32.0% | 37.1% | 116 |
| 0.4 to 0.6 | 52.6% | 52.6% | 397 |
| 0.6 to 0.8 | 69.0% | 70.9% | 1253 |
| 0.8 to 1.0 | 82.9% | 80.8% | 620 |

Left share of agent picks (no label, excluded above): 10.4% of 9,227 picks (every question).
Mean predicted p_left of those picks: 8.4%.

### Agent picks, every question (a player picked for several questions counts each time)

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 15.0% | 32.8% | 61 |
| 0.2 to 0.4 | 32.5% | 33.3% | 273 |
| 0.4 to 0.6 | 52.4% | 49.9% | 1058 |
| 0.6 to 0.8 | 69.6% | 73.4% | 3949 |
| 0.8 to 1.0 | 83.0% | 82.2% | 2922 |

### Whole pool, all windows

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 11.7% | 14.0% | 3866 |
| 0.2 to 0.4 | 30.8% | 32.9% | 3478 |
| 0.4 to 0.6 | 51.3% | 53.7% | 5298 |
| 0.6 to 0.8 | 67.9% | 67.6% | 6299 |
| 0.8 to 1.0 | 82.7% | 79.5% | 1656 |

### ECE by year group

ECE over 5 quantile bins of the prediction (count-weighted |mean predicted - observed|, `backend/models/fit.py` `reliability`). 2018 to 2020 are outside the years used to choose the beat label and to leave p_fit uncalibrated; 2021 to 2023 are inside them.

| Prediction | ECE 2018 to 2020 | n | ECE 2021 to 2023 | n |
|---|---:|---:|---:|---:|
| p_beat_pool, whole pool | 0.035 | 10,519 | 0.013 | 10,078 |
| p_beat_pool, agent picks | 0.035 | 1,062 | 0.025 | 1,359 |
| p_fit, whole cohort | 0.037 | 10,475 | 0.021 | 10,747 |
| p_left, whole pool | 0.030 | 11,629 | 0.075 | 12,012 |

Higher ECE in 2018 to 2020 than in 2021 to 2023 for: p_beat_pool, whole pool; p_beat_pool, agent picks; p_fit, whole cohort. Lower in 2018 to 2020 for: p_left, whole pool. The early bundles also train on fewer cohorts (3 to 5 against 6 to 8), so for the predictions that calibrate worse early, this split cannot tell a choice tuned to the later years from thinner training.

| As of | p_beat_pool, whole pool | p_beat_pool, agent picks | p_fit, whole cohort | p_left, whole pool |
|---|---:|---:|---:|---:|
| 2018-07-01 | 0.026 | 0.023 | 0.051 | 0.050 |
| 2019-07-01 | 0.034 | 0.036 | 0.049 | 0.022 |
| 2020-07-01 | 0.053 | 0.059 | 0.038 | 0.037 |
| 2021-07-01 | 0.023 | 0.051 | 0.029 | 0.048 |
| 2022-07-01 | 0.022 | 0.034 | 0.029 | 0.084 |
| 2023-07-01 | 0.031 | 0.072 | 0.019 | 0.194 |

### 80% interval coverage

| As of | Whole pool | n | Agent picks | n | Calibration cohort (out of fold) |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 79.1% | 3,573 | 74.3% | 1,212 | 80.0% |
| 2019-07-01 | 80.6% | 3,541 | 76.4% | 1,273 | 80.0% |
| 2020-07-01 | 81.5% | 3,410 | 78.9% | 1,117 | 80.0% |
| 2021-07-01 | 78.1% | 3,896 | 80.3% | 1,454 | 80.0% |
| 2022-07-01 | 81.9% | 3,147 | 79.1% | 1,591 | 79.9% |
| 2023-07-01 | 80.1% | 3,036 | 76.9% | 1,616 | 80.0% |
| Pooled | 80.2% | 20,603 | 77.7% | 8,263 |  |

The agent's picks are a selected subset (the solver favours high forecasts), so their coverage can differ from the pool's. The panel's coverage figure is the agent-picks one, every question counted, all windows; the whole-pool figure measures the intervals themselves.

## Definitions

- Growth: ln(value 24 months on / as-of value), less the median of the same quantity over every valued player in that window's pool; the median over picks is converted to a fraction, exp(x) - 1. Picks that left are excluded and counted in the left share.
- Beats position median: `beat_label`, growth above the median of the same sub_position in the window's pool (valued players). Real signings outside the pool are compared with the same median.
- Beats actual signing: share of questions, both players still valued, where the pick's growth is higher.
- Left covered leagues: no valuation in the 24-month window (as_of + 640 to 820 days).
- Minutes share: domestic league minutes in the season after as_of over 90 x league games of the club the player played most league minutes for; 0 if no covered league minutes. Agent picks did not move, so this is their minutes at their real club.
- Regret: (best value created in the valued affordable pool - the pick's value created) / budget, value created = 24-month value - proxied price; median over questions with a valued pick. Negative for an actual signing from outside the pool that beat everything in it.
- Random: 1,000 uniform draws per question from the affordable pool, seed 7. In the per-window and all-window Baselines tables each metric is computed per draw and averaged over all 1,000 draws, and the bracket after its growth is the 5th to 95th percentile across draws, not a confidence interval. In the Headline, subset and fee-paid tables the point and its bootstrap interval come from the same draws and the same statistic: rates pooled over all 1,000 draws, medians (growth, regret) the per-draw median averaged over the first 100 draws (all 1,000 would add about a minute per median figure), so the interval is the bootstrap of that same point.
- 95% intervals: cluster bootstrap, 1,000 resamples, numpy seed 0. Rows are not independent (one player answers many questions and sits in many portfolios, for the agent and for the baselines), and intervals that treat them as independent are too narrow, which manufactures ahead and behind verdicts. sign_one resamples connected groups of questions: questions are linked when they read the same (window, player) outcome, counting the agent's pick, the baseline's pick and the real signing for agent minus a baseline (a strategy's own interval: its pick and the real signing). squad_fill resamples club-windows (multiplicity c) and (window, player) picks (multiplicity m, shared by every strategy that picked the player) together: a club-window's weight is c times, for the agent's portfolio and the baseline's, max(0, 1 + the sum of (m - 1) over its members). A seeded null test in tests/backtest (portfolios sharing players at about the headline's reuse, no true difference) shows club-window clusters alone excluding zero in more than 30% of runs and this resample in at most 5%; it errs wide, so a squad_fill tie can hide a small real gap. Random has no fixed pick and uses the agent's resample; its medians, point and interval alike, use its first 100 draws.
- Ahead, behind, tie: ahead or behind only when the 95% interval of agent minus baseline excludes zero, else tie. For beats actual signing the agent is compared with 50%.
- Leavers counted as losses: growth -100% (ln value ratio minus infinity), never beats the position median, loses to a still-valued real signing, value created = minus the proxied price. Questions where both players left are dropped from the hit rate.
- Once per distinct pick: each question weighted 1 / (questions answered by the same strategy with the same player in the same window); valued basis.
- Age curve (baseline): from the affordable pool, the player with the highest age curve value, ties to the lower proxied price, then the lower player_id. The age curve value is the median realised 24-month log growth, ln(24-month value / as-of value), of players in the same position group (Goalkeeper, Defender, Midfield or Attack, Transfermarkt's grouping of sub_positions) and the same age in whole years at their cohort's as_of, over the window's training cohorts (`training_cohorts(con, as_of)`: cohorts dated 1 July two or more years earlier, with every 24-month value dated before the window's as_of). A cell needs 30 growth rows; a thinner cell takes the median over every position at that age, and a player with neither has no value and is skipped. Nothing from the evaluation window itself is read. Within a sign_one question every candidate shares the signing's position group, so the curve value depends on age alone and the pick is the cheapest player at the best-predicted age; the price tie-break keeps its spend, and so its value per budget euro, low by construction.
- Value created per budget euro: over solved questions, the sum of (24-month value - proxied price) over the sum of budgets. A pick that left is worth 0 at 24 months (value created = minus its price); no pick creates 0 and its budget still counts. Interval: the same linked-pick groups as every other sign_one interval here (one clustering across the report); a (window, buying club) cluster bootstrap is shown beside it for reference. It does not tie together questions from different clubs that share a pick, so it is narrower.
- Growth above the age curve: realised 24-month log growth of a valued pick minus its age curve value (as defined for the Age curve baseline, as of the window's as_of), averaged over valued picks with a curve value; picks that left are excluded. The real signing counts only when it was in the 900-minute pool (no age is recorded for the others), so agent minus actual signing is computed on the questions where both have a value (the table gives how many); agent minus a baseline uses each side's own valued picks. Same two intervals as value per budget euro.
- Pick reuse: per window, the agent's distinct picks and the most questions one player answers; overall, distinct (window, player) picks, distinct players, the most questions one (window, player) answers and the most one player answers across windows. Distinct picks by strategy: the same counts for the agent and each deterministic baseline over the headline's solved questions.
- Price: as-of market value x fee model prediction at as_of for the question's buying club: HistGradientBoosting median on log(fee/value) trained on fee-paid transfers before as_of (`backend/data/fee_model.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.

## Caveats

- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on 3,307 rows (2018), 3,527 rows (2019) (bundle cohort sizes).
- Two model choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so the reader can see whether those choices hold outside the years used to make them.
- The objective weights (lam 0.5, kappa 0) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not. They were tuned on the same question set as this report (2,716 tune questions), with fee-model prices, and are kept fixed here.
- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.
- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it (see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like.
- The agent repeats players: one strong, cheap player can be the pick for many questions at his position (see Pick concentration); Youngest reuses more than the agent (12.7 questions per pick against 3.4). The effective sample is the number of distinct picks, not the number of questions; the intervals resample a reused player as one block, for both sides of each comparison, and the "once per distinct pick" table reweights them. Reliability tables show distinct picks.
- Left share of the pool is not steady across windows and ends higher than it starts (2018 10.4%, 2019 11.6%, 2020 6.2%, 2021 5.9%, 2022 18.7%, 2023 24.1%; pool players with no valuation in as_of + 640 to 820 days). Part of the change may be the snapshot updating values less often in recent years rather than players leaving the covered leagues; the cause is not verified. The leavers-as-losses tables show how much the headline depends on it.
- squad_fill baselines fill slots greedily in signing order under the shared budget; the agent optimises all slots jointly. Both face the same total budget, so the comparison is fair on money, but a jointly optimised baseline could do better than its greedy fill.
- Value is Transfermarkt's crowd estimate, so the target is partly circular; minutes share and paid fees are the outside checks.
- The price proxy breaks for release clauses, contracts near expiry and loan fees (a fee-paid loan counts as a signing).
- Agent picks are counterfactual: their minutes and value are at the club they really played for, not at the buying club.
- Movers questions add back loans made permanent, but still drop a player bought and moved on in the same summer and buyers with no league games in the new season by 15 October. They also drop buyers outside the covered leagues at as_of, which includes newly promoted clubs. The fee-paid table above keeps the old set.
- The movers question set is selected partly on the real signing's own outcome: appearance-detected questions exist only because he played a league game for the buyer by 15 October. That favours the Actual signing on minutes share and left share (and so on agent minus actual and hit rate); agent and baseline picks carry no such condition. Compare the "Detected by" subset rows.

## Sources

- Data: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Tables read: transfers (questions, fee sample), player_valuations (as-of value, 24-month value), appearances and games (pool features, as-of club and league, next-season minutes), players (position, age, foot).
- Models: `backend/models/score.py` `train_models(con, as_of)` per window, cached in state/models/bundles/.
- Solver: `backend/solver/milp.py` `solve`, PuLP with HiGHS.
- Full figures per question and club-window: reports/backtest.json.
