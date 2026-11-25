# Walk-forward backtest

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Windows as of 1 July 2018 to 2023; questions are real fee-paid signings dated 1 July to 31 August; outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). Generated 2026-11-25 by `uv run tda backtest`; window compute time 29.8 minutes in total.

Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee/value ratio fitted on fees before as_of). Baselines choose from the same affordable pool. Models are retrained per window on outcomes dated before its as_of. Definitions are at the end.

## What the agent is and is not better at (2020 to 2023)

Read from the 95% intervals below (bootstrap that resamples a reused player as one block on both sides of each comparison, 1,000 resamples, seed 0). A difference counts as a lead only when its interval excludes zero; otherwise it is a tie. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2020 to 2023; outcomes 24 months later.

- Against the clubs' real signings the agent leads them on median growth: +125.0% against +65.0% (+60.0 pp, 95% interval +32.2 to +106.7). Counting picks that left as losses it leads them: +100.0% against +60.0% (+40.0 pp, 95% interval +11.1 to +86.2).
- Question by question the margin is thin. The agent's pick grew more than the real signing in 59.0% (55.4 to 62.5) of questions where both were still valued (more often than not), and in 54.7% (50.3 to 58.7) when a pick that left counts as a loss (more often than not). Its picks leave the covered leagues more often than the real signings (9.7% against 3.1%; +6.6 pp, 95% interval +3.1 to +10.8).
- Against the one-line rule "sign the youngest affordable player" the agent is statistically tied on growth, beat rate and hit rate, with leavers excluded and with leavers as losses. Leavers excluded: tie on median growth (+25.0 pp, 95% interval -26.7 to +75.8); share beating the position median (+1.9 pp, 95% interval -5.8 to +11.9); share beating the actual signing (+2.4 pp, 95% interval -3.4 to +9.8); ahead on none; behind on none. Leavers as losses: tie on median growth (+22.2 pp, 95% interval -12.7 to +64.5); share beating the position median (+5.9 pp, 95% interval -2.3 to +15.6); share beating the actual signing (+5.0 pp, 95% interval -1.3 to +11.6); ahead on none; behind on none.
- Counted once per distinct pick, Youngest's median growth is +90.5% against the agent's +86.7% (agent minus Youngest -3.8 pp, 95% interval -28.0 to +22.2, tie).
- Where the intervals support a real edge over Youngest: none. Ties: share leaving the covered leagues (-5.0 pp, 95% interval -12.5 to +1.5); minutes share (+2.9 pp, 95% interval -3.7 to +9.8); median regret (-0.51x, 95% interval -1.09 to +0.04). Behind: none. Regret with leavers as losses: ahead (-0.67x, 95% interval -1.20 to -0.16). Weighted once per distinct pick: ahead on share leaving the covered leagues (-12.3 pp, 95% interval -17.6 to -7.8); minutes share (+11.3 pp, 95% interval +7.2 to +15.3); tie on none; behind on median regret (+0.49x, 95% interval +0.10 to +0.93).
- Against the other baselines: Highest MV: ahead on growth, beat rate and hit rate in both views; Most minutes: ahead on growth, beat rate and hit rate in both views; Random (1,000 draws): ahead on growth, beat rate and hit rate in both views.
- squad_fill (769 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: the agent is ahead of the clubs' actual squads (+113.5 pp, 95% interval +47.4 to +193.0) and tied with Youngest (+62.7 pp, 95% interval -7.4 to +128.5). Agent squads lose a larger share of members than the actual squads (13.0% against 2.7%; +10.3 pp, 95% interval +5.0 to +16.8) and about the same share of members as Youngest, a tie (13.0% against 10.9%; +2.0 pp, 95% interval -5.2 to +9.5).
- squad_fill against Youngest, valued members: +64.4 pp, 95% interval -6.3 to +135.9 (tie). The interval resamples players shared across club-windows (one agent pick sits in up to 78 portfolios). By window, the agent's median squad growth is above Youngest's in 4 of 4 headline windows; too few windows to test, so this is not evidence of a lead.
- The agent reuses players: 3,346 questions are answered by 589 distinct (window, player) picks; the top 10% of picks (58) answer 37.7% of questions, one player up to 63. Youngest reuses more than the agent (12.6 questions per pick against 5.7). Every interval resamples a reused player as one block, on both sides of a comparison, so this reuse widens the intervals instead of counting as independent evidence.

## Headline (2020 to 2023)

The objective weights (lam 0.5, kappa 0.5) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not.

sign_one, 3,346 questions pooled over the windows as of 1 July 2020 to 2023, 574 resampled groups for the agent (questions linked by a shared agent pick or real signing); agent minus Actual signing 574, Highest MV 505, Youngest 192, Most minutes 190 groups. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Each cell: point estimate, then its 95% interval in brackets (percent, or multiples of the budget for regret).

### Valued picks (picks that left are excluded and counted in the left share)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +125.0% (+100.0 to +166.7) | 85.7% (82.1 to 88.9) | 59.0% (55.4 to 62.5) | 9.7% (6.1 to 14.0) | 35.1% (31.1 to 39.1) | 2.99x (2.54 to 3.50) |
| Actual signing | +65.0% (+57.9 to +66.7) | 71.2% (69.7 to 72.8) | n/a | 3.1% (2.6 to 3.7) | 29.0% (28.0 to 30.0) | 3.53x (3.40 to 3.67) |
| Highest MV | -33.3% (-33.3 to -25.9) | 25.9% (22.8 to 29.0) | 16.6% (14.8 to 18.4) | 29.9% (26.6 to 33.4) | 37.5% (35.4 to 39.6) | 4.40x (4.16 to 4.78) |
| Youngest | +100.0% (+66.7 to +166.7) | 83.8% (74.3 to 91.3) | 56.6% (50.3 to 62.8) | 14.7% (7.5 to 24.0) | 32.2% (25.6 to 38.6) | 3.50x (2.95 to 3.92) |
| Most minutes | -20.0% (-33.3 to -6.7) | 32.3% (24.2 to 41.7) | 23.5% (19.0 to 28.4) | 16.9% (11.8 to 24.3) | 50.7% (44.2 to 57.3) | 4.40x (3.67 to 5.09) |
| Random (1,000 draws) | +7.3% (+5.5 to +9.3) | 53.3% (52.5 to 54.1) | 36.8% (35.1 to 38.2) | 31.6% (29.6 to 33.7) | 31.0% (30.2 to 31.7) | 4.07x (3.69 to 4.44) |

Valued picks per strategy: Agent 3,021, Actual signing 3,241, Highest MV 2,344, Youngest 2,854, Most minutes 2,781, Random (1,000 draws) 2,290 of 3,346. Random: the bracket on its point estimate is the bootstrap interval, not the spread across draws (that spread, 5th to 95th percentile of the per-draw median growth, is +3.1% to +11.1%).

### Leavers counted as losses

A pick that left the covered leagues counts as growth -100%, never beats the position median, loses to a still-valued real signing, and creates minus its price in value (regret on that basis). Questions where both players left are dropped from the hit rate.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +100.0% (+77.8 to +140.0) | 77.3% (72.5 to 81.9) | 54.7% (50.3 to 58.7) | 9.7% (6.1 to 14.0) | 35.1% (31.1 to 39.1) | 3.00x (2.55 to 3.60) |
| Actual signing | +60.0% (+50.0 to +65.9) | 68.9% (67.4 to 70.5) | n/a | 3.1% (2.6 to 3.7) | 29.0% (28.0 to 30.0) | 3.60x (3.50 to 3.75) |
| Highest MV | -50.0% (-55.0 to -46.7) | 18.1% (15.9 to 20.4) | 12.9% (11.5 to 14.4) | 29.9% (26.6 to 33.4) | 37.5% (35.4 to 39.6) | 4.81x (4.54 to 5.00) |
| Youngest | +77.8% (+50.0 to +125.0) | 71.5% (61.1 to 80.9) | 49.7% (42.7 to 56.9) | 14.7% (7.5 to 24.0) | 32.2% (25.6 to 38.6) | 3.67x (3.14 to 4.21) |
| Most minutes | -33.3% (-45.8 to -16.7) | 26.9% (20.1 to 35.0) | 21.5% (17.9 to 25.5) | 16.9% (11.8 to 24.3) | 50.7% (44.2 to 57.3) | 4.40x (3.83 to 4.92) |
| Random (1,000 draws) | -30.9% (-33.5 to -26.8) | 36.4% (35.3 to 37.6) | 26.7% (25.1 to 27.9) | 31.6% (29.6 to 33.7) | 31.0% (30.2 to 31.7) | 4.29x (3.87 to 4.71) |

### Once per distinct pick

Valued basis; each question weighted 1 / (questions the same strategy answered with the same player in the same window), so every distinct pick counts once. Random has no fixed picks and is left out.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +86.7% (+75.0 to +100.0) | 81.5% (78.3 to 84.7) | 50.8% (47.6 to 54.0) | 9.2% (6.9 to 11.6) | 40.0% (37.6 to 42.6) | 2.07x (1.88 to 2.33) |
| Actual signing | +64.6% (+57.7 to +66.7) | 71.1% (69.7 to 72.8) | n/a | 3.2% (2.6 to 3.8) | 28.9% (27.9 to 29.9) | 3.50x (3.40 to 3.67) |
| Highest MV | -30.4% (-33.3 to -25.9) | 28.8% (26.2 to 31.4) | 15.8% (14.1 to 17.7) | 23.2% (21.0 to 25.5) | 38.9% (37.3 to 40.6) | 3.57x (3.36 to 3.80) |
| Youngest | +90.5% (+71.5 to +110.5) | 78.8% (73.4 to 84.2) | 47.4% (42.7 to 52.4) | 21.5% (16.6 to 26.4) | 28.7% (25.4 to 32.1) | 1.58x (1.17 to 1.95) |
| Most minutes | -11.1% (-20.0 to +0.0) | 42.6% (36.8 to 48.5) | 25.5% (21.7 to 29.1) | 22.5% (18.5 to 27.1) | 49.5% (46.0 to 52.9) | 2.62x (2.30 to 3.02) |

### Agent minus each baseline, valued picks

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +60.0 pp, 95% interval +32.2 to +106.7 | ahead, +14.5 pp, 95% interval +10.0 to +18.6 | ahead, +9.0 pp, 95% interval +5.4 to +12.5 | behind, +6.6 pp, 95% interval +3.1 to +10.8 | ahead, +6.1 pp, 95% interval +2.1 to +10.5 | ahead, -0.55x, 95% interval -0.96 to -0.17 |
| Highest MV | ahead, +158.3 pp, 95% interval +130.1 to +200.0 | ahead, +59.8 pp, 95% interval +55.0 to +64.4 | ahead, +42.5 pp, 95% interval +38.4 to +46.5 | ahead, -20.2 pp, 95% interval -24.8 to -15.7 | tie, -2.4 pp, 95% interval -6.7 to +2.2 | ahead, -1.41x, 95% interval -1.90 to -1.04 |
| Youngest | tie, +25.0 pp, 95% interval -26.7 to +75.8 | tie, +1.9 pp, 95% interval -5.8 to +11.9 | tie, +2.4 pp, 95% interval -3.4 to +9.8 | tie, -5.0 pp, 95% interval -12.5 to +1.5 | tie, +2.9 pp, 95% interval -3.7 to +9.8 | tie, -0.51x, 95% interval -1.09 to +0.04 |
| Most minutes | ahead, +145.0 pp, 95% interval +116.7 to +191.7 | ahead, +53.3 pp, 95% interval +44.4 to +61.5 | ahead, +35.6 pp, 95% interval +30.1 to +40.6 | tie, -7.2 pp, 95% interval -14.1 to +0.5 | behind, -15.7 pp, 95% interval -21.2 to -10.2 | ahead, -1.41x, 95% interval -2.01 to -0.88 |
| Random (1,000 draws) | ahead, +117.7 pp, 95% interval +91.6 to +160.3 | ahead, +32.4 pp, 95% interval +28.8 to +35.7 | ahead, +22.2 pp, 95% interval +19.0 to +25.4 | ahead, -21.9 pp, 95% interval -24.9 to -18.4 | ahead, +4.1 pp, 95% interval +0.4 to +8.0 | ahead, -1.08x, 95% interval -1.48 to -0.71 |

### Agent minus each baseline, leavers counted as losses

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +40.0 pp, 95% interval +11.1 to +86.2 | ahead, +8.4 pp, 95% interval +2.6 to +14.1 | ahead, +4.7 pp, 95% interval +0.3 to +8.7 | behind, +6.6 pp, 95% interval +3.1 to +10.8 | ahead, +6.1 pp, 95% interval +2.1 to +10.5 | ahead, -0.60x, 95% interval -0.98 to -0.25 |
| Highest MV | ahead, +150.0 pp, 95% interval +126.6 to +188.1 | ahead, +59.2 pp, 95% interval +53.8 to +64.1 | ahead, +41.8 pp, 95% interval +37.6 to +45.7 | ahead, -20.2 pp, 95% interval -24.8 to -15.7 | tie, -2.4 pp, 95% interval -6.7 to +2.2 | ahead, -1.81x, 95% interval -2.15 to -1.43 |
| Youngest | tie, +22.2 pp, 95% interval -12.7 to +64.5 | tie, +5.9 pp, 95% interval -2.3 to +15.6 | tie, +5.0 pp, 95% interval -1.3 to +11.6 | tie, -5.0 pp, 95% interval -12.5 to +1.5 | tie, +2.9 pp, 95% interval -3.7 to +9.8 | ahead, -0.67x, 95% interval -1.20 to -0.16 |
| Most minutes | ahead, +133.3 pp, 95% interval +102.8 to +165.0 | ahead, +50.5 pp, 95% interval +41.9 to +58.2 | ahead, +33.1 pp, 95% interval +28.1 to +37.4 | tie, -7.2 pp, 95% interval -14.1 to +0.5 | behind, -15.7 pp, 95% interval -21.2 to -10.2 | ahead, -1.40x, 95% interval -1.74 to -0.97 |
| Random (1,000 draws) | ahead, +130.9 pp, 95% interval +106.9 to +170.7 | ahead, +40.9 pp, 95% interval +36.2 to +45.4 | ahead, +28.0 pp, 95% interval +24.5 to +31.5 | ahead, -21.9 pp, 95% interval -24.9 to -18.4 | ahead, +4.1 pp, 95% interval +0.4 to +8.0 | ahead, -1.29x, 95% interval -1.65 to -0.91 |

### Agent minus each baseline, once per distinct pick

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +22.1 pp, 95% interval +7.7 to +42.4 | ahead, +10.4 pp, 95% interval +6.6 to +14.2 | tie, +0.8 pp, 95% interval -2.4 to +4.0 | behind, +6.0 pp, 95% interval +3.6 to +8.6 | ahead, +11.1 pp, 95% interval +8.4 to +13.9 | ahead, -1.43x, 95% interval -1.83 to -1.13 |
| Highest MV | ahead, +117.1 pp, 95% interval +102.8 to +133.3 | ahead, +52.7 pp, 95% interval +48.2 to +56.8 | ahead, +35.0 pp, 95% interval +31.3 to +38.8 | ahead, -14.0 pp, 95% interval -17.2 to -11.0 | tie, +1.1 pp, 95% interval -1.8 to +3.8 | ahead, -1.50x, 95% interval -1.85 to -1.19 |
| Youngest | tie, -3.8 pp, 95% interval -28.0 to +22.2 | tie, +2.6 pp, 95% interval -2.7 to +8.9 | tie, +3.4 pp, 95% interval -1.5 to +8.8 | ahead, -12.3 pp, 95% interval -17.6 to -7.8 | ahead, +11.3 pp, 95% interval +7.2 to +15.3 | behind, +0.49x, 95% interval +0.10 to +0.93 |
| Most minutes | ahead, +97.8 pp, 95% interval +80.0 to +117.9 | ahead, +38.8 pp, 95% interval +33.0 to +44.8 | ahead, +25.3 pp, 95% interval +20.7 to +29.9 | ahead, -13.3 pp, 95% interval -17.5 to -9.1 | behind, -9.5 pp, 95% interval -13.3 to -5.8 | ahead, -0.56x, 95% interval -0.98 to -0.17 |

### Agent against each baseline, pooled and by window

- Pooled 2020 to 2023, median growth, valued picks: ahead of Actual signing (+60.0 pp, 95% interval +32.2 to +106.7); Highest MV (+158.3 pp, 95% interval +130.1 to +200.0); Most minutes (+145.0 pp, 95% interval +116.7 to +191.7); Random (1,000 draws) (+117.7 pp, 95% interval +91.6 to +160.3), tie with Youngest (+25.0 pp, 95% interval -26.7 to +75.8).
- Pooled 2020 to 2023, median growth, leavers as losses: ahead of Actual signing (+40.0 pp, 95% interval +11.1 to +86.2); Highest MV (+150.0 pp, 95% interval +126.6 to +188.1); Most minutes (+133.3 pp, 95% interval +102.8 to +165.0); Random (1,000 draws) (+130.9 pp, 95% interval +106.9 to +170.7), tie with Youngest (+22.2 pp, 95% interval -12.7 to +64.5).
- Pooled 2020 to 2023, share beating the position median, valued picks: ahead of Actual signing (+14.5 pp, 95% interval +10.0 to +18.6); Highest MV (+59.8 pp, 95% interval +55.0 to +64.4); Most minutes (+53.3 pp, 95% interval +44.4 to +61.5); Random (1,000 draws) (+32.4 pp, 95% interval +28.8 to +35.7), tie with Youngest (+1.9 pp, 95% interval -5.8 to +11.9).
- Pooled 2020 to 2023, share beating the position median, leavers as losses: ahead of Actual signing (+8.4 pp, 95% interval +2.6 to +14.1); Highest MV (+59.2 pp, 95% interval +53.8 to +64.1); Most minutes (+50.5 pp, 95% interval +41.9 to +58.2); Random (1,000 draws) (+40.9 pp, 95% interval +36.2 to +45.4), tie with Youngest (+5.9 pp, 95% interval -2.3 to +15.6).
- Pooled 2020 to 2023, share beating the actual signing, valued picks: ahead of a coin flip (50%) (+9.0 pp, 95% interval +5.4 to +12.5); Highest MV (+42.5 pp, 95% interval +38.4 to +46.5); Most minutes (+35.6 pp, 95% interval +30.1 to +40.6); Random (1,000 draws) (+22.2 pp, 95% interval +19.0 to +25.4), tie with Youngest (+2.4 pp, 95% interval -3.4 to +9.8).
- Pooled 2020 to 2023, share beating the actual signing, leavers as losses: ahead of a coin flip (50%) (+4.7 pp, 95% interval +0.3 to +8.7); Highest MV (+41.8 pp, 95% interval +37.6 to +45.7); Most minutes (+33.1 pp, 95% interval +28.1 to +37.4); Random (1,000 draws) (+28.0 pp, 95% interval +24.5 to +31.5), tie with Youngest (+5.0 pp, 95% interval -1.3 to +11.6).

Agent minus baseline by window, median growth, valued picks:

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, -8.3 pp, 95% interval -69.3 to +207.4 | ahead, +148.8 pp, 95% interval +93.6 to +370.4 | tie, +8.9 pp, 95% interval -222.3 to +167.8 | ahead, +88.9 pp, 95% interval +37.0 to +311.1 | ahead, +96.8 pp, 95% interval +46.4 to +317.4 |
| 2021-07-01 | tie, +18.1 pp, 95% interval -37.5 to +60.8 | ahead, +115.0 pp, 95% interval +75.0 to +156.8 | tie, +37.5 pp, 95% interval -20.0 to +75.0 | ahead, +112.5 pp, 95% interval +75.0 to +150.0 | ahead, +83.1 pp, 95% interval +43.5 to +120.3 |
| 2022-07-01 | ahead, +87.6 pp, 95% interval +21.3 to +133.3 | ahead, +173.3 pp, 95% interval +111.1 to +205.7 | tie, -10.0 pp, 95% interval -163.1 to +61.5 | ahead, +156.7 pp, 95% interval +85.7 to +205.7 | ahead, +132.5 pp, 95% interval +70.3 to +162.5 |
| 2023-07-01 | ahead, +106.7 pp, 95% interval +38.1 to +203.2 | ahead, +200.0 pp, 95% interval +133.3 to +288.9 | tie, +0.0 pp, 95% interval -53.3 to +166.8 | ahead, +200.0 pp, 95% interval +123.8 to +288.9 | ahead, +162.7 pp, 95% interval +94.1 to +252.6 |

Agent minus baseline by window, share beating the position median, valued picks:

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, +2.8 pp, 95% interval -9.4 to +13.8 | ahead, +48.9 pp, 95% interval +36.2 to +59.8 | tie, +10.4 pp, 95% interval -7.6 to +27.4 | tie, +17.4 pp, 95% interval -0.0 to +33.4 | ahead, +24.8 pp, 95% interval +13.9 to +34.5 |
| 2021-07-01 | tie, -0.6 pp, 95% interval -11.3 to +9.2 | ahead, +47.6 pp, 95% interval +37.6 to +57.3 | behind, -10.8 pp, 95% interval -19.1 to -0.4 | ahead, +42.1 pp, 95% interval +19.9 to +61.0 | ahead, +22.1 pp, 95% interval +12.4 to +31.1 |
| 2022-07-01 | ahead, +20.2 pp, 95% interval +13.0 to +26.3 | ahead, +67.2 pp, 95% interval +58.7 to +74.2 | tie, -5.1 pp, 95% interval -8.5 to +1.3 | ahead, +62.1 pp, 95% interval +45.1 to +73.9 | ahead, +34.7 pp, 95% interval +28.1 to +39.6 |
| 2023-07-01 | ahead, +23.5 pp, 95% interval +16.7 to +29.3 | ahead, +65.4 pp, 95% interval +56.9 to +73.7 | tie, +13.3 pp, 95% interval -5.4 to +37.9 | ahead, +64.3 pp, 95% interval +51.5 to +75.7 | ahead, +40.3 pp, 95% interval +35.5 to +44.1 |

Agent minus baseline by window, share beating the actual signing, valued picks (the Actual signing column is the agent's hit rate minus 50%):

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, +0.2 pp, 95% interval -9.0 to +8.7 | ahead, +38.2 pp, 95% interval +29.6 to +47.2 | tie, -0.8 pp, 95% interval -12.0 to +9.3 | ahead, +19.0 pp, 95% interval +9.9 to +27.1 | ahead, +17.5 pp, 95% interval +9.8 to +24.5 |
| 2021-07-01 | tie, -1.2 pp, 95% interval -9.1 to +6.5 | ahead, +34.6 pp, 95% interval +28.0 to +41.7 | tie, +3.0 pp, 95% interval -5.7 to +10.5 | ahead, +31.0 pp, 95% interval +22.5 to +38.1 | ahead, +16.6 pp, 95% interval +9.8 to +23.1 |
| 2022-07-01 | ahead, +12.5 pp, 95% interval +6.3 to +17.6 | ahead, +44.1 pp, 95% interval +37.3 to +50.1 | tie, -6.0 pp, 95% interval -12.1 to +3.3 | ahead, +35.3 pp, 95% interval +21.8 to +46.3 | ahead, +22.3 pp, 95% interval +16.9 to +26.9 |
| 2023-07-01 | ahead, +16.3 pp, 95% interval +9.3 to +22.7 | ahead, +47.5 pp, 95% interval +39.7 to +55.5 | tie, +9.0 pp, 95% interval -5.4 to +27.1 | ahead, +43.9 pp, 95% interval +35.5 to +50.8 | ahead, +26.4 pp, 95% interval +20.3 to +32.1 |

### Pick concentration

Distinct picks are (window, player) pairs. Top 10% share: the share of questions answered by the most reused tenth of a strategy's distinct picks. Pooled 2020 to 2023. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| Strategy | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 3,346 | 589 | 5.7 | 37.7% | 63 |
| Actual signing | 3,346 | 3,317 | 1.0 | 10.8% | 2 |
| Highest MV | 3,346 | 1,494 | 2.2 | 30.9% | 18 |
| Youngest | 3,346 | 265 | 12.6 | 51.8% | 157 |
| Most minutes | 3,346 | 351 | 9.5 | 44.2% | 121 |

Agent picks by window:

| As of | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 698 | 145 | 4.8 | 38.4% | 34 |
| 2019-07-01 | 830 | 176 | 4.7 | 32.3% | 30 |
| 2020-07-01 | 341 | 102 | 3.3 | 33.7% | 18 |
| 2021-07-01 | 767 | 161 | 4.8 | 34.0% | 27 |
| 2022-07-01 | 1,014 | 167 | 6.1 | 34.7% | 32 |
| 2023-07-01 | 1,224 | 159 | 7.7 | 36.1% | 63 |

squad_fill, pooled 2020 to 2023: slots filled per strategy, distinct (window, player) picks, and the most club-windows one player sits in. Shared players tie portfolios together, which is why the squad_fill intervals resample players as well as club-windows.

| Strategy | Slots | Distinct picks | Slots per pick | Top 10% share of slots | Most club-windows for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 2,677 | 468 | 5.7 | 44.0% | 78 |
| Actual signing | 2,677 | 2,659 | 1.0 | 10.6% | 2 |
| Highest MV | 2,677 | 1,102 | 2.4 | 49.9% | 85 |
| Youngest | 2,677 | 290 | 9.2 | 50.5% | 112 |
| Most minutes | 2,677 | 392 | 6.8 | 40.3% | 70 |

### Coverage

80% interval coverage, whole pool, pooled: 78.8% (target 80%); on the agent's picks: 78.3%.

## Windows

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); training sizes from the window's model bundle (`train_models(con, as_of)`).

| As of | Signings | Priced | Solved | Empty pool | Distinct agent picks | Buyer in covered league | Signing in 900-min pool | Pool | Pool left | Signing valued over 365 days before | Train rows | Calibration rows | Runtime |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 773 | 708 | 698 | 10 | 145 | 65.1% | 40.3% | 3,987 | 10.4% | 1.7% | 9,543 | 3,129 | 421s |
| 2019-07-01 | 905 | 837 | 830 | 7 | 176 | 60.6% | 41.2% | 4,006 | 11.6% | 1.2% | 13,070 | 3,435 | 306s |
| 2020-07-01 | 376 | 343 | 341 | 2 | 102 | 58.0% | 29.4% | 3,636 | 6.2% | 2.3% | 16,735 | 3,345 | 65s |
| 2021-07-01 | 812 | 780 | 767 | 13 | 161 | 63.6% | 40.3% | 4,141 | 5.9% | 0.6% | 20,308 | 3,454 | 237s |
| 2022-07-01 | 1,079 | 1,029 | 1,014 | 15 | 167 | 58.3% | 40.2% | 3,872 | 18.7% | 0.2% | 23,849 | 3,338 | 317s |
| 2023-07-01 | 1,273 | 1,234 | 1,224 | 10 | 159 | 56.2% | 38.0% | 3,999 | 24.1% | 0.6% | 27,259 | 3,775 | 444s |

Signings: fee-paid, 1 July to 31 August, with a known sub_position. Priced: the player has a valuation before as_of. Empty pool: no candidate at that position within budget. Pool left: pool players with no valuation 24 months on. Signing valued over 365 days before: the real signing's latest valuation is older than the pool's recency limit; it is still priced from it.

## Baselines

Agent against five baselines, sign_one, per window. Each figure: questions solved in that window, outcomes 24 months after its as_of. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### As of 2018-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +226.5% | 89.5% | 61.4% | 5.9% | 45.1% | 2.24x | 657 |
| Actual signing | +94.9% | 79.0% | n/a | 0.9% | 32.0% | 2.88x | 692 |
| Highest MV | -34.6% | 24.5% | 12.5% | 21.8% | 41.1% | 4.21x | 546 |
| Youngest | +114.3% | 94.1% | 52.7% | 17.0% | 26.0% | 3.59x | 579 |
| Most minutes | +14.3% | 54.9% | 33.6% | 20.6% | 50.1% | 3.92x | 554 |
| Random (1,000 draws) | +6.1% (+0.0% to +13.1%) | 53.2% | 29.8% | 25.5% | 32.5% | 3.81x | 520 |

### As of 2019-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +172.7% | 82.6% | 55.9% | 9.8% | 42.0% | 2.48x | 749 |
| Actual signing | +85.6% | 77.2% | n/a | 5.3% | 30.9% | 2.60x | 786 |
| Highest MV | -20.5% | 25.9% | 13.5% | 20.8% | 39.7% | 3.59x | 657 |
| Youngest | +397.2% | 95.9% | 73.8% | 18.2% | 29.2% | 2.10x | 679 |
| Most minutes | +32.6% | 66.5% | 38.5% | 23.4% | 66.1% | 2.81x | 636 |
| Random (1,000 draws) | +10.8% (+6.1% to +19.3%) | 54.2% | 32.9% | 24.1% | 32.0% | 3.12x | 630 |

### As of 2020-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +122.2% | 83.4% | 50.2% | 7.9% | 36.2% | 3.90x | 314 |
| Actual signing | +130.5% | 80.7% | n/a | 1.5% | 29.5% | 3.45x | 336 |
| Highest MV | -26.6% | 34.5% | 12.0% | 18.5% | 35.0% | 4.59x | 278 |
| Youngest | +113.3% | 73.1% | 50.9% | 4.1% | 37.4% | 3.64x | 327 |
| Most minutes | +33.3% | 66.1% | 31.2% | 17.9% | 55.3% | 5.20x | 280 |
| Random (1,000 draws) | +25.4% (+12.3% to +33.3%) | 58.7% | 32.7% | 15.3% | 35.8% | 4.52x | 289 |

### As of 2021-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +87.5% | 73.8% | 48.8% | 4.8% | 33.5% | 2.81x | 730 |
| Actual signing | +69.4% | 74.5% | n/a | 0.4% | 30.3% | 2.95x | 764 |
| Highest MV | -27.5% | 26.3% | 14.2% | 13.7% | 36.7% | 3.96x | 662 |
| Youngest | +50.0% | 84.7% | 45.8% | 2.2% | 25.3% | 3.33x | 750 |
| Most minutes | -25.0% | 31.7% | 17.9% | 4.7% | 47.3% | 3.67x | 731 |
| Random (1,000 draws) | +4.4% (+0.0% to +12.5%) | 51.7% | 32.2% | 14.5% | 28.5% | 3.48x | 655 |

### As of 2022-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +140.0% | 88.1% | 62.5% | 5.1% | 39.0% | 3.75x | 962 |
| Actual signing | +52.4% | 68.0% | n/a | 0.9% | 29.5% | 4.14x | 1005 |
| Highest MV | -33.3% | 21.0% | 18.4% | 29.9% | 40.5% | 5.04x | 711 |
| Youngest | +150.0% | 93.2% | 68.5% | 22.9% | 32.2% | 3.67x | 782 |
| Most minutes | -16.7% | 26.0% | 27.2% | 22.0% | 50.2% | 5.12x | 791 |
| Random (1,000 draws) | +7.5% (+0.0% to +11.1%) | 53.5% | 40.1% | 35.3% | 32.4% | 4.49x | 656 |

### As of 2023-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +166.7% | 92.5% | 66.3% | 17.1% | 32.5% | 2.20x | 1015 |
| Actual signing | +60.0% | 69.0% | n/a | 7.2% | 27.6% | 3.54x | 1136 |
| Highest MV | -33.3% | 27.1% | 18.8% | 43.4% | 36.2% | 4.03x | 693 |
| Youngest | +166.7% | 79.2% | 57.3% | 18.7% | 35.0% | 3.43x | 995 |
| Most minutes | -33.3% | 28.2% | 22.5% | 20.0% | 52.1% | 4.20x | 979 |
| Random (1,000 draws) | +3.9% (+0.0% to +11.1%) | 52.2% | 39.9% | 43.7% | 30.1% | 4.00x | 689 |

### Pooled, all windows (2018 to 2023)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +144.8% | 85.7% | 58.9% | 9.2% | 37.7% | 2.76x | 4427 |
| Actual signing | +69.7% | 73.3% | n/a | 3.2% | 29.7% | 3.26x | 4719 |
| Highest MV | -32.4% | 25.7% | 15.3% | 27.2% | 38.4% | 4.18x | 3547 |
| Youngest | +132.0% | 87.2% | 58.8% | 15.6% | 30.8% | 3.28x | 4112 |
| Most minutes | -14.3% | 40.9% | 27.3% | 18.5% | 53.3% | 4.05x | 3971 |
| Random (1,000 draws) | +7.6% (+6.1% to +11.1%) | 53.4% | 35.0% | 29.4% | 31.4% | 3.82x | 3440 |

### Subsets (2020 to 2023)

Median growth, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|
| All questions | 3,346 | +125.0% | +65.0% | -33.3% | +100.0% | -20.0% | +7.3% |
| Buyer in a covered league | 1,978 | +116.7% | +60.0% | -33.3% | +100.0% | -20.0% | +5.3% |
| Buyer outside the covered leagues | 1,368 | +140.0% | +71.4% | -33.3% | +100.0% | -20.0% | +10.4% |
| Actual signing in the 900-minute pool | 1,298 | +113.3% | +25.0% | -33.3% | +106.7% | -16.7% | +3.4% |
| Actual signing outside the pool | 2,048 | +140.0% | +100.0% | -33.3% | +100.0% | -20.0% | +10.2% |

Share beating the position median, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|
| All questions | 3,346 | 85.7% | 71.2% | 25.9% | 83.8% | 32.3% | 53.3% |
| Buyer in a covered league | 1,978 | 84.3% | 69.9% | 26.8% | 83.8% | 30.6% | 52.1% |
| Buyer outside the covered leagues | 1,368 | 87.9% | 73.0% | 24.3% | 83.7% | 35.0% | 55.1% |
| Actual signing in the 900-minute pool | 1,298 | 85.5% | 60.3% | 27.5% | 84.9% | 28.7% | 51.2% |
| Actual signing outside the pool | 2,048 | 85.8% | 78.2% | 24.5% | 83.0% | 34.9% | 54.8% |

Share beating the actual signing, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|
| All questions | 3,346 | 59.0% | n/a | 16.6% | 56.6% | 23.5% | 36.8% |
| Buyer in a covered league | 1,978 | 57.7% | n/a | 15.9% | 57.2% | 23.1% | 37.0% |
| Buyer outside the covered leagues | 1,368 | 61.3% | n/a | 17.7% | 55.7% | 24.1% | 36.5% |
| Actual signing in the 900-minute pool | 1,298 | 64.7% | n/a | 17.4% | 64.8% | 29.2% | 43.6% |
| Actual signing outside the pool | 2,048 | 54.9% | n/a | 15.8% | 50.6% | 19.4% | 31.7% |

The agent chooses only from the 900-minute pool; most real signings come from outside it. The row "Actual signing in the 900-minute pool" compares like with like: every strategy chose from the same players.

#### Like for like with intervals (1,298 questions whose real signing was in the pool)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +113.3% (+92.9 to +166.7) | 85.5% (81.6 to 89.6) | 64.7% (60.6 to 68.8) | 2.5% (1.0 to 4.3) | 41.8% (37.2 to 46.4) | 2.60x (2.20 to 3.19) |
| Actual signing | +25.0% (+17.5 to +33.3) | 60.3% (57.7 to 62.9) | n/a | 2.3% (1.5 to 3.2) | 43.9% (42.2 to 45.5) | 3.50x (3.31 to 3.67) |
| Highest MV | -33.3% (-33.3 to -25.0) | 27.5% (23.8 to 31.1) | 17.4% (14.9 to 19.9) | 16.4% (13.4 to 19.5) | 45.0% (42.4 to 47.6) | 4.03x (3.66 to 4.32) |
| Youngest | +106.7% (+66.7 to +166.7) | 84.9% (74.7 to 93.4) | 64.8% (56.7 to 72.1) | 7.4% (2.2 to 15.2) | 37.4% (28.5 to 45.1) | 3.36x (2.74 to 3.82) |
| Most minutes | -16.7% (-33.3 to -9.1) | 28.7% (19.7 to 38.5) | 29.2% (23.3 to 34.8) | 11.7% (6.2 to 18.0) | 57.4% (50.0 to 63.6) | 3.89x (3.24 to 4.53) |
| Random (1,000 draws) | +3.4% (+2.2 to +4.9) | 51.2% (50.7 to 51.6) | 43.6% (41.9 to 45.3) | 24.6% (22.8 to 26.2) | 34.3% (33.7 to 35.0) | 3.65x (3.19 to 4.04) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +88.3 pp, 95% interval +66.3 to +146.7 | ahead, +25.2 pp, 95% interval +20.3 to +29.8 | ahead, +14.7 pp, 95% interval +10.6 to +18.8 | tie, +0.2 pp, 95% interval -1.3 to +1.9 | tie, -2.1 pp, 95% interval -6.1 to +2.3 | ahead, -0.90x, 95% interval -1.21 to -0.49 |
| Highest MV | ahead, +146.7 pp, 95% interval +120.0 to +200.0 | ahead, +58.1 pp, 95% interval +52.1 to +63.9 | ahead, +47.2 pp, 95% interval +42.8 to +51.6 | ahead, -13.9 pp, 95% interval -17.6 to -10.3 | tie, -3.2 pp, 95% interval -7.7 to +1.3 | ahead, -1.43x, 95% interval -1.79 to -0.93 |
| Youngest | tie, +6.6 pp, 95% interval -53.3 to +60.0 | tie, +0.7 pp, 95% interval -7.7 to +11.0 | tie, -0.1 pp, 95% interval -7.1 to +8.2 | ahead, -4.9 pp, 95% interval -12.4 to -0.1 | tie, +4.4 pp, 95% interval -4.2 to +13.1 | ahead, -0.76x, 95% interval -1.15 to -0.29 |
| Most minutes | ahead, +130.0 pp, 95% interval +108.3 to +193.3 | ahead, +56.8 pp, 95% interval +44.7 to +67.0 | ahead, +35.4 pp, 95% interval +28.5 to +42.5 | ahead, -9.2 pp, 95% interval -16.1 to -3.6 | behind, -15.6 pp, 95% interval -21.1 to -10.6 | ahead, -1.29x, 95% interval -1.76 to -0.72 |
| Random (1,000 draws) | ahead, +109.9 pp, 95% interval +89.5 to +163.7 | ahead, +34.4 pp, 95% interval +30.3 to +38.5 | ahead, +21.1 pp, 95% interval +17.7 to +24.8 | ahead, -22.0 pp, 95% interval -24.0 to -20.1 | ahead, +7.4 pp, 95% interval +3.4 to +11.8 | ahead, -1.05x, 95% interval -1.38 to -0.66 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +113.3% (+87.5 to +166.7) | 83.4% (79.1 to 87.5) | 64.0% (59.8 to 68.0) | 2.5% (1.0 to 4.3) | 41.8% (37.2 to 46.4) | 2.73x (2.25 to 3.25) |
| Actual signing | +20.0% (+14.3 to +33.3) | 58.9% (56.2 to 61.7) | n/a | 2.3% (1.5 to 3.2) | 43.9% (42.2 to 45.5) | 3.52x (3.36 to 3.73) |
| Highest MV | -40.0% (-42.9 to -33.3) | 23.0% (19.9 to 26.0) | 15.5% (13.2 to 17.8) | 16.4% (13.4 to 19.5) | 45.0% (42.4 to 47.6) | 4.36x (4.13 to 4.67) |
| Youngest | +89.2% (+53.8 to +166.7) | 78.6% (66.8 to 88.1) | 60.8% (51.6 to 68.5) | 7.4% (2.2 to 15.2) | 37.4% (28.5 to 45.1) | 3.56x (2.90 to 4.02) |
| Most minutes | -25.0% (-40.0 to -16.7) | 25.3% (17.5 to 34.1) | 27.2% (21.8 to 32.5) | 11.7% (6.2 to 18.0) | 57.4% (50.0 to 63.6) | 3.98x (3.40 to 4.53) |
| Random (1,000 draws) | -22.8% (-25.2 to -20.4) | 38.6% (37.8 to 39.5) | 34.0% (32.6 to 35.3) | 24.6% (22.8 to 26.2) | 34.3% (33.7 to 35.0) | 3.89x (3.45 to 4.31) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +93.3 pp, 95% interval +61.7 to +146.7 | ahead, +24.4 pp, 95% interval +19.2 to +29.4 | ahead, +14.0 pp, 95% interval +9.8 to +18.0 | tie, +0.2 pp, 95% interval -1.3 to +1.9 | tie, -2.1 pp, 95% interval -6.1 to +2.3 | ahead, -0.78x, 95% interval -1.21 to -0.49 |
| Highest MV | ahead, +153.3 pp, 95% interval +126.2 to +206.7 | ahead, +60.4 pp, 95% interval +54.4 to +66.0 | ahead, +48.4 pp, 95% interval +44.1 to +52.6 | ahead, -13.9 pp, 95% interval -17.6 to -10.3 | tie, -3.2 pp, 95% interval -7.7 to +1.3 | ahead, -1.62x, 95% interval -2.08 to -1.26 |
| Youngest | tie, +24.1 pp, 95% interval -50.1 to +61.7 | tie, +4.8 pp, 95% interval -4.3 to +14.4 | tie, +3.1 pp, 95% interval -4.5 to +11.4 | ahead, -4.9 pp, 95% interval -12.4 to -0.1 | tie, +4.4 pp, 95% interval -4.2 to +13.1 | ahead, -0.83x, 95% interval -1.22 to -0.41 |
| Most minutes | ahead, +138.3 pp, 95% interval +109.5 to +200.0 | ahead, +58.0 pp, 95% interval +46.9 to +67.8 | ahead, +36.7 pp, 95% interval +30.2 to +43.4 | ahead, -9.2 pp, 95% interval -16.1 to -3.6 | behind, -15.6 pp, 95% interval -21.1 to -10.6 | ahead, -1.24x, 95% interval -1.73 to -0.83 |
| Random (1,000 draws) | ahead, +136.2 pp, 95% interval +110.0 to +189.9 | ahead, +44.8 pp, 95% interval +40.3 to +49.1 | ahead, +30.0 pp, 95% interval +26.4 to +33.8 | ahead, -22.0 pp, 95% interval -24.0 to -20.1 | ahead, +7.4 pp, 95% interval +3.4 to +11.8 | ahead, -1.15x, 95% interval -1.58 to -0.82 |

## Squad fill

One question per club with 2 or more priced signings in the window: slots are their positions, the budget their total proxied price. Every strategy works to that one shared budget: the agent solves the MILP; each baseline fills the slots in signing order, taking its rule's best candidate (Random: a uniform draw) among those whose price still leaves enough budget to fill the remaining slots with the cheapest players at their positions; no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. Intervals: club-windows share players (see Pick concentration), so the bootstrap resamples club-windows and (window, player) picks together, 1,000 resamples, seed 0; see Definitions. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### Pooled (2020 to 2023), 769 club-windows

Valued members only (members that left are dropped from growth and beat rate; regret only where no member left):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +202.3% (+156.5 to +255.5) | 86.7% (82.1 to 90.7) | 70.7% (62.7 to 78.8) | 13.0% (8.2 to 18.4) | 33.5% (29.9 to 37.8) | 4.50x (3.56 to 5.50) |
| Actual signing | +76.4% (+63.2 to +101.8) | 71.7% (67.5 to 75.1) | n/a | 2.7% (1.5 to 4.3) | 30.3% (27.6 to 34.3) | 6.15x (5.46 to 6.69) |
| Highest MV | -20.0% (-33.3 to -9.5) | 30.2% (24.7 to 36.7) | 17.4% (12.1 to 23.3) | 43.1% (36.9 to 50.3) | 30.3% (26.9 to 33.6) | 5.92x (4.55 to 7.33) |
| Youngest | +137.9% (+100.0 to +181.2) | 82.6% (76.4 to 87.4) | 61.0% (51.3 to 69.7) | 10.9% (6.7 to 16.6) | 33.7% (29.0 to 38.0) | 5.72x (4.78 to 6.55) |
| Most minutes | -14.5% (-21.7 to -4.8) | 32.9% (26.3 to 40.3) | 19.5% (13.2 to 25.4) | 19.1% (13.9 to 25.7) | 50.5% (46.1 to 54.9) | 6.52x (5.42 to 7.84) |
| Random (1,000 draws) | +14.2% (+12.2 to +16.7) | 51.5% (50.7 to 52.3) | 30.9% (27.1 to 35.0) | 27.4% (23.0 to 31.3) | 33.3% (32.3 to 34.7) | 6.27x (5.39 to 7.13) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +125.8 pp, 95% interval +53.6 to +198.1 | ahead, +15.0 pp, 95% interval +6.6 to +24.9 | ahead, +20.7 pp, 95% interval +8.8 to +31.7 | behind, +10.3 pp, 95% interval +5.0 to +16.8 | tie, +3.2 pp, 95% interval -3.5 to +8.9 | ahead, -1.65x, 95% interval -2.88 to -0.40 |
| Highest MV | ahead, +222.3 pp, 95% interval +154.0 to +301.8 | ahead, +56.5 pp, 95% interval +45.3 to +67.0 | ahead, +53.3 pp, 95% interval +38.1 to +66.7 | ahead, -30.2 pp, 95% interval -39.3 to -21.9 | tie, +3.2 pp, 95% interval -1.6 to +10.0 | tie, -1.42x, 95% interval -4.04 to +0.61 |
| Youngest | tie, +64.4 pp, 95% interval -6.3 to +135.9 | tie, +4.1 pp, 95% interval -4.1 to +13.1 | tie, +9.6 pp, 95% interval -2.8 to +22.8 | tie, +2.0 pp, 95% interval -5.2 to +9.5 | tie, -0.3 pp, 95% interval -6.6 to +7.5 | tie, -1.22x, 95% interval -2.46 to +0.09 |
| Most minutes | ahead, +216.7 pp, 95% interval +158.9 to +295.3 | ahead, +53.9 pp, 95% interval +41.4 to +64.9 | ahead, +51.2 pp, 95% interval +38.1 to +67.0 | tie, -6.1 pp, 95% interval -14.7 to +0.7 | behind, -17.0 pp, 95% interval -22.5 to -10.9 | ahead, -2.02x, 95% interval -3.76 to -0.65 |
| Random (1,000 draws) | ahead, +188.1 pp, 95% interval +142.9 to +240.9 | ahead, +35.2 pp, 95% interval +30.9 to +39.3 | ahead, +39.8 pp, 95% interval +32.9 to +46.6 | ahead, -14.5 pp, 95% interval -18.2 to -10.4 | tie, +0.2 pp, 95% interval -3.0 to +3.5 | ahead, -1.77x, 95% interval -2.63 to -0.95 |

Leavers counted as losses (a member that left is worth 0 at 24 months, never beats, creates minus its price):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +185.7% (+148.9 to +236.8) | 75.1% (69.8 to 80.0) | 68.0% (60.0 to 76.0) | 13.0% (8.2 to 18.4) | 33.5% (29.9 to 37.8) | 5.11x (4.22 to 6.17) |
| Actual signing | +72.2% (+57.5 to +99.7) | 69.8% (65.4 to 73.2) | n/a | 2.7% (1.5 to 4.3) | 30.3% (27.6 to 34.3) | 6.28x (5.66 to 6.81) |
| Highest MV | -33.3% (-42.3 to -20.4) | 17.1% (13.8 to 20.9) | 15.9% (11.0 to 21.7) | 43.1% (36.9 to 50.3) | 30.3% (26.9 to 33.6) | 7.44x (6.78 to 8.06) |
| Youngest | +123.0% (+90.0 to +171.3) | 73.8% (66.8 to 79.4) | 59.3% (49.7 to 68.7) | 10.9% (6.7 to 16.6) | 33.7% (29.0 to 38.0) | 6.26x (5.29 to 7.26) |
| Most minutes | -25.0% (-33.3 to -13.3) | 26.3% (21.0 to 32.4) | 17.0% (11.4 to 22.4) | 19.1% (13.9 to 25.7) | 50.5% (46.1 to 54.9) | 7.23x (6.31 to 8.07) |
| Random (1,000 draws) | -6.3% (-9.9 to -0.9) | 37.3% (35.4 to 39.5) | 25.7% (22.5 to 29.6) | 27.4% (23.0 to 31.3) | 33.3% (32.3 to 34.7) | 7.09x (6.06 to 7.89) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +113.5 pp, 95% interval +47.4 to +193.0 | tie, +5.4 pp, 95% interval -4.1 to +16.8 | ahead, +18.0 pp, 95% interval +6.7 to +29.9 | behind, +10.3 pp, 95% interval +5.0 to +16.8 | tie, +3.2 pp, 95% interval -3.5 to +8.9 | ahead, -1.17x, 95% interval -2.12 to -0.08 |
| Highest MV | ahead, +219.0 pp, 95% interval +157.7 to +298.5 | ahead, +58.0 pp, 95% interval +49.6 to +65.8 | ahead, +52.1 pp, 95% interval +37.7 to +64.8 | ahead, -30.2 pp, 95% interval -39.3 to -21.9 | tie, +3.2 pp, 95% interval -1.6 to +10.0 | ahead, -2.33x, 95% interval -3.41 to -1.32 |
| Youngest | tie, +62.7 pp, 95% interval -7.4 to +128.5 | tie, +1.4 pp, 95% interval -6.2 to +9.9 | tie, +8.7 pp, 95% interval -2.9 to +21.3 | tie, +2.0 pp, 95% interval -5.2 to +9.5 | tie, -0.3 pp, 95% interval -6.6 to +7.5 | ahead, -1.15x, 95% interval -2.05 to -0.17 |
| Most minutes | ahead, +210.7 pp, 95% interval +159.6 to +296.6 | ahead, +48.9 pp, 95% interval +37.8 to +59.2 | ahead, +51.0 pp, 95% interval +37.9 to +66.6 | tie, -6.1 pp, 95% interval -14.7 to +0.7 | behind, -17.0 pp, 95% interval -22.5 to -10.9 | ahead, -2.12x, 95% interval -3.21 to -1.19 |
| Random (1,000 draws) | ahead, +192.0 pp, 95% interval +153.3 to +243.6 | ahead, +37.8 pp, 95% interval +32.8 to +42.7 | ahead, +42.3 pp, 95% interval +35.7 to +49.3 | ahead, -14.5 pp, 95% interval -18.2 to -10.4 | tie, +0.2 pp, 95% interval -3.0 to +3.5 | ahead, -1.98x, 95% interval -2.66 to -1.35 |

Club-windows where a strategy left a slot empty (no feasible candidate under the shared budget): Agent 0, Highest MV 0, Youngest 0, Most minutes 0.

By window, valued members only (point estimates):

| As of | Club-windows | Agent growth | Actual growth | Youngest growth | Random growth | Agent beats actual | Agent regret | n | Actual regret | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 163 | +332.2% | +141.3% | +150.0% | +12.9% | 79.0% | 3.90x | 122 | 5.79x | 159 |
| 2019-07-01 | 209 | +207.5% | +91.3% | +287.8% | +15.9% | 66.3% | 3.27x | 142 | 4.19x | 190 |
| 2020-07-01 | 77 | +181.9% | +147.2% | +140.9% | +23.3% | 58.4% | 5.77x | 63 | 6.19x | 76 |
| 2021-07-01 | 177 | +133.3% | +92.6% | +94.7% | +12.6% | 60.5% | 4.46x | 142 | 4.93x | 174 |
| 2022-07-01 | 230 | +176.5% | +66.2% | +125.4% | +14.9% | 73.8% | 6.00x | 169 | 7.40x | 226 |
| 2023-07-01 | 285 | +260.7% | +72.3% | +189.5% | +13.0% | 78.0% | 3.55x | 149 | 5.94x | 234 |

Valued-members regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it); the leavers-as-losses table above has no such gap.

## Calibration

p_beat_pool is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months). Players who left the covered leagues have no label; their share is reported beside each table. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets), outcomes 24 months after each window's as_of.

### Agent picks, all windows (2018 to 2023), one row per window and player

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 18.6% | 0.0% | 1 |
| 0.2 to 0.4 | 34.7% | 71.4% | 7 |
| 0.4 to 0.6 | 53.0% | 66.7% | 15 |
| 0.6 to 0.8 | 72.7% | 78.3% | 309 |
| 0.8 to 1.0 | 83.0% | 82.1% | 497 |

Left share of agent picks (no label, excluded above): 9.2% of 4,874 picks (every question).
Mean predicted p_left of those picks: 6.6%.

### Agent picks, every question (a player picked for several questions counts each time)

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 18.6% | 0.0% | 2 |
| 0.2 to 0.4 | 34.3% | 83.3% | 30 |
| 0.4 to 0.6 | 53.6% | 77.4% | 31 |
| 0.6 to 0.8 | 73.5% | 81.6% | 1158 |
| 0.8 to 1.0 | 82.8% | 87.4% | 3206 |

### Whole pool, all windows

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 12.4% | 13.8% | 3770 |
| 0.2 to 0.4 | 30.8% | 31.8% | 3465 |
| 0.4 to 0.6 | 50.4% | 53.7% | 5063 |
| 0.6 to 0.8 | 68.3% | 67.5% | 6842 |
| 0.8 to 1.0 | 83.1% | 78.5% | 1457 |

### ECE by year group

ECE over 5 quantile bins of the prediction (count-weighted |mean predicted - observed|), Task 5's definition. 2018 to 2020 are outside the years used to choose the beat label and to leave p_fit uncalibrated; 2021 to 2023 are inside them.

| Prediction | ECE 2018 to 2020 | n | ECE 2021 to 2023 | n |
|---|---:|---:|---:|---:|
| p_beat_pool, whole pool | 0.031 | 10,519 | 0.015 | 10,078 |
| p_beat_pool, agent picks | 0.091 | 390 | 0.047 | 439 |
| p_fit, whole cohort | 0.037 | 11,526 | 0.010 | 11,889 |
| p_left, whole pool | 0.020 | 11,629 | 0.118 | 12,012 |

Higher ECE in 2018 to 2020 than in 2021 to 2023 for: p_beat_pool, whole pool; p_beat_pool, agent picks; p_fit, whole cohort. Lower in 2018 to 2020 for: p_left, whole pool. The early bundles also train on fewer cohorts (3 to 5 against 6 to 8), so for the predictions that calibrate worse early, this split cannot tell a choice tuned to the later years from thinner training.

| As of | p_beat_pool, whole pool | p_beat_pool, agent picks | p_fit, whole cohort | p_left, whole pool |
|---|---:|---:|---:|---:|
| 2018-07-01 | 0.026 | 0.042 | 0.033 | 0.011 |
| 2019-07-01 | 0.046 | 0.099 | 0.053 | 0.046 |
| 2020-07-01 | 0.054 | 0.170 | 0.065 | 0.050 |
| 2021-07-01 | 0.036 | 0.044 | 0.015 | 0.009 |
| 2022-07-01 | 0.024 | 0.042 | 0.020 | 0.157 |
| 2023-07-01 | 0.025 | 0.057 | 0.011 | 0.192 |

### 80% interval coverage

| As of | Whole pool | n | Agent picks | n | Calibration cohort (out of fold) |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 82.3% | 3,573 | 68.2% | 657 | 80.1% |
| 2019-07-01 | 79.5% | 3,541 | 76.0% | 749 | 80.3% |
| 2020-07-01 | 74.3% | 3,410 | 70.4% | 314 | 80.0% |
| 2021-07-01 | 81.6% | 3,896 | 77.7% | 730 | 80.1% |
| 2022-07-01 | 79.8% | 3,147 | 81.2% | 962 | 80.0% |
| 2023-07-01 | 79.2% | 3,036 | 78.3% | 1,015 | 80.0% |
| Pooled | 79.5% | 20,603 | 76.4% | 4,427 |  |

The agent's picks are a selected subset (the solver favours high forecasts), so their coverage can differ from the pool's. The panel's coverage figure is the agent-picks one, every question counted, all windows; the whole-pool figure measures the intervals themselves.

## Definitions

- Growth: ln(value 24 months on / as-of value), less the median of the same quantity over every valued player in that window's pool; the median over picks is converted to a fraction, exp(x) - 1. Picks that left are excluded and counted in the left share.
- Beats position median: `beat_label`, growth above the median of the same sub_position in the window's pool (valued players). Real signings outside the pool are compared with the same median.
- Beats actual signing: share of questions, both players still valued, where the pick's growth is higher.
- Left covered leagues: no valuation in the 24-month window (as_of + 640 to 820 days).
- Minutes share: domestic league minutes in the season after as_of over 90 x league games of the club the player played most league minutes for; 0 if no covered league minutes. Agent picks did not move, so this is their minutes at their real club.
- Regret: (best value created in the valued affordable pool - the pick's value created) / budget, value created = 24-month value - proxied price; median over questions with a valued pick. Negative for an actual signing from outside the pool that beat everything in it.
- Random: 1,000 uniform draws per question from the affordable pool, seed 7; each metric is computed per draw and averaged over draws. In the per-window and all-window Baselines tables the bracket after its growth is the 5th to 95th percentile across draws, not a confidence interval; in the Headline tables the bracket is the bootstrap interval.
- 95% intervals: cluster bootstrap, 1,000 resamples, numpy seed 0. Rows are not independent (one player answers many questions and sits in many portfolios, for the agent and for the baselines), and intervals that treat them as independent are too narrow, which manufactures ahead and behind verdicts. sign_one resamples connected groups of questions: questions are linked when they read the same (window, player) outcome, counting the agent's pick, the baseline's pick and the real signing for agent minus a baseline (a strategy's own interval: its pick and the real signing). squad_fill resamples club-windows (multiplicity c) and (window, player) picks (multiplicity m, shared by every strategy that picked the player) together: a club-window's weight is c times, for the agent's portfolio and the baseline's, max(0, 1 + the sum of (m - 1) over its members). A seeded null test in tests/backtest (portfolios sharing players at about the headline's reuse, no true difference) shows club-window clusters alone excluding zero in more than 30% of runs and this resample in at most 5%; it errs wide, so a squad_fill tie can hide a small real gap. Random has no fixed pick and uses the agent's resample; its medians use its first 100 draws.
- Ahead, behind, tie: ahead or behind only when the 95% interval of agent minus baseline excludes zero, else tie. For beats actual signing the agent is compared with 50%.
- Leavers counted as losses: growth -100% (ln value ratio minus infinity), never beats the position median, loses to a still-valued real signing, value created = minus the proxied price. Questions where both players left are dropped from the hit rate.
- Once per distinct pick: each question weighted 1 / (questions answered by the same strategy with the same player in the same window); valued basis.
- Price: as-of market value x median fee/value ratio over fee-paid transfers before as_of (`backend/data/price.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.

## Caveats

- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on 3,129 rows (2018), 3,435 rows (2019) (bundle cohort sizes).
- Two Task 5 choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so the reader can see whether those choices hold outside the years used to make them.
- The objective weights (lam 0.5, kappa 0.5) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not.
- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.
- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it (see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like.
- The agent repeats players: one strong, cheap player can be the pick for many questions at his position (see Pick concentration); Youngest reuses more than the agent (12.6 questions per pick against 5.7). The effective sample is the number of distinct picks, not the number of questions; the intervals resample a reused player as one block, for both sides of each comparison, and the "once per distinct pick" table reweights them. Reliability tables show distinct picks.
- Left share of the pool is not steady across windows and ends higher than it starts (2018 10.4%, 2019 11.6%, 2020 6.2%, 2021 5.9%, 2022 18.7%, 2023 24.1%; pool players with no valuation in as_of + 640 to 820 days). Part of the change may be the snapshot updating values less often in recent years rather than players leaving the covered leagues; the cause is not verified. The leavers-as-losses tables show how much the headline depends on it.
- squad_fill baselines fill slots greedily in signing order under the shared budget; the agent optimises all slots jointly. Both face the same total budget, so the comparison is fair on money, but a jointly optimised baseline could do better than its greedy fill.
- Value is Transfermarkt's crowd estimate, so the target is partly circular; minutes share and paid fees are the outside checks.
- The price proxy breaks for release clauses, contracts near expiry and loan fees (a fee-paid loan counts as a signing).
- Agent picks are counterfactual: their minutes and value are at the club they really played for, not at the buying club.
- Clubs outside the covered leagues buy too; their questions have no target league, so p_fit uses the candidate's own league.

## Sources

- Data: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Tables read: transfers (questions, fee sample), player_valuations (as-of value, 24-month value), appearances and games (pool features, as-of club and league, next-season minutes), players (position, age, foot).
- Models: `backend/models/score.py` `train_models(con, as_of)` per window, cached in state/models/bundles/.
- Solver: `backend/solver/milp.py` `solve`, PuLP with HiGHS.
- Full figures per question and club-window: reports/backtest.json.
