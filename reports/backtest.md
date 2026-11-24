# Walk-forward backtest

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Windows as of 1 July 2018 to 2023; questions are real fee-paid signings dated 1 July to 31 August; outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). Generated 2026-11-24 by `uv run tda backtest`; window compute time 37.7 minutes in total.

Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee/value ratio fitted on fees before as_of). Baselines choose from the same affordable pool. Models are retrained per window on outcomes dated before its as_of. Definitions are at the end.

## What the agent is and is not better at (2020 to 2023)

Read from the 95% intervals below (cluster bootstrap by window and agent pick, 1,000 resamples, seed 0). A difference counts as a lead only when its interval excludes zero; otherwise it is a tie. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2020 to 2023; outcomes 24 months later.

- Against the clubs' real signings the agent leads them on median growth: +110.5% against +65.0% (+45.5 pp, 95% interval +26.2 to +80.0). Counting picks that left as losses it leads them: +90.5% against +60.0% (+30.5 pp, 95% interval +11.1 to +57.4).
- Question by question the margin is thin. The agent's pick grew more than the real signing in 55.9% (52.7 to 58.9) of questions where both were still valued (more often than not), and in 51.8% (48.2 to 55.1) when a pick that left counts as a loss (no more often than a coin flip). Its picks leave the covered leagues more often: 9.8% against 3.1%.
- Against the one-line rule "sign the youngest affordable player" the agent is statistically tied on growth, beat rate and hit rate, with leavers excluded and with leavers as losses. Leavers excluded: tie on median growth (+10.5 pp, 95% interval -12.3 to +40.0); share beating the position median (-0.7 pp, 95% interval -5.1 to +3.1); share beating the actual signing (-0.7 pp, 95% interval -4.3 to +2.8); ahead on none; behind on none. Leavers as losses: tie on median growth (+12.7 pp, 95% interval -8.9 to +38.5); share beating the position median (+3.5 pp, 95% interval -1.2 to +7.7); share beating the actual signing (+2.2 pp, 95% interval -1.5 to +5.7); ahead on none; behind on none.
- Counted once per distinct pick, Youngest's median growth is +90.5% against the agent's +77.8% (agent minus Youngest -12.7 pp, 95% interval -33.7 to +2.2, tie).
- Where the intervals support a real edge over Youngest: share leaving the covered leagues (-4.9 pp, 95% interval -8.1 to -1.2); minutes share (+6.6 pp, 95% interval +3.2 to +10.5); median regret (-0.50x, 95% interval -0.89 to -0.07). Ties: none. Behind: none. Regret with leavers as losses: ahead (-0.67x, 95% interval -1.06 to -0.25). Weighted once per distinct pick: ahead on share leaving the covered leagues (-13.1 pp, 95% interval -17.3 to -9.1); minutes share (+14.0 pp, 95% interval +11.0 to +17.0); tie on none; behind on median regret (+0.72x, 95% interval +0.41 to +1.09).
- Against the other baselines: Highest MV: ahead on growth, beat rate and hit rate in both views; Most minutes: ahead on growth, beat rate and hit rate in both views; Random (1,000 draws): ahead on growth, beat rate and hit rate in both views.
- squad_fill (769 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: the agent is ahead of the clubs' actual squads (+104.1 pp, 95% interval +86.4 to +123.5) and ahead of Youngest (+53.3 pp, 95% interval +33.6 to +72.2). Agent squads lose more members: 14.5% against 2.7% for the actual squads and 10.9% for Youngest.
- The agent reuses players: 3,346 questions are answered by 863 distinct (window, player) picks; the top 10% of picks (86) answer 36.2% of questions, one player up to 35. The intervals resample whole picks, so they already allow for this.

## Headline (2020 to 2023)

sign_one, 3,346 questions pooled over the windows as of 1 July 2020 to 2023, 863 distinct (window, agent pick) clusters. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Each cell: point estimate, then its 95% interval in brackets (percent, or multiples of the budget for regret).

### Valued picks (picks that left are excluded and counted in the left share)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +110.5% (+90.5 to +140.0) | 83.1% (79.5 to 86.2) | 55.9% (52.7 to 58.9) | 9.8% (7.1 to 13.2) | 38.8% (35.5 to 42.2) | 3.00x (2.60 to 3.46) |
| Actual signing | +65.0% (+55.6 to +70.0) | 71.2% (69.2 to 73.2) | n/a | 3.1% (2.5 to 3.8) | 29.0% (27.5 to 30.6) | 3.53x (3.26 to 3.92) |
| Highest MV | -33.3% (-33.3 to -25.9) | 25.9% (22.8 to 29.2) | 16.6% (14.6 to 18.6) | 29.9% (26.3 to 34.0) | 37.5% (35.4 to 39.6) | 4.40x (4.10 to 4.81) |
| Youngest | +100.0% (+86.7 to +125.2) | 83.8% (80.4 to 86.6) | 56.6% (53.1 to 59.6) | 14.7% (11.1 to 18.3) | 32.2% (29.5 to 35.0) | 3.50x (3.17 to 3.79) |
| Most minutes | -20.0% (-25.0 to -16.7) | 32.3% (28.1 to 36.6) | 23.5% (21.1 to 26.6) | 16.9% (13.9 to 20.0) | 50.7% (47.4 to 54.1) | 4.40x (4.03 to 4.75) |
| Random (1,000 draws) | +7.3% (+5.9 to +8.9) | 53.3% (52.6 to 53.9) | 36.8% (35.4 to 38.2) | 31.6% (29.9 to 33.3) | 31.0% (30.4 to 31.6) | 4.07x (3.76 to 4.39) |

Valued picks per strategy: Agent 3,018, Actual signing 3,241, Highest MV 2,344, Youngest 2,854, Most minutes 2,781, Random (1,000 draws) 2,290 of 3,346. Random: the bracket on its point estimate is the bootstrap interval, not the spread across draws (that spread, 5th to 95th percentile of the per-draw median growth, is +3.1% to +11.1%).

### Leavers counted as losses

A pick that left the covered leagues counts as growth -100%, never beats the position median, loses to a still-valued real signing, and creates minus its price in value (regret on that basis). Questions where both players left are dropped from the hit rate.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +90.5% (+74.3 to +110.0) | 74.9% (71.0 to 78.8) | 51.8% (48.2 to 55.1) | 9.8% (7.1 to 13.2) | 38.8% (35.5 to 42.2) | 3.00x (2.59 to 3.50) |
| Actual signing | +60.0% (+50.0 to +66.7) | 68.9% (67.1 to 70.9) | n/a | 3.1% (2.5 to 3.8) | 29.0% (27.5 to 30.6) | 3.60x (3.33 to 4.00) |
| Highest MV | -50.0% (-55.0 to -46.7) | 18.1% (15.8 to 20.7) | 12.9% (11.3 to 14.6) | 29.9% (26.3 to 34.0) | 37.5% (35.4 to 39.6) | 4.81x (4.49 to 5.09) |
| Youngest | +77.8% (+60.0 to +87.5) | 71.5% (67.4 to 75.4) | 49.7% (46.2 to 53.0) | 14.7% (11.1 to 18.3) | 32.2% (29.5 to 35.0) | 3.67x (3.37 to 4.05) |
| Most minutes | -33.3% (-33.3 to -25.0) | 26.9% (23.2 to 30.6) | 21.5% (19.3 to 24.1) | 16.9% (13.9 to 20.0) | 50.7% (47.4 to 54.1) | 4.40x (4.12 to 4.70) |
| Random (1,000 draws) | -30.9% (-33.1 to -27.4) | 36.4% (35.4 to 37.4) | 26.7% (25.5 to 27.8) | 31.6% (29.9 to 33.3) | 31.0% (30.4 to 31.6) | 4.29x (3.96 to 4.67) |

### Once per distinct pick

Valued basis; each question weighted 1 / (questions the same strategy answered with the same player in the same window), so every distinct pick counts once. Random has no fixed picks and is left out.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +77.8% (+66.7 to +87.5) | 78.7% (75.9 to 81.4) | 48.4% (45.4 to 51.2) | 8.5% (6.6 to 10.3) | 42.7% (40.8 to 44.8) | 2.30x (2.10 to 2.53) |
| Actual signing | +64.6% (+55.6 to +69.7) | 71.1% (69.2 to 73.1) | n/a | 3.2% (2.5 to 3.8) | 28.9% (27.4 to 30.5) | 3.50x (3.26 to 3.89) |
| Highest MV | -30.4% (-33.3 to -25.0) | 28.8% (26.2 to 31.5) | 15.8% (13.9 to 17.8) | 23.2% (20.7 to 25.9) | 38.9% (37.2 to 40.7) | 3.57x (3.26 to 3.87) |
| Youngest | +90.5% (+74.4 to +107.4) | 78.8% (74.9 to 83.0) | 47.4% (42.6 to 51.7) | 21.5% (16.8 to 26.2) | 28.7% (26.0 to 31.6) | 1.58x (1.19 to 1.93) |
| Most minutes | -11.1% (-20.0 to -4.0) | 42.6% (38.4 to 47.2) | 25.5% (22.2 to 28.9) | 22.5% (19.0 to 26.4) | 49.5% (46.5 to 52.3) | 2.62x (2.31 to 3.04) |

### Agent minus each baseline, valued picks

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +45.5 pp, 95% interval +26.2 to +80.0 | ahead, +11.9 pp, 95% interval +8.0 to +15.7 | ahead, +5.9 pp, 95% interval +2.7 to +8.9 | behind, +6.7 pp, 95% interval +4.0 to +9.8 | ahead, +9.8 pp, 95% interval +6.5 to +13.2 | ahead, -0.53x, 95% interval -0.91 to -0.14 |
| Highest MV | ahead, +143.9 pp, 95% interval +123.8 to +173.3 | ahead, +57.2 pp, 95% interval +52.3 to +61.7 | ahead, +39.3 pp, 95% interval +35.8 to +42.6 | ahead, -20.1 pp, 95% interval -24.3 to -16.1 | tie, +1.3 pp, 95% interval -2.3 to +5.0 | ahead, -1.40x, 95% interval -1.84 to -0.99 |
| Youngest | tie, +10.5 pp, 95% interval -12.3 to +40.0 | tie, -0.7 pp, 95% interval -5.1 to +3.1 | tie, -0.7 pp, 95% interval -4.3 to +2.8 | ahead, -4.9 pp, 95% interval -8.1 to -1.2 | ahead, +6.6 pp, 95% interval +3.2 to +10.5 | ahead, -0.50x, 95% interval -0.89 to -0.07 |
| Most minutes | ahead, +130.5 pp, 95% interval +108.4 to +162.5 | ahead, +50.7 pp, 95% interval +45.4 to +56.2 | ahead, +32.4 pp, 95% interval +28.7 to +35.8 | ahead, -7.1 pp, 95% interval -11.0 to -3.1 | behind, -11.9 pp, 95% interval -15.6 to -7.8 | ahead, -1.40x, 95% interval -1.81 to -0.95 |
| Random (1,000 draws) | ahead, +103.2 pp, 95% interval +83.5 to +133.5 | ahead, +29.8 pp, 95% interval +26.4 to +32.9 | ahead, +19.1 pp, 95% interval +16.2 to +21.7 | ahead, -21.8 pp, 95% interval -24.3 to -19.2 | ahead, +7.8 pp, 95% interval +4.7 to +11.2 | ahead, -1.07x, 95% interval -1.44 to -0.69 |

### Agent minus each baseline, leavers counted as losses

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +30.5 pp, 95% interval +11.1 to +57.4 | ahead, +6.0 pp, 95% interval +1.5 to +10.5 | tie, +1.8 pp, 95% interval -1.8 to +5.1 | behind, +6.7 pp, 95% interval +4.0 to +9.8 | ahead, +9.8 pp, 95% interval +6.5 to +13.2 | ahead, -0.60x, 95% interval -0.93 to -0.20 |
| Highest MV | ahead, +140.5 pp, 95% interval +121.7 to +161.1 | ahead, +56.8 pp, 95% interval +52.1 to +61.7 | ahead, +39.0 pp, 95% interval +35.4 to +42.2 | ahead, -20.1 pp, 95% interval -24.3 to -16.1 | tie, +1.3 pp, 95% interval -2.3 to +5.0 | ahead, -1.81x, 95% interval -2.17 to -1.37 |
| Youngest | tie, +12.7 pp, 95% interval -8.9 to +38.5 | tie, +3.5 pp, 95% interval -1.2 to +7.7 | tie, +2.2 pp, 95% interval -1.5 to +5.7 | ahead, -4.9 pp, 95% interval -8.1 to -1.2 | ahead, +6.6 pp, 95% interval +3.2 to +10.5 | ahead, -0.67x, 95% interval -1.06 to -0.25 |
| Most minutes | ahead, +123.8 pp, 95% interval +102.8 to +141.7 | ahead, +48.1 pp, 95% interval +42.7 to +53.2 | ahead, +30.3 pp, 95% interval +27.1 to +33.5 | ahead, -7.1 pp, 95% interval -11.0 to -3.1 | behind, -11.9 pp, 95% interval -15.6 to -7.8 | ahead, -1.40x, 95% interval -1.74 to -1.00 |
| Random (1,000 draws) | ahead, +121.4 pp, 95% interval +103.3 to +141.3 | ahead, +38.5 pp, 95% interval +34.6 to +42.2 | ahead, +25.2 pp, 95% interval +22.1 to +27.9 | ahead, -21.8 pp, 95% interval -24.3 to -19.2 | ahead, +7.8 pp, 95% interval +4.7 to +11.2 | ahead, -1.29x, 95% interval -1.63 to -0.88 |

### Agent minus each baseline, once per distinct pick

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +13.2 pp, 95% interval +0.0 to +25.9 | ahead, +7.6 pp, 95% interval +4.4 to +10.9 | tie, -1.6 pp, 95% interval -4.6 to +1.2 | behind, +5.3 pp, 95% interval +3.3 to +7.2 | ahead, +13.8 pp, 95% interval +11.5 to +16.1 | ahead, -1.20x, 95% interval -1.56 to -0.97 |
| Highest MV | ahead, +108.2 pp, 95% interval +92.6 to +119.3 | ahead, +49.9 pp, 95% interval +46.2 to +53.7 | ahead, +32.6 pp, 95% interval +29.4 to +35.7 | ahead, -14.7 pp, 95% interval -17.5 to -12.2 | ahead, +3.8 pp, 95% interval +1.4 to +6.3 | ahead, -1.27x, 95% interval -1.55 to -0.98 |
| Youngest | tie, -12.7 pp, 95% interval -33.7 to +2.2 | tie, -0.1 pp, 95% interval -4.7 to +4.1 | tie, +0.9 pp, 95% interval -3.6 to +5.5 | ahead, -13.1 pp, 95% interval -17.3 to -9.1 | ahead, +14.0 pp, 95% interval +11.0 to +17.0 | behind, +0.72x, 95% interval +0.41 to +1.09 |
| Most minutes | ahead, +88.9 pp, 95% interval +73.3 to +100.0 | ahead, +36.1 pp, 95% interval +30.6 to +40.9 | ahead, +22.9 pp, 95% interval +18.8 to +26.9 | ahead, -14.0 pp, 95% interval -17.1 to -10.7 | behind, -6.8 pp, 95% interval -9.7 to -3.6 | ahead, -0.33x, 95% interval -0.70 to -0.05 |

### Agent against each baseline, pooled and by window

- Pooled 2020 to 2023, median growth, valued picks: ahead of Actual signing (+45.5 pp, 95% interval +26.2 to +80.0); Highest MV (+143.9 pp, 95% interval +123.8 to +173.3); Most minutes (+130.5 pp, 95% interval +108.4 to +162.5); Random (1,000 draws) (+103.2 pp, 95% interval +83.5 to +133.5), tie with Youngest (+10.5 pp, 95% interval -12.3 to +40.0).
- Pooled 2020 to 2023, median growth, leavers as losses: ahead of Actual signing (+30.5 pp, 95% interval +11.1 to +57.4); Highest MV (+140.5 pp, 95% interval +121.7 to +161.1); Most minutes (+123.8 pp, 95% interval +102.8 to +141.7); Random (1,000 draws) (+121.4 pp, 95% interval +103.3 to +141.3), tie with Youngest (+12.7 pp, 95% interval -8.9 to +38.5).
- Pooled 2020 to 2023, share beating the position median, valued picks: ahead of Actual signing (+11.9 pp, 95% interval +8.0 to +15.7); Highest MV (+57.2 pp, 95% interval +52.3 to +61.7); Most minutes (+50.7 pp, 95% interval +45.4 to +56.2); Random (1,000 draws) (+29.8 pp, 95% interval +26.4 to +32.9), tie with Youngest (-0.7 pp, 95% interval -5.1 to +3.1).
- Pooled 2020 to 2023, share beating the position median, leavers as losses: ahead of Actual signing (+6.0 pp, 95% interval +1.5 to +10.5); Highest MV (+56.8 pp, 95% interval +52.1 to +61.7); Most minutes (+48.1 pp, 95% interval +42.7 to +53.2); Random (1,000 draws) (+38.5 pp, 95% interval +34.6 to +42.2), tie with Youngest (+3.5 pp, 95% interval -1.2 to +7.7).
- Pooled 2020 to 2023, share beating the actual signing, valued picks: ahead of a coin flip (50%) (+5.9 pp, 95% interval +2.7 to +8.9); Highest MV (+39.3 pp, 95% interval +35.8 to +42.6); Most minutes (+32.4 pp, 95% interval +28.7 to +35.8); Random (1,000 draws) (+19.1 pp, 95% interval +16.2 to +21.7), tie with Youngest (-0.7 pp, 95% interval -4.3 to +2.8).
- Pooled 2020 to 2023, share beating the actual signing, leavers as losses: ahead of Highest MV (+39.0 pp, 95% interval +35.4 to +42.2); Most minutes (+30.3 pp, 95% interval +27.1 to +33.5); Random (1,000 draws) (+25.2 pp, 95% interval +22.1 to +27.9), tie with a coin flip (50%) (+1.8 pp, 95% interval -1.8 to +5.1); Youngest (+2.2 pp, 95% interval -1.5 to +5.7).

Agent minus baseline by window, median growth, valued picks:

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, -8.3 pp, 95% interval -61.5 to +155.0 | ahead, +148.8 pp, 95% interval +95.7 to +303.8 | tie, +8.9 pp, 95% interval -123.1 to +120.2 | ahead, +88.9 pp, 95% interval +38.1 to +246.2 | ahead, +96.8 pp, 95% interval +49.4 to +253.1 |
| 2021-07-01 | tie, +10.6 pp, 95% interval -37.5 to +50.0 | ahead, +107.5 pp, 95% interval +75.0 to +139.3 | tie, +30.0 pp, 95% interval -2.2 to +60.0 | ahead, +105.0 pp, 95% interval +75.0 to +135.0 | ahead, +75.6 pp, 95% interval +42.9 to +105.1 |
| 2022-07-01 | ahead, +81.0 pp, 95% interval +34.9 to +133.3 | ahead, +166.7 pp, 95% interval +123.8 to +203.9 | tie, -16.7 pp, 95% interval -133.3 to +40.1 | ahead, +150.0 pp, 95% interval +107.1 to +186.7 | ahead, +125.8 pp, 95% interval +84.1 to +160.8 |
| 2023-07-01 | ahead, +80.0 pp, 95% interval +20.2 to +148.7 | ahead, +173.3 pp, 95% interval +113.8 to +233.3 | tie, -26.7 pp, 95% interval -66.7 to +66.7 | ahead, +173.3 pp, 95% interval +110.5 to +233.3 | ahead, +136.1 pp, 95% interval +74.1 to +196.2 |

Agent minus baseline by window, share beating the position median, valued picks:

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, +6.5 pp, 95% interval -2.6 to +14.7 | ahead, +52.6 pp, 95% interval +41.7 to +62.9 | ahead, +14.1 pp, 95% interval +6.5 to +22.4 | ahead, +21.1 pp, 95% interval +8.3 to +33.9 | ahead, +28.5 pp, 95% interval +21.4 to +35.0 |
| 2021-07-01 | tie, -1.6 pp, 95% interval -10.5 to +7.4 | ahead, +46.6 pp, 95% interval +37.6 to +55.6 | behind, -11.8 pp, 95% interval -20.2 to -3.6 | ahead, +41.2 pp, 95% interval +28.3 to +52.8 | ahead, +21.2 pp, 95% interval +13.2 to +29.2 |
| 2022-07-01 | ahead, +16.2 pp, 95% interval +10.2 to +21.7 | ahead, +63.2 pp, 95% interval +54.9 to +70.4 | behind, -9.1 pp, 95% interval -14.3 to -4.7 | ahead, +58.1 pp, 95% interval +47.2 to +68.3 | ahead, +30.7 pp, 95% interval +25.2 to +35.5 |
| 2023-07-01 | ahead, +19.2 pp, 95% interval +13.3 to +24.8 | ahead, +61.1 pp, 95% interval +51.5 to +70.0 | ahead, +9.0 pp, 95% interval +0.3 to +18.2 | ahead, +60.0 pp, 95% interval +50.8 to +68.5 | ahead, +35.9 pp, 95% interval +30.4 to +40.6 |

Agent minus baseline by window, share beating the actual signing, valued picks (the Actual signing column is the agent's hit rate minus 50%):

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, -0.3 pp, 95% interval -8.0 to +7.5 | ahead, +37.7 pp, 95% interval +30.1 to +45.6 | tie, -1.2 pp, 95% interval -9.1 to +7.2 | ahead, +18.5 pp, 95% interval +10.0 to +27.0 | ahead, +17.0 pp, 95% interval +10.8 to +23.9 |
| 2021-07-01 | tie, -3.9 pp, 95% interval -11.3 to +3.1 | ahead, +31.9 pp, 95% interval +25.2 to +38.2 | tie, +0.3 pp, 95% interval -6.8 to +7.2 | ahead, +28.3 pp, 95% interval +20.9 to +35.1 | ahead, +13.9 pp, 95% interval +7.6 to +20.0 |
| 2022-07-01 | ahead, +10.4 pp, 95% interval +5.2 to +15.3 | ahead, +42.0 pp, 95% interval +35.2 to +47.9 | behind, -8.1 pp, 95% interval -13.3 to -3.2 | ahead, +33.2 pp, 95% interval +26.0 to +40.0 | ahead, +20.3 pp, 95% interval +15.4 to +24.5 |
| 2023-07-01 | ahead, +11.1 pp, 95% interval +5.4 to +16.9 | ahead, +42.3 pp, 95% interval +35.4 to +48.8 | tie, +3.8 pp, 95% interval -3.7 to +11.7 | ahead, +38.7 pp, 95% interval +32.0 to +45.1 | ahead, +21.2 pp, 95% interval +15.3 to +26.4 |

### Pick concentration

Distinct picks are (window, player) pairs. Top 10% share: the share of questions answered by the most reused tenth of a strategy's distinct picks. Pooled 2020 to 2023. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| Strategy | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 3,346 | 863 | 3.9 | 36.2% | 35 |
| Actual signing | 3,346 | 3,317 | 1.0 | 10.8% | 2 |
| Highest MV | 3,346 | 1,494 | 2.2 | 30.9% | 18 |
| Youngest | 3,346 | 265 | 12.6 | 51.8% | 157 |
| Most minutes | 3,346 | 351 | 9.5 | 44.2% | 121 |

Agent picks by window:

| As of | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 698 | 208 | 3.4 | 34.0% | 34 |
| 2019-07-01 | 830 | 258 | 3.2 | 34.8% | 23 |
| 2020-07-01 | 341 | 149 | 2.3 | 29.9% | 9 |
| 2021-07-01 | 767 | 213 | 3.6 | 34.3% | 25 |
| 2022-07-01 | 1,014 | 244 | 4.2 | 33.7% | 30 |
| 2023-07-01 | 1,224 | 257 | 4.8 | 36.3% | 35 |

### Coverage

80% interval coverage, whole pool, pooled: 78.8% (target 80%); on the agent's picks: 74.7%.

## Windows

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); training sizes from the window's model bundle (`train_models(con, as_of)`).

| As of | Signings | Priced | Solved | Empty pool | Distinct agent picks | Buyer in covered league | Signing in 900-min pool | Pool | Pool left | Signing valued over 365 days before | Train rows | Calibration rows | Runtime |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 773 | 708 | 698 | 10 | 208 | 65.1% | 40.3% | 3,987 | 10.4% | 1.7% | 9,543 | 3,129 | 384s |
| 2019-07-01 | 905 | 837 | 830 | 7 | 258 | 60.6% | 41.2% | 4,006 | 11.6% | 1.2% | 13,070 | 3,435 | 447s |
| 2020-07-01 | 376 | 343 | 341 | 2 | 149 | 58.0% | 29.4% | 3,636 | 6.2% | 2.3% | 16,735 | 3,345 | 89s |
| 2021-07-01 | 812 | 780 | 767 | 13 | 213 | 63.6% | 40.3% | 4,141 | 5.9% | 0.6% | 20,308 | 3,454 | 322s |
| 2022-07-01 | 1,079 | 1,029 | 1,014 | 15 | 244 | 58.3% | 40.2% | 3,872 | 18.7% | 0.2% | 23,849 | 3,338 | 417s |
| 2023-07-01 | 1,273 | 1,234 | 1,224 | 10 | 257 | 56.2% | 38.0% | 3,999 | 24.1% | 0.6% | 27,259 | 3,775 | 601s |

Signings: fee-paid, 1 July to 31 August, with a known sub_position. Priced: the player has a valuation before as_of. Empty pool: no candidate at that position within budget. Pool left: pool players with no valuation 24 months on. Signing valued over 365 days before: the real signing's latest valuation is older than the pool's recency limit; it is still priced from it.

## Baselines

Agent against five baselines, sign_one, per window. Each figure: questions solved in that window, outcomes 24 months after its as_of. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### As of 2018-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +128.6% | 86.0% | 54.8% | 5.0% | 48.2% | 2.32x | 663 |
| Actual signing | +94.9% | 79.0% | n/a | 0.9% | 32.0% | 2.88x | 692 |
| Highest MV | -34.6% | 24.5% | 12.5% | 21.8% | 41.1% | 4.21x | 546 |
| Youngest | +114.3% | 94.1% | 52.7% | 17.0% | 26.0% | 3.59x | 579 |
| Most minutes | +14.3% | 54.9% | 33.6% | 20.6% | 50.1% | 3.92x | 554 |
| Random (1,000 draws) | +6.1% (+0.0% to +13.1%) | 53.2% | 29.8% | 25.5% | 32.5% | 3.81x | 520 |

### As of 2019-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +138.6% | 80.9% | 52.3% | 8.3% | 43.6% | 2.33x | 761 |
| Actual signing | +85.6% | 77.2% | n/a | 5.3% | 30.9% | 2.60x | 786 |
| Highest MV | -20.5% | 25.9% | 13.5% | 20.8% | 39.7% | 3.59x | 657 |
| Youngest | +397.2% | 95.9% | 73.8% | 18.2% | 29.2% | 2.10x | 679 |
| Most minutes | +32.6% | 66.5% | 38.5% | 23.4% | 66.1% | 2.81x | 636 |
| Random (1,000 draws) | +10.8% (+6.1% to +19.3%) | 54.2% | 32.9% | 24.1% | 32.0% | 3.12x | 630 |

### As of 2020-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +122.2% | 87.2% | 49.7% | 4.1% | 42.2% | 3.68x | 327 |
| Actual signing | +130.5% | 80.7% | n/a | 1.5% | 29.5% | 3.45x | 336 |
| Highest MV | -26.6% | 34.5% | 12.0% | 18.5% | 35.0% | 4.59x | 278 |
| Youngest | +113.3% | 73.1% | 50.9% | 4.1% | 37.4% | 3.64x | 327 |
| Most minutes | +33.3% | 66.1% | 31.2% | 17.9% | 55.3% | 5.20x | 280 |
| Random (1,000 draws) | +25.4% (+12.3% to +33.3%) | 58.7% | 32.7% | 15.3% | 35.8% | 4.52x | 289 |

### As of 2021-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +80.0% | 72.9% | 46.1% | 3.8% | 35.1% | 2.76x | 738 |
| Actual signing | +69.4% | 74.5% | n/a | 0.4% | 30.3% | 2.95x | 764 |
| Highest MV | -27.5% | 26.3% | 14.2% | 13.7% | 36.7% | 3.96x | 662 |
| Youngest | +50.0% | 84.7% | 45.8% | 2.2% | 25.3% | 3.33x | 750 |
| Most minutes | -25.0% | 31.7% | 17.9% | 4.7% | 47.3% | 3.67x | 731 |
| Random (1,000 draws) | +4.4% (+0.0% to +12.5%) | 51.7% | 32.2% | 14.5% | 28.5% | 3.48x | 655 |

### As of 2022-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +133.3% | 84.2% | 60.4% | 5.9% | 39.7% | 3.75x | 954 |
| Actual signing | +52.4% | 68.0% | n/a | 0.9% | 29.5% | 4.14x | 1005 |
| Highest MV | -33.3% | 21.0% | 18.4% | 29.9% | 40.5% | 5.04x | 711 |
| Youngest | +150.0% | 93.2% | 68.5% | 22.9% | 32.2% | 3.67x | 782 |
| Most minutes | -16.7% | 26.0% | 27.2% | 22.0% | 50.2% | 5.12x | 791 |
| Random (1,000 draws) | +7.5% (+0.0% to +11.1%) | 53.5% | 40.1% | 35.3% | 32.4% | 4.49x | 656 |

### As of 2023-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +140.0% | 88.2% | 61.1% | 18.4% | 39.5% | 2.39x | 999 |
| Actual signing | +60.0% | 69.0% | n/a | 7.2% | 27.6% | 3.54x | 1136 |
| Highest MV | -33.3% | 27.1% | 18.8% | 43.4% | 36.2% | 4.03x | 693 |
| Youngest | +166.7% | 79.2% | 57.3% | 18.7% | 35.0% | 3.43x | 995 |
| Most minutes | -33.3% | 28.2% | 22.5% | 20.0% | 52.1% | 4.20x | 979 |
| Random (1,000 draws) | +3.9% (+0.0% to +11.1%) | 52.2% | 39.9% | 43.7% | 30.1% | 4.00x | 689 |

### Pooled, all windows (2018 to 2023)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +116.7% | 83.1% | 55.1% | 8.9% | 41.0% | 2.75x | 4442 |
| Actual signing | +69.7% | 73.3% | n/a | 3.2% | 29.7% | 3.26x | 4719 |
| Highest MV | -32.4% | 25.7% | 15.3% | 27.2% | 38.4% | 4.18x | 3547 |
| Youngest | +132.0% | 87.2% | 58.8% | 15.6% | 30.8% | 3.28x | 4112 |
| Most minutes | -14.3% | 40.9% | 27.3% | 18.5% | 53.3% | 4.05x | 3971 |
| Random (1,000 draws) | +7.6% (+6.1% to +11.1%) | 53.4% | 35.0% | 29.4% | 31.4% | 3.82x | 3440 |

### Subsets (2020 to 2023)

Median growth, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|
| All questions | 3,346 | +110.5% | +65.0% | -33.3% | +100.0% | -20.0% | +7.3% |
| Buyer in a covered league | 1,978 | +105.1% | +60.0% | -33.3% | +100.0% | -20.0% | +5.3% |
| Buyer outside the covered leagues | 1,368 | +140.0% | +71.4% | -33.3% | +100.0% | -20.0% | +10.4% |
| Actual signing in the 900-minute pool | 1,298 | +100.0% | +25.0% | -33.3% | +106.7% | -16.7% | +3.4% |
| Actual signing outside the pool | 2,048 | +133.3% | +100.0% | -33.3% | +100.0% | -20.0% | +10.2% |

Share beating the position median, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|
| All questions | 3,346 | 83.1% | 71.2% | 25.9% | 83.8% | 32.3% | 53.3% |
| Buyer in a covered league | 1,978 | 81.1% | 69.9% | 26.8% | 83.8% | 30.6% | 52.1% |
| Buyer outside the covered leagues | 1,368 | 86.3% | 73.0% | 24.3% | 83.7% | 35.0% | 55.1% |
| Actual signing in the 900-minute pool | 1,298 | 81.5% | 60.3% | 27.5% | 84.9% | 28.7% | 51.2% |
| Actual signing outside the pool | 2,048 | 84.2% | 78.2% | 24.5% | 83.0% | 34.9% | 54.8% |

Share beating the actual signing, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|
| All questions | 3,346 | 55.9% | n/a | 16.6% | 56.6% | 23.5% | 36.8% |
| Buyer in a covered league | 1,978 | 53.8% | n/a | 15.9% | 57.2% | 23.1% | 37.0% |
| Buyer outside the covered leagues | 1,368 | 59.4% | n/a | 17.7% | 55.7% | 24.1% | 36.5% |
| Actual signing in the 900-minute pool | 1,298 | 59.4% | n/a | 17.4% | 64.8% | 29.2% | 43.6% |
| Actual signing outside the pool | 2,048 | 53.3% | n/a | 15.8% | 50.6% | 19.4% | 31.7% |

The agent chooses only from the 900-minute pool; most real signings come from outside it. The row "Actual signing in the 900-minute pool" compares like with like: every strategy chose from the same players.

#### Like for like with intervals (1,298 questions whose real signing was in the pool)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +100.0% (+77.8 to +114.3) | 81.5% (77.3 to 85.4) | 59.4% (55.6 to 63.3) | 2.5% (1.1 to 4.5) | 44.7% (41.0 to 48.1) | 2.71x (2.36 to 3.17) |
| Actual signing | +25.0% (+17.3 to +33.3) | 60.3% (57.6 to 63.0) | n/a | 2.3% (1.6 to 3.2) | 43.9% (42.1 to 45.6) | 3.50x (3.12 to 3.88) |
| Highest MV | -33.3% (-33.3 to -25.0) | 27.5% (23.9 to 31.3) | 17.4% (14.6 to 20.2) | 16.4% (13.3 to 19.9) | 45.0% (42.5 to 47.4) | 4.03x (3.60 to 4.36) |
| Youngest | +106.7% (+86.7 to +150.0) | 84.9% (81.1 to 88.0) | 64.8% (61.1 to 68.1) | 7.4% (5.0 to 10.2) | 37.4% (34.1 to 41.1) | 3.36x (2.97 to 3.75) |
| Most minutes | -16.7% (-25.0 to -16.7) | 28.7% (24.1 to 33.9) | 29.2% (25.9 to 32.9) | 11.7% (8.5 to 15.2) | 57.4% (53.7 to 60.6) | 3.89x (3.47 to 4.23) |
| Random (1,000 draws) | +3.4% (+2.5 to +4.6) | 51.2% (50.8 to 51.6) | 43.6% (41.9 to 45.2) | 24.6% (23.1 to 26.1) | 34.3% (33.8 to 34.8) | 3.65x (3.28 to 4.02) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +75.0 pp, 95% interval +51.1 to +92.6 | ahead, +21.2 pp, 95% interval +15.8 to +25.6 | ahead, +9.4 pp, 95% interval +5.6 to +13.3 | tie, +0.2 pp, 95% interval -1.3 to +2.1 | tie, +0.8 pp, 95% interval -2.8 to +4.3 | ahead, -0.79x, 95% interval -1.14 to -0.47 |
| Highest MV | ahead, +133.3 pp, 95% interval +105.0 to +146.7 | ahead, +54.0 pp, 95% interval +48.6 to +58.9 | ahead, +42.0 pp, 95% interval +37.7 to +46.5 | ahead, -13.9 pp, 95% interval -17.1 to -10.7 | tie, -0.3 pp, 95% interval -4.5 to +3.3 | ahead, -1.32x, 95% interval -1.68 to -0.92 |
| Youngest | tie, -6.7 pp, 95% interval -50.0 to +17.6 | tie, -3.4 pp, 95% interval -8.4 to +2.0 | behind, -5.3 pp, 95% interval -9.8 to -0.8 | ahead, -4.9 pp, 95% interval -7.6 to -2.3 | ahead, +7.3 pp, 95% interval +3.2 to +11.2 | ahead, -0.65x, 95% interval -1.01 to -0.31 |
| Most minutes | ahead, +116.7 pp, 95% interval +94.4 to +138.3 | ahead, +52.8 pp, 95% interval +45.9 to +58.9 | ahead, +30.2 pp, 95% interval +25.3 to +34.9 | ahead, -9.2 pp, 95% interval -12.8 to -5.8 | behind, -12.7 pp, 95% interval -16.6 to -8.7 | ahead, -1.18x, 95% interval -1.53 to -0.80 |
| Random (1,000 draws) | ahead, +96.6 pp, 95% interval +74.1 to +110.8 | ahead, +30.3 pp, 95% interval +26.0 to +34.2 | ahead, +15.9 pp, 95% interval +12.3 to +19.2 | ahead, -22.0 pp, 95% interval -23.7 to -19.9 | ahead, +10.4 pp, 95% interval +6.8 to +13.7 | ahead, -0.94x, 95% interval -1.29 to -0.63 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +92.9% (+75.0 to +113.3) | 79.4% (74.9 to 83.4) | 58.9% (55.1 to 62.8) | 2.5% (1.1 to 4.5) | 44.7% (41.0 to 48.1) | 2.77x (2.43 to 3.25) |
| Actual signing | +20.0% (+13.3 to +33.3) | 58.9% (56.0 to 61.7) | n/a | 2.3% (1.6 to 3.2) | 43.9% (42.1 to 45.6) | 3.52x (3.17 to 3.94) |
| Highest MV | -40.0% (-42.9 to -33.3) | 23.0% (19.7 to 26.1) | 15.5% (13.0 to 18.1) | 16.4% (13.3 to 19.9) | 45.0% (42.5 to 47.4) | 4.36x (4.06 to 4.75) |
| Youngest | +89.2% (+86.7 to +110.0) | 78.6% (74.2 to 82.5) | 60.8% (57.2 to 64.5) | 7.4% (5.0 to 10.2) | 37.4% (34.1 to 41.1) | 3.56x (3.14 to 3.92) |
| Most minutes | -25.0% (-33.3 to -16.7) | 25.3% (21.0 to 30.0) | 27.2% (24.2 to 30.6) | 11.7% (8.5 to 15.2) | 57.4% (53.7 to 60.6) | 3.98x (3.64 to 4.35) |
| Random (1,000 draws) | -22.8% (-24.9 to -20.7) | 38.6% (37.9 to 39.3) | 34.0% (32.6 to 35.3) | 24.6% (23.1 to 26.1) | 34.3% (33.8 to 34.8) | 3.89x (3.52 to 4.27) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +72.9 pp, 95% interval +50.0 to +93.1 | ahead, +20.5 pp, 95% interval +14.9 to +25.2 | ahead, +8.9 pp, 95% interval +5.1 to +12.8 | tie, +0.2 pp, 95% interval -1.3 to +2.1 | tie, +0.8 pp, 95% interval -2.8 to +4.3 | ahead, -0.74x, 95% interval -1.13 to -0.44 |
| Highest MV | ahead, +132.9 pp, 95% interval +111.1 to +153.3 | ahead, +56.5 pp, 95% interval +51.2 to +61.2 | ahead, +43.4 pp, 95% interval +39.2 to +47.9 | ahead, -13.9 pp, 95% interval -17.1 to -10.7 | tie, -0.3 pp, 95% interval -4.5 to +3.3 | ahead, -1.58x, 95% interval -1.95 to -1.24 |
| Youngest | tie, +3.7 pp, 95% interval -23.3 to +23.3 | tie, +0.8 pp, 95% interval -4.5 to +6.4 | tie, -1.9 pp, 95% interval -6.4 to +2.7 | ahead, -4.9 pp, 95% interval -7.6 to -2.3 | ahead, +7.3 pp, 95% interval +3.2 to +11.2 | ahead, -0.79x, 95% interval -1.14 to -0.40 |
| Most minutes | ahead, +117.9 pp, 95% interval +100.0 to +143.3 | ahead, +54.1 pp, 95% interval +47.3 to +59.9 | ahead, +31.7 pp, 95% interval +26.9 to +36.4 | ahead, -9.2 pp, 95% interval -12.8 to -5.8 | behind, -12.7 pp, 95% interval -16.6 to -8.7 | ahead, -1.21x, 95% interval -1.58 to -0.82 |
| Random (1,000 draws) | ahead, +115.7 pp, 95% interval +97.3 to +135.6 | ahead, +40.8 pp, 95% interval +36.1 to +44.8 | ahead, +25.0 pp, 95% interval +21.4 to +28.4 | ahead, -22.0 pp, 95% interval -23.7 to -19.9 | ahead, +10.4 pp, 95% interval +6.8 to +13.7 | ahead, -1.11x, 95% interval -1.48 to -0.76 |

## Squad fill

One question per club with 2 or more priced signings in the window: slots are their positions, the budget their total proxied price. Every strategy works to that one shared budget: the agent solves the MILP; each baseline fills the slots in signing order, taking its rule's best candidate (Random: a uniform draw) among those whose price still leaves enough budget to fill the remaining slots with the cheapest players at their positions; no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. Intervals: bootstrap over club-windows, 1,000 resamples, seed 0. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### Pooled (2020 to 2023), 769 club-windows

Valued members only (members that left are dropped from growth and beat rate; regret only where no member left):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +195.5% (+173.3 to +213.6) | 85.2% (83.5 to 86.8) | 70.2% (66.9 to 73.5) | 14.5% (13.0 to 16.0) | 35.6% (34.2 to 37.0) | 4.61x (4.20 to 4.93) |
| Actual signing | +76.4% (+70.2 to +88.6) | 71.7% (69.6 to 73.9) | n/a | 2.7% (1.9 to 3.4) | 30.3% (28.5 to 31.9) | 6.15x (5.77 to 6.38) |
| Highest MV | -20.0% (-25.0 to -15.2) | 30.2% (27.7 to 32.9) | 17.4% (14.7 to 20.3) | 43.1% (41.1 to 45.2) | 30.3% (29.0 to 31.6) | 5.92x (5.14 to 6.52) |
| Youngest | +137.9% (+122.6 to +146.7) | 82.6% (80.8 to 84.1) | 61.0% (57.3 to 64.6) | 10.9% (9.6 to 12.4) | 33.7% (32.5 to 35.0) | 5.72x (5.43 to 6.08) |
| Most minutes | -14.5% (-17.2 to -11.1) | 32.9% (30.6 to 35.1) | 19.5% (16.8 to 22.5) | 19.1% (17.4 to 20.9) | 50.5% (49.1 to 52.0) | 6.52x (6.08 to 7.08) |
| Random (1,000 draws) | +14.2% (+12.7 to +14.6) | 51.5% (51.2 to 51.8) | 30.9% (29.1 to 32.8) | 27.4% (26.5 to 28.5) | 33.3% (32.9 to 33.7) | 6.27x (5.90 to 6.60) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +119.1 pp, 95% interval +94.0 to +139.1 | ahead, +13.5 pp, 95% interval +10.5 to +16.2 | ahead, +20.2 pp, 95% interval +16.9 to +23.5 | behind, +11.8 pp, 95% interval +10.2 to +13.5 | ahead, +5.3 pp, 95% interval +3.3 to +7.4 | ahead, -1.54x, 95% interval -1.88 to -1.18 |
| Highest MV | ahead, +215.5 pp, 95% interval +191.9 to +234.4 | ahead, +55.0 pp, 95% interval +51.7 to +58.2 | ahead, +52.8 pp, 95% interval +49.0 to +56.6 | ahead, -28.6 pp, 95% interval -30.8 to -26.6 | ahead, +5.3 pp, 95% interval +3.6 to +6.9 | ahead, -1.31x, 95% interval -1.93 to -0.62 |
| Youngest | ahead, +57.6 pp, 95% interval +35.8 to +78.2 | ahead, +2.6 pp, 95% interval +0.3 to +4.8 | ahead, +9.1 pp, 95% interval +5.7 to +12.8 | behind, +3.5 pp, 95% interval +1.8 to +5.3 | ahead, +1.8 pp, 95% interval +0.3 to +3.4 | ahead, -1.11x, 95% interval -1.49 to -0.80 |
| Most minutes | ahead, +210.0 pp, 95% interval +186.7 to +227.9 | ahead, +52.4 pp, 95% interval +49.4 to +55.1 | ahead, +50.7 pp, 95% interval +47.0 to +54.7 | ahead, -4.6 pp, 95% interval -6.5 to -2.5 | behind, -14.9 pp, 95% interval -16.5 to -13.3 | ahead, -1.91x, 95% interval -2.44 to -1.52 |
| Random (1,000 draws) | ahead, +181.3 pp, 95% interval +160.0 to +199.8 | ahead, +33.7 pp, 95% interval +31.9 to +35.4 | ahead, +39.3 pp, 95% interval +36.7 to +42.1 | ahead, -12.9 pp, 95% interval -14.4 to -11.6 | ahead, +2.3 pp, 95% interval +1.0 to +3.5 | ahead, -1.66x, 95% interval -2.03 to -1.33 |

Leavers counted as losses (a member that left is worth 0 at 24 months, never beats, creates minus its price):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +176.3% (+162.7 to +195.9) | 72.5% (70.7 to 74.4) | 68.4% (65.1 to 71.8) | 14.5% (13.0 to 16.0) | 35.6% (34.2 to 37.0) | 5.16x (4.92 to 5.43) |
| Actual signing | +72.2% (+65.3 to +83.3) | 69.8% (67.7 to 71.9) | n/a | 2.7% (1.9 to 3.4) | 30.3% (28.5 to 31.9) | 6.28x (5.94 to 6.54) |
| Highest MV | -33.3% (-38.6 to -27.8) | 17.1% (15.5 to 18.8) | 15.9% (13.3 to 18.5) | 43.1% (41.1 to 45.2) | 30.3% (29.0 to 31.6) | 7.44x (7.13 to 7.78) |
| Youngest | +123.0% (+110.2 to +137.9) | 73.8% (71.8 to 75.5) | 59.3% (55.9 to 62.8) | 10.9% (9.6 to 12.4) | 33.7% (32.5 to 35.0) | 6.26x (5.94 to 6.59) |
| Most minutes | -25.0% (-28.2 to -20.0) | 26.3% (24.4 to 28.1) | 17.0% (14.4 to 19.8) | 19.1% (17.4 to 20.9) | 50.5% (49.1 to 52.0) | 7.23x (6.98 to 7.62) |
| Random (1,000 draws) | -6.3% (-8.1 to -5.2) | 37.3% (36.8 to 37.9) | 25.7% (24.1 to 27.5) | 27.4% (26.5 to 28.5) | 33.3% (32.9 to 33.7) | 7.09x (6.84 to 7.41) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +104.1 pp, 95% interval +86.4 to +123.5 | tie, +2.8 pp, 95% interval -0.4 to +5.7 | ahead, +18.4 pp, 95% interval +15.1 to +21.8 | behind, +11.8 pp, 95% interval +10.2 to +13.5 | ahead, +5.3 pp, 95% interval +3.3 to +7.4 | ahead, -1.12x, 95% interval -1.37 to -0.83 |
| Highest MV | ahead, +209.7 pp, 95% interval +194.2 to +229.5 | ahead, +55.4 pp, 95% interval +52.9 to +57.7 | ahead, +52.5 pp, 95% interval +48.8 to +56.3 | ahead, -28.6 pp, 95% interval -30.8 to -26.6 | ahead, +5.3 pp, 95% interval +3.6 to +6.9 | ahead, -2.28x, 95% interval -2.52 to -1.99 |
| Youngest | ahead, +53.3 pp, 95% interval +33.6 to +72.2 | tie, -1.3 pp, 95% interval -3.4 to +0.9 | ahead, +9.1 pp, 95% interval +5.7 to +12.6 | behind, +3.5 pp, 95% interval +1.8 to +5.3 | ahead, +1.8 pp, 95% interval +0.3 to +3.4 | ahead, -1.10x, 95% interval -1.35 to -0.81 |
| Most minutes | ahead, +201.3 pp, 95% interval +186.7 to +220.9 | ahead, +46.2 pp, 95% interval +43.7 to +48.8 | ahead, +51.4 pp, 95% interval +47.7 to +55.3 | ahead, -4.6 pp, 95% interval -6.5 to -2.5 | behind, -14.9 pp, 95% interval -16.5 to -13.3 | ahead, -2.07x, 95% interval -2.36 to -1.86 |
| Random (1,000 draws) | ahead, +182.6 pp, 95% interval +169.5 to +201.3 | ahead, +35.2 pp, 95% interval +33.3 to +37.0 | ahead, +42.7 pp, 95% interval +40.0 to +45.6 | ahead, -12.9 pp, 95% interval -14.4 to -11.6 | ahead, +2.3 pp, 95% interval +1.0 to +3.5 | ahead, -1.93x, 95% interval -2.17 to -1.72 |

Club-windows where a strategy left a slot empty (no feasible candidate under the shared budget): Agent 0, Highest MV 0, Youngest 0, Most minutes 0.

By window, valued members only (point estimates):

| As of | Club-windows | Agent growth | Actual growth | Youngest growth | Random growth | Agent beats actual | Agent regret | n | Actual regret | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 163 | +302.3% | +141.3% | +150.0% | +12.9% | 77.8% | 4.02x | 122 | 5.79x | 159 |
| 2019-07-01 | 209 | +192.5% | +91.3% | +287.8% | +15.9% | 64.4% | 3.20x | 148 | 4.19x | 190 |
| 2020-07-01 | 77 | +168.6% | +147.2% | +140.9% | +23.3% | 62.3% | 5.40x | 63 | 6.19x | 76 |
| 2021-07-01 | 177 | +130.8% | +92.6% | +94.7% | +12.6% | 60.5% | 4.55x | 136 | 4.93x | 174 |
| 2022-07-01 | 230 | +180.0% | +66.2% | +125.4% | +14.9% | 75.1% | 5.56x | 161 | 7.40x | 226 |
| 2023-07-01 | 285 | +246.1% | +72.3% | +189.5% | +13.0% | 74.5% | 3.51x | 137 | 5.94x | 234 |

Valued-members regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it); the leavers-as-losses table above has no such gap.

## Calibration

p_beat_pool is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months). Players who left the covered leagues have no label; their share is reported beside each table. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets), outcomes 24 months after each window's as_of.

### Agent picks, all windows (2018 to 2023), one row per window and player

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 17.2% | 50.0% | 4 |
| 0.2 to 0.4 | 33.1% | 41.7% | 12 |
| 0.4 to 0.6 | 52.7% | 69.8% | 53 |
| 0.6 to 0.8 | 72.0% | 76.9% | 562 |
| 0.8 to 1.0 | 87.1% | 81.6% | 591 |

Left share of agent picks (no label, excluded above): 8.9% of 4,874 picks (every question).
Mean predicted p_left of those picks: 7.0%.

### Agent picks, every question (a player picked for several questions counts each time)

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 17.5% | 40.0% | 5 |
| 0.2 to 0.4 | 32.8% | 65.6% | 32 |
| 0.4 to 0.6 | 53.2% | 75.9% | 87 |
| 0.6 to 0.8 | 72.8% | 79.2% | 1502 |
| 0.8 to 1.0 | 87.4% | 85.7% | 2816 |

### Whole pool, all windows

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 11.0% | 13.8% | 3770 |
| 0.2 to 0.4 | 30.8% | 31.8% | 3465 |
| 0.4 to 0.6 | 50.4% | 53.7% | 5063 |
| 0.6 to 0.8 | 68.3% | 67.4% | 6835 |
| 0.8 to 1.0 | 86.5% | 78.6% | 1464 |

### ECE by year group

ECE over 5 quantile bins of the prediction (count-weighted |mean predicted - observed|), Task 5's definition. 2018 to 2020 are outside the years used to choose the beat label and to leave p_fit uncalibrated; 2021 to 2023 are inside them.

| Prediction | ECE 2018 to 2020 | n | ECE 2021 to 2023 | n |
|---|---:|---:|---:|---:|
| p_beat_pool, whole pool | 0.036 | 10,519 | 0.015 | 10,078 |
| p_beat_pool, agent picks | 0.095 | 576 | 0.034 | 646 |
| p_fit, whole cohort | 0.037 | 11,526 | 0.010 | 11,889 |
| p_left, whole pool | 0.031 | 11,629 | 0.113 | 12,012 |

Higher ECE in 2018 to 2020 than in 2021 to 2023 for: p_beat_pool, whole pool; p_beat_pool, agent picks; p_fit, whole cohort. Lower in 2018 to 2020 for: p_left, whole pool. The early bundles also train on fewer cohorts (3 to 5 against 6 to 8), so for the predictions that calibrate worse early, this split cannot tell a choice tuned to the later years from thinner training.

| As of | p_beat_pool, whole pool | p_beat_pool, agent picks | p_fit, whole cohort | p_left, whole pool |
|---|---:|---:|---:|---:|
| 2018-07-01 | 0.031 | 0.027 | 0.033 | 0.023 |
| 2019-07-01 | 0.052 | 0.124 | 0.053 | 0.039 |
| 2020-07-01 | 0.052 | 0.178 | 0.065 | 0.057 |
| 2021-07-01 | 0.035 | 0.076 | 0.015 | 0.006 |
| 2022-07-01 | 0.027 | 0.079 | 0.020 | 0.156 |
| 2023-07-01 | 0.026 | 0.048 | 0.011 | 0.183 |

### 80% interval coverage

| As of | Whole pool | n | Agent picks | n | Calibration cohort (out of fold) |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 82.3% | 3,573 | 68.5% | 663 | 80.1% |
| 2019-07-01 | 79.5% | 3,541 | 74.1% | 761 | 80.3% |
| 2020-07-01 | 74.3% | 3,410 | 65.4% | 327 | 80.0% |
| 2021-07-01 | 81.6% | 3,896 | 77.1% | 738 | 80.1% |
| 2022-07-01 | 79.8% | 3,147 | 76.4% | 954 | 80.0% |
| 2023-07-01 | 79.2% | 3,036 | 74.4% | 999 | 80.0% |
| Pooled | 79.5% | 20,603 | 73.7% | 4,442 |  |

The agent's picks are a selected subset (the solver favours high forecasts), so their coverage can differ from the pool's. The panel's coverage figure is the agent-picks one, every question counted, all windows; the whole-pool figure measures the intervals themselves.

## Definitions

- Growth: ln(value 24 months on / as-of value), less the median of the same quantity over every valued player in that window's pool; the median over picks is converted to a fraction, exp(x) - 1. Picks that left are excluded and counted in the left share.
- Beats position median: `beat_label`, growth above the median of the same sub_position in the window's pool (valued players). Real signings outside the pool are compared with the same median.
- Beats actual signing: share of questions, both players still valued, where the pick's growth is higher.
- Left covered leagues: no valuation in the 24-month window (as_of + 640 to 820 days).
- Minutes share: domestic league minutes in the season after as_of over 90 x league games of the club the player played most league minutes for; 0 if no covered league minutes. Agent picks did not move, so this is their minutes at their real club.
- Regret: (best value created in the valued affordable pool - the pick's value created) / budget, value created = 24-month value - proxied price; median over questions with a valued pick. Negative for an actual signing from outside the pool that beat everything in it.
- Random: 1,000 uniform draws per question from the affordable pool, seed 7; each metric is computed per draw and averaged over draws. In the per-window and all-window Baselines tables the bracket after its growth is the 5th to 95th percentile across draws, not a confidence interval; in the Headline tables the bracket is the bootstrap interval.
- 95% intervals: cluster bootstrap, 1,000 resamples, numpy seed 0. sign_one resamples (window, agent pick) clusters, because one player answers many questions; squad_fill resamples club-windows. Every strategy and every agent-minus-baseline difference is computed on the same resample. Random's medians use its first 100 draws in the bootstrap. Baselines' own reuse of a player is not resampled as a block, so their intervals are if anything too narrow, which favours a tie verdict over a win for the agent.
- Ahead, behind, tie: ahead or behind only when the 95% interval of agent minus baseline excludes zero, else tie. For beats actual signing the agent is compared with 50%.
- Leavers counted as losses: growth -100% (ln value ratio minus infinity), never beats the position median, loses to a still-valued real signing, value created = minus the proxied price. Questions where both players left are dropped from the hit rate.
- Once per distinct pick: each question weighted 1 / (questions answered by the same strategy with the same player in the same window); valued basis.
- Price: as-of market value x median fee/value ratio over fee-paid transfers before as_of (`backend/data/price.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.

## Caveats

- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on 3,129 rows (2018), 3,435 rows (2019) (bundle cohort sizes).
- Two Task 5 choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so the reader can see whether those choices hold outside the years used to make them.
- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.
- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it (see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like.
- The agent repeats players: one strong, cheap player can be the pick for many questions at his position (see Pick concentration), and Youngest repeats more. The effective sample is the number of distinct picks, not the number of questions; the intervals resample whole picks and the "once per distinct pick" table reweights them. Reliability tables show distinct picks.
- Left share of the pool rises across windows (2018 10.4%, 2019 11.6%, 2020 6.2%, 2021 5.9%, 2022 18.7%, 2023 24.1%; pool players with no valuation in as_of + 640 to 820 days). Part of this may be the snapshot updating values less often in recent years rather than players leaving the covered leagues; the cause is not verified. The leavers-as-losses tables show how much the headline depends on it.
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
