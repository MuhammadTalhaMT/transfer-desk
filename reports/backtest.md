# Walk-forward backtest

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Windows as of 1 July 2018 to 2023; questions are real fee-paid signings dated 1 July to 31 August; outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). Generated 2026-11-25 by `uv run tda backtest`; window compute time 32.0 minutes in total.

Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee/value ratio fitted on fees before as_of). Baselines choose from the same affordable pool. Models are retrained per window on outcomes dated before its as_of. Definitions are at the end.

## What the agent is and is not better at (2020 to 2023)

Read from the 95% intervals below (bootstrap that resamples a reused player as one block on both sides of each comparison, 1,000 resamples, seed 0). A difference counts as a lead only when its interval excludes zero; otherwise it is a tie. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2020 to 2023; outcomes 24 months later.

- Against the clubs' real signings the agent leads them on median growth: +110.5% against +65.0% (+45.5 pp, 95% interval +26.2 to +78.5). Counting picks that left as losses it leads them: +90.5% against +60.0% (+30.5 pp, 95% interval +11.1 to +57.6).
- Question by question the margin is thin. The agent's pick grew more than the real signing in 55.9% (52.6 to 59.1) of questions where both were still valued (more often than not), and in 51.8% (48.4 to 55.1) when a pick that left counts as a loss (no more often than a coin flip). Its picks leave the covered leagues more often than the real signings (9.8% against 3.1%; +6.7 pp, 95% interval +3.7 to +10.0).
- Against the one-line rule "sign the youngest affordable player" the agent is statistically tied on growth, beat rate and hit rate, with leavers excluded and with leavers as losses. Leavers excluded: tie on median growth (+10.5 pp, 95% interval -52.4 to +46.7); share beating the position median (-0.7 pp, 95% interval -8.8 to +9.3); share beating the actual signing (-0.7 pp, 95% interval -7.0 to +5.6); ahead on none; behind on none. Leavers as losses: tie on median growth (+12.7 pp, 95% interval -40.0 to +50.0); share beating the position median (+3.5 pp, 95% interval -5.4 to +13.6); share beating the actual signing (+2.2 pp, 95% interval -4.2 to +8.6); ahead on none; behind on none.
- Counted once per distinct pick, Youngest's median growth is +90.5% against the agent's +77.8% (agent minus Youngest -12.7 pp, 95% interval -38.5 to +7.1, tie).
- Where the intervals support a real edge over Youngest: minutes share (+6.6 pp, 95% interval +0.5 to +13.3). Ties: share leaving the covered leagues (-4.9 pp, 95% interval -12.5 to +1.4); median regret (-0.50x, 95% interval -0.95 to +0.08). Behind: none. Regret with leavers as losses: ahead (-0.67x, 95% interval -1.11 to -0.16). Weighted once per distinct pick: ahead on share leaving the covered leagues (-13.1 pp, 95% interval -17.7 to -8.6); minutes share (+14.0 pp, 95% interval +10.1 to +17.7); tie on none; behind on median regret (+0.72x, 95% interval +0.32 to +1.21).
- Against the other baselines: Highest MV: ahead on growth, beat rate and hit rate in both views; Most minutes: ahead on growth, beat rate and hit rate in both views; Random (1,000 draws): ahead on growth, beat rate and hit rate in both views.
- squad_fill (769 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: the agent is ahead of the clubs' actual squads (+104.1 pp, 95% interval +31.4 to +178.4) and tied with Youngest (+53.3 pp, 95% interval -18.5 to +116.3). Agent squads lose a larger share of members than the actual squads (14.5% against 2.7%; +11.8 pp, 95% interval +6.1 to +19.0) and about the same share of members as Youngest, a tie (14.5% against 10.9%; +3.5 pp, 95% interval -3.1 to +11.9).
- squad_fill against Youngest, valued members: +57.6 pp, 95% interval -15.7 to +117.7 (tie). The interval resamples players shared across club-windows (one agent pick sits in up to 58 portfolios). By window, the agent's median squad growth is above Youngest's in 4 of 4 headline windows; too few windows to test, so this is not evidence of a lead.
- The agent reuses players: 3,346 questions are answered by 863 distinct (window, player) picks; the top 10% of picks (86) answer 36.2% of questions, one player up to 35. Youngest reuses more than the agent (12.6 questions per pick against 3.9). Every interval resamples a reused player as one block, on both sides of a comparison, so this reuse widens the intervals instead of counting as independent evidence.

## Headline (2020 to 2023)

sign_one, 3,346 questions pooled over the windows as of 1 July 2020 to 2023, 836 resampled groups for the agent (questions linked by a shared agent pick or real signing); agent minus Actual signing 836, Highest MV 714, Youngest 212, Most minutes 244 groups. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Each cell: point estimate, then its 95% interval in brackets (percent, or multiples of the budget for regret).

### Valued picks (picks that left are excluded and counted in the left share)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +110.5% (+90.5 to +140.0) | 83.1% (79.9 to 86.5) | 55.9% (52.6 to 59.1) | 9.8% (6.8 to 13.2) | 38.8% (35.5 to 42.2) | 3.00x (2.60 to 3.50) |
| Actual signing | +65.0% (+57.9 to +66.7) | 71.2% (69.7 to 72.8) | n/a | 3.1% (2.6 to 3.7) | 29.0% (28.0 to 30.0) | 3.53x (3.40 to 3.67) |
| Highest MV | -33.3% (-33.3 to -25.9) | 25.9% (22.8 to 29.0) | 16.6% (14.8 to 18.4) | 29.9% (26.6 to 33.4) | 37.5% (35.4 to 39.6) | 4.40x (4.16 to 4.78) |
| Youngest | +100.0% (+66.7 to +166.7) | 83.8% (74.3 to 91.3) | 56.6% (50.3 to 62.8) | 14.7% (7.5 to 24.0) | 32.2% (25.6 to 38.6) | 3.50x (2.95 to 3.92) |
| Most minutes | -20.0% (-33.3 to -6.7) | 32.3% (24.2 to 41.7) | 23.5% (19.0 to 28.4) | 16.9% (11.8 to 24.3) | 50.7% (44.2 to 57.3) | 4.40x (3.67 to 5.09) |
| Random (1,000 draws) | +7.3% (+5.8 to +8.9) | 53.3% (52.6 to 54.0) | 36.8% (35.4 to 38.2) | 31.6% (29.8 to 33.3) | 31.0% (30.3 to 31.6) | 4.07x (3.74 to 4.39) |

Valued picks per strategy: Agent 3,018, Actual signing 3,241, Highest MV 2,344, Youngest 2,854, Most minutes 2,781, Random (1,000 draws) 2,290 of 3,346. Random: the bracket on its point estimate is the bootstrap interval, not the spread across draws (that spread, 5th to 95th percentile of the per-draw median growth, is +3.1% to +11.1%).

### Leavers counted as losses

A pick that left the covered leagues counts as growth -100%, never beats the position median, loses to a still-valued real signing, and creates minus its price in value (regret on that basis). Questions where both players left are dropped from the hit rate.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +90.5% (+75.0 to +110.0) | 74.9% (70.6 to 78.8) | 51.8% (48.4 to 55.1) | 9.8% (6.8 to 13.2) | 38.8% (35.5 to 42.2) | 3.00x (2.62 to 3.54) |
| Actual signing | +60.0% (+50.0 to +65.9) | 68.9% (67.4 to 70.5) | n/a | 3.1% (2.6 to 3.7) | 29.0% (28.0 to 30.0) | 3.60x (3.50 to 3.75) |
| Highest MV | -50.0% (-55.0 to -46.7) | 18.1% (15.9 to 20.4) | 12.9% (11.5 to 14.4) | 29.9% (26.6 to 33.4) | 37.5% (35.4 to 39.6) | 4.81x (4.54 to 5.00) |
| Youngest | +77.8% (+50.0 to +125.0) | 71.5% (61.1 to 80.9) | 49.7% (42.7 to 56.9) | 14.7% (7.5 to 24.0) | 32.2% (25.6 to 38.6) | 3.67x (3.14 to 4.21) |
| Most minutes | -33.3% (-45.8 to -16.7) | 26.9% (20.1 to 35.0) | 21.5% (17.9 to 25.5) | 16.9% (11.8 to 24.3) | 50.7% (44.2 to 57.3) | 4.40x (3.83 to 4.92) |
| Random (1,000 draws) | -30.9% (-33.0 to -27.5) | 36.4% (35.5 to 37.4) | 26.7% (25.4 to 27.8) | 31.6% (29.8 to 33.3) | 31.0% (30.3 to 31.6) | 4.29x (3.94 to 4.64) |

### Once per distinct pick

Valued basis; each question weighted 1 / (questions the same strategy answered with the same player in the same window), so every distinct pick counts once. Random has no fixed picks and is left out.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +77.8% (+66.7 to +87.5) | 78.7% (75.9 to 81.7) | 48.4% (45.5 to 51.4) | 8.5% (6.7 to 10.3) | 42.7% (40.7 to 44.9) | 2.30x (2.07 to 2.56) |
| Actual signing | +64.6% (+57.7 to +66.7) | 71.1% (69.7 to 72.8) | n/a | 3.2% (2.6 to 3.8) | 28.9% (27.9 to 29.9) | 3.50x (3.40 to 3.67) |
| Highest MV | -30.4% (-33.3 to -25.9) | 28.8% (26.2 to 31.4) | 15.8% (14.1 to 17.7) | 23.2% (21.0 to 25.5) | 38.9% (37.3 to 40.6) | 3.57x (3.36 to 3.80) |
| Youngest | +90.5% (+71.5 to +110.5) | 78.8% (73.4 to 84.2) | 47.4% (42.7 to 52.4) | 21.5% (16.6 to 26.4) | 28.7% (25.4 to 32.1) | 1.58x (1.17 to 1.95) |
| Most minutes | -11.1% (-20.0 to +0.0) | 42.6% (36.8 to 48.5) | 25.5% (21.7 to 29.1) | 22.5% (18.5 to 27.1) | 49.5% (46.0 to 52.9) | 2.62x (2.30 to 3.02) |

### Agent minus each baseline, valued picks

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +45.5 pp, 95% interval +26.2 to +78.5 | ahead, +11.9 pp, 95% interval +8.1 to +15.6 | ahead, +5.9 pp, 95% interval +2.6 to +9.1 | behind, +6.7 pp, 95% interval +3.7 to +10.0 | ahead, +9.8 pp, 95% interval +6.5 to +13.2 | ahead, -0.53x, 95% interval -0.88 to -0.15 |
| Highest MV | ahead, +143.9 pp, 95% interval +120.8 to +175.4 | ahead, +57.2 pp, 95% interval +51.9 to +61.9 | ahead, +39.3 pp, 95% interval +35.7 to +43.2 | ahead, -20.1 pp, 95% interval -24.1 to -15.9 | tie, +1.3 pp, 95% interval -2.2 to +4.7 | ahead, -1.40x, 95% interval -1.83 to -0.98 |
| Youngest | tie, +10.5 pp, 95% interval -52.4 to +46.7 | tie, -0.7 pp, 95% interval -8.8 to +9.3 | tie, -0.7 pp, 95% interval -7.0 to +5.6 | tie, -4.9 pp, 95% interval -12.5 to +1.4 | ahead, +6.6 pp, 95% interval +0.5 to +13.3 | tie, -0.50x, 95% interval -0.95 to +0.08 |
| Most minutes | ahead, +130.5 pp, 95% interval +106.7 to +170.0 | ahead, +50.7 pp, 95% interval +40.7 to +59.5 | ahead, +32.4 pp, 95% interval +26.6 to +38.3 | ahead, -7.1 pp, 95% interval -13.7 to -0.1 | behind, -11.9 pp, 95% interval -17.4 to -6.1 | ahead, -1.40x, 95% interval -1.91 to -0.87 |
| Random (1,000 draws) | ahead, +103.2 pp, 95% interval +82.9 to +133.3 | ahead, +29.8 pp, 95% interval +26.6 to +33.3 | ahead, +19.1 pp, 95% interval +16.4 to +21.9 | ahead, -21.8 pp, 95% interval -24.4 to -18.7 | ahead, +7.8 pp, 95% interval +4.7 to +10.9 | ahead, -1.07x, 95% interval -1.40 to -0.68 |

### Agent minus each baseline, leavers counted as losses

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +30.5 pp, 95% interval +11.1 to +57.6 | ahead, +6.0 pp, 95% interval +1.0 to +10.7 | tie, +1.8 pp, 95% interval -1.6 to +5.1 | behind, +6.7 pp, 95% interval +3.7 to +10.0 | ahead, +9.8 pp, 95% interval +6.5 to +13.2 | ahead, -0.60x, 95% interval -0.93 to -0.19 |
| Highest MV | ahead, +140.5 pp, 95% interval +124.3 to +163.3 | ahead, +56.8 pp, 95% interval +51.6 to +61.7 | ahead, +39.0 pp, 95% interval +35.4 to +42.7 | ahead, -20.1 pp, 95% interval -24.1 to -15.9 | tie, +1.3 pp, 95% interval -2.2 to +4.7 | ahead, -1.81x, 95% interval -2.17 to -1.36 |
| Youngest | tie, +12.7 pp, 95% interval -40.0 to +50.0 | tie, +3.5 pp, 95% interval -5.4 to +13.6 | tie, +2.2 pp, 95% interval -4.2 to +8.6 | tie, -4.9 pp, 95% interval -12.5 to +1.4 | ahead, +6.6 pp, 95% interval +0.5 to +13.3 | ahead, -0.67x, 95% interval -1.11 to -0.16 |
| Most minutes | ahead, +123.8 pp, 95% interval +97.8 to +146.7 | ahead, +48.1 pp, 95% interval +39.3 to +56.4 | ahead, +30.3 pp, 95% interval +25.3 to +35.1 | ahead, -7.1 pp, 95% interval -13.7 to -0.1 | behind, -11.9 pp, 95% interval -17.4 to -6.1 | ahead, -1.40x, 95% interval -1.71 to -1.00 |
| Random (1,000 draws) | ahead, +121.4 pp, 95% interval +105.8 to +141.9 | ahead, +38.5 pp, 95% interval +34.4 to +42.5 | ahead, +25.2 pp, 95% interval +22.2 to +28.2 | ahead, -21.8 pp, 95% interval -24.4 to -18.7 | ahead, +7.8 pp, 95% interval +4.7 to +10.9 | ahead, -1.29x, 95% interval -1.62 to -0.87 |

### Agent minus each baseline, once per distinct pick

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +13.2 pp, 95% interval +0.0 to +26.7 | ahead, +7.6 pp, 95% interval +4.1 to +10.9 | tie, -1.6 pp, 95% interval -4.5 to +1.4 | behind, +5.3 pp, 95% interval +3.5 to +7.3 | ahead, +13.8 pp, 95% interval +11.5 to +16.0 | ahead, -1.20x, 95% interval -1.57 to -0.94 |
| Highest MV | ahead, +108.2 pp, 95% interval +93.0 to +120.4 | ahead, +49.9 pp, 95% interval +45.8 to +53.9 | ahead, +32.6 pp, 95% interval +29.3 to +35.9 | ahead, -14.7 pp, 95% interval -17.6 to -12.0 | ahead, +3.8 pp, 95% interval +1.5 to +6.1 | ahead, -1.27x, 95% interval -1.56 to -1.01 |
| Youngest | tie, -12.7 pp, 95% interval -38.5 to +7.1 | tie, -0.1 pp, 95% interval -5.7 to +5.1 | tie, +0.9 pp, 95% interval -4.4 to +5.8 | ahead, -13.1 pp, 95% interval -17.7 to -8.6 | ahead, +14.0 pp, 95% interval +10.1 to +17.7 | behind, +0.72x, 95% interval +0.32 to +1.21 |
| Most minutes | ahead, +88.9 pp, 95% interval +71.1 to +102.2 | ahead, +36.1 pp, 95% interval +29.6 to +42.2 | ahead, +22.9 pp, 95% interval +18.6 to +27.3 | ahead, -14.0 pp, 95% interval -17.9 to -9.7 | behind, -6.8 pp, 95% interval -10.2 to -3.1 | tie, -0.33x, 95% interval -0.73 to +0.08 |

### Agent against each baseline, pooled and by window

- Pooled 2020 to 2023, median growth, valued picks: ahead of Actual signing (+45.5 pp, 95% interval +26.2 to +78.5); Highest MV (+143.9 pp, 95% interval +120.8 to +175.4); Most minutes (+130.5 pp, 95% interval +106.7 to +170.0); Random (1,000 draws) (+103.2 pp, 95% interval +82.9 to +133.3), tie with Youngest (+10.5 pp, 95% interval -52.4 to +46.7).
- Pooled 2020 to 2023, median growth, leavers as losses: ahead of Actual signing (+30.5 pp, 95% interval +11.1 to +57.6); Highest MV (+140.5 pp, 95% interval +124.3 to +163.3); Most minutes (+123.8 pp, 95% interval +97.8 to +146.7); Random (1,000 draws) (+121.4 pp, 95% interval +105.8 to +141.9), tie with Youngest (+12.7 pp, 95% interval -40.0 to +50.0).
- Pooled 2020 to 2023, share beating the position median, valued picks: ahead of Actual signing (+11.9 pp, 95% interval +8.1 to +15.6); Highest MV (+57.2 pp, 95% interval +51.9 to +61.9); Most minutes (+50.7 pp, 95% interval +40.7 to +59.5); Random (1,000 draws) (+29.8 pp, 95% interval +26.6 to +33.3), tie with Youngest (-0.7 pp, 95% interval -8.8 to +9.3).
- Pooled 2020 to 2023, share beating the position median, leavers as losses: ahead of Actual signing (+6.0 pp, 95% interval +1.0 to +10.7); Highest MV (+56.8 pp, 95% interval +51.6 to +61.7); Most minutes (+48.1 pp, 95% interval +39.3 to +56.4); Random (1,000 draws) (+38.5 pp, 95% interval +34.4 to +42.5), tie with Youngest (+3.5 pp, 95% interval -5.4 to +13.6).
- Pooled 2020 to 2023, share beating the actual signing, valued picks: ahead of a coin flip (50%) (+5.9 pp, 95% interval +2.6 to +9.1); Highest MV (+39.3 pp, 95% interval +35.7 to +43.2); Most minutes (+32.4 pp, 95% interval +26.6 to +38.3); Random (1,000 draws) (+19.1 pp, 95% interval +16.4 to +21.9), tie with Youngest (-0.7 pp, 95% interval -7.0 to +5.6).
- Pooled 2020 to 2023, share beating the actual signing, leavers as losses: ahead of Highest MV (+39.0 pp, 95% interval +35.4 to +42.7); Most minutes (+30.3 pp, 95% interval +25.3 to +35.1); Random (1,000 draws) (+25.2 pp, 95% interval +22.2 to +28.2), tie with a coin flip (50%) (+1.8 pp, 95% interval -1.6 to +5.1); Youngest (+2.2 pp, 95% interval -4.2 to +8.6).

Agent minus baseline by window, median growth, valued picks:

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, -8.3 pp, 95% interval -61.5 to +141.9 | ahead, +148.8 pp, 95% interval +92.6 to +300.2 | tie, +8.9 pp, 95% interval -222.2 to +161.8 | ahead, +88.9 pp, 95% interval +33.3 to +276.9 | ahead, +96.8 pp, 95% interval +48.6 to +248.0 |
| 2021-07-01 | tie, +10.6 pp, 95% interval -37.5 to +50.0 | ahead, +107.5 pp, 95% interval +75.0 to +135.7 | tie, +30.0 pp, 95% interval -25.0 to +52.5 | ahead, +105.0 pp, 95% interval +67.5 to +127.5 | ahead, +75.6 pp, 95% interval +43.0 to +105.4 |
| 2022-07-01 | ahead, +81.0 pp, 95% interval +36.9 to +129.5 | ahead, +166.7 pp, 95% interval +120.0 to +204.8 | tie, -16.7 pp, 95% interval -166.7 to +53.3 | ahead, +150.0 pp, 95% interval +100.5 to +213.3 | ahead, +125.8 pp, 95% interval +83.5 to +161.1 |
| 2023-07-01 | ahead, +80.0 pp, 95% interval +29.6 to +148.5 | ahead, +173.3 pp, 95% interval +111.1 to +233.3 | tie, -26.7 pp, 95% interval -66.7 to +133.3 | ahead, +173.3 pp, 95% interval +97.8 to +233.3 | ahead, +136.1 pp, 95% interval +75.0 to +196.5 |

Agent minus baseline by window, share beating the position median, valued picks:

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, +6.5 pp, 95% interval -2.7 to +15.0 | ahead, +52.6 pp, 95% interval +42.3 to +62.4 | tie, +14.1 pp, 95% interval -2.1 to +29.3 | ahead, +21.1 pp, 95% interval +0.5 to +39.7 | ahead, +28.5 pp, 95% interval +21.1 to +35.1 |
| 2021-07-01 | tie, -1.6 pp, 95% interval -11.4 to +7.6 | ahead, +46.6 pp, 95% interval +37.6 to +55.3 | tie, -11.8 pp, 95% interval -21.0 to +0.1 | ahead, +41.2 pp, 95% interval +17.8 to +60.8 | ahead, +21.2 pp, 95% interval +12.5 to +29.4 |
| 2022-07-01 | ahead, +16.2 pp, 95% interval +10.2 to +21.9 | ahead, +63.2 pp, 95% interval +54.0 to +70.6 | behind, -9.1 pp, 95% interval -14.8 to -2.5 | ahead, +58.1 pp, 95% interval +39.3 to +72.0 | ahead, +30.7 pp, 95% interval +25.7 to +35.3 |
| 2023-07-01 | ahead, +19.2 pp, 95% interval +13.3 to +25.3 | ahead, +61.1 pp, 95% interval +51.1 to +70.6 | tie, +9.0 pp, 95% interval -10.7 to +36.7 | ahead, +60.0 pp, 95% interval +47.2 to +71.3 | ahead, +35.9 pp, 95% interval +30.8 to +40.5 |

Agent minus baseline by window, share beating the actual signing, valued picks (the Actual signing column is the agent's hit rate minus 50%):

| As of | Actual signing | Highest MV | Youngest | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, -0.3 pp, 95% interval -7.9 to +7.8 | ahead, +37.7 pp, 95% interval +29.7 to +44.9 | tie, -1.2 pp, 95% interval -14.8 to +11.2 | ahead, +18.5 pp, 95% interval +8.1 to +28.7 | ahead, +17.0 pp, 95% interval +10.6 to +23.4 |
| 2021-07-01 | tie, -3.9 pp, 95% interval -11.7 to +3.3 | ahead, +31.9 pp, 95% interval +25.3 to +38.9 | tie, +0.3 pp, 95% interval -8.2 to +7.6 | ahead, +28.3 pp, 95% interval +20.6 to +34.6 | ahead, +13.9 pp, 95% interval +7.0 to +20.2 |
| 2022-07-01 | ahead, +10.4 pp, 95% interval +5.1 to +15.5 | ahead, +42.0 pp, 95% interval +35.4 to +48.0 | tie, -8.1 pp, 95% interval -14.9 to +0.2 | ahead, +33.2 pp, 95% interval +17.9 to +45.3 | ahead, +20.3 pp, 95% interval +15.7 to +24.6 |
| 2023-07-01 | ahead, +11.1 pp, 95% interval +5.6 to +16.5 | ahead, +42.3 pp, 95% interval +34.6 to +49.8 | tie, +3.8 pp, 95% interval -9.9 to +22.1 | ahead, +38.7 pp, 95% interval +28.9 to +46.8 | ahead, +21.2 pp, 95% interval +15.8 to +26.2 |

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

squad_fill, pooled 2020 to 2023: slots filled per strategy, distinct (window, player) picks, and the most club-windows one player sits in. Shared players tie portfolios together, which is why the squad_fill intervals resample players as well as club-windows.

| Strategy | Slots | Distinct picks | Slots per pick | Top 10% share of slots | Most club-windows for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 2,677 | 572 | 4.7 | 45.9% | 58 |
| Actual signing | 2,677 | 2,659 | 1.0 | 10.6% | 2 |
| Highest MV | 2,677 | 1,102 | 2.4 | 49.9% | 85 |
| Youngest | 2,677 | 290 | 9.2 | 50.5% | 112 |
| Most minutes | 2,677 | 392 | 6.8 | 40.3% | 70 |

### Coverage

80% interval coverage, whole pool, pooled: 78.8% (target 80%); on the agent's picks: 74.7%.

## Windows

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); training sizes from the window's model bundle (`train_models(con, as_of)`).

| As of | Signings | Priced | Solved | Empty pool | Distinct agent picks | Buyer in covered league | Signing in 900-min pool | Pool | Pool left | Signing valued over 365 days before | Train rows | Calibration rows | Runtime |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 773 | 708 | 698 | 10 | 208 | 65.1% | 40.3% | 3,987 | 10.4% | 1.7% | 9,543 | 3,129 | 425s |
| 2019-07-01 | 905 | 837 | 830 | 7 | 258 | 60.6% | 41.2% | 4,006 | 11.6% | 1.2% | 13,070 | 3,435 | 348s |
| 2020-07-01 | 376 | 343 | 341 | 2 | 149 | 58.0% | 29.4% | 3,636 | 6.2% | 2.3% | 16,735 | 3,345 | 102s |
| 2021-07-01 | 812 | 780 | 767 | 13 | 213 | 63.6% | 40.3% | 4,141 | 5.9% | 0.6% | 20,308 | 3,454 | 275s |
| 2022-07-01 | 1,079 | 1,029 | 1,014 | 15 | 244 | 58.3% | 40.2% | 3,872 | 18.7% | 0.2% | 23,849 | 3,338 | 341s |
| 2023-07-01 | 1,273 | 1,234 | 1,224 | 10 | 257 | 56.2% | 38.0% | 3,999 | 24.1% | 0.6% | 27,259 | 3,775 | 432s |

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
| Agent | +100.0% (+77.8 to +113.3) | 81.5% (77.0 to 85.2) | 59.4% (55.4 to 63.1) | 2.5% (1.1 to 4.3) | 44.7% (41.2 to 48.3) | 2.71x (2.36 to 3.19) |
| Actual signing | +25.0% (+17.5 to +33.3) | 60.3% (57.7 to 62.9) | n/a | 2.3% (1.5 to 3.2) | 43.9% (42.2 to 45.5) | 3.50x (3.31 to 3.67) |
| Highest MV | -33.3% (-33.3 to -25.0) | 27.5% (23.8 to 31.1) | 17.4% (14.9 to 19.9) | 16.4% (13.4 to 19.5) | 45.0% (42.4 to 47.6) | 4.03x (3.66 to 4.32) |
| Youngest | +106.7% (+66.7 to +166.7) | 84.9% (74.7 to 93.4) | 64.8% (56.7 to 72.1) | 7.4% (2.2 to 15.2) | 37.4% (28.5 to 45.1) | 3.36x (2.74 to 3.82) |
| Most minutes | -16.7% (-33.3 to -9.1) | 28.7% (19.7 to 38.5) | 29.2% (23.3 to 34.8) | 11.7% (6.2 to 18.0) | 57.4% (50.0 to 63.6) | 3.89x (3.24 to 4.53) |
| Random (1,000 draws) | +3.4% (+2.5 to +4.7) | 51.2% (50.8 to 51.5) | 43.6% (42.0 to 45.1) | 24.6% (23.2 to 26.1) | 34.3% (33.8 to 34.8) | 3.65x (3.27 to 4.03) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +75.0 pp, 95% interval +49.2 to +93.3 | ahead, +21.2 pp, 95% interval +16.0 to +25.9 | ahead, +9.4 pp, 95% interval +5.4 to +13.1 | tie, +0.2 pp, 95% interval -1.3 to +2.0 | tie, +0.8 pp, 95% interval -2.6 to +4.3 | ahead, -0.79x, 95% interval -1.12 to -0.46 |
| Highest MV | ahead, +133.3 pp, 95% interval +105.3 to +155.6 | ahead, +54.0 pp, 95% interval +48.2 to +59.7 | ahead, +42.0 pp, 95% interval +37.6 to +46.4 | ahead, -13.9 pp, 95% interval -17.6 to -10.4 | tie, -0.3 pp, 95% interval -3.8 to +3.7 | ahead, -1.32x, 95% interval -1.71 to -0.90 |
| Youngest | tie, -6.7 pp, 95% interval -73.8 to +26.7 | tie, -3.4 pp, 95% interval -12.8 to +7.2 | tie, -5.3 pp, 95% interval -12.5 to +2.3 | ahead, -4.9 pp, 95% interval -11.4 to -0.1 | tie, +7.3 pp, 95% interval -0.1 to +15.1 | ahead, -0.65x, 95% interval -1.04 to -0.23 |
| Most minutes | ahead, +116.7 pp, 95% interval +93.2 to +146.7 | ahead, +52.8 pp, 95% interval +41.5 to +62.5 | ahead, +30.2 pp, 95% interval +22.9 to +37.4 | ahead, -9.2 pp, 95% interval -16.4 to -3.7 | behind, -12.7 pp, 95% interval -17.5 to -7.0 | ahead, -1.18x, 95% interval -1.67 to -0.67 |
| Random (1,000 draws) | ahead, +96.6 pp, 95% interval +74.4 to +110.4 | ahead, +30.3 pp, 95% interval +25.9 to +34.1 | ahead, +15.9 pp, 95% interval +12.3 to +19.2 | ahead, -22.0 pp, 95% interval -23.9 to -20.2 | ahead, +10.4 pp, 95% interval +7.0 to +13.6 | ahead, -0.94x, 95% interval -1.28 to -0.63 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +92.9% (+75.0 to +113.3) | 79.4% (74.8 to 83.2) | 58.9% (55.0 to 62.4) | 2.5% (1.1 to 4.3) | 44.7% (41.2 to 48.3) | 2.77x (2.44 to 3.27) |
| Actual signing | +20.0% (+14.3 to +33.3) | 58.9% (56.2 to 61.7) | n/a | 2.3% (1.5 to 3.2) | 43.9% (42.2 to 45.5) | 3.52x (3.36 to 3.73) |
| Highest MV | -40.0% (-42.9 to -33.3) | 23.0% (19.9 to 26.0) | 15.5% (13.2 to 17.8) | 16.4% (13.4 to 19.5) | 45.0% (42.4 to 47.6) | 4.36x (4.13 to 4.67) |
| Youngest | +89.2% (+53.8 to +166.7) | 78.6% (66.8 to 88.1) | 60.8% (51.6 to 68.5) | 7.4% (2.2 to 15.2) | 37.4% (28.5 to 45.1) | 3.56x (2.90 to 4.02) |
| Most minutes | -25.0% (-40.0 to -16.7) | 25.3% (17.5 to 34.1) | 27.2% (21.8 to 32.5) | 11.7% (6.2 to 18.0) | 57.4% (50.0 to 63.6) | 3.98x (3.40 to 4.53) |
| Random (1,000 draws) | -22.8% (-24.9 to -20.8) | 38.6% (37.8 to 39.2) | 34.0% (32.6 to 35.2) | 24.6% (23.2 to 26.1) | 34.3% (33.8 to 34.8) | 3.89x (3.53 to 4.28) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +72.9 pp, 95% interval +49.8 to +92.7 | ahead, +20.5 pp, 95% interval +15.5 to +25.1 | ahead, +8.9 pp, 95% interval +5.0 to +12.4 | tie, +0.2 pp, 95% interval -1.3 to +2.0 | tie, +0.8 pp, 95% interval -2.6 to +4.3 | ahead, -0.74x, 95% interval -1.09 to -0.44 |
| Highest MV | ahead, +132.9 pp, 95% interval +111.6 to +154.3 | ahead, +56.5 pp, 95% interval +50.7 to +62.1 | ahead, +43.4 pp, 95% interval +39.3 to +47.6 | ahead, -13.9 pp, 95% interval -17.6 to -10.4 | tie, -0.3 pp, 95% interval -3.8 to +3.7 | ahead, -1.58x, 95% interval -1.96 to -1.27 |
| Youngest | tie, +3.7 pp, 95% interval -66.7 to +37.5 | tie, +0.8 pp, 95% interval -8.2 to +12.1 | tie, -1.9 pp, 95% interval -9.8 to +5.7 | ahead, -4.9 pp, 95% interval -11.4 to -0.1 | tie, +7.3 pp, 95% interval -0.1 to +15.1 | ahead, -0.79x, 95% interval -1.09 to -0.39 |
| Most minutes | ahead, +117.9 pp, 95% interval +96.7 to +147.8 | ahead, +54.1 pp, 95% interval +44.1 to +62.9 | ahead, +31.7 pp, 95% interval +25.0 to +38.2 | ahead, -9.2 pp, 95% interval -16.4 to -3.7 | behind, -12.7 pp, 95% interval -17.5 to -7.0 | ahead, -1.21x, 95% interval -1.61 to -0.77 |
| Random (1,000 draws) | ahead, +115.7 pp, 95% interval +97.1 to +135.4 | ahead, +40.8 pp, 95% interval +36.4 to +44.7 | ahead, +25.0 pp, 95% interval +21.5 to +28.4 | ahead, -22.0 pp, 95% interval -23.9 to -20.2 | ahead, +10.4 pp, 95% interval +7.0 to +13.6 | ahead, -1.11x, 95% interval -1.48 to -0.76 |

## Squad fill

One question per club with 2 or more priced signings in the window: slots are their positions, the budget their total proxied price. Every strategy works to that one shared budget: the agent solves the MILP; each baseline fills the slots in signing order, taking its rule's best candidate (Random: a uniform draw) among those whose price still leaves enough budget to fill the remaining slots with the cheapest players at their positions; no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. Intervals: club-windows share players (see Pick concentration), so the bootstrap resamples club-windows and (window, player) picks together, 1,000 resamples, seed 0; see Definitions. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### Pooled (2020 to 2023), 769 club-windows

Valued members only (members that left are dropped from growth and beat rate; regret only where no member left):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +195.5% (+150.2 to +238.6) | 85.2% (80.7 to 89.0) | 70.2% (62.4 to 77.3) | 14.5% (10.1 to 20.1) | 35.6% (32.1 to 39.6) | 4.61x (3.55 to 5.36) |
| Actual signing | +76.4% (+63.2 to +102.2) | 71.7% (67.5 to 74.8) | n/a | 2.7% (1.4 to 4.4) | 30.3% (27.6 to 34.2) | 6.15x (5.44 to 6.68) |
| Highest MV | -20.0% (-30.1 to -10.9) | 30.2% (25.0 to 36.2) | 17.4% (12.5 to 23.6) | 43.1% (37.0 to 49.9) | 30.3% (27.3 to 33.7) | 5.92x (4.55 to 7.43) |
| Youngest | +137.9% (+100.0 to +177.6) | 82.6% (76.5 to 87.1) | 61.0% (51.6 to 69.5) | 10.9% (6.7 to 16.2) | 33.7% (29.3 to 37.7) | 5.72x (4.73 to 6.54) |
| Most minutes | -14.5% (-23.1 to -5.3) | 32.9% (25.9 to 40.2) | 19.5% (13.0 to 26.1) | 19.1% (14.2 to 25.9) | 50.5% (46.1 to 55.2) | 6.52x (5.40 to 7.84) |
| Random (1,000 draws) | +14.2% (+12.3 to +16.4) | 51.5% (50.6 to 52.3) | 30.9% (27.0 to 34.6) | 27.4% (23.2 to 30.9) | 33.3% (32.3 to 34.7) | 6.27x (5.37 to 7.15) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +119.1 pp, 95% interval +41.5 to +180.5 | ahead, +13.5 pp, 95% interval +5.2 to +23.4 | ahead, +20.2 pp, 95% interval +8.3 to +30.9 | behind, +11.8 pp, 95% interval +6.1 to +19.0 | tie, +5.3 pp, 95% interval -1.5 to +11.2 | ahead, -1.54x, 95% interval -2.91 to -0.42 |
| Highest MV | ahead, +215.5 pp, 95% interval +148.9 to +280.9 | ahead, +55.0 pp, 95% interval +42.6 to +65.9 | ahead, +52.8 pp, 95% interval +37.9 to +66.8 | ahead, -28.6 pp, 95% interval -36.4 to -20.6 | tie, +5.3 pp, 95% interval -0.3 to +11.3 | tie, -1.31x, 95% interval -4.23 to +0.54 |
| Youngest | tie, +57.6 pp, 95% interval -15.7 to +117.7 | tie, +2.6 pp, 95% interval -5.0 to +11.6 | tie, +9.1 pp, 95% interval -2.5 to +20.3 | tie, +3.5 pp, 95% interval -3.1 to +11.9 | tie, +1.8 pp, 95% interval -4.0 to +8.8 | tie, -1.11x, 95% interval -2.48 to +0.05 |
| Most minutes | ahead, +210.0 pp, 95% interval +152.6 to +276.9 | ahead, +52.4 pp, 95% interval +39.0 to +63.4 | ahead, +50.7 pp, 95% interval +38.4 to +65.1 | tie, -4.6 pp, 95% interval -11.9 to +2.4 | behind, -14.9 pp, 95% interval -21.0 to -8.7 | ahead, -1.91x, 95% interval -3.58 to -0.66 |
| Random (1,000 draws) | ahead, +181.3 pp, 95% interval +134.8 to +224.2 | ahead, +33.7 pp, 95% interval +29.1 to +37.9 | ahead, +39.3 pp, 95% interval +32.6 to +45.9 | ahead, -12.9 pp, 95% interval -16.4 to -8.7 | tie, +2.3 pp, 95% interval -0.8 to +5.6 | ahead, -1.66x, 95% interval -2.60 to -0.95 |

Leavers counted as losses (a member that left is worth 0 at 24 months, never beats, creates minus its price):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +176.3% (+141.4 to +220.8) | 72.5% (67.5 to 77.5) | 68.4% (60.2 to 75.6) | 14.5% (10.1 to 20.1) | 35.6% (32.1 to 39.6) | 5.16x (4.37 to 5.99) |
| Actual signing | +72.2% (+57.5 to +95.9) | 69.8% (65.6 to 72.9) | n/a | 2.7% (1.4 to 4.4) | 30.3% (27.6 to 34.2) | 6.28x (5.58 to 6.77) |
| Highest MV | -33.3% (-42.0 to -20.9) | 17.1% (13.9 to 20.9) | 15.9% (11.3 to 21.8) | 43.1% (37.0 to 49.9) | 30.3% (27.3 to 33.7) | 7.44x (6.77 to 8.16) |
| Youngest | +123.0% (+90.5 to +167.7) | 73.8% (67.2 to 79.4) | 59.3% (49.6 to 67.9) | 10.9% (6.7 to 16.2) | 33.7% (29.3 to 37.7) | 6.26x (5.18 to 7.11) |
| Most minutes | -25.0% (-33.3 to -15.0) | 26.3% (20.8 to 32.0) | 17.0% (11.3 to 22.8) | 19.1% (14.2 to 25.9) | 50.5% (46.1 to 55.2) | 7.23x (6.20 to 8.09) |
| Random (1,000 draws) | -6.3% (-10.0 to -1.3) | 37.3% (35.5 to 39.4) | 25.7% (22.3 to 29.3) | 27.4% (23.2 to 30.9) | 33.3% (32.3 to 34.7) | 7.09x (6.12 to 7.91) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +104.1 pp, 95% interval +31.4 to +178.4 | tie, +2.8 pp, 95% interval -7.5 to +13.4 | ahead, +18.4 pp, 95% interval +6.0 to +29.6 | behind, +11.8 pp, 95% interval +6.1 to +19.0 | tie, +5.3 pp, 95% interval -1.5 to +11.2 | ahead, -1.12x, 95% interval -2.16 to -0.11 |
| Highest MV | ahead, +209.7 pp, 95% interval +150.9 to +284.1 | ahead, +55.4 pp, 95% interval +45.9 to +62.2 | ahead, +52.5 pp, 95% interval +38.0 to +65.9 | ahead, -28.6 pp, 95% interval -36.4 to -20.6 | tie, +5.3 pp, 95% interval -0.3 to +11.3 | ahead, -2.28x, 95% interval -3.29 to -1.26 |
| Youngest | tie, +53.3 pp, 95% interval -18.5 to +116.3 | tie, -1.3 pp, 95% interval -8.6 to +7.2 | tie, +9.1 pp, 95% interval -2.3 to +20.0 | tie, +3.5 pp, 95% interval -3.1 to +11.9 | tie, +1.8 pp, 95% interval -4.0 to +8.8 | ahead, -1.10x, 95% interval -1.93 to -0.15 |
| Most minutes | ahead, +201.3 pp, 95% interval +151.6 to +277.4 | ahead, +46.2 pp, 95% interval +34.4 to +55.3 | ahead, +51.4 pp, 95% interval +39.0 to +65.5 | tie, -4.6 pp, 95% interval -11.9 to +2.4 | behind, -14.9 pp, 95% interval -21.0 to -8.7 | ahead, -2.07x, 95% interval -3.03 to -1.20 |
| Random (1,000 draws) | ahead, +182.6 pp, 95% interval +144.6 to +227.8 | ahead, +35.2 pp, 95% interval +30.4 to +39.7 | ahead, +42.7 pp, 95% interval +35.6 to +49.5 | ahead, -12.9 pp, 95% interval -16.4 to -8.7 | tie, +2.3 pp, 95% interval -0.8 to +5.6 | ahead, -1.93x, 95% interval -2.58 to -1.36 |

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
| 0.6 to 0.8 | 72.0% | 77.0% | 566 |
| 0.8 to 1.0 | 83.0% | 81.4% | 587 |

Left share of agent picks (no label, excluded above): 8.9% of 4,874 picks (every question).
Mean predicted p_left of those picks: 6.0%.

### Agent picks, every question (a player picked for several questions counts each time)

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 17.5% | 40.0% | 5 |
| 0.2 to 0.4 | 32.8% | 65.6% | 32 |
| 0.4 to 0.6 | 53.2% | 75.9% | 87 |
| 0.6 to 0.8 | 72.7% | 79.4% | 1513 |
| 0.8 to 1.0 | 82.7% | 85.7% | 2805 |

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
| p_beat_pool, agent picks | 0.092 | 576 | 0.025 | 646 |
| p_fit, whole cohort | 0.037 | 11,526 | 0.010 | 11,889 |
| p_left, whole pool | 0.020 | 11,629 | 0.118 | 12,012 |

Higher ECE in 2018 to 2020 than in 2021 to 2023 for: p_beat_pool, whole pool; p_beat_pool, agent picks; p_fit, whole cohort. Lower in 2018 to 2020 for: p_left, whole pool. The early bundles also train on fewer cohorts (3 to 5 against 6 to 8), so for the predictions that calibrate worse early, this split cannot tell a choice tuned to the later years from thinner training.

| As of | p_beat_pool, whole pool | p_beat_pool, agent picks | p_fit, whole cohort | p_left, whole pool |
|---|---:|---:|---:|---:|
| 2018-07-01 | 0.026 | 0.051 | 0.033 | 0.011 |
| 2019-07-01 | 0.046 | 0.099 | 0.053 | 0.046 |
| 2020-07-01 | 0.054 | 0.186 | 0.065 | 0.050 |
| 2021-07-01 | 0.036 | 0.061 | 0.015 | 0.009 |
| 2022-07-01 | 0.024 | 0.034 | 0.020 | 0.157 |
| 2023-07-01 | 0.025 | 0.060 | 0.011 | 0.192 |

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
- 95% intervals: cluster bootstrap, 1,000 resamples, numpy seed 0. Rows are not independent (one player answers many questions and sits in many portfolios, for the agent and for the baselines), and intervals that treat them as independent are too narrow, which manufactures ahead and behind verdicts. sign_one resamples connected groups of questions: questions are linked when they read the same (window, player) outcome, counting the agent's pick, the baseline's pick and the real signing for agent minus a baseline (a strategy's own interval: its pick and the real signing). squad_fill resamples club-windows (multiplicity c) and (window, player) picks (multiplicity m, shared by every strategy that picked the player) together: a club-window's weight is c times, for the agent's portfolio and the baseline's, max(0, 1 + the sum of (m - 1) over its members). A seeded null test in tests/backtest (portfolios sharing players at about the headline's reuse, no true difference) shows club-window clusters alone excluding zero in more than 30% of runs and this resample in at most 5%; it errs wide, so a squad_fill tie can hide a small real gap. Random has no fixed pick and uses the agent's resample; its medians use its first 100 draws.
- Ahead, behind, tie: ahead or behind only when the 95% interval of agent minus baseline excludes zero, else tie. For beats actual signing the agent is compared with 50%.
- Leavers counted as losses: growth -100% (ln value ratio minus infinity), never beats the position median, loses to a still-valued real signing, value created = minus the proxied price. Questions where both players left are dropped from the hit rate.
- Once per distinct pick: each question weighted 1 / (questions answered by the same strategy with the same player in the same window); valued basis.
- Price: as-of market value x median fee/value ratio over fee-paid transfers before as_of (`backend/data/price.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.

## Caveats

- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on 3,129 rows (2018), 3,435 rows (2019) (bundle cohort sizes).
- Two Task 5 choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so the reader can see whether those choices hold outside the years used to make them.
- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.
- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it (see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like.
- The agent repeats players: one strong, cheap player can be the pick for many questions at his position (see Pick concentration); Youngest reuses more than the agent (12.6 questions per pick against 3.9). The effective sample is the number of distinct picks, not the number of questions; the intervals resample a reused player as one block, for both sides of each comparison, and the "once per distinct pick" table reweights them. Reliability tables show distinct picks.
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
