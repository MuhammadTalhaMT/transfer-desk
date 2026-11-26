# Walk-forward backtest

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Windows as of 1 July 2018 to 2023; questions are real summer moves into clubs in the covered leagues at as_of (`summer_movers`: appearance-detected moves plus `transfers` rows dated 1 June to 30 September, appearances to 15 October; free transfers, loans and moves without a fee included), plus loans made permanent into those clubs (see backend/backtest/windows.py); squad_fill questions are the fee-paid signings dated 1 July to 31 August throughout; outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). Generated 2026-11-26 by `uv run tda backtest`; window compute time 44.6 minutes in total.

Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee model prediction at as_of for the question's buying club: HistGradientBoosting median on log(fee/value) trained on fee-paid transfers before as_of). Baselines choose from the same affordable pool. Models are retrained per window on outcomes dated before its as_of. squad_fill is posed by the fee-paid signings (1 July to 31 August) whatever the sign_one question set. Definitions are at the end.

Selection on the outcome: an "appearance" or "appearance and transfers row" question exists only because the real signing played a league game for the buyer by 15 October, and a player bought and moved on in the same summer is dropped. Agent and baseline picks carry no such condition. This favours the Actual signing on minutes share and left share, and through them on agent minus actual and hit rate. The "Detected by" rows of the subsets table show the size of the gap; the fee-paid table has no such condition.

## What the agent is and is not better at (2020 to 2023)

Read from the 95% intervals below (bootstrap that resamples a reused player as one block on both sides of each comparison, 1,000 resamples, seed 0). A difference counts as a lead only when its interval excludes zero; otherwise it is a tie. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2020 to 2023; outcomes 24 months later.

- Against the clubs' real signings the agent leads them on median growth: +51.5% against +33.3% (+18.2 pp, 95% interval +6.8 to +33.3). Counting picks that left as losses it is tied with them: +33.3% against +25.0% (+8.3 pp, 95% interval +0.0 to +21.4).
- Question by question the margin is thin. The agent's pick grew more than the real signing in 50.7% (48.3 to 53.0) of questions where both were still valued (no more often than a coin flip), and in 48.7% (46.4 to 51.1) when a pick that left counts as a loss (no more often than a coin flip). Its picks leave the covered leagues more often than the real signings (12.2% against 8.6%; +3.7 pp, 95% interval +1.4 to +6.0).
- Against the one-line rule "sign the youngest affordable player" the agent is behind on growth, beat rate and hit rate in both views. Leavers excluded: tie on none; ahead on none; behind on median growth (-39.4 pp, 95% interval -77.1 to -8.9); share beating the position median (-11.6 pp, 95% interval -17.9 to -5.2); share beating the actual signing (-10.1 pp, 95% interval -14.8 to -5.6). Leavers as losses: tie on none; ahead on none; behind on median growth (-33.3 pp, 95% interval -54.2 to -5.6); share beating the position median (-7.2 pp, 95% interval -13.5 to -0.3); share beating the actual signing (-6.2 pp, 95% interval -10.7 to -1.8).
- Counted once per distinct pick, Youngest's median growth is +71.4% against the agent's +33.3% (agent minus Youngest -38.1 pp, 95% interval -51.0 to -22.2, behind).
- Where the intervals support a real edge over Youngest: minutes share (+9.0 pp, 95% interval +4.3 to +13.2); median regret (-0.42x, 95% interval -0.77 to -0.06). Ties: share leaving the covered leagues (-3.7 pp, 95% interval -8.9 to +1.0). Behind: none. Regret with leavers as losses: ahead (-0.51x, 95% interval -0.79 to -0.25). Weighted once per distinct pick: ahead on share leaving the covered leagues (-10.3 pp, 95% interval -13.8 to -6.8); minutes share (+11.9 pp, 95% interval +8.9 to +14.9); tie on none; behind on median regret (+0.89x, 95% interval +0.51 to +1.21).
- Against the other baselines: Age curve: not clearly ahead on median growth, share beating the position median, share beating the actual signing; Highest MV: ahead on growth, beat rate and hit rate in both views; Most minutes: ahead on growth, beat rate and hit rate in both views; Random (1,000 draws): ahead on growth, beat rate and hit rate in both views.
- squad_fill (771 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: the agent is tied with the clubs' actual squads (+46.6 pp, 95% interval -9.1 to +106.7) and tied with Youngest (+5.4 pp, 95% interval -70.0 to +61.7). Agent squads lose a larger share of members than the actual squads (16.5% against 2.7%; +13.8 pp, 95% interval +8.4 to +20.4) and about the same share of members as Youngest, a tie (16.5% against 14.5%; +2.0 pp, 95% interval -5.4 to +9.9).
- squad_fill against Youngest, valued members: -4.0 pp, 95% interval -78.2 to +61.0 (tie). The interval resamples players shared across club-windows (one agent pick sits in up to 52 portfolios). By window, the agent's median squad growth is above Youngest's in 2 of 4 headline windows; too few windows to test, so this is not evidence of a lead.
- The agent reuses players: 6,516 questions are answered by 1,948 distinct (window, player) picks; the top 10% of picks (194) answer 37.8% of questions, one player up to 56. Youngest reuses more than the agent (12.4 questions per pick against 3.3). Every interval resamples a reused player as one block, on both sides of a comparison, so this reuse widens the intervals instead of counting as independent evidence.

## Headline (2020 to 2023)

The objective weights (lam 0.5, kappa 0) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not. They were tuned on the same question set as this report (2,716 tune questions), with fee-model prices, and are kept fixed here.

sign_one, 6,516 questions pooled over the windows as of 1 July 2020 to 2023, 1,734 resampled groups for the agent (questions linked by a shared agent pick or real signing); agent minus Actual signing 1,734, Highest MV 416, Youngest 186, Age curve 135, Most minutes 133 groups. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Each cell: point estimate, then its 95% interval in brackets (percent, or multiples of the budget for regret).

### Valued picks (picks that left are excluded and counted in the left share)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +51.5% (+43.6 to +66.7) | 71.5% (68.3 to 74.7) | 50.7% (48.3 to 53.0) | 12.2% (10.1 to 14.5) | 40.2% (38.1 to 42.5) | 2.78x (2.54 to 3.03) |
| Actual signing | +33.3% (+33.3 to +41.7) | 64.0% (62.7 to 65.2) | n/a | 8.6% (7.8 to 9.3) | 38.7% (38.0 to 39.4) | 3.22x (3.10 to 3.34) |
| Highest MV | -35.7% (-40.0 to -33.3) | 20.0% (17.5 to 22.5) | 18.4% (17.1 to 19.7) | 21.1% (19.0 to 23.5) | 41.6% (39.9 to 43.3) | 3.71x (3.51 to 3.90) |
| Youngest | +90.9% (+66.7 to +143.8) | 83.1% (74.5 to 90.0) | 60.7% (55.8 to 65.3) | 15.9% (10.4 to 22.2) | 31.2% (26.3 to 36.5) | 3.20x (2.78 to 3.59) |
| Age curve | +100.0% (+70.4 to +166.7) | 84.1% (76.2 to 91.2) | 62.0% (56.6 to 67.2) | 18.1% (12.0 to 25.1) | 28.3% (22.5 to 34.4) | 3.20x (2.79 to 3.59) |
| Most minutes | -20.0% (-33.3 to -13.3) | 31.8% (24.3 to 40.3) | 27.4% (23.6 to 30.8) | 17.8% (12.4 to 23.8) | 53.4% (47.9 to 58.7) | 3.84x (3.34 to 4.38) |
| Random (1,000 draws) | +0.4% (+0.5 to +1.9) | 49.9% (49.4 to 50.4) | 39.7% (38.7 to 40.7) | 30.1% (28.7 to 31.4) | 31.4% (30.9 to 31.9) | 3.65x (3.40 to 3.90) |

Valued picks per strategy: Agent 5,719, Actual signing 5,957, Highest MV 5,138, Youngest 5,481, Age curve 5,332, Most minutes 5,357, Random (1,000 draws) 4,558 of 6,516. Random: the bracket on its point estimate is the bootstrap interval, not the spread across draws (that spread, 5th to 95th percentile of the per-draw median growth, is +0.0% to +2.6%).

### Leavers counted as losses

A pick that left the covered leagues counts as growth -100%, never beats the position median, loses to a still-valued real signing, and creates minus its price in value (regret on that basis). Questions where both players left are dropped from the hit rate.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +33.3% (+25.0 to +48.1) | 62.8% (59.5 to 66.1) | 48.7% (46.4 to 51.1) | 12.2% (10.1 to 14.5) | 40.2% (38.1 to 42.5) | 2.89x (2.66 to 3.10) |
| Actual signing | +25.0% (+20.0 to +33.3) | 58.5% (57.3 to 59.8) | n/a | 8.6% (7.8 to 9.3) | 38.7% (38.0 to 39.4) | 3.34x (3.22 to 3.42) |
| Highest MV | -46.7% (-50.0 to -44.4) | 15.8% (13.9 to 17.8) | 19.0% (17.8 to 20.4) | 21.1% (19.0 to 23.5) | 41.6% (39.9 to 43.3) | 3.91x (3.73 to 4.12) |
| Youngest | +66.7% (+48.1 to +100.0) | 69.9% (61.6 to 77.3) | 54.9% (49.7 to 59.7) | 15.9% (10.4 to 22.2) | 31.2% (26.3 to 36.5) | 3.40x (2.99 to 3.80) |
| Age curve | +60.0% (+39.9 to +100.0) | 68.9% (60.7 to 76.8) | 54.5% (48.7 to 60.3) | 18.1% (12.0 to 25.1) | 28.3% (22.5 to 34.4) | 3.37x (2.96 to 3.78) |
| Most minutes | -33.3% (-45.8 to -20.0) | 26.1% (19.9 to 33.3) | 27.7% (24.6 to 30.8) | 17.8% (12.4 to 23.8) | 53.4% (47.9 to 58.7) | 3.89x (3.45 to 4.35) |
| Random (1,000 draws) | -32.3% (-33.2 to -28.8) | 34.9% (34.2 to 35.7) | 31.7% (30.9 to 32.5) | 30.1% (28.7 to 31.4) | 31.4% (30.9 to 31.9) | 3.80x (3.56 to 4.06) |

### Once per distinct pick

Valued basis; each question weighted 1 / (questions the same strategy answered with the same player in the same window), so every distinct pick counts once. Random has no fixed picks and is left out.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +33.3% (+33.3 to +44.2) | 66.0% (63.8 to 68.4) | 43.7% (41.7 to 45.7) | 11.9% (10.6 to 13.4) | 41.2% (39.9 to 42.7) | 2.37x (2.24 to 2.52) |
| Actual signing | +33.3% (+33.3 to +41.7) | 64.0% (62.7 to 65.2) | n/a | 8.6% (7.8 to 9.3) | 38.7% (38.0 to 39.4) | 3.22x (3.10 to 3.34) |
| Highest MV | -33.3% (-35.0 to -33.3) | 23.6% (21.7 to 25.5) | 18.3% (16.8 to 19.7) | 19.5% (18.1 to 21.2) | 41.9% (40.6 to 43.2) | 3.43x (3.19 to 3.65) |
| Youngest | +71.4% (+60.0 to +87.5) | 79.0% (74.5 to 83.1) | 50.0% (46.1 to 53.8) | 22.2% (18.9 to 25.9) | 29.3% (26.7 to 31.7) | 1.48x (1.28 to 1.72) |
| Age curve | +67.7% (+55.6 to +87.5) | 77.7% (73.2 to 82.7) | 50.3% (46.1 to 54.8) | 24.9% (20.7 to 29.1) | 27.9% (25.1 to 30.8) | 1.42x (1.14 to 1.65) |
| Most minutes | -16.7% (-22.2 to -7.2) | 40.0% (34.9 to 45.1) | 26.8% (23.7 to 29.9) | 24.1% (20.3 to 27.8) | 48.2% (45.5 to 51.3) | 2.27x (2.00 to 2.61) |

### Agent minus each baseline, valued picks

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +18.2 pp, 95% interval +6.8 to +33.3 | ahead, +7.5 pp, 95% interval +3.9 to +11.0 | tie, +0.7 pp, 95% interval -1.7 to +3.0 | behind, +3.7 pp, 95% interval +1.4 to +6.0 | tie, +1.5 pp, 95% interval -0.5 to +3.6 | ahead, -0.43x, 95% interval -0.63 to -0.24 |
| Highest MV | ahead, +87.2 pp, 95% interval +72.9 to +106.1 | ahead, +51.5 pp, 95% interval +47.6 to +55.3 | ahead, +32.3 pp, 95% interval +29.0 to +35.3 | ahead, -8.9 pp, 95% interval -12.5 to -5.3 | tie, -1.4 pp, 95% interval -4.6 to +1.3 | ahead, -0.92x, 95% interval -1.16 to -0.67 |
| Youngest | behind, -39.4 pp, 95% interval -77.1 to -8.9 | behind, -11.6 pp, 95% interval -17.9 to -5.2 | behind, -10.1 pp, 95% interval -14.8 to -5.6 | tie, -3.7 pp, 95% interval -8.9 to +1.0 | ahead, +9.0 pp, 95% interval +4.3 to +13.2 | ahead, -0.42x, 95% interval -0.77 to -0.06 |
| Age curve | behind, -48.5 pp, 95% interval -112.5 to -9.7 | behind, -12.6 pp, 95% interval -19.1 to -5.2 | behind, -11.3 pp, 95% interval -17.0 to -5.6 | ahead, -5.9 pp, 95% interval -11.0 to -1.4 | ahead, +11.9 pp, 95% interval +6.5 to +16.3 | ahead, -0.42x, 95% interval -0.80 to -0.03 |
| Most minutes | ahead, +71.5 pp, 95% interval +61.1 to +91.7 | ahead, +39.7 pp, 95% interval +31.0 to +47.2 | ahead, +23.3 pp, 95% interval +19.5 to +27.0 | ahead, -5.6 pp, 95% interval -10.5 to -1.0 | behind, -13.2 pp, 95% interval -17.6 to -8.1 | ahead, -1.06x, 95% interval -1.32 to -0.82 |
| Random (1,000 draws) | ahead, +51.1 pp, 95% interval +42.5 to +65.8 | ahead, +21.6 pp, 95% interval +18.4 to +24.6 | ahead, +11.0 pp, 95% interval +8.8 to +13.3 | ahead, -17.8 pp, 95% interval -19.9 to -15.5 | ahead, +8.8 pp, 95% interval +6.8 to +10.9 | ahead, -0.86x, 95% interval -1.08 to -0.66 |

### Agent minus each baseline, leavers counted as losses

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +8.3 pp, 95% interval +0.0 to +21.4 | ahead, +4.2 pp, 95% interval +0.8 to +7.8 | tie, -1.3 pp, 95% interval -3.6 to +1.1 | behind, +3.7 pp, 95% interval +1.4 to +6.0 | tie, +1.5 pp, 95% interval -0.5 to +3.6 | ahead, -0.44x, 95% interval -0.61 to -0.27 |
| Highest MV | ahead, +80.0 pp, 95% interval +71.4 to +96.7 | ahead, +47.0 pp, 95% interval +42.5 to +51.5 | ahead, +29.7 pp, 95% interval +26.3 to +32.8 | ahead, -8.9 pp, 95% interval -12.5 to -5.3 | tie, -1.4 pp, 95% interval -4.6 to +1.3 | ahead, -1.02x, 95% interval -1.25 to -0.83 |
| Youngest | behind, -33.3 pp, 95% interval -54.2 to -5.6 | behind, -7.2 pp, 95% interval -13.5 to -0.3 | behind, -6.2 pp, 95% interval -10.7 to -1.8 | tie, -3.7 pp, 95% interval -8.9 to +1.0 | ahead, +9.0 pp, 95% interval +4.3 to +13.2 | ahead, -0.51x, 95% interval -0.79 to -0.25 |
| Age curve | behind, -26.7 pp, 95% interval -66.7 to -1.7 | tie, -6.1 pp, 95% interval -13.1 to +1.3 | tie, -5.8 pp, 95% interval -11.6 to +0.0 | ahead, -5.9 pp, 95% interval -11.0 to -1.4 | ahead, +11.9 pp, 95% interval +6.5 to +16.3 | ahead, -0.48x, 95% interval -0.82 to -0.16 |
| Most minutes | ahead, +66.7 pp, 95% interval +55.5 to +82.2 | ahead, +36.6 pp, 95% interval +29.5 to +43.0 | ahead, +21.0 pp, 95% interval +17.6 to +24.3 | ahead, -5.6 pp, 95% interval -10.5 to -1.0 | behind, -13.2 pp, 95% interval -17.6 to -8.1 | ahead, -0.99x, 95% interval -1.23 to -0.78 |
| Random (1,000 draws) | ahead, +65.7 pp, 95% interval +57.5 to +78.4 | ahead, +27.8 pp, 95% interval +24.6 to +31.2 | ahead, +17.0 pp, 95% interval +14.9 to +19.3 | ahead, -17.8 pp, 95% interval -19.9 to -15.5 | ahead, +8.8 pp, 95% interval +6.8 to +10.9 | ahead, -0.90x, 95% interval -1.10 to -0.73 |

### Agent minus each baseline, once per distinct pick

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +0.0 pp, 95% interval -7.3 to +9.2 | tie, +2.0 pp, 95% interval -0.5 to +4.5 | behind, -6.3 pp, 95% interval -8.3 to -4.3 | behind, +3.3 pp, 95% interval +1.7 to +5.1 | ahead, +2.5 pp, 95% interval +1.1 to +4.1 | ahead, -0.85x, 95% interval -1.05 to -0.63 |
| Highest MV | ahead, +66.7 pp, 95% interval +66.7 to +77.9 | ahead, +42.4 pp, 95% interval +39.1 to +45.4 | ahead, +25.4 pp, 95% interval +23.0 to +27.6 | ahead, -7.6 pp, 95% interval -9.7 to -5.6 | tie, -0.7 pp, 95% interval -2.8 to +1.1 | ahead, -1.06x, 95% interval -1.36 to -0.64 |
| Youngest | behind, -38.1 pp, 95% interval -51.0 to -22.2 | behind, -12.9 pp, 95% interval -17.1 to -8.5 | behind, -6.3 pp, 95% interval -10.5 to -1.7 | ahead, -10.3 pp, 95% interval -13.8 to -6.8 | ahead, +11.9 pp, 95% interval +8.9 to +14.9 | behind, +0.89x, 95% interval +0.51 to +1.21 |
| Age curve | behind, -34.4 pp, 95% interval -52.0 to -18.7 | behind, -11.7 pp, 95% interval -16.1 to -7.0 | behind, -6.7 pp, 95% interval -11.6 to -1.2 | ahead, -13.0 pp, 95% interval -17.2 to -9.0 | ahead, +13.3 pp, 95% interval +10.2 to +16.1 | behind, +0.94x, 95% interval +0.63 to +1.28 |
| Most minutes | ahead, +50.0 pp, 95% interval +42.4 to +61.1 | ahead, +26.0 pp, 95% interval +21.0 to +30.9 | ahead, +16.9 pp, 95% interval +13.3 to +20.2 | ahead, -12.1 pp, 95% interval -16.0 to -8.3 | behind, -7.0 pp, 95% interval -9.2 to -4.6 | tie, +0.10x, 95% interval -0.20 to +0.36 |

### Agent against each baseline, pooled and by window

- Pooled 2020 to 2023, median growth, valued picks: ahead of Actual signing (+18.2 pp, 95% interval +6.8 to +33.3); Highest MV (+87.2 pp, 95% interval +72.9 to +106.1); Most minutes (+71.5 pp, 95% interval +61.1 to +91.7); Random (1,000 draws) (+51.1 pp, 95% interval +42.5 to +65.8), behind Youngest (-39.4 pp, 95% interval -77.1 to -8.9); Age curve (-48.5 pp, 95% interval -112.5 to -9.7).
- Pooled 2020 to 2023, median growth, leavers as losses: ahead of Highest MV (+80.0 pp, 95% interval +71.4 to +96.7); Most minutes (+66.7 pp, 95% interval +55.5 to +82.2); Random (1,000 draws) (+65.7 pp, 95% interval +57.5 to +78.4), tie with Actual signing (+8.3 pp, 95% interval +0.0 to +21.4), behind Youngest (-33.3 pp, 95% interval -54.2 to -5.6); Age curve (-26.7 pp, 95% interval -66.7 to -1.7).
- Pooled 2020 to 2023, share beating the position median, valued picks: ahead of Actual signing (+7.5 pp, 95% interval +3.9 to +11.0); Highest MV (+51.5 pp, 95% interval +47.6 to +55.3); Most minutes (+39.7 pp, 95% interval +31.0 to +47.2); Random (1,000 draws) (+21.6 pp, 95% interval +18.4 to +24.6), behind Youngest (-11.6 pp, 95% interval -17.9 to -5.2); Age curve (-12.6 pp, 95% interval -19.1 to -5.2).
- Pooled 2020 to 2023, share beating the position median, leavers as losses: ahead of Actual signing (+4.2 pp, 95% interval +0.8 to +7.8); Highest MV (+47.0 pp, 95% interval +42.5 to +51.5); Most minutes (+36.6 pp, 95% interval +29.5 to +43.0); Random (1,000 draws) (+27.8 pp, 95% interval +24.6 to +31.2), tie with Age curve (-6.1 pp, 95% interval -13.1 to +1.3), behind Youngest (-7.2 pp, 95% interval -13.5 to -0.3).
- Pooled 2020 to 2023, share beating the actual signing, valued picks: ahead of Highest MV (+32.3 pp, 95% interval +29.0 to +35.3); Most minutes (+23.3 pp, 95% interval +19.5 to +27.0); Random (1,000 draws) (+11.0 pp, 95% interval +8.8 to +13.3), tie with a coin flip (50%) (+0.7 pp, 95% interval -1.7 to +3.0), behind Youngest (-10.1 pp, 95% interval -14.8 to -5.6); Age curve (-11.3 pp, 95% interval -17.0 to -5.6).
- Pooled 2020 to 2023, share beating the actual signing, leavers as losses: ahead of Highest MV (+29.7 pp, 95% interval +26.3 to +32.8); Most minutes (+21.0 pp, 95% interval +17.6 to +24.3); Random (1,000 draws) (+17.0 pp, 95% interval +14.9 to +19.3), tie with a coin flip (50%) (-1.3 pp, 95% interval -3.6 to +1.1); Age curve (-5.8 pp, 95% interval -11.6 to +0.0), behind Youngest (-6.2 pp, 95% interval -10.7 to -1.8).

Agent minus baseline by window, median growth, valued picks:

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | ahead, +26.3 pp, 95% interval +7.1 to +66.2 | ahead, +108.3 pp, 95% interval +77.4 to +152.2 | tie, -153.3 pp, 95% interval -290.6 to +0.0 | tie, -153.3 pp, 95% interval -504.4 to +14.8 | ahead, +41.7 pp, 95% interval +22.2 to +80.8 | ahead, +56.1 pp, 95% interval +36.6 to +94.6 |
| 2021-07-01 | tie, +2.8 pp, 95% interval -9.4 to +37.5 | ahead, +87.5 pp, 95% interval +72.8 to +120.0 | tie, +0.0 pp, 95% interval -40.0 to +30.0 | tie, +0.0 pp, 95% interval -48.2 to +30.0 | ahead, +75.0 pp, 95% interval +63.5 to +111.5 | ahead, +49.1 pp, 95% interval +36.6 to +79.0 |
| 2022-07-01 | tie, +26.7 pp, 95% interval +0.0 to +51.3 | ahead, +93.3 pp, 95% interval +66.7 to +127.3 | behind, -80.0 pp, 95% interval -251.9 to -15.4 | tie, -173.3 pp, 95% interval -1600.0 to +18.5 | ahead, +80.0 pp, 95% interval +52.8 to +113.3 | ahead, +60.1 pp, 95% interval +34.6 to +81.8 |
| 2023-07-01 | tie, +0.0 pp, 95% interval -26.2 to +26.7 | ahead, +66.7 pp, 95% interval +56.4 to +96.5 | tie, -39.2 pp, 95% interval -133.3 to +0.3 | behind, -66.7 pp, 95% interval -133.3 to -13.3 | ahead, +66.7 pp, 95% interval +53.3 to +93.3 | ahead, +34.6 pp, 95% interval +15.7 to +62.0 |

Agent minus baseline by window, share beating the position median, valued picks:

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | ahead, +8.8 pp, 95% interval +1.9 to +15.4 | ahead, +52.1 pp, 95% interval +42.0 to +62.4 | tie, -5.7 pp, 95% interval -18.6 to +7.6 | tie, -13.5 pp, 95% interval -26.7 to +2.2 | ahead, +14.2 pp, 95% interval +1.4 to +27.7 | ahead, +20.9 pp, 95% interval +14.2 to +27.3 |
| 2021-07-01 | ahead, +8.0 pp, 95% interval +1.1 to +14.4 | ahead, +52.7 pp, 95% interval +42.6 to +59.5 | behind, -13.2 pp, 95% interval -20.4 to -4.2 | tie, -9.2 pp, 95% interval -20.5 to +5.6 | ahead, +42.3 pp, 95% interval +24.1 to +60.2 | ahead, +22.5 pp, 95% interval +15.9 to +28.7 |
| 2022-07-01 | ahead, +11.0 pp, 95% interval +4.6 to +17.6 | ahead, +51.1 pp, 95% interval +41.7 to +58.3 | behind, -16.6 pp, 95% interval -22.7 to -8.4 | tie, -11.7 pp, 95% interval -24.5 to +10.4 | ahead, +51.2 pp, 95% interval +36.5 to +61.0 | ahead, +24.2 pp, 95% interval +18.2 to +29.6 |
| 2023-07-01 | tie, +2.5 pp, 95% interval -4.1 to +8.4 | ahead, +50.7 pp, 95% interval +43.5 to +56.1 | tie, -10.2 pp, 95% interval -27.1 to +11.4 | tie, -15.9 pp, 95% interval -29.0 to +0.5 | ahead, +44.3 pp, 95% interval +32.4 to +55.8 | ahead, +19.4 pp, 95% interval +12.7 to +25.3 |

Agent minus baseline by window, share beating the actual signing, valued picks (the Actual signing column is the agent's hit rate minus 50%):

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | tie, +4.2 pp, 95% interval -1.4 to +8.8 | ahead, +36.4 pp, 95% interval +28.4 to +43.9 | tie, -11.2 pp, 95% interval -26.1 to +1.3 | behind, -15.4 pp, 95% interval -31.7 to -1.8 | ahead, +15.2 pp, 95% interval +5.1 to +22.2 | ahead, +13.1 pp, 95% interval +7.8 to +18.1 |
| 2021-07-01 | tie, -2.0 pp, 95% interval -6.3 to +2.3 | ahead, +31.3 pp, 95% interval +25.5 to +36.1 | tie, -4.4 pp, 95% interval -10.5 to +0.2 | tie, -3.9 pp, 95% interval -11.6 to +3.3 | ahead, +23.1 pp, 95% interval +19.3 to +26.6 | ahead, +10.7 pp, 95% interval +6.5 to +14.6 |
| 2022-07-01 | ahead, +4.9 pp, 95% interval +0.7 to +9.1 | ahead, +32.5 pp, 95% interval +25.8 to +38.2 | behind, -14.5 pp, 95% interval -21.0 to -7.0 | behind, -16.4 pp, 95% interval -26.3 to -2.5 | ahead, +28.3 pp, 95% interval +18.3 to +35.7 | ahead, +13.4 pp, 95% interval +9.3 to +16.8 |
| 2023-07-01 | tie, -4.0 pp, 95% interval -9.3 to +0.9 | ahead, +29.6 pp, 95% interval +23.3 to +35.3 | behind, -11.4 pp, 95% interval -21.4 to -0.5 | behind, -11.9 pp, 95% interval -20.9 to -2.2 | ahead, +24.7 pp, 95% interval +17.8 to +31.6 | ahead, +6.8 pp, 95% interval +2.1 to +11.6 |

### Pick concentration

Distinct picks are (window, player) pairs. Top 10% share: the share of questions answered by the most reused tenth of a strategy's distinct picks. Pooled 2020 to 2023. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| Strategy | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 6,516 | 1,948 | 3.3 | 37.8% | 56 |
| Actual signing | 6,516 | 6,516 | 1.0 | 10.0% | 1 |
| Highest MV | 6,516 | 2,312 | 2.8 | 31.3% | 28 |
| Youngest | 6,516 | 526 | 12.4 | 53.3% | 153 |
| Age curve | 6,511 | 413 | 15.8 | 55.1% | 188 |
| Most minutes | 6,516 | 474 | 13.7 | 45.5% | 152 |

Agent picks by window:

| As of | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 1,287 | 389 | 3.3 | 39.2% | 32 |
| 2019-07-01 | 1,429 | 464 | 3.1 | 36.5% | 26 |
| 2020-07-01 | 1,199 | 378 | 3.2 | 36.3% | 32 |
| 2021-07-01 | 1,495 | 451 | 3.3 | 37.6% | 42 |
| 2022-07-01 | 1,842 | 528 | 3.5 | 37.2% | 34 |
| 2023-07-01 | 1,980 | 591 | 3.4 | 38.7% | 56 |

squad_fill, pooled 2020 to 2023: slots filled per strategy, distinct (window, player) picks, and the most club-windows one player sits in. Shared players tie portfolios together, which is why the squad_fill intervals resample players as well as club-windows.

| Strategy | Slots | Distinct picks | Slots per pick | Top 10% share of slots | Most club-windows for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 2,681 | 815 | 3.3 | 43.3% | 52 |
| Actual signing | 2,681 | 2,663 | 1.0 | 10.6% | 2 |
| Highest MV | 2,681 | 1,202 | 2.2 | 41.9% | 48 |
| Youngest | 2,681 | 393 | 6.8 | 54.0% | 89 |
| Age curve | 2,678 | 263 | 10.2 | 52.7% | 111 |
| Most minutes | 2,681 | 440 | 6.1 | 44.0% | 67 |

### Coverage

80% interval coverage, whole pool, pooled: 78.8% (target 80%); on the agent's picks: 76.7%.

## Fee-paid questions only

The old sign_one question set, run as its own backtest on the same windows, models and pools: real fee-paid signings dated 1 July to 31 August, any buyer (clubs outside the covered leagues included), one question per signing. Same pricing, solver and baselines as the headline. This table covers sign_one only: squad_fill is posed by the fee-paid signings in both runs, so the Squad fill section is already on this set. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| As of | Signings | Priced | Solved | Buyer in covered league | Also a movers question | Runtime |
|---|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 773 | 708 | 708 | 65.1% | 406 | 100s |
| 2019-07-01 | 905 | 837 | 833 | 60.6% | 438 | 130s |
| 2020-07-01 | 376 | 343 | 340 | 58.0% | 177 | 51s |
| 2021-07-01 | 812 | 780 | 776 | 63.6% | 439 | 135s |
| 2022-07-01 | 1,079 | 1,029 | 1,019 | 58.3% | 529 | 149s |
| 2023-07-01 | 1,273 | 1,234 | 1,232 | 56.2% | 622 | 171s |

Also a movers question: evaluated fee-paid questions whose (player, buying club) is an evaluated sign_one question of the headline set in the same window.

### Fee-paid questions only, 2020 to 2023, valued picks (3,367 questions)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +57.9% (+48.1 to +77.8) | 71.9% (68.1 to 75.6) | 46.4% (43.4 to 49.2) | 10.3% (7.9 to 13.0) | 40.9% (37.9 to 43.7) | 2.99x (2.74 to 3.24) |
| Actual signing | +66.7% (+60.0 to +69.7) | 71.4% (69.8 to 73.0) | n/a | 3.1% (2.5 to 3.7) | 28.8% (27.8 to 30.0) | 3.26x (3.11 to 3.40) |
| Highest MV | -37.5% (-40.7 to -33.3) | 18.1% (15.4 to 21.1) | 13.8% (12.3 to 15.3) | 21.6% (18.8 to 24.5) | 42.7% (40.5 to 44.7) | 3.92x (3.71 to 4.23) |
| Youngest | +100.0% (+66.7 to +166.7) | 83.4% (74.3 to 91.0) | 56.0% (49.6 to 62.8) | 16.8% (8.7 to 26.3) | 31.0% (24.3 to 37.3) | 3.34x (2.89 to 3.78) |
| Age curve | +100.0% (+55.6 to +166.7) | 83.1% (73.0 to 91.8) | 56.3% (49.5 to 62.6) | 17.7% (9.5 to 27.5) | 28.5% (21.3 to 35.3) | 3.42x (2.92 to 3.91) |
| Most minutes | -25.0% (-33.3 to -16.7) | 27.0% (19.0 to 36.8) | 20.1% (16.1 to 24.4) | 15.8% (10.6 to 22.0) | 53.4% (47.0 to 60.1) | 4.08x (3.41 to 4.77) |
| Random (1,000 draws) | +1.3% (+1.1 to +3.1) | 50.4% (49.9 to 50.8) | 34.3% (33.0 to 35.5) | 30.6% (29.3 to 32.0) | 31.6% (31.2 to 32.1) | 3.85x (3.57 to 4.13) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, -8.8 pp, 95% interval -21.4 to +11.1 | tie, +0.5 pp, 95% interval -3.6 to +4.5 | behind, -3.6 pp, 95% interval -6.6 to -0.8 | behind, +7.3 pp, 95% interval +5.0 to +9.7 | ahead, +12.1 pp, 95% interval +9.0 to +14.8 | ahead, -0.28x, 95% interval -0.51 to -0.04 |
| Highest MV | ahead, +95.4 pp, 95% interval +83.3 to +113.8 | ahead, +53.8 pp, 95% interval +49.9 to +57.3 | ahead, +32.6 pp, 95% interval +29.7 to +35.5 | ahead, -11.2 pp, 95% interval -14.4 to -7.9 | tie, -1.8 pp, 95% interval -5.1 to +1.2 | ahead, -0.93x, 95% interval -1.22 to -0.72 |
| Youngest | tie, -42.1 pp, 95% interval -96.2 to +0.0 | behind, -11.5 pp, 95% interval -18.6 to -2.9 | behind, -9.6 pp, 95% interval -14.2 to -4.3 | tie, -6.4 pp, 95% interval -14.2 to +0.5 | ahead, +9.9 pp, 95% interval +5.6 to +14.0 | tie, -0.36x, 95% interval -0.72 to +0.08 |
| Age curve | tie, -42.1 pp, 95% interval -112.8 to +1.3 | behind, -11.2 pp, 95% interval -19.6 to -1.3 | behind, -9.9 pp, 95% interval -16.5 to -3.8 | tie, -7.3 pp, 95% interval -15.7 to +0.1 | ahead, +12.4 pp, 95% interval +7.6 to +17.1 | tie, -0.43x, 95% interval -0.89 to +0.16 |
| Most minutes | ahead, +82.9 pp, 95% interval +66.7 to +100.0 | ahead, +44.9 pp, 95% interval +35.8 to +54.0 | ahead, +26.3 pp, 95% interval +21.4 to +30.9 | ahead, -5.4 pp, 95% interval -10.4 to -0.9 | behind, -12.5 pp, 95% interval -18.3 to -7.4 | ahead, -1.09x, 95% interval -1.40 to -0.76 |
| Random (1,000 draws) | ahead, +56.6 pp, 95% interval +45.5 to +75.3 | ahead, +21.5 pp, 95% interval +17.6 to +25.1 | ahead, +12.1 pp, 95% interval +9.4 to +14.8 | ahead, -20.3 pp, 95% interval -22.6 to -17.6 | ahead, +9.3 pp, 95% interval +6.5 to +11.9 | ahead, -0.86x, 95% interval -1.11 to -0.63 |

### Fee-paid questions only, 2020 to 2023, leavers counted as losses (3,367 questions)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +38.5% (+33.3 to +51.5) | 64.5% (60.3 to 68.4) | 43.2% (40.1 to 46.0) | 10.3% (7.9 to 13.0) | 40.9% (37.9 to 43.7) | 3.10x (2.89 to 3.43) |
| Actual signing | +60.0% (+51.5 to +66.7) | 69.2% (67.5 to 70.8) | n/a | 3.1% (2.5 to 3.7) | 28.8% (27.8 to 30.0) | 3.34x (3.17 to 3.45) |
| Highest MV | -46.7% (-50.0 to -45.5) | 14.2% (12.1 to 16.4) | 12.8% (11.5 to 14.1) | 21.6% (18.8 to 24.5) | 42.7% (40.5 to 44.7) | 4.28x (3.99 to 4.54) |
| Youngest | +66.7% (+35.0 to +105.1) | 69.4% (58.3 to 79.0) | 48.0% (40.1 to 55.0) | 16.8% (8.7 to 26.3) | 31.0% (24.3 to 37.3) | 3.70x (3.20 to 4.23) |
| Age curve | +77.8% (+35.0 to +125.0) | 68.4% (56.7 to 78.4) | 47.7% (39.3 to 55.2) | 17.7% (9.5 to 27.5) | 28.5% (21.3 to 35.3) | 3.74x (3.27 to 4.29) |
| Most minutes | -33.3% (-46.7 to -20.0) | 22.8% (16.3 to 30.8) | 19.0% (15.4 to 22.6) | 15.8% (10.6 to 22.0) | 53.4% (47.0 to 60.1) | 4.12x (3.54 to 4.72) |
| Random (1,000 draws) | -32.3% (-33.5 to -29.8) | 35.0% (34.2 to 35.7) | 25.3% (24.3 to 26.2) | 30.6% (29.3 to 32.0) | 31.6% (31.2 to 32.1) | 4.08x (3.80 to 4.37) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | behind, -21.5 pp, 95% interval -33.3 to -2.4 | behind, -4.7 pp, 95% interval -9.2 to -0.4 | behind, -6.8 pp, 95% interval -9.9 to -4.0 | behind, +7.3 pp, 95% interval +5.0 to +9.7 | ahead, +12.1 pp, 95% interval +9.0 to +14.8 | tie, -0.24x, 95% interval -0.43 to +0.04 |
| Highest MV | ahead, +85.1 pp, 95% interval +79.8 to +102.4 | ahead, +50.3 pp, 95% interval +46.1 to +53.9 | ahead, +30.4 pp, 95% interval +27.4 to +33.3 | ahead, -11.2 pp, 95% interval -14.4 to -7.9 | tie, -1.8 pp, 95% interval -5.1 to +1.2 | ahead, -1.18x, 95% interval -1.36 to -0.92 |
| Youngest | tie, -28.2 pp, 95% interval -55.7 to +0.0 | tie, -5.0 pp, 95% interval -12.2 to +2.6 | tie, -4.8 pp, 95% interval -9.6 to +0.1 | tie, -6.4 pp, 95% interval -14.2 to +0.5 | ahead, +9.9 pp, 95% interval +5.6 to +14.0 | ahead, -0.60x, 95% interval -0.99 to -0.15 |
| Age curve | tie, -39.3 pp, 95% interval -85.6 to +5.3 | tie, -4.0 pp, 95% interval -12.9 to +6.0 | tie, -4.5 pp, 95% interval -11.6 to +2.2 | tie, -7.3 pp, 95% interval -15.7 to +0.1 | ahead, +12.4 pp, 95% interval +7.6 to +17.1 | ahead, -0.64x, 95% interval -1.05 to -0.07 |
| Most minutes | ahead, +71.8 pp, 95% interval +58.3 to +90.0 | ahead, +41.7 pp, 95% interval +33.9 to +48.8 | ahead, +24.2 pp, 95% interval +20.1 to +28.0 | ahead, -5.4 pp, 95% interval -10.4 to -0.9 | behind, -12.5 pp, 95% interval -18.3 to -7.4 | ahead, -1.02x, 95% interval -1.28 to -0.71 |
| Random (1,000 draws) | ahead, +70.8 pp, 95% interval +63.5 to +83.3 | ahead, +29.5 pp, 95% interval +25.4 to +33.5 | ahead, +17.9 pp, 95% interval +15.0 to +20.5 | ahead, -20.3 pp, 95% interval -22.6 to -17.6 | ahead, +9.3 pp, 95% interval +6.5 to +11.9 | ahead, -0.99x, 95% interval -1.22 to -0.70 |

## Value per budget euro, growth above the age curve, pick reuse (2020 to 2023)

sign_one, 6,516 solved questions, windows as of 1 July 2020 to 2023, outcomes 24 months later. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). 95% intervals: bootstrap, 1,000 resamples, numpy seed 0, agent minus a baseline recomputed on the same draw. Method: the main interval resamples the same linked-pick groups as every other sign_one interval in this report; the (window, buying club) interval (834 clusters) is shown beside it for reference and is narrower because it ignores one player answering several clubs' questions. Definitions are at the end.

Value created per budget euro (a pick that left is worth 0 at 24 months):

| Strategy | Value per budget EUR (linked-pick interval) | (window, club) interval | Agent minus this strategy, linked-pick groups | Agent minus this strategy, (window, club) clusters |
|---|---:|---:|---:|---:|
| Agent | 0.361 (0.271 to 0.453) | 0.307 to 0.424 |  |  |
| Actual signing | 0.121 (0.083 to 0.163) | 0.070 to 0.179 | ahead, +0.240 (+0.153 to +0.328), 1,734 groups | ahead, +0.240 (+0.181 to +0.302) |
| Highest MV | -0.300 (-0.328 to -0.269) | -0.323 to -0.274 | ahead, +0.661 (+0.536 to +0.774), 416 groups | ahead, +0.661 (+0.607 to +0.723) |
| Youngest | 0.080 (-0.026 to 0.203) | 0.051 to 0.110 | ahead, +0.282 (+0.159 to +0.400), 186 groups | ahead, +0.282 (+0.236 to +0.338) |
| Age curve | 0.074 (-0.039 to 0.200) | 0.048 to 0.105 | ahead, +0.287 (+0.123 to +0.440), 135 groups | ahead, +0.287 (+0.239 to +0.341) |
| Most minutes | -0.144 (-0.195 to -0.087) | -0.161 to -0.126 | ahead, +0.505 (+0.392 to +0.607), 133 groups | ahead, +0.505 (+0.455 to +0.562) |

Growth above the age curve (mean log growth over valued picks with a curve value; the real signing only when it was in the 900-minute pool, so agent minus actual signing is computed on the questions where both have a value, and its row gives how many):

| Strategy | Mean log growth above the age curve (linked-pick interval) | (window, club) interval | Picks | Agent minus this strategy, linked-pick groups | Agent minus this strategy, (window, club) clusters |
|---|---:|---:|---:|---:|---:|
| Agent | +0.196 (+0.133 to +0.256) | +0.172 to +0.219 | 5,702 |  |  |
| Actual signing | +0.016 (-0.014 to +0.045) | -0.016 to +0.048 | 2,632 | ahead, +0.123 (+0.056 to +0.186), 1,734 groups, paired on 2,482 questions (38.1% of 6,516; groups counted over all questions) | ahead, +0.123 (+0.082 to +0.170), paired on 2,482 questions (38.1% of 6,516; groups counted over all questions) |
| Highest MV | -0.027 (-0.060 to +0.007) | -0.045 to -0.007 | 5,104 | ahead, +0.223 (+0.148 to +0.298), 416 groups | ahead, +0.223 (+0.197 to +0.250) |
| Youngest | +0.010 (-0.173 to +0.214) | -0.029 to +0.050 | 5,248 | tie, +0.186 (-0.013 to +0.380), 186 groups | ahead, +0.186 (+0.153 to +0.222) |
| Age curve | +0.075 (-0.162 to +0.333) | +0.033 to +0.117 | 5,332 | tie, +0.121 (-0.171 to +0.382), 135 groups | ahead, +0.121 (+0.081 to +0.163) |
| Most minutes | +0.190 (+0.102 to +0.275) | +0.173 to +0.208 | 5,006 | tie, +0.006 (-0.080 to +0.090), 133 groups | tie, +0.006 (-0.020 to +0.030) |

Age curve cells: share of each window's pool on the age-only fallback (its position group and age have fewer than 30 growth rows), and with no curve value at all (the age is thin at every position, or no birth date):

| As of | Pool | Age-only fallback | No curve value |
|---|---:|---:|---:|
| 2018-07-01 | 3,987 | 1.7% | 1.4% |
| 2019-07-01 | 4,006 | 2.1% | 1.4% |
| 2020-07-01 | 3,636 | 2.3% | 0.7% |
| 2021-07-01 | 4,141 | 2.4% | 0.7% |
| 2022-07-01 | 3,872 | 1.2% | 0.7% |
| 2023-07-01 | 3,999 | 2.1% | 0.4% |

The age curve value is a median (of ln growth per position group and age over the training cohorts), not a mean, so one breakout player does not move it. Per window, the table gives the training rows behind the age-18 and age-19 values (a position group's own cell when it has 30 growth rows, else every position at that age) and the mean residual, realised 24-month log growth minus the curve value, of that window's valued pool players at those ages; negative means the curve over-predicted them. The mean residual is negative at 18 in 6 of 6 windows and at 19 in 5 of 6. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2018 to 2023, pool outcomes 24 months later; each curve reads only outcomes dated before its window's as_of (the latest is in the second column).

| As of | Curve outcomes up to | Curve growth rows | Age 18 value (training rows) | Age 19 value (training rows) | Pool mean residual at 18 (players) | Pool mean residual at 19 (players) |
|---|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 2018-06-30 | 12,645 | +0.770 (34 rows; own cell 0 of 4 groups) | +0.405 to +0.842 (56 to 175 rows; own cell 3 of 4 groups) | -0.064 (11) | +0.191 (37) |
| 2019-07-01 | 2019-06-30 | 16,473 | +1.005 (50 rows; own cell 0 of 4 groups) | +0.445 to +0.757 (72 to 237 rows; own cell 3 of 4 groups) | -0.235 (10) | -0.242 (42) |
| 2020-07-01 | 2020-06-30 | 20,043 | +0.909 (62 rows; own cell 0 of 4 groups) | +0.511 to +0.847 (90 to 278 rows; own cell 3 of 4 groups) | -0.322 (9) | -0.177 (42) |
| 2021-07-01 | 2021-06-30 | 23,722 | +0.909 (72 rows; own cell 0 of 4 groups) | +0.511 to +0.829 (101 to 321 rows; own cell 3 of 4 groups) | -0.831 (20) | -0.649 (47) |
| 2022-07-01 | 2022-06-30 | 27,146 | +0.847 (81 rows; own cell 0 of 4 groups) | +0.442 to +0.771 (112 to 362 rows; own cell 3 of 4 groups) | -0.366 (6) | -0.140 (46) |
| 2023-07-01 | 2023-06-30 | 30,991 | +0.449 to +0.693 (31 to 101 rows; own cell 2 of 4 groups) | +0.442 to +0.693 (124 to 407 rows; own cell 3 of 4 groups) | -0.209 (17) | -0.080 (39) |

Agent pick reuse by window, all windows (2018 to 2023):

| As of | Questions | Distinct picks | Most questions for one pick |
|---|---:|---:|---:|
| 2018-07-01 | 1,287 | 389 | 32 |
| 2019-07-01 | 1,429 | 464 | 26 |
| 2020-07-01 | 1,199 | 378 | 32 |
| 2021-07-01 | 1,495 | 451 | 42 |
| 2022-07-01 | 1,842 | 528 | 34 |
| 2023-07-01 | 1,980 | 591 | 56 |
| Headline 2020 to 2023 | 6,516 | 1,948 (1,685 players) | 56 (56 for one player across windows) |
| All windows | 9,232 | 2,801 (2,309 players) | 56 (58 for one player across windows) |

Distinct picks by strategy, headline 2020 to 2023 (the same solved questions; fewer distinct picks means one player answers more questions):

| Strategy | Questions with a pick | Distinct (window, player) picks | Distinct players |
|---|---:|---:|---:|
| Agent | 6,516 | 1,948 | 1,685 |
| Highest MV | 6,516 | 2,312 | 1,603 |
| Youngest | 6,516 | 526 | 485 |
| Age curve | 6,511 | 413 | 389 |
| Most minutes | 6,516 | 474 | 408 |

## Windows

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); training sizes from the window's model bundle (`train_models(con, as_of)`).

| As of | Signings | Priced | Solved | Empty pool | Distinct agent picks | Buyer in covered league | Signing in 900-min pool | Pool | Pool left | Signing valued over 365 days before | Train rows | Calibration rows | Runtime |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 1,389 | 1,294 | 1,287 | 7 | 389 | 100.0% | 53.6% | 3,987 | 10.4% | 1.7% | 9,543 | 3,129 | 541s |
| 2019-07-01 | 1,550 | 1,431 | 1,429 | 2 | 464 | 100.0% | 50.7% | 4,006 | 11.6% | 1.6% | 13,070 | 3,435 | 534s |
| 2020-07-01 | 1,358 | 1,209 | 1,199 | 10 | 378 | 100.0% | 42.8% | 3,636 | 6.2% | 3.1% | 16,735 | 3,345 | 197s |
| 2021-07-01 | 1,621 | 1,509 | 1,495 | 14 | 451 | 100.0% | 47.1% | 4,141 | 5.9% | 1.7% | 20,308 | 3,454 | 369s |
| 2022-07-01 | 2,045 | 1,874 | 1,842 | 32 | 528 | 100.0% | 42.8% | 3,872 | 18.7% | 2.0% | 23,849 | 3,338 | 478s |
| 2023-07-01 | 2,166 | 2,001 | 1,980 | 21 | 591 | 100.0% | 39.1% | 3,999 | 24.1% | 1.7% | 27,259 | 3,775 | 554s |

Signings: summer movers and loans made permanent into a club in the covered leagues at as_of, with a known sub_position (fee-paid, free, loan, undisclosed or no transfers row). Priced: the player has a valuation before as_of. Empty pool: no candidate at that position within budget. Pool left: pool players with no valuation 24 months on. Signing valued over 365 days before: the real signing's latest valuation is older than the pool's recency limit; it is still priced from it.

## Baselines

Agent against 6 baselines, sign_one, per window. Each figure: questions solved in that window, outcomes 24 months after its as_of. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### As of 2018-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +71.4% | 70.1% | 48.4% | 4.4% | 42.7% | 2.95x | 1230 |
| Actual signing | +42.9% | 66.8% | n/a | 5.2% | 42.1% | 3.53x | 1220 |
| Highest MV | -28.6% | 24.5% | 20.6% | 13.2% | 44.3% | 3.97x | 1117 |
| Youngest | +114.3% | 91.3% | 59.7% | 19.3% | 21.4% | 3.81x | 1038 |
| Age curve | +114.3% | 82.3% | 54.8% | 26.0% | 14.6% | 4.16x | 949 |
| Most minutes | +3.9% | 51.2% | 39.2% | 17.6% | 49.9% | 3.70x | 1061 |
| Random (1,000 draws) | +2.1% (-4.8% to +7.1%) | 51.0% | 37.2% | 25.4% | 32.3% | 3.95x | 960 |

### As of 2019-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +59.1% | 71.1% | 48.4% | 12.1% | 43.1% | 2.70x | 1256 |
| Actual signing | +59.1% | 67.3% | n/a | 6.4% | 42.0% | 3.01x | 1338 |
| Highest MV | -36.4% | 23.3% | 16.5% | 17.5% | 45.4% | 3.30x | 1179 |
| Youngest | +397.2% | 94.4% | 76.7% | 22.7% | 28.6% | 2.10x | 1105 |
| Age curve | +483.3% | 87.4% | 76.2% | 26.1% | 20.2% | 2.39x | 1055 |
| Most minutes | +27.3% | 61.1% | 43.3% | 27.4% | 65.6% | 2.67x | 1037 |
| Random (1,000 draws) | +6.0% (+2.3% to +10.4%) | 51.7% | 38.9% | 24.1% | 32.1% | 3.16x | 1085 |

### As of 2020-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +66.7% | 74.2% | 54.2% | 7.4% | 40.5% | 3.23x | 1110 |
| Actual signing | +40.4% | 65.4% | n/a | 1.7% | 40.0% | 3.99x | 1179 |
| Highest MV | -41.7% | 22.1% | 17.8% | 9.0% | 42.0% | 4.61x | 1091 |
| Youngest | +220.0% | 79.9% | 65.4% | 3.3% | 40.7% | 3.60x | 1159 |
| Age curve | +220.0% | 87.7% | 69.6% | 4.5% | 42.4% | 3.50x | 1140 |
| Most minutes | +25.0% | 60.0% | 38.9% | 13.2% | 54.5% | 4.89x | 1041 |
| Random (1,000 draws) | +10.6% (+2.6% to +16.7%) | 53.3% | 41.1% | 13.6% | 35.8% | 4.38x | 1036 |

### As of 2021-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +50.0% | 72.0% | 48.0% | 3.3% | 39.8% | 2.53x | 1446 |
| Actual signing | +47.2% | 64.0% | n/a | 1.3% | 40.0% | 2.99x | 1476 |
| Highest MV | -37.5% | 19.3% | 16.7% | 9.6% | 41.9% | 3.68x | 1351 |
| Youngest | +50.0% | 85.2% | 52.4% | 1.7% | 22.6% | 3.37x | 1469 |
| Age curve | +50.0% | 81.2% | 51.8% | 4.4% | 19.6% | 3.28x | 1429 |
| Most minutes | -25.0% | 29.7% | 24.9% | 4.3% | 49.2% | 3.60x | 1430 |
| Random (1,000 draws) | +0.9% (+0.0% to +7.1%) | 49.5% | 37.3% | 14.5% | 28.9% | 3.43x | 1278 |

### As of 2022-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +60.0% | 73.5% | 54.9% | 15.7% | 43.5% | 3.10x | 1553 |
| Actual signing | +33.3% | 62.4% | n/a | 5.8% | 39.3% | 3.45x | 1735 |
| Highest MV | -33.3% | 22.4% | 22.4% | 26.7% | 43.3% | 3.70x | 1350 |
| Youngest | +140.0% | 90.1% | 69.5% | 27.4% | 30.8% | 3.10x | 1337 |
| Age curve | +233.3% | 85.1% | 71.3% | 32.8% | 27.7% | 3.07x | 1238 |
| Most minutes | -20.0% | 22.2% | 26.6% | 25.8% | 52.8% | 4.48x | 1367 |
| Random (1,000 draws) | -0.1% (-4.0% to +3.7%) | 49.3% | 41.6% | 36.6% | 32.7% | 3.88x | 1168 |

### As of 2023-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +33.3% | 67.3% | 46.0% | 18.7% | 37.2% | 2.43x | 1610 |
| Actual signing | +33.3% | 64.8% | n/a | 20.9% | 36.4% | 2.62x | 1567 |
| Highest MV | -33.3% | 16.6% | 16.3% | 32.0% | 39.7% | 3.16x | 1346 |
| Youngest | +72.5% | 77.4% | 57.3% | 23.4% | 32.4% | 2.95x | 1516 |
| Age curve | +100.0% | 83.2% | 57.8% | 23.0% | 27.0% | 3.08x | 1525 |
| Most minutes | -33.3% | 23.0% | 21.3% | 23.3% | 56.6% | 3.13x | 1519 |
| Random (1,000 draws) | -1.3% (-5.7% to +0.0%) | 47.8% | 39.2% | 45.7% | 29.4% | 3.16x | 1076 |

### Pooled, all windows (2018 to 2023)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +58.7% | 71.2% | 50.0% | 11.1% | 41.0% | 2.79x | 8205 |
| Actual signing | +40.4% | 64.9% | n/a | 7.8% | 39.7% | 3.23x | 8515 |
| Highest MV | -34.4% | 21.2% | 18.4% | 19.5% | 42.6% | 3.69x | 7434 |
| Youngest | +110.0% | 85.9% | 62.9% | 17.4% | 29.4% | 3.14x | 7624 |
| Age curve | +128.6% | 84.3% | 63.1% | 20.4% | 25.2% | 3.19x | 7336 |
| Most minutes | -16.7% | 38.6% | 31.4% | 19.2% | 54.8% | 3.64x | 7455 |
| Random (1,000 draws) | +1.5% (+0.0% to +5.9%) | 50.4% | 39.2% | 28.5% | 31.6% | 3.60x | 6602 |

### Subsets (2020 to 2023)

Median growth, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,516 | +51.5% | +33.3% | -35.7% | +90.9% | +100.0% | -20.0% | +0.4% |
| Buyer in a covered league | 6,516 | +51.5% | +33.3% | -35.7% | +90.9% | +100.0% | -20.0% | +0.4% |
| Actual signing in the 900-minute pool | 2,813 | +57.9% | +7.1% | -40.0% | +100.0% | +100.0% | -25.0% | +0.8% |
| Actual signing in the pool and not already at the buyer | 2,520 | +56.9% | +6.7% | -38.9% | +100.0% | +100.0% | -25.0% | +0.8% |
| Actual signing outside the pool | 3,703 | +50.0% | +75.0% | -33.3% | +87.5% | +100.0% | -20.0% | +0.8% |
| Detected by appearance only | 497 | +66.7% | -16.2% | -33.3% | +100.0% | +100.0% | -16.7% | +5.6% |
| Detected by appearance and transfers row | 2,539 | +53.8% | +17.2% | -38.3% | +100.0% | +100.0% | -25.0% | +1.0% |
| Detected by transfers row only | 3,480 | +50.0% | +70.3% | -33.3% | +87.5% | +100.0% | -20.0% | +0.5% |
| Loan made permanent | 353 | +66.7% | +33.3% | -42.9% | +110.0% | +111.1% | -16.7% | +1.6% |
| Fee paid (fee above 0) | 2,047 | +53.1% | +55.6% | -40.0% | +105.1% | +110.3% | -25.0% | +0.8% |
| No fee (free, loan, undisclosed or no transfers row) | 4,469 | +50.0% | +33.3% | -33.3% | +86.7% | +100.0% | -20.0% | +0.7% |
| Move dated in June, before as_of | 608 | +50.0% | +44.1% | -40.0% | +86.7% | +100.0% | -20.0% | +1.3% |
| Real signing already at the buyer at as_of | 293 | +66.7% | +18.5% | -43.3% | +93.6% | +111.6% | -25.0% | +1.7% |

Share beating the position median, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,516 | 71.5% | 64.0% | 20.0% | 83.1% | 84.1% | 31.8% | 49.9% |
| Buyer in a covered league | 6,516 | 71.5% | 64.0% | 20.0% | 83.1% | 84.1% | 31.8% | 49.9% |
| Actual signing in the 900-minute pool | 2,813 | 71.2% | 53.9% | 17.8% | 83.1% | 82.8% | 29.8% | 49.7% |
| Actual signing in the pool and not already at the buyer | 2,520 | 71.2% | 53.5% | 18.0% | 83.4% | 82.9% | 29.2% | 49.7% |
| Actual signing outside the pool | 3,703 | 71.8% | 72.0% | 22.0% | 83.1% | 85.2% | 33.4% | 50.1% |
| Detected by appearance only | 497 | 74.2% | 37.9% | 21.9% | 84.7% | 85.7% | 41.3% | 51.6% |
| Detected by appearance and transfers row | 2,539 | 71.1% | 57.6% | 19.0% | 81.5% | 81.5% | 28.7% | 49.8% |
| Detected by transfers row only | 3,480 | 71.4% | 72.0% | 20.5% | 84.1% | 85.9% | 32.7% | 49.7% |
| Loan made permanent | 353 | 70.5% | 62.7% | 15.0% | 79.2% | 82.1% | 32.6% | 49.6% |
| Fee paid (fee above 0) | 2,047 | 69.9% | 69.0% | 17.1% | 82.9% | 82.7% | 26.9% | 49.7% |
| No fee (free, loan, undisclosed or no transfers row) | 4,469 | 72.3% | 61.5% | 21.5% | 83.2% | 84.8% | 34.1% | 50.0% |
| Move dated in June, before as_of | 608 | 70.6% | 67.3% | 19.5% | 82.2% | 83.6% | 32.7% | 49.5% |
| Real signing already at the buyer at as_of | 293 | 70.9% | 57.5% | 16.2% | 81.1% | 82.5% | 34.9% | 49.4% |

Share beating the actual signing, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,516 | 50.7% | n/a | 18.4% | 60.7% | 62.0% | 27.4% | 39.7% |
| Buyer in a covered league | 6,516 | 50.7% | n/a | 18.4% | 60.7% | 62.0% | 27.4% | 39.7% |
| Actual signing in the 900-minute pool | 2,813 | 56.5% | n/a | 20.0% | 68.2% | 68.9% | 32.7% | 47.1% |
| Actual signing in the pool and not already at the buyer | 2,520 | 56.6% | n/a | 20.1% | 68.6% | 69.3% | 32.8% | 47.7% |
| Actual signing outside the pool | 3,703 | 45.5% | n/a | 16.9% | 54.1% | 55.7% | 22.8% | 33.0% |
| Detected by appearance only | 497 | 73.8% | n/a | 31.3% | 78.6% | 78.6% | 53.8% | 61.2% |
| Detected by appearance and transfers row | 2,539 | 53.7% | n/a | 20.7% | 64.8% | 65.2% | 28.6% | 43.9% |
| Detected by transfers row only | 3,480 | 45.3% | n/a | 14.8% | 55.0% | 57.1% | 22.9% | 33.3% |
| Loan made permanent | 353 | 51.5% | n/a | 11.8% | 64.3% | 65.7% | 28.7% | 39.9% |
| Fee paid (fee above 0) | 2,047 | 45.4% | n/a | 13.5% | 58.6% | 59.1% | 22.1% | 35.9% |
| No fee (free, loan, undisclosed or no transfers row) | 4,469 | 53.5% | n/a | 21.1% | 61.9% | 63.5% | 30.1% | 41.7% |
| Move dated in June, before as_of | 608 | 51.0% | n/a | 18.8% | 58.5% | 60.5% | 24.7% | 37.0% |
| Real signing already at the buyer at as_of | 293 | 56.0% | n/a | 19.0% | 64.5% | 65.6% | 32.5% | 42.5% |

Share leaving the covered leagues, every pick, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,516 | 12.2% | 8.6% | 21.1% | 15.9% | 18.1% | 17.8% | 30.1% |
| Buyer in a covered league | 6,516 | 12.2% | 8.6% | 21.1% | 15.9% | 18.1% | 17.8% | 30.1% |
| Actual signing in the 900-minute pool | 2,813 | 6.4% | 6.3% | 14.2% | 10.1% | 12.1% | 14.4% | 24.4% |
| Actual signing in the pool and not already at the buyer | 2,520 | 6.7% | 6.7% | 14.0% | 10.4% | 12.3% | 14.5% | 24.8% |
| Actual signing outside the pool | 3,703 | 16.7% | 10.3% | 26.4% | 20.3% | 22.7% | 20.4% | 34.3% |
| Detected by appearance only | 497 | 11.9% | 23.5% | 20.9% | 11.9% | 15.3% | 15.3% | 24.2% |
| Detected by appearance and transfers row | 2,539 | 8.1% | 5.5% | 17.0% | 12.1% | 14.0% | 14.4% | 27.2% |
| Detected by transfers row only | 3,480 | 15.3% | 8.7% | 24.2% | 19.3% | 21.5% | 20.6% | 33.0% |
| Loan made permanent | 353 | 5.9% | 2.8% | 14.7% | 9.9% | 11.6% | 15.6% | 23.1% |
| Fee paid (fee above 0) | 2,047 | 6.9% | 2.7% | 14.3% | 11.6% | 12.8% | 14.6% | 25.6% |
| No fee (free, loan, undisclosed or no transfers row) | 4,469 | 14.7% | 11.3% | 24.3% | 17.9% | 20.5% | 19.3% | 32.1% |
| Move dated in June, before as_of | 608 | 12.7% | 10.5% | 23.4% | 16.1% | 18.6% | 16.9% | 30.3% |
| Real signing already at the buyer at as_of | 293 | 3.8% | 2.7% | 15.7% | 7.8% | 10.2% | 13.0% | 21.4% |

Minutes share, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,516 | 40.2% | 38.7% | 41.6% | 31.2% | 28.3% | 53.4% | 31.4% |
| Buyer in a covered league | 6,516 | 40.2% | 38.7% | 41.6% | 31.2% | 28.3% | 53.4% | 31.4% |
| Actual signing in the 900-minute pool | 2,813 | 44.4% | 46.4% | 46.6% | 34.6% | 29.5% | 57.4% | 33.8% |
| Actual signing in the pool and not already at the buyer | 2,520 | 44.1% | 47.6% | 46.5% | 34.6% | 29.4% | 57.1% | 33.7% |
| Actual signing outside the pool | 3,703 | 37.0% | 32.9% | 37.9% | 28.7% | 27.5% | 50.4% | 29.6% |
| Detected by appearance only | 497 | 38.2% | 37.0% | 37.2% | 26.7% | 27.9% | 46.1% | 30.4% |
| Detected by appearance and transfers row | 2,539 | 43.3% | 46.6% | 45.1% | 33.6% | 28.7% | 55.8% | 32.9% |
| Detected by transfers row only | 3,480 | 38.3% | 33.2% | 39.8% | 30.1% | 28.1% | 52.7% | 30.5% |
| Loan made permanent | 353 | 46.0% | 53.4% | 47.3% | 36.0% | 30.5% | 57.7% | 35.1% |
| Fee paid (fee above 0) | 2,047 | 44.8% | 46.1% | 46.7% | 34.6% | 29.3% | 57.5% | 33.8% |
| No fee (free, loan, undisclosed or no transfers row) | 4,469 | 38.1% | 35.3% | 39.3% | 29.7% | 27.9% | 51.5% | 30.3% |
| Move dated in June, before as_of | 608 | 40.5% | 24.9% | 41.9% | 31.4% | 28.3% | 55.4% | 31.4% |
| Real signing already at the buyer at as_of | 293 | 47.1% | 35.9% | 47.9% | 34.1% | 29.7% | 59.7% | 34.8% |

The agent chooses only from the 900-minute pool; most real signings come from outside it. The row "Actual signing in the pool and not already at the buyer" compares like with like: every strategy could pick the same players.

Movers questions only have buyers in the covered leagues, so there is no "outside" row. Detected by: the first league appearance for a new club (appearance), the same plus a `transfers` row into that club (appearance and transfers row), or a `transfers` row alone. Fee: the `transfers` row's fee; free, loan, undisclosed and no-row moves have none. A move dated in June sits before as_of, so the player is usually already at the buyer in the as-of data: when he is in the 900-minute pool he counts as the buyer's own player and is excluded from every strategy's pool for that question (row "Real signing already at the buyer at as_of"). So "Actual signing in the 900-minute pool" does not mean every strategy could have picked him; the row "Actual signing in the pool and not already at the buyer" does. A loan made permanent (his latest summer row goes to a club he played for in the 12 months before 1 July) counts as transfers row only.

#### Like for like with intervals (2,813 questions whose real signing was in the pool)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +57.9% (+48.1 to +75.0) | 71.2% (67.7 to 74.7) | 56.5% (53.7 to 59.1) | 6.4% (4.7 to 8.2) | 44.4% (42.1 to 46.6) | 2.64x (2.41 to 2.90) |
| Actual signing | +7.1% (+5.0 to +11.1) | 53.9% (52.1 to 55.9) | n/a | 6.3% (5.3 to 7.1) | 46.4% (45.5 to 47.4) | 3.22x (3.05 to 3.36) |
| Highest MV | -40.0% (-41.2 to -33.8) | 17.8% (15.1 to 20.3) | 20.0% (18.1 to 21.8) | 14.2% (12.2 to 16.5) | 46.6% (44.8 to 48.5) | 3.64x (3.35 to 3.83) |
| Youngest | +100.0% (+66.7 to +166.7) | 83.1% (73.9 to 90.6) | 68.2% (62.4 to 73.2) | 10.1% (5.1 to 16.1) | 34.6% (27.8 to 40.7) | 3.21x (2.75 to 3.60) |
| Age curve | +100.0% (+68.8 to +166.7) | 82.8% (73.8 to 91.3) | 68.9% (62.9 to 75.0) | 12.1% (5.8 to 19.1) | 29.5% (23.4 to 36.0) | 3.19x (2.75 to 3.58) |
| Most minutes | -25.0% (-33.3 to -16.7) | 29.8% (22.0 to 38.9) | 32.7% (28.4 to 37.4) | 14.4% (8.8 to 20.3) | 57.4% (51.6 to 62.6) | 3.66x (3.16 to 4.25) |
| Random (1,000 draws) | +0.8% (+0.5 to +1.9) | 49.7% (49.3 to 50.1) | 47.1% (46.0 to 48.4) | 24.4% (23.4 to 25.7) | 33.8% (33.4 to 34.3) | 3.46x (3.20 to 3.74) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +50.8 pp, 95% interval +38.9 to +66.7 | ahead, +17.3 pp, 95% interval +13.8 to +20.6 | ahead, +6.5 pp, 95% interval +3.7 to +9.1 | tie, +0.1 pp, 95% interval -1.6 to +2.0 | tie, -2.0 pp, 95% interval -4.2 to +0.3 | ahead, -0.58x, 95% interval -0.79 to -0.36 |
| Highest MV | ahead, +97.9 pp, 95% interval +83.3 to +111.5 | ahead, +53.4 pp, 95% interval +49.5 to +57.3 | ahead, +36.5 pp, 95% interval +33.2 to +39.5 | ahead, -7.8 pp, 95% interval -10.7 to -4.9 | tie, -2.2 pp, 95% interval -5.4 to +1.2 | ahead, -1.00x, 95% interval -1.17 to -0.70 |
| Youngest | behind, -42.1 pp, 95% interval -100.9 to -11.1 | behind, -12.0 pp, 95% interval -18.9 to -3.9 | behind, -11.7 pp, 95% interval -16.6 to -6.3 | tie, -3.8 pp, 95% interval -9.2 to +1.0 | ahead, +9.8 pp, 95% interval +4.8 to +14.8 | ahead, -0.56x, 95% interval -0.81 to -0.28 |
| Age curve | tie, -42.1 pp, 95% interval -114.3 to +0.0 | behind, -11.6 pp, 95% interval -19.5 to -3.1 | behind, -12.4 pp, 95% interval -18.3 to -6.1 | ahead, -5.7 pp, 95% interval -11.4 to -0.4 | ahead, +14.9 pp, 95% interval +9.1 to +20.7 | ahead, -0.54x, 95% interval -0.87 to -0.19 |
| Most minutes | ahead, +82.9 pp, 95% interval +66.7 to +97.8 | ahead, +41.4 pp, 95% interval +32.4 to +50.5 | ahead, +23.7 pp, 95% interval +19.2 to +28.0 | ahead, -8.0 pp, 95% interval -13.9 to -2.5 | behind, -13.0 pp, 95% interval -16.8 to -8.8 | ahead, -1.02x, 95% interval -1.31 to -0.73 |
| Random (1,000 draws) | ahead, +57.1 pp, 95% interval +46.8 to +73.7 | ahead, +21.5 pp, 95% interval +18.0 to +24.9 | ahead, +9.4 pp, 95% interval +6.5 to +12.2 | ahead, -18.1 pp, 95% interval -19.9 to -16.2 | ahead, +10.6 pp, 95% interval +8.4 to +12.6 | ahead, -0.82x, 95% interval -1.04 to -0.61 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +48.1% (+33.3 to +60.0) | 66.7% (63.1 to 70.1) | 55.8% (53.1 to 58.5) | 6.4% (4.7 to 8.2) | 44.4% (42.1 to 46.6) | 2.80x (2.53 to 3.06) |
| Actual signing | +0.0% (+0.0 to +6.7) | 50.6% (48.7 to 52.5) | n/a | 6.3% (5.3 to 7.1) | 46.4% (45.5 to 47.4) | 3.35x (3.20 to 3.50) |
| Highest MV | -44.4% (-46.7 to -42.9) | 15.3% (13.0 to 17.4) | 20.4% (18.7 to 22.1) | 14.2% (12.2 to 16.5) | 46.6% (44.8 to 48.5) | 3.86x (3.66 to 4.08) |
| Youngest | +86.7% (+50.0 to +125.0) | 74.7% (65.5 to 83.0) | 63.9% (58.0 to 69.7) | 10.1% (5.1 to 16.1) | 34.6% (27.8 to 40.7) | 3.40x (2.96 to 3.85) |
| Age curve | +77.8% (+50.0 to +150.0) | 72.8% (62.6 to 82.2) | 63.2% (55.9 to 69.3) | 12.1% (5.8 to 19.1) | 29.5% (23.4 to 36.0) | 3.37x (2.95 to 3.86) |
| Most minutes | -33.3% (-45.8 to -20.0) | 25.5% (18.8 to 33.6) | 31.8% (27.7 to 35.9) | 14.4% (8.8 to 20.3) | 57.4% (51.6 to 62.6) | 3.76x (3.30 to 4.38) |
| Random (1,000 draws) | -24.1% (-25.6 to -22.5) | 37.6% (36.8 to 38.2) | 38.5% (37.6 to 39.5) | 24.4% (23.4 to 25.7) | 33.8% (33.4 to 34.3) | 3.71x (3.42 to 4.00) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +48.1 pp, 95% interval +33.3 to +60.0 | ahead, +16.1 pp, 95% interval +12.5 to +19.5 | ahead, +5.8 pp, 95% interval +3.1 to +8.5 | tie, +0.1 pp, 95% interval -1.6 to +2.0 | tie, -2.0 pp, 95% interval -4.2 to +0.3 | ahead, -0.55x, 95% interval -0.75 to -0.36 |
| Highest MV | ahead, +92.6 pp, 95% interval +77.8 to +106.7 | ahead, +51.4 pp, 95% interval +47.2 to +55.5 | ahead, +35.4 pp, 95% interval +32.1 to +38.6 | ahead, -7.8 pp, 95% interval -10.7 to -4.9 | tie, -2.2 pp, 95% interval -5.4 to +1.2 | ahead, -1.06x, 95% interval -1.28 to -0.80 |
| Youngest | behind, -38.5 pp, 95% interval -66.7 to -1.9 | tie, -8.1 pp, 95% interval -15.4 to +0.1 | behind, -8.1 pp, 95% interval -13.2 to -2.7 | tie, -3.8 pp, 95% interval -9.2 to +1.0 | ahead, +9.8 pp, 95% interval +4.8 to +14.8 | ahead, -0.60x, 95% interval -0.85 to -0.37 |
| Age curve | tie, -29.6 pp, 95% interval -100.0 to +6.7 | tie, -6.2 pp, 95% interval -15.1 to +2.7 | tie, -7.4 pp, 95% interval -14.3 to +0.4 | ahead, -5.7 pp, 95% interval -11.4 to -0.4 | ahead, +14.9 pp, 95% interval +9.1 to +20.7 | ahead, -0.57x, 95% interval -0.92 to -0.29 |
| Most minutes | ahead, +81.5 pp, 95% interval +64.5 to +97.8 | ahead, +41.1 pp, 95% interval +33.1 to +49.4 | ahead, +24.0 pp, 95% interval +19.2 to +28.4 | ahead, -8.0 pp, 95% interval -13.9 to -2.5 | behind, -13.0 pp, 95% interval -16.8 to -8.8 | ahead, -0.96x, 95% interval -1.25 to -0.73 |
| Random (1,000 draws) | ahead, +72.2 pp, 95% interval +57.7 to +85.1 | ahead, +29.1 pp, 95% interval +25.6 to +32.6 | ahead, +17.3 pp, 95% interval +14.6 to +20.0 | ahead, -18.1 pp, 95% interval -19.9 to -16.2 | ahead, +10.6 pp, 95% interval +8.4 to +12.6 | ahead, -0.91x, 95% interval -1.12 to -0.70 |

#### Like for like with intervals (2,520 questions whose real signing was in the pool and not already the buyer's own player, so every strategy could pick him)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +56.9% (+48.1 to +73.7) | 71.2% (67.4 to 74.5) | 56.6% (53.7 to 59.2) | 6.7% (4.9 to 8.6) | 44.1% (41.7 to 46.5) | 2.70x (2.44 to 2.97) |
| Actual signing | +6.7% (+3.7 to +11.1) | 53.5% (51.5 to 55.5) | n/a | 6.7% (5.8 to 7.5) | 47.6% (46.6 to 48.6) | 3.31x (3.15 to 3.43) |
| Highest MV | -38.9% (-40.7 to -33.3) | 18.0% (15.5 to 20.5) | 20.1% (18.2 to 22.0) | 14.0% (11.8 to 16.5) | 46.5% (44.3 to 48.5) | 3.69x (3.46 to 3.90) |
| Youngest | +100.0% (+66.7 to +152.2) | 83.4% (74.2 to 90.8) | 68.6% (63.0 to 73.9) | 10.4% (5.2 to 16.6) | 34.6% (28.6 to 40.6) | 3.24x (2.80 to 3.71) |
| Age curve | +100.0% (+55.5 to +166.7) | 82.9% (72.6 to 90.7) | 69.3% (62.4 to 75.4) | 12.3% (6.5 to 19.7) | 29.4% (22.8 to 36.2) | 3.23x (2.80 to 3.72) |
| Most minutes | -25.0% (-33.3 to -16.7) | 29.2% (21.0 to 38.5) | 32.8% (28.5 to 37.3) | 14.5% (9.2 to 20.6) | 57.1% (51.9 to 62.0) | 3.75x (3.24 to 4.43) |
| Random (1,000 draws) | +0.8% (+0.5 to +2.0) | 49.7% (49.4 to 50.1) | 47.7% (46.5 to 48.9) | 24.8% (23.7 to 26.0) | 33.7% (33.3 to 34.1) | 3.56x (3.28 to 3.85) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +50.2 pp, 95% interval +38.9 to +65.9 | ahead, +17.7 pp, 95% interval +13.6 to +21.2 | ahead, +6.6 pp, 95% interval +3.7 to +9.2 | tie, +0.0 pp, 95% interval -1.8 to +1.9 | behind, -3.5 pp, 95% interval -5.9 to -1.2 | ahead, -0.61x, 95% interval -0.83 to -0.39 |
| Highest MV | ahead, +95.8 pp, 95% interval +83.3 to +108.5 | ahead, +53.3 pp, 95% interval +49.0 to +57.0 | ahead, +36.5 pp, 95% interval +33.2 to +39.6 | ahead, -7.3 pp, 95% interval -10.5 to -4.3 | tie, -2.4 pp, 95% interval -5.5 to +0.9 | ahead, -0.98x, 95% interval -1.23 to -0.70 |
| Youngest | behind, -43.1 pp, 95% interval -100.0 to -10.0 | behind, -12.2 pp, 95% interval -18.9 to -3.7 | behind, -12.1 pp, 95% interval -17.4 to -6.9 | tie, -3.7 pp, 95% interval -9.0 to +0.9 | ahead, +9.5 pp, 95% interval +4.5 to +14.3 | ahead, -0.54x, 95% interval -0.84 to -0.22 |
| Age curve | tie, -43.1 pp, 95% interval -114.3 to +0.0 | behind, -11.6 pp, 95% interval -19.9 to -2.8 | behind, -12.8 pp, 95% interval -19.0 to -6.4 | ahead, -5.6 pp, 95% interval -11.6 to -0.1 | ahead, +14.6 pp, 95% interval +8.6 to +20.2 | ahead, -0.53x, 95% interval -0.90 to -0.18 |
| Most minutes | ahead, +81.9 pp, 95% interval +66.7 to +96.5 | ahead, +42.0 pp, 95% interval +31.8 to +50.9 | ahead, +23.8 pp, 95% interval +18.8 to +28.2 | ahead, -7.9 pp, 95% interval -13.9 to -2.6 | behind, -13.1 pp, 95% interval -17.3 to -9.0 | ahead, -1.05x, 95% interval -1.37 to -0.78 |
| Random (1,000 draws) | ahead, +56.0 pp, 95% interval +46.4 to +73.0 | ahead, +21.5 pp, 95% interval +17.7 to +24.8 | ahead, +8.9 pp, 95% interval +6.1 to +11.4 | ahead, -18.1 pp, 95% interval -20.0 to -16.1 | ahead, +10.4 pp, 95% interval +8.1 to +12.7 | ahead, -0.86x, 95% interval -1.12 to -0.65 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +48.1% (+33.3 to +60.0) | 66.5% (62.7 to 70.0) | 55.9% (53.0 to 58.5) | 6.7% (4.9 to 8.6) | 44.1% (41.7 to 46.5) | 2.86x (2.56 to 3.17) |
| Actual signing | +0.0% (-2.2 to +5.0) | 49.9% (48.0 to 51.9) | n/a | 6.7% (5.8 to 7.5) | 47.6% (46.6 to 48.6) | 3.43x (3.30 to 3.59) |
| Highest MV | -44.4% (-46.7 to -41.7) | 15.4% (13.3 to 17.7) | 20.8% (18.9 to 22.5) | 14.0% (11.8 to 16.5) | 46.5% (44.3 to 48.5) | 3.92x (3.71 to 4.20) |
| Youngest | +86.7% (+50.0 to +125.0) | 74.7% (65.4 to 83.7) | 64.3% (58.1 to 70.0) | 10.4% (5.2 to 16.6) | 34.6% (28.6 to 40.6) | 3.49x (3.06 to 3.98) |
| Age curve | +77.8% (+50.0 to +150.0) | 72.7% (62.1 to 81.4) | 63.5% (56.3 to 70.1) | 12.3% (6.5 to 19.7) | 29.4% (22.8 to 36.2) | 3.47x (2.97 to 3.99) |
| Most minutes | -33.3% (-45.8 to -20.0) | 25.0% (17.9 to 33.1) | 32.0% (28.0 to 36.1) | 14.5% (9.2 to 20.6) | 57.1% (51.9 to 62.0) | 3.85x (3.38 to 4.49) |
| Random (1,000 draws) | -24.4% (-26.1 to -23.0) | 37.4% (36.7 to 38.0) | 39.0% (37.9 to 40.0) | 24.8% (23.7 to 26.0) | 33.7% (33.3 to 34.1) | 3.81x (3.52 to 4.12) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +48.1 pp, 95% interval +33.3 to +60.0 | ahead, +16.5 pp, 95% interval +12.3 to +20.2 | ahead, +5.9 pp, 95% interval +3.0 to +8.5 | tie, +0.0 pp, 95% interval -1.8 to +1.9 | behind, -3.5 pp, 95% interval -5.9 to -1.2 | ahead, -0.57x, 95% interval -0.81 to -0.37 |
| Highest MV | ahead, +92.6 pp, 95% interval +77.1 to +104.6 | ahead, +51.0 pp, 95% interval +46.7 to +55.1 | ahead, +35.1 pp, 95% interval +31.7 to +38.3 | ahead, -7.3 pp, 95% interval -10.5 to -4.3 | tie, -2.4 pp, 95% interval -5.5 to +0.9 | ahead, -1.06x, 95% interval -1.34 to -0.81 |
| Youngest | behind, -38.5 pp, 95% interval -71.1 to -3.8 | behind, -8.3 pp, 95% interval -15.3 to -0.1 | behind, -8.4 pp, 95% interval -13.4 to -2.7 | tie, -3.7 pp, 95% interval -9.0 to +0.9 | ahead, +9.5 pp, 95% interval +4.5 to +14.3 | ahead, -0.64x, 95% interval -0.88 to -0.33 |
| Age curve | tie, -29.6 pp, 95% interval -101.6 to +1.9 | tie, -6.2 pp, 95% interval -15.0 to +3.0 | behind, -7.7 pp, 95% interval -15.1 to -0.6 | ahead, -5.6 pp, 95% interval -11.6 to -0.1 | ahead, +14.6 pp, 95% interval +8.6 to +20.2 | ahead, -0.61x, 95% interval -0.93 to -0.28 |
| Most minutes | ahead, +81.5 pp, 95% interval +63.5 to +94.4 | ahead, +41.5 pp, 95% interval +32.6 to +49.5 | ahead, +23.9 pp, 95% interval +18.9 to +28.5 | ahead, -7.9 pp, 95% interval -13.9 to -2.6 | behind, -13.1 pp, 95% interval -17.3 to -9.0 | ahead, -0.99x, 95% interval -1.30 to -0.75 |
| Random (1,000 draws) | ahead, +72.6 pp, 95% interval +57.6 to +84.5 | ahead, +29.1 pp, 95% interval +25.3 to +32.5 | ahead, +16.9 pp, 95% interval +14.2 to +19.5 | ahead, -18.1 pp, 95% interval -20.0 to -16.1 | ahead, +10.4 pp, 95% interval +8.1 to +12.7 | ahead, -0.95x, 95% interval -1.20 to -0.72 |

## Squad fill

One question per club with 2 or more priced fee-paid signings dated 1 July to 31 August (the same set whatever the sign_one questions): slots are their positions, the budget their total proxied price. Every strategy works to that one shared budget: the agent solves the MILP; each baseline fills the slots in signing order, taking its rule's best candidate (Random: a uniform draw) among those whose price still leaves enough budget to fill the remaining slots with the cheapest players at their positions; no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. Intervals: club-windows share players (see Pick concentration), so the bootstrap resamples club-windows and (window, player) picks together, 1,000 resamples, seed 0; see Definitions. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### Pooled (2020 to 2023), 771 club-windows

Valued members only (members that left are dropped from growth and beat rate; regret only where no member left):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +129.4% (+100.0 to +164.8) | 73.9% (69.7 to 78.4) | 58.7% (51.9 to 66.3) | 16.5% (13.5 to 20.8) | 37.5% (34.0 to 40.9) | 5.66x (4.03 to 6.76) |
| Actual signing | +76.7% (+63.3 to +102.5) | 71.8% (67.2 to 74.7) | n/a | 2.7% (1.4 to 4.5) | 30.2% (27.5 to 34.2) | 6.37x (5.62 to 7.01) |
| Highest MV | -33.3% (-39.0 to -25.0) | 21.5% (17.2 to 26.3) | 9.7% (5.9 to 14.6) | 36.8% (32.4 to 42.4) | 35.3% (31.8 to 38.7) | 5.99x (4.39 to 7.53) |
| Youngest | +133.3% (+99.6 to +169.9) | 82.9% (77.3 to 87.6) | 62.9% (54.2 to 71.1) | 14.5% (9.5 to 20.2) | 31.6% (27.4 to 36.3) | 6.04x (4.62 to 7.19) |
| Age curve | +121.9% (+83.3 to +176.9) | 82.0% (75.2 to 87.2) | 60.7% (49.2 to 70.4) | 14.7% (8.2 to 22.0) | 27.6% (23.7 to 31.7) | 6.30x (4.89 to 7.32) |
| Most minutes | -20.0% (-30.5 to -11.1) | 27.9% (21.7 to 34.9) | 15.4% (10.1 to 20.8) | 17.6% (13.6 to 23.3) | 54.1% (49.5 to 58.2) | 6.97x (5.60 to 8.28) |
| Random (1,000 draws) | +9.5% (+8.6 to +12.5) | 49.6% (49.0 to 50.0) | 29.1% (25.7 to 32.7) | 26.3% (22.9 to 29.0) | 34.1% (33.3 to 35.2) | 6.46x (5.43 to 7.30) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +52.7 pp, 95% interval -4.6 to +106.3 | tie, +2.1 pp, 95% interval -5.5 to +12.2 | tie, +8.7 pp, 95% interval -1.4 to +21.4 | behind, +13.8 pp, 95% interval +8.4 to +20.4 | tie, +7.2 pp, 95% interval -0.5 to +12.4 | tie, -0.70x, 95% interval -2.64 to +1.06 |
| Highest MV | ahead, +162.7 pp, 95% interval +115.6 to +210.2 | ahead, +52.4 pp, 95% interval +42.5 to +61.1 | ahead, +49.0 pp, 95% interval +37.5 to +62.5 | ahead, -20.3 pp, 95% interval -27.6 to -12.4 | tie, +2.1 pp, 95% interval -2.2 to +7.8 | tie, -0.32x, 95% interval -3.17 to +2.28 |
| Youngest | tie, -4.0 pp, 95% interval -78.2 to +61.0 | tie, -9.0 pp, 95% interval -16.4 to +0.4 | tie, -4.1 pp, 95% interval -17.0 to +10.2 | tie, +2.0 pp, 95% interval -5.4 to +9.9 | tie, +5.8 pp, 95% interval -0.9 to +11.7 | tie, -0.37x, 95% interval -2.15 to +1.74 |
| Age curve | tie, +7.5 pp, 95% interval -73.2 to +77.2 | tie, -8.1 pp, 95% interval -15.9 to +2.9 | tie, -2.0 pp, 95% interval -15.6 to +15.4 | tie, +1.8 pp, 95% interval -6.2 to +10.6 | ahead, +9.8 pp, 95% interval +2.6 to +16.1 | tie, -0.64x, 95% interval -2.60 to +1.49 |
| Most minutes | ahead, +149.4 pp, 95% interval +102.9 to +201.5 | ahead, +46.0 pp, 95% interval +35.8 to +56.4 | ahead, +43.3 pp, 95% interval +30.9 to +58.8 | tie, -1.1 pp, 95% interval -8.7 to +6.2 | behind, -16.6 pp, 95% interval -22.2 to -10.2 | tie, -1.31x, 95% interval -3.51 to +0.67 |
| Random (1,000 draws) | ahead, +119.8 pp, 95% interval +90.9 to +154.4 | ahead, +24.3 pp, 95% interval +20.2 to +28.9 | ahead, +29.7 pp, 95% interval +24.4 to +36.8 | ahead, -9.7 pp, 95% interval -13.4 to -4.3 | ahead, +3.4 pp, 95% interval +0.1 to +6.4 | tie, -0.80x, 95% interval -1.98 to +0.16 |

Leavers counted as losses (a member that left is worth 0 at 24 months, never beats, creates minus its price):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +119.5% (+89.2 to +153.3) | 61.4% (56.8 to 66.0) | 57.1% (50.4 to 65.1) | 16.5% (13.5 to 20.8) | 37.5% (34.0 to 40.9) | 5.83x (4.73 to 6.70) |
| Actual signing | +72.8% (+56.5 to +99.7) | 69.8% (65.3 to 73.0) | n/a | 2.7% (1.4 to 4.5) | 30.2% (27.5 to 34.2) | 6.56x (5.81 to 7.15) |
| Highest MV | -40.3% (-46.6 to -33.3) | 14.1% (11.0 to 17.3) | 9.6% (5.8 to 14.4) | 36.8% (32.4 to 42.4) | 35.3% (31.8 to 38.7) | 7.61x (6.90 to 8.47) |
| Youngest | +114.0% (+84.0 to +162.7) | 71.1% (64.1 to 77.1) | 60.4% (51.8 to 69.0) | 14.5% (9.5 to 20.2) | 31.6% (27.4 to 36.3) | 6.95x (5.68 to 7.98) |
| Age curve | +105.1% (+74.0 to +150.0) | 69.5% (62.3 to 75.4) | 57.6% (46.5 to 67.2) | 14.7% (8.2 to 22.0) | 27.6% (23.7 to 31.7) | 7.21x (5.98 to 8.17) |
| Most minutes | -29.6% (-37.1 to -19.2) | 23.0% (17.5 to 28.9) | 13.2% (8.4 to 18.4) | 17.6% (13.6 to 23.3) | 54.1% (49.5 to 58.2) | 7.62x (6.35 to 8.67) |
| Random (1,000 draws) | -9.1% (-11.4 to -3.9) | 36.6% (35.1 to 38.2) | 24.4% (21.3 to 27.9) | 26.3% (22.9 to 29.0) | 34.1% (33.3 to 35.2) | 7.42x (6.42 to 8.24) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | tie, +46.6 pp, 95% interval -9.1 to +106.7 | tie, -8.4 pp, 95% interval -16.3 to +1.2 | tie, +7.1 pp, 95% interval -2.6 to +20.2 | behind, +13.8 pp, 95% interval +8.4 to +20.4 | tie, +7.2 pp, 95% interval -0.5 to +12.4 | tie, -0.74x, 95% interval -1.83 to +0.23 |
| Highest MV | ahead, +159.8 pp, 95% interval +114.6 to +207.4 | ahead, +47.4 pp, 95% interval +39.3 to +53.4 | ahead, +47.5 pp, 95% interval +35.9 to +61.0 | ahead, -20.3 pp, 95% interval -27.6 to -12.4 | tie, +2.1 pp, 95% interval -2.2 to +7.8 | ahead, -1.79x, 95% interval -3.09 to -1.02 |
| Youngest | tie, +5.4 pp, 95% interval -70.0 to +61.7 | behind, -9.6 pp, 95% interval -18.6 to -0.4 | tie, -3.4 pp, 95% interval -16.6 to +10.9 | tie, +2.0 pp, 95% interval -5.4 to +9.9 | tie, +5.8 pp, 95% interval -0.9 to +11.7 | ahead, -1.12x, 95% interval -2.14 to -0.07 |
| Age curve | tie, +14.4 pp, 95% interval -62.1 to +83.6 | tie, -8.0 pp, 95% interval -16.6 to +2.6 | tie, -0.5 pp, 95% interval -14.6 to +16.7 | tie, +1.8 pp, 95% interval -6.2 to +10.6 | ahead, +9.8 pp, 95% interval +2.6 to +16.1 | ahead, -1.38x, 95% interval -2.46 to -0.29 |
| Most minutes | ahead, +149.0 pp, 95% interval +99.8 to +203.3 | ahead, +38.5 pp, 95% interval +29.6 to +47.4 | ahead, +43.8 pp, 95% interval +31.6 to +60.3 | tie, -1.1 pp, 95% interval -8.7 to +6.2 | behind, -16.6 pp, 95% interval -22.2 to -10.2 | ahead, -1.79x, 95% interval -2.90 to -0.79 |
| Random (1,000 draws) | ahead, +128.5 pp, 95% interval +98.3 to +160.6 | ahead, +24.9 pp, 95% interval +20.4 to +29.4 | ahead, +32.7 pp, 95% interval +27.5 to +39.7 | ahead, -9.7 pp, 95% interval -13.4 to -4.3 | ahead, +3.4 pp, 95% interval +0.1 to +6.4 | ahead, -1.59x, 95% interval -2.18 to -1.02 |

Club-windows where a strategy left a slot empty (no feasible candidate under the shared budget): Agent 0, Highest MV 0, Youngest 0, Age curve 3, Most minutes 0.

By window, valued members only (point estimates):

| As of | Club-windows | Agent growth | Actual growth | Youngest growth | Random growth | Agent beats actual | Agent regret | n | Actual regret | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 163 | +139.7% | +141.3% | +154.3% | +10.3% | 54.9% | 5.38x | 118 | 6.04x | 159 |
| 2019-07-01 | 209 | +69.7% | +91.3% | +293.6% | +13.1% | 45.1% | 3.81x | 117 | 4.07x | 190 |
| 2020-07-01 | 77 | +109.3% | +147.2% | +139.4% | +15.2% | 48.1% | 6.05x | 50 | 6.43x | 76 |
| 2021-07-01 | 178 | +132.8% | +93.1% | +98.1% | +9.8% | 54.5% | 4.55x | 119 | 5.25x | 175 |
| 2022-07-01 | 230 | +136.1% | +66.2% | +133.5% | +10.2% | 64.3% | 6.60x | 110 | 7.67x | 227 |
| 2023-07-01 | 286 | +126.3% | +73.1% | +166.7% | +7.9% | 59.8% | 5.71x | 148 | 6.60x | 236 |

Valued-members regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it); the leavers-as-losses table above has no such gap.

## Calibration

p_beat_pool is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months). Players who left the covered leagues have no label; their share is reported beside each table. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets), outcomes 24 months after each window's as_of.

### Agent picks, all windows (2018 to 2023), one row per window and player

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 15.9% | 32.0% | 25 |
| 0.2 to 0.4 | 31.2% | 26.5% | 117 |
| 0.4 to 0.6 | 51.5% | 55.2% | 426 |
| 0.6 to 0.8 | 69.6% | 68.0% | 1333 |
| 0.8 to 1.0 | 83.0% | 80.5% | 573 |

Left share of agent picks (no label, excluded above): 11.1% of 9,232 picks (every question).
Mean predicted p_left of those picks: 5.6%.

### Agent picks, every question (a player picked for several questions counts each time)

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 16.2% | 38.5% | 39 |
| 0.2 to 0.4 | 30.8% | 26.0% | 262 |
| 0.4 to 0.6 | 51.9% | 56.2% | 1067 |
| 0.6 to 0.8 | 70.1% | 70.4% | 4106 |
| 0.8 to 1.0 | 82.8% | 83.2% | 2731 |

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
| p_beat_pool, agent picks | 0.045 | 1,119 | 0.015 | 1,355 |
| p_fit, whole cohort | 0.033 | 10,475 | 0.020 | 10,747 |
| p_left, whole pool | 0.020 | 11,629 | 0.118 | 12,012 |

Higher ECE in 2018 to 2020 than in 2021 to 2023 for: p_beat_pool, whole pool; p_beat_pool, agent picks; p_fit, whole cohort. Lower in 2018 to 2020 for: p_left, whole pool. The early bundles also train on fewer cohorts (3 to 5 against 6 to 8), so for the predictions that calibrate worse early, this split cannot tell a choice tuned to the later years from thinner training.

| As of | p_beat_pool, whole pool | p_beat_pool, agent picks | p_fit, whole cohort | p_left, whole pool |
|---|---:|---:|---:|---:|
| 2018-07-01 | 0.026 | 0.027 | 0.032 | 0.011 |
| 2019-07-01 | 0.046 | 0.073 | 0.046 | 0.046 |
| 2020-07-01 | 0.054 | 0.073 | 0.038 | 0.050 |
| 2021-07-01 | 0.036 | 0.027 | 0.025 | 0.009 |
| 2022-07-01 | 0.024 | 0.047 | 0.033 | 0.157 |
| 2023-07-01 | 0.025 | 0.038 | 0.012 | 0.192 |

### 80% interval coverage

| As of | Whole pool | n | Agent picks | n | Calibration cohort (out of fold) |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 82.3% | 3,573 | 79.3% | 1,230 | 80.1% |
| 2019-07-01 | 79.5% | 3,541 | 76.8% | 1,256 | 80.3% |
| 2020-07-01 | 74.3% | 3,410 | 68.6% | 1,110 | 80.0% |
| 2021-07-01 | 81.6% | 3,896 | 80.8% | 1,446 | 80.1% |
| 2022-07-01 | 79.8% | 3,147 | 80.8% | 1,553 | 80.0% |
| 2023-07-01 | 79.2% | 3,036 | 74.6% | 1,610 | 80.0% |
| Pooled | 79.5% | 20,603 | 77.1% | 8,205 |  |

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
- Age curve (baseline): from the affordable pool, the player with the highest age curve value, ties to the lower proxied price, then the lower player_id. The age curve value is the median realised 24-month log growth, ln(24-month value / as-of value), of players in the same position group (Goalkeeper, Defender, Midfield or Attack, Transfermarkt's grouping of sub_positions) and the same age in whole years at their cohort's as_of, over the window's training cohorts (`training_cohorts(con, as_of)`: cohorts dated 1 July two or more years earlier, with every 24-month value dated before the window's as_of). A cell needs 30 growth rows; a thinner cell takes the median over every position at that age, and a player with neither has no value and is skipped. Nothing from the evaluation window itself is read. Within a sign_one question every candidate shares the signing's position group, so the curve value depends on age alone and the pick is the cheapest player at the best-predicted age; the price tie-break keeps its spend, and so its value per budget euro, low by construction.
- Value created per budget euro: over solved questions, the sum of (24-month value - proxied price) over the sum of budgets. A pick that left is worth 0 at 24 months (value created = minus its price); no pick creates 0 and its budget still counts. Interval: the same linked-pick groups as every other sign_one interval here (one clustering across the report); a (window, buying club) cluster bootstrap is shown beside it for reference. It does not tie together questions from different clubs that share a pick, so it is narrower.
- Growth above the age curve: realised 24-month log growth of a valued pick minus its age curve value (as defined for the Age curve baseline, as of the window's as_of), averaged over valued picks with a curve value; picks that left are excluded. The real signing counts only when it was in the 900-minute pool (no age is recorded for the others), so agent minus actual signing is computed on the questions where both have a value (the table gives how many); agent minus a baseline uses each side's own valued picks. Same two intervals as value per budget euro.
- Pick reuse: per window, the agent's distinct picks and the most questions one player answers; overall, distinct (window, player) picks, distinct players, the most questions one (window, player) answers and the most one player answers across windows. Distinct picks by strategy: the same counts for the agent and each deterministic baseline over the headline's solved questions.
- Price: as-of market value x fee model prediction at as_of for the question's buying club: HistGradientBoosting median on log(fee/value) trained on fee-paid transfers before as_of (`backend/data/fee_model.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.

## Caveats

- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on 3,129 rows (2018), 3,435 rows (2019) (bundle cohort sizes).
- Two Task 5 choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so the reader can see whether those choices hold outside the years used to make them.
- The objective weights (lam 0.5, kappa 0) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not. They were tuned on the same question set as this report (2,716 tune questions), with fee-model prices, and are kept fixed here.
- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.
- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it (see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like.
- The agent repeats players: one strong, cheap player can be the pick for many questions at his position (see Pick concentration); Youngest reuses more than the agent (12.4 questions per pick against 3.3). The effective sample is the number of distinct picks, not the number of questions; the intervals resample a reused player as one block, for both sides of each comparison, and the "once per distinct pick" table reweights them. Reliability tables show distinct picks.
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
