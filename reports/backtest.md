# Walk-forward backtest

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Windows as of 1 July 2018 to 2023; questions are real summer moves into clubs in the covered leagues at as_of (`summer_movers`: appearance-detected moves plus `transfers` rows dated 1 June to 30 September, appearances to 15 October; free transfers, loans and moves without a fee included), plus loans made permanent into those clubs (see backend/backtest/windows.py); squad_fill questions are the fee-paid signings dated 1 July to 31 August throughout; outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). Generated 2026-11-26 by `uv run tda backtest`; window compute time 50.5 minutes in total.

Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee/value ratio fitted on fees before as_of). Baselines choose from the same affordable pool. Models are retrained per window on outcomes dated before its as_of. squad_fill is posed by the fee-paid signings (1 July to 31 August) whatever the sign_one question set. Definitions are at the end.

Selection on the outcome: an "appearance" or "appearance and transfers row" question exists only because the real signing played a league game for the buyer by 15 October, and a player bought and moved on in the same summer is dropped. Agent and baseline picks carry no such condition. This favours the Actual signing on minutes share and left share, and through them on agent minus actual and hit rate. The "Detected by" rows of the subsets table show the size of the gap; the fee-paid table has no such condition.

## What the agent is and is not better at (2020 to 2023)

Read from the 95% intervals below (bootstrap that resamples a reused player as one block on both sides of each comparison, 1,000 resamples, seed 0). A difference counts as a lead only when its interval excludes zero; otherwise it is a tie. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); windows as of 1 July 2020 to 2023; outcomes 24 months later.

- Against the clubs' real signings the agent leads them on median growth: +110.0% against +33.3% (+76.7 pp, 95% interval +57.1 to +116.7). Counting picks that left as losses it leads them: +87.5% against +23.1% (+64.4 pp, 95% interval +40.0 to +86.2).
- Question by question the margin is thin. The agent's pick grew more than the real signing in 63.3% (60.2 to 66.3) of questions where both were still valued (more often than not), and in 59.6% (55.9 to 63.0) when a pick that left counts as a loss (more often than not). Its picks leave the covered leagues about as often as the real signings, a tie (11.7% against 8.6%; +3.1 pp, 95% interval -0.1 to +6.9).
- Against the one-line rule "sign the youngest affordable player" the agent is statistically tied on growth, beat rate and hit rate, with leavers excluded and with leavers as losses. Leavers excluded: tie on median growth (+10.0 pp, 95% interval -36.7 to +59.3); share beating the position median (+2.7 pp, 95% interval -5.8 to +11.9); share beating the actual signing (+1.8 pp, 95% interval -3.9 to +7.5); ahead on none; behind on none. Leavers as losses: tie on median growth (+20.8 pp, 95% interval -13.3 to +50.0); share beating the position median (+4.9 pp, 95% interval -2.9 to +12.3); share beating the actual signing (+3.4 pp, 95% interval -2.0 to +8.4); ahead on none; behind on none.
- Counted once per distinct pick, Youngest's median growth is +87.1% against the agent's +87.5% (agent minus Youngest +0.4 pp, 95% interval -22.2 to +24.9, tie).
- Where the intervals support a real edge over Youngest: none. Ties: share leaving the covered leagues (-3.1 pp, 95% interval -8.5 to +1.7); minutes share (+1.6 pp, 95% interval -5.0 to +7.0); median regret (-0.48x, 95% interval -0.95 to +0.08). Behind: none. Regret with leavers as losses: ahead (-0.59x, 95% interval -0.97 to -0.12). Weighted once per distinct pick: ahead on share leaving the covered leagues (-14.0 pp, 95% interval -18.8 to -9.6); minutes share (+12.8 pp, 95% interval +9.4 to +16.1); tie on median regret (+0.30x, 95% interval -0.07 to +0.68); behind on none.
- Against the other baselines: Age curve: not clearly ahead on median growth, share beating the position median, share beating the actual signing; Highest MV: ahead on growth, beat rate and hit rate in both views; Most minutes: ahead on growth, beat rate and hit rate in both views; Random (1,000 draws): ahead on growth, beat rate and hit rate in both views.
- squad_fill (769 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: the agent is ahead of the clubs' actual squads (+109.7 pp, 95% interval +37.8 to +185.6) and tied with Youngest (+58.9 pp, 95% interval -5.9 to +126.5). Agent squads lose a larger share of members than the actual squads (12.8% against 2.7%; +10.2 pp, 95% interval +5.0 to +16.8) and about the same share of members as Youngest, a tie (12.8% against 10.9%; +1.9 pp, 95% interval -4.5 to +8.8).
- squad_fill against Youngest, valued members: +60.2 pp, 95% interval +0.0 to +128.9 (tie). The interval resamples players shared across club-windows (one agent pick sits in up to 82 portfolios). By window, the agent's median squad growth is above Youngest's in 4 of 4 headline windows; too few windows to test, so this is not evidence of a lead.
- The agent reuses players: 6,416 questions are answered by 672 distinct (window, player) picks; the top 10% of picks (67) answer 36.8% of questions, one player up to 86. Youngest reuses more than the agent (20.5 questions per pick against 9.5). Every interval resamples a reused player as one block, on both sides of a comparison, so this reuse widens the intervals instead of counting as independent evidence.

## Headline (2020 to 2023)

The objective weights (lam 0.5, kappa 0.5) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not. They were tuned on the fee-paid question set, with prices from the flat fee/value ratio, and are kept fixed here.

sign_one, 6,416 questions pooled over the windows as of 1 July 2020 to 2023, 629 resampled groups for the agent (questions linked by a shared agent pick or real signing); agent minus Actual signing 629, Highest MV 537, Youngest 210, Age curve 172, Most minutes 182 groups. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Each cell: point estimate, then its 95% interval in brackets (percent, or multiples of the budget for regret).

### Valued picks (picks that left are excluded and counted in the left share)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +110.0% (+90.5 to +150.2) | 83.9% (79.7 to 87.8) | 63.3% (60.2 to 66.3) | 11.7% (8.5 to 15.6) | 33.3% (29.7 to 37.2) | 2.85x (2.41 to 3.40) |
| Actual signing | +33.3% (+33.3 to +36.4) | 63.5% (62.4 to 64.8) | n/a | 8.6% (7.9 to 9.3) | 39.1% (38.4 to 39.8) | 3.50x (3.40 to 3.60) |
| Highest MV | -33.3% (-33.3 to -26.4) | 25.4% (23.0 to 28.1) | 20.0% (18.5 to 21.5) | 29.8% (26.9 to 32.7) | 37.3% (35.3 to 39.3) | 4.30x (4.10 to 4.57) |
| Youngest | +100.0% (+60.0 to +150.0) | 81.2% (72.1 to 89.0) | 61.5% (55.5 to 66.6) | 14.8% (9.0 to 21.6) | 31.7% (26.1 to 37.2) | 3.33x (2.78 to 3.75) |
| Age curve | +125.0% (+66.5 to +187.2) | 81.8% (71.1 to 91.3) | 64.0% (56.4 to 71.3) | 18.7% (11.2 to 27.8) | 23.2% (17.3 to 29.8) | 3.22x (2.67 to 3.78) |
| Most minutes | -16.7% (-25.0 to +0.0) | 36.9% (28.8 to 45.6) | 30.7% (26.9 to 34.8) | 19.2% (14.4 to 25.2) | 51.2% (45.2 to 56.8) | 4.15x (3.61 to 4.67) |
| Random (1,000 draws) | +8.2% (+5.8 to +10.2) | 53.3% (52.4 to 54.2) | 43.1% (42.0 to 44.1) | 31.4% (29.2 to 33.5) | 30.5% (29.7 to 31.3) | 3.90x (3.56 to 4.27) |

Valued picks per strategy: Agent 5,664, Actual signing 5,866, Highest MV 4,503, Youngest 5,465, Age curve 5,196, Most minutes 5,186, Random (1,000 draws) 4,405 of 6,416. Random: the bracket on its point estimate is the bootstrap interval, not the spread across draws (that spread, 5th to 95th percentile of the per-draw median growth, is +6.7% to +11.1%).

### Leavers counted as losses

A pick that left the covered leagues counts as growth -100%, never beats the position median, loses to a still-valued real signing, and creates minus its price in value (regret on that basis). Questions where both players left are dropped from the hit rate.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +87.5% (+66.7 to +110.0) | 74.1% (69.0 to 78.8) | 59.6% (55.9 to 63.0) | 11.7% (8.5 to 15.6) | 33.3% (29.7 to 37.2) | 2.76x (2.33 to 3.29) |
| Actual signing | +23.1% (+20.0 to +28.6) | 58.0% (56.9 to 59.3) | n/a | 8.6% (7.9 to 9.3) | 39.1% (38.4 to 39.8) | 3.59x (3.50 to 3.69) |
| Highest MV | -50.0% (-55.0 to -46.7) | 17.8% (16.0 to 19.8) | 17.8% (16.5 to 19.0) | 29.8% (26.9 to 32.7) | 37.3% (35.3 to 39.3) | 4.50x (4.26 to 4.67) |
| Youngest | +66.7% (+48.1 to +105.1) | 69.2% (60.2 to 77.6) | 56.2% (50.2 to 61.7) | 14.8% (9.0 to 21.6) | 31.7% (26.1 to 37.2) | 3.35x (2.77 to 3.82) |
| Age curve | +74.4% (+35.0 to +150.0) | 66.5% (55.8 to 77.0) | 55.8% (47.8 to 63.7) | 18.7% (11.2 to 27.8) | 23.2% (17.3 to 29.8) | 3.37x (2.80 to 3.95) |
| Most minutes | -33.3% (-40.0 to -20.0) | 29.8% (23.4 to 37.0) | 29.8% (26.3 to 33.2) | 19.2% (14.4 to 25.2) | 51.2% (45.2 to 56.8) | 4.14x (3.64 to 4.53) |
| Random (1,000 draws) | -30.5% (-33.3 to -25.6) | 36.6% (35.2 to 37.9) | 33.4% (32.2 to 34.5) | 31.4% (29.2 to 33.5) | 30.5% (29.7 to 31.3) | 3.97x (3.58 to 4.36) |

### Once per distinct pick

Valued basis; each question weighted 1 / (questions the same strategy answered with the same player in the same window), so every distinct pick counts once. Random has no fixed picks and is left out.

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +87.5% (+72.6 to +100.0) | 81.4% (78.0 to 84.4) | 58.5% (55.5 to 61.1) | 10.6% (8.3 to 13.1) | 40.4% (38.0 to 42.9) | 1.80x (1.62 to 2.00) |
| Actual signing | +33.3% (+33.3 to +36.4) | 63.5% (62.4 to 64.8) | n/a | 8.6% (7.9 to 9.3) | 39.1% (38.4 to 39.8) | 3.50x (3.40 to 3.60) |
| Highest MV | -28.0% (-33.3 to -25.0) | 31.1% (28.9 to 33.2) | 20.4% (18.7 to 22.1) | 21.0% (19.2 to 22.7) | 40.4% (39.0 to 41.8) | 3.50x (3.29 to 3.69) |
| Youngest | +87.1% (+60.0 to +105.6) | 78.8% (73.6 to 83.8) | 54.6% (50.0 to 59.2) | 24.6% (19.8 to 29.5) | 27.7% (24.5 to 30.6) | 1.50x (1.08 to 1.93) |
| Age curve | +87.5% (+63.3 to +133.3) | 81.9% (75.9 to 87.2) | 57.8% (52.7 to 63.0) | 27.6% (22.0 to 34.1) | 24.8% (21.2 to 28.3) | 1.27x (0.77 to 1.84) |
| Most minutes | -11.1% (-20.0 to +0.0) | 42.3% (37.0 to 48.0) | 31.3% (27.6 to 35.4) | 23.6% (19.4 to 27.8) | 48.4% (45.0 to 51.8) | 2.57x (2.21 to 2.95) |

### Agent minus each baseline, valued picks

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +76.7 pp, 95% interval +57.1 to +116.7 | ahead, +20.4 pp, 95% interval +15.9 to +24.8 | ahead, +13.3 pp, 95% interval +10.2 to +16.3 | tie, +3.1 pp, 95% interval -0.1 to +6.9 | behind, -5.8 pp, 95% interval -8.9 to -2.3 | ahead, -0.65x, 95% interval -0.99 to -0.30 |
| Highest MV | ahead, +143.3 pp, 95% interval +120.8 to +190.5 | ahead, +58.5 pp, 95% interval +53.4 to +63.2 | ahead, +43.4 pp, 95% interval +39.9 to +46.9 | ahead, -18.1 pp, 95% interval -22.5 to -14.0 | tie, -3.9 pp, 95% interval -7.8 to +0.4 | ahead, -1.45x, 95% interval -1.88 to -1.10 |
| Youngest | tie, +10.0 pp, 95% interval -36.7 to +59.3 | tie, +2.7 pp, 95% interval -5.8 to +11.9 | tie, +1.8 pp, 95% interval -3.9 to +7.5 | tie, -3.1 pp, 95% interval -8.5 to +1.7 | tie, +1.6 pp, 95% interval -5.0 to +7.0 | tie, -0.48x, 95% interval -0.95 to +0.08 |
| Age curve | tie, -15.0 pp, 95% interval -71.5 to +47.2 | tie, +2.1 pp, 95% interval -6.3 to +11.5 | tie, -0.7 pp, 95% interval -7.2 to +5.6 | ahead, -7.0 pp, 95% interval -15.3 to -0.6 | ahead, +10.1 pp, 95% interval +3.9 to +16.7 | tie, -0.37x, 95% interval -0.85 to +0.13 |
| Most minutes | ahead, +126.7 pp, 95% interval +103.3 to +170.1 | ahead, +47.0 pp, 95% interval +37.9 to +55.3 | ahead, +32.6 pp, 95% interval +27.8 to +37.0 | ahead, -7.5 pp, 95% interval -14.4 to -0.7 | behind, -17.9 pp, 95% interval -24.1 to -11.7 | ahead, -1.30x, 95% interval -1.74 to -0.91 |
| Random (1,000 draws) | ahead, +101.8 pp, 95% interval +82.1 to +144.0 | ahead, +30.6 pp, 95% interval +26.3 to +34.7 | ahead, +20.2 pp, 95% interval +17.3 to +23.3 | ahead, -19.6 pp, 95% interval -22.6 to -16.5 | tie, +2.8 pp, 95% interval -0.5 to +6.3 | ahead, -1.05x, 95% interval -1.42 to -0.71 |

### Agent minus each baseline, leavers counted as losses

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +64.4 pp, 95% interval +40.0 to +86.2 | ahead, +16.0 pp, 95% interval +10.6 to +21.0 | ahead, +9.6 pp, 95% interval +5.9 to +13.0 | tie, +3.1 pp, 95% interval -0.1 to +6.9 | behind, -5.8 pp, 95% interval -8.9 to -2.3 | ahead, -0.83x, 95% interval -1.15 to -0.50 |
| Highest MV | ahead, +137.5 pp, 95% interval +116.7 to +160.0 | ahead, +56.2 pp, 95% interval +50.6 to +61.0 | ahead, +41.9 pp, 95% interval +38.2 to +45.2 | ahead, -18.1 pp, 95% interval -22.5 to -14.0 | tie, -3.9 pp, 95% interval -7.8 to +0.4 | ahead, -1.74x, 95% interval -2.06 to -1.40 |
| Youngest | tie, +20.8 pp, 95% interval -13.3 to +50.0 | tie, +4.9 pp, 95% interval -2.9 to +12.3 | tie, +3.4 pp, 95% interval -2.0 to +8.4 | tie, -3.1 pp, 95% interval -8.5 to +1.7 | tie, +1.6 pp, 95% interval -5.0 to +7.0 | ahead, -0.59x, 95% interval -0.97 to -0.12 |
| Age curve | tie, +13.1 pp, 95% interval -48.1 to +55.5 | tie, +7.6 pp, 95% interval -1.6 to +18.1 | tie, +3.9 pp, 95% interval -2.8 to +11.4 | ahead, -7.0 pp, 95% interval -15.3 to -0.6 | ahead, +10.1 pp, 95% interval +3.9 to +16.7 | ahead, -0.61x, 95% interval -1.03 to -0.09 |
| Most minutes | ahead, +120.8 pp, 95% interval +97.8 to +140.8 | ahead, +44.3 pp, 95% interval +35.9 to +52.5 | ahead, +29.8 pp, 95% interval +25.4 to +34.2 | ahead, -7.5 pp, 95% interval -14.4 to -0.7 | behind, -17.9 pp, 95% interval -24.1 to -11.7 | ahead, -1.38x, 95% interval -1.72 to -1.03 |
| Random (1,000 draws) | ahead, +118.0 pp, 95% interval +95.4 to +139.0 | ahead, +37.5 pp, 95% interval +32.7 to +42.2 | ahead, +26.2 pp, 95% interval +22.8 to +29.4 | ahead, -19.6 pp, 95% interval -22.6 to -16.5 | tie, +2.8 pp, 95% interval -0.5 to +6.3 | ahead, -1.21x, 95% interval -1.53 to -0.87 |

### Agent minus each baseline, once per distinct pick

Verdict from the agent's side: ahead or behind only when the 95% interval excludes zero, tie otherwise. Lower is better for the left share and regret. Growth and rates in percentage points; regret in multiples of the budget.

| Baseline | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +54.2 pp, 95% interval +35.4 to +66.7 | ahead, +17.9 pp, 95% interval +14.3 to +21.1 | ahead, +8.5 pp, 95% interval +5.5 to +11.1 | tie, +2.0 pp, 95% interval -0.5 to +4.4 | tie, +1.3 pp, 95% interval -1.1 to +3.7 | ahead, -1.70x, 95% interval -2.01 to -1.37 |
| Highest MV | ahead, +115.5 pp, 95% interval +99.0 to +129.8 | ahead, +50.3 pp, 95% interval +46.0 to +53.9 | ahead, +38.2 pp, 95% interval +34.7 to +41.4 | ahead, -10.4 pp, 95% interval -13.5 to -7.6 | tie, +0.1 pp, 95% interval -2.7 to +2.6 | ahead, -1.70x, 95% interval -2.03 to -1.39 |
| Youngest | tie, +0.4 pp, 95% interval -22.2 to +24.9 | tie, +2.6 pp, 95% interval -2.8 to +7.7 | tie, +3.9 pp, 95% interval -0.8 to +8.8 | ahead, -14.0 pp, 95% interval -18.8 to -9.6 | ahead, +12.8 pp, 95% interval +9.4 to +16.1 | tie, +0.30x, 95% interval -0.07 to +0.68 |
| Age curve | tie, +0.0 pp, 95% interval -38.3 to +23.8 | tie, -0.5 pp, 95% interval -6.4 to +5.5 | tie, +0.7 pp, 95% interval -4.3 to +6.3 | ahead, -17.0 pp, 95% interval -21.6 to -12.6 | ahead, +15.6 pp, 95% interval +12.0 to +19.5 | behind, +0.53x, 95% interval +0.07 to +0.94 |
| Most minutes | ahead, +98.6 pp, 95% interval +81.5 to +115.3 | ahead, +39.0 pp, 95% interval +33.5 to +45.0 | ahead, +27.3 pp, 95% interval +23.6 to +31.2 | ahead, -13.1 pp, 95% interval -17.1 to -8.8 | behind, -8.0 pp, 95% interval -11.6 to -4.0 | ahead, -0.77x, 95% interval -1.15 to -0.37 |

### Agent against each baseline, pooled and by window

- Pooled 2020 to 2023, median growth, valued picks: ahead of Actual signing (+76.7 pp, 95% interval +57.1 to +116.7); Highest MV (+143.3 pp, 95% interval +120.8 to +190.5); Most minutes (+126.7 pp, 95% interval +103.3 to +170.1); Random (1,000 draws) (+101.8 pp, 95% interval +82.1 to +144.0), tie with Youngest (+10.0 pp, 95% interval -36.7 to +59.3); Age curve (-15.0 pp, 95% interval -71.5 to +47.2).
- Pooled 2020 to 2023, median growth, leavers as losses: ahead of Actual signing (+64.4 pp, 95% interval +40.0 to +86.2); Highest MV (+137.5 pp, 95% interval +116.7 to +160.0); Most minutes (+120.8 pp, 95% interval +97.8 to +140.8); Random (1,000 draws) (+118.0 pp, 95% interval +95.4 to +139.0), tie with Youngest (+20.8 pp, 95% interval -13.3 to +50.0); Age curve (+13.1 pp, 95% interval -48.1 to +55.5).
- Pooled 2020 to 2023, share beating the position median, valued picks: ahead of Actual signing (+20.4 pp, 95% interval +15.9 to +24.8); Highest MV (+58.5 pp, 95% interval +53.4 to +63.2); Most minutes (+47.0 pp, 95% interval +37.9 to +55.3); Random (1,000 draws) (+30.6 pp, 95% interval +26.3 to +34.7), tie with Youngest (+2.7 pp, 95% interval -5.8 to +11.9); Age curve (+2.1 pp, 95% interval -6.3 to +11.5).
- Pooled 2020 to 2023, share beating the position median, leavers as losses: ahead of Actual signing (+16.0 pp, 95% interval +10.6 to +21.0); Highest MV (+56.2 pp, 95% interval +50.6 to +61.0); Most minutes (+44.3 pp, 95% interval +35.9 to +52.5); Random (1,000 draws) (+37.5 pp, 95% interval +32.7 to +42.2), tie with Youngest (+4.9 pp, 95% interval -2.9 to +12.3); Age curve (+7.6 pp, 95% interval -1.6 to +18.1).
- Pooled 2020 to 2023, share beating the actual signing, valued picks: ahead of a coin flip (50%) (+13.3 pp, 95% interval +10.2 to +16.3); Highest MV (+43.4 pp, 95% interval +39.9 to +46.9); Most minutes (+32.6 pp, 95% interval +27.8 to +37.0); Random (1,000 draws) (+20.2 pp, 95% interval +17.3 to +23.3), tie with Youngest (+1.8 pp, 95% interval -3.9 to +7.5); Age curve (-0.7 pp, 95% interval -7.2 to +5.6).
- Pooled 2020 to 2023, share beating the actual signing, leavers as losses: ahead of a coin flip (50%) (+9.6 pp, 95% interval +5.9 to +13.0); Highest MV (+41.9 pp, 95% interval +38.2 to +45.2); Most minutes (+29.8 pp, 95% interval +25.4 to +34.2); Random (1,000 draws) (+26.2 pp, 95% interval +22.8 to +29.4), tie with Youngest (+3.4 pp, 95% interval -2.0 to +8.4); Age curve (+3.9 pp, 95% interval -2.8 to +11.4).

Agent minus baseline by window, median growth, valued picks:

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | ahead, +66.2 pp, 95% interval +26.3 to +222.2 | ahead, +138.5 pp, 95% interval +92.6 to +312.9 | tie, -91.2 pp, 95% interval -270.1 to +120.9 | tie, -239.3 pp, 95% interval -506.0 to +25.6 | ahead, +71.8 pp, 95% interval +33.3 to +300.2 | ahead, +84.2 pp, 95% interval +43.9 to +239.0 |
| 2021-07-01 | ahead, +60.7 pp, 95% interval +11.5 to +90.5 | ahead, +125.0 pp, 95% interval +75.0 to +153.0 | tie, +50.0 pp, 95% interval -7.5 to +75.0 | tie, +65.0 pp, 95% interval -9.1 to +125.0 | ahead, +125.0 pp, 95% interval +75.0 to +150.0 | ahead, +95.4 pp, 95% interval +44.8 to +120.3 |
| 2022-07-01 | ahead, +77.2 pp, 95% interval +30.3 to +133.3 | ahead, +143.9 pp, 95% interval +97.0 to +200.0 | tie, -39.5 pp, 95% interval -166.7 to +50.0 | tie, -122.8 pp, 95% interval -1591.1 to +77.8 | ahead, +127.2 pp, 95% interval +83.3 to +200.0 | ahead, +104.8 pp, 95% interval +57.4 to +163.0 |
| 2023-07-01 | ahead, +133.3 pp, 95% interval +48.5 to +200.0 | ahead, +200.0 pp, 95% interval +123.8 to +266.7 | tie, +59.3 pp, 95% interval -59.3 to +140.7 | tie, +0.0 pp, 95% interval -166.7 to +88.9 | ahead, +200.0 pp, 95% interval +111.1 to +253.3 | ahead, +163.2 pp, 95% interval +87.0 to +232.2 |

Agent minus baseline by window, share beating the position median, valued picks:

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | ahead, +17.2 pp, 95% interval +6.0 to +27.7 | ahead, +52.3 pp, 95% interval +37.2 to +65.1 | tie, +6.6 pp, 95% interval -8.6 to +21.3 | tie, -5.1 pp, 95% interval -18.6 to +10.0 | tie, +18.8 pp, 95% interval -3.4 to +37.7 | ahead, +24.5 pp, 95% interval +14.4 to +34.2 |
| 2021-07-01 | ahead, +11.9 pp, 95% interval +2.5 to +21.2 | ahead, +47.4 pp, 95% interval +37.9 to +57.2 | tie, -5.5 pp, 95% interval -13.3 to +4.8 | tie, +13.8 pp, 95% interval -9.2 to +37.0 | ahead, +40.9 pp, 95% interval +19.0 to +59.8 | ahead, +23.8 pp, 95% interval +14.8 to +32.8 |
| 2022-07-01 | ahead, +22.4 pp, 95% interval +13.1 to +29.7 | ahead, +64.3 pp, 95% interval +56.4 to +72.1 | tie, -7.7 pp, 95% interval -16.1 to +3.8 | tie, -1.1 pp, 95% interval -16.0 to +20.0 | ahead, +57.0 pp, 95% interval +46.5 to +67.1 | ahead, +31.8 pp, 95% interval +23.0 to +39.6 |
| 2023-07-01 | ahead, +28.5 pp, 95% interval +22.6 to +32.9 | ahead, +68.2 pp, 95% interval +59.9 to +75.7 | tie, +16.3 pp, 95% interval -5.0 to +43.6 | tie, -2.9 pp, 95% interval -9.3 to +5.5 | ahead, +62.6 pp, 95% interval +52.8 to +71.9 | ahead, +40.7 pp, 95% interval +36.2 to +44.1 |

Agent minus baseline by window, share beating the actual signing, valued picks (the Actual signing column is the agent's hit rate minus 50%):

| As of | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|
| 2020-07-01 | ahead, +14.9 pp, 95% interval +7.4 to +22.6 | ahead, +45.0 pp, 95% interval +35.9 to +54.2 | tie, -0.6 pp, 95% interval -12.8 to +10.2 | tie, -8.9 pp, 95% interval -17.1 to +1.0 | ahead, +21.4 pp, 95% interval +8.4 to +33.1 | ahead, +19.4 pp, 95% interval +12.6 to +26.7 |
| 2021-07-01 | tie, +6.0 pp, 95% interval -0.9 to +12.4 | ahead, +36.7 pp, 95% interval +30.1 to +43.2 | tie, +3.9 pp, 95% interval -1.9 to +9.0 | ahead, +12.2 pp, 95% interval +1.6 to +20.1 | ahead, +30.6 pp, 95% interval +20.8 to +38.5 | ahead, +16.4 pp, 95% interval +10.3 to +22.4 |
| 2022-07-01 | ahead, +15.9 pp, 95% interval +10.5 to +20.7 | ahead, +43.9 pp, 95% interval +38.4 to +49.9 | tie, -5.0 pp, 95% interval -12.5 to +5.9 | tie, -5.2 pp, 95% interval -17.1 to +10.2 | ahead, +35.2 pp, 95% interval +26.7 to +44.1 | ahead, +21.0 pp, 95% interval +16.1 to +26.0 |
| 2023-07-01 | ahead, +17.0 pp, 95% interval +10.8 to +22.2 | ahead, +48.5 pp, 95% interval +41.5 to +55.4 | tie, +7.7 pp, 95% interval -7.2 to +26.3 | tie, -5.5 pp, 95% interval -14.7 to +4.2 | ahead, +40.5 pp, 95% interval +32.7 to +48.0 | ahead, +23.8 pp, 95% interval +18.6 to +28.6 |

### Pick concentration

Distinct picks are (window, player) pairs. Top 10% share: the share of questions answered by the most reused tenth of a strategy's distinct picks. Pooled 2020 to 2023. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| Strategy | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 6,416 | 672 | 9.5 | 36.8% | 86 |
| Actual signing | 6,416 | 6,416 | 1.0 | 10.0% | 1 |
| Highest MV | 6,416 | 2,038 | 3.1 | 31.1% | 20 |
| Youngest | 6,416 | 313 | 20.5 | 47.5% | 185 |
| Age curve | 6,390 | 221 | 28.9 | 48.2% | 219 |
| Most minutes | 6,416 | 402 | 16.0 | 39.4% | 169 |

Agent picks by window:

| As of | Questions | Distinct picks | Questions per pick | Top 10% share | Most questions for one pick |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 1,279 | 168 | 7.6 | 37.8% | 68 |
| 2019-07-01 | 1,414 | 179 | 7.9 | 34.8% | 43 |
| 2020-07-01 | 1,183 | 149 | 7.9 | 39.4% | 48 |
| 2021-07-01 | 1,475 | 170 | 8.7 | 36.1% | 55 |
| 2022-07-01 | 1,802 | 186 | 9.7 | 32.8% | 54 |
| 2023-07-01 | 1,956 | 167 | 11.7 | 35.7% | 86 |

squad_fill, pooled 2020 to 2023: slots filled per strategy, distinct (window, player) picks, and the most club-windows one player sits in. Shared players tie portfolios together, which is why the squad_fill intervals resample players as well as club-windows.

| Strategy | Slots | Distinct picks | Slots per pick | Top 10% share of slots | Most club-windows for one pick |
|---|---:|---:|---:|---:|---:|
| Agent | 2,677 | 463 | 5.8 | 43.3% | 82 |
| Actual signing | 2,677 | 2,659 | 1.0 | 10.6% | 2 |
| Highest MV | 2,677 | 1,102 | 2.4 | 49.9% | 85 |
| Youngest | 2,677 | 290 | 9.2 | 50.5% | 112 |
| Age curve | 2,675 | 202 | 13.2 | 49.6% | 136 |
| Most minutes | 2,677 | 392 | 6.8 | 40.3% | 70 |

### Coverage

80% interval coverage, whole pool, pooled: 78.8% (target 80%); on the agent's picks: 76.5%.

## Fee-paid questions only

The old sign_one question set, run as its own backtest on the same windows, models and pools: real fee-paid signings dated 1 July to 31 August, any buyer (clubs outside the covered leagues included), one question per signing. Same pricing, solver and baselines as the headline. This table covers sign_one only: squad_fill is posed by the fee-paid signings in both runs, so the Squad fill section is already on this set. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| As of | Signings | Priced | Solved | Buyer in covered league | Also a movers question | Runtime |
|---|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 773 | 708 | 698 | 65.1% | 406 | 69s |
| 2019-07-01 | 905 | 837 | 830 | 60.6% | 438 | 84s |
| 2020-07-01 | 376 | 343 | 341 | 58.0% | 177 | 35s |
| 2021-07-01 | 812 | 780 | 767 | 63.6% | 439 | 81s |
| 2022-07-01 | 1,079 | 1,029 | 1,014 | 58.3% | 529 | 96s |
| 2023-07-01 | 1,273 | 1,234 | 1,224 | 56.2% | 622 | 118s |

Also a movers question: evaluated fee-paid questions whose (player, buying club) is an evaluated sign_one question of the headline set in the same window.

### Fee-paid questions only, 2020 to 2023, valued picks (3,346 questions)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +140.0% (+100.0 to +166.7) | 85.4% (80.8 to 89.0) | 59.2% (55.3 to 62.8) | 9.4% (6.0 to 13.4) | 35.2% (31.1 to 39.3) | 2.86x (2.50 to 3.33) |
| Actual signing | +65.0% (+57.9 to +66.7) | 71.2% (69.7 to 72.8) | n/a | 3.1% (2.6 to 3.7) | 29.0% (28.0 to 30.0) | 3.53x (3.40 to 3.67) |
| Highest MV | -33.3% (-33.3 to -25.9) | 25.9% (22.8 to 29.0) | 16.6% (14.8 to 18.4) | 29.9% (26.6 to 33.4) | 37.5% (35.4 to 39.6) | 4.40x (4.16 to 4.78) |
| Youngest | +100.0% (+66.7 to +166.7) | 83.8% (74.3 to 91.3) | 56.6% (50.3 to 62.8) | 14.7% (7.5 to 24.0) | 32.2% (25.6 to 38.6) | 3.50x (2.95 to 3.92) |
| Age curve | +134.0% (+70.3 to +187.2) | 81.9% (69.2 to 92.0) | 58.8% (49.4 to 67.4) | 19.3% (10.1 to 30.7) | 23.2% (16.1 to 30.9) | 3.25x (2.68 to 3.82) |
| Most minutes | -20.0% (-33.3 to -6.7) | 32.3% (24.2 to 41.7) | 23.5% (19.0 to 28.4) | 16.9% (11.8 to 24.3) | 50.7% (44.2 to 57.3) | 4.40x (3.67 to 5.09) |
| Random (1,000 draws) | +7.3% (+5.5 to +9.2) | 53.3% (52.5 to 54.0) | 36.8% (35.4 to 38.3) | 31.6% (29.5 to 33.6) | 31.0% (30.3 to 31.7) | 4.07x (3.66 to 4.43) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +75.0 pp, 95% interval +33.3 to +106.7 | ahead, +14.2 pp, 95% interval +9.4 to +18.5 | ahead, +9.2 pp, 95% interval +5.3 to +12.8 | behind, +6.2 pp, 95% interval +2.9 to +10.2 | ahead, +6.3 pp, 95% interval +2.1 to +10.6 | ahead, -0.68x, 95% interval -1.03 to -0.30 |
| Highest MV | ahead, +173.3 pp, 95% interval +133.3 to +200.0 | ahead, +59.5 pp, 95% interval +54.7 to +64.1 | ahead, +42.6 pp, 95% interval +38.8 to +46.8 | ahead, -20.6 pp, 95% interval -25.3 to -15.8 | tie, -2.3 pp, 95% interval -6.8 to +2.2 | ahead, -1.54x, 95% interval -1.99 to -1.10 |
| Youngest | tie, +40.0 pp, 95% interval -25.0 to +80.0 | tie, +1.6 pp, 95% interval -6.3 to +11.7 | tie, +2.6 pp, 95% interval -3.1 to +9.3 | tie, -5.3 pp, 95% interval -13.1 to +0.3 | tie, +3.1 pp, 95% interval -3.2 to +9.2 | ahead, -0.64x, 95% interval -1.10 to -0.14 |
| Age curve | tie, +6.0 pp, 95% interval -66.7 to +72.2 | tie, +3.5 pp, 95% interval -6.0 to +14.2 | tie, +0.3 pp, 95% interval -7.3 to +8.2 | ahead, -9.9 pp, 95% interval -19.1 to -1.9 | ahead, +12.1 pp, 95% interval +4.6 to +20.0 | tie, -0.39x, 95% interval -0.94 to +0.19 |
| Most minutes | ahead, +160.0 pp, 95% interval +116.7 to +191.7 | ahead, +53.0 pp, 95% interval +44.3 to +61.0 | ahead, +35.7 pp, 95% interval +30.1 to +40.9 | ahead, -7.5 pp, 95% interval -14.9 to -0.9 | behind, -15.5 pp, 95% interval -22.3 to -8.9 | ahead, -1.54x, 95% interval -2.08 to -0.96 |
| Random (1,000 draws) | ahead, +132.7 pp, 95% interval +91.9 to +160.7 | ahead, +32.1 pp, 95% interval +27.9 to +35.9 | ahead, +22.4 pp, 95% interval +18.8 to +25.6 | ahead, -22.2 pp, 95% interval -25.3 to -18.8 | ahead, +4.2 pp, 95% interval +0.4 to +8.2 | ahead, -1.21x, 95% interval -1.54 to -0.83 |

### Fee-paid questions only, 2020 to 2023, leavers counted as losses (3,346 questions)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +105.1% (+77.8 to +150.0) | 77.3% (72.2 to 82.2) | 55.0% (50.4 to 58.9) | 9.4% (6.0 to 13.4) | 35.2% (31.1 to 39.3) | 2.88x (2.50 to 3.45) |
| Actual signing | +60.0% (+50.0 to +65.9) | 68.9% (67.4 to 70.5) | n/a | 3.1% (2.6 to 3.7) | 29.0% (28.0 to 30.0) | 3.60x (3.50 to 3.75) |
| Highest MV | -50.0% (-55.0 to -46.7) | 18.1% (15.9 to 20.4) | 12.9% (11.5 to 14.4) | 29.9% (26.6 to 33.4) | 37.5% (35.4 to 39.6) | 4.81x (4.54 to 5.00) |
| Youngest | +77.8% (+50.0 to +125.0) | 71.5% (61.1 to 80.9) | 49.7% (42.7 to 56.9) | 14.7% (7.5 to 24.0) | 32.2% (25.6 to 38.6) | 3.67x (3.14 to 4.21) |
| Age curve | +77.8% (+33.3 to +166.7) | 66.1% (52.4 to 78.6) | 48.8% (39.1 to 58.5) | 19.3% (10.1 to 30.7) | 23.2% (16.1 to 30.9) | 3.60x (2.95 to 4.23) |
| Most minutes | -33.3% (-45.8 to -16.7) | 26.9% (20.1 to 35.0) | 21.5% (17.9 to 25.5) | 16.9% (11.8 to 24.3) | 50.7% (44.2 to 57.3) | 4.40x (3.83 to 4.92) |
| Random (1,000 draws) | -30.9% (-33.3 to -26.8) | 36.4% (35.3 to 37.5) | 26.7% (25.3 to 27.9) | 31.6% (29.5 to 33.6) | 31.0% (30.3 to 31.7) | 4.29x (3.86 to 4.68) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +45.1 pp, 95% interval +16.2 to +92.5 | ahead, +8.4 pp, 95% interval +2.3 to +14.1 | ahead, +5.0 pp, 95% interval +0.4 to +8.9 | behind, +6.2 pp, 95% interval +2.9 to +10.2 | ahead, +6.3 pp, 95% interval +2.1 to +10.6 | ahead, -0.73x, 95% interval -1.03 to -0.30 |
| Highest MV | ahead, +155.1 pp, 95% interval +130.0 to +201.5 | ahead, +59.2 pp, 95% interval +54.0 to +64.6 | ahead, +42.1 pp, 95% interval +38.0 to +46.1 | ahead, -20.6 pp, 95% interval -25.3 to -15.8 | tie, -2.3 pp, 95% interval -6.8 to +2.2 | ahead, -1.94x, 95% interval -2.30 to -1.50 |
| Youngest | tie, +27.4 pp, 95% interval -0.0 to +75.0 | tie, +5.9 pp, 95% interval -2.7 to +16.2 | tie, +5.3 pp, 95% interval -0.6 to +12.6 | tie, -5.3 pp, 95% interval -13.1 to +0.3 | tie, +3.1 pp, 95% interval -3.2 to +9.2 | ahead, -0.79x, 95% interval -1.30 to -0.27 |
| Age curve | tie, +27.4 pp, 95% interval -53.4 to +88.9 | tie, +11.3 pp, 95% interval -0.1 to +23.3 | tie, +6.1 pp, 95% interval -2.5 to +15.5 | ahead, -9.9 pp, 95% interval -19.1 to -1.9 | ahead, +12.1 pp, 95% interval +4.6 to +20.0 | ahead, -0.73x, 95% interval -1.34 to -0.05 |
| Most minutes | ahead, +138.5 pp, 95% interval +110.5 to +181.6 | ahead, +50.5 pp, 95% interval +42.0 to +58.2 | ahead, +33.4 pp, 95% interval +29.0 to +37.8 | ahead, -7.5 pp, 95% interval -14.9 to -0.9 | behind, -15.5 pp, 95% interval -22.3 to -8.9 | ahead, -1.53x, 95% interval -1.87 to -1.07 |
| Random (1,000 draws) | ahead, +136.1 pp, 95% interval +108.8 to +179.3 | ahead, +40.9 pp, 95% interval +36.2 to +45.8 | ahead, +28.3 pp, 95% interval +24.4 to +31.8 | ahead, -22.2 pp, 95% interval -25.3 to -18.8 | ahead, +4.2 pp, 95% interval +0.4 to +8.2 | ahead, -1.41x, 95% interval -1.72 to -1.01 |

## Value per budget euro, growth above the age curve, pick reuse (2020 to 2023)

sign_one, 6,416 solved questions, windows as of 1 July 2020 to 2023, outcomes 24 months later. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). 95% intervals: bootstrap, 1,000 resamples, numpy seed 0, agent minus a baseline recomputed on the same draw. Method: the main interval resamples the same linked-pick groups as every other sign_one interval in this report; the (window, buying club) interval (833 clusters) is shown beside it for reference and is narrower because it ignores one player answering several clubs' questions. Definitions are at the end.

Value created per budget euro (a pick that left is worth 0 at 24 months):

| Strategy | Value per budget EUR (linked-pick interval) | (window, club) interval | Agent minus this strategy, linked-pick groups | Agent minus this strategy, (window, club) clusters |
|---|---:|---:|---:|---:|
| Agent | 0.712 (0.560 to 0.879) | 0.654 to 0.778 |  |  |
| Actual signing | 0.165 (0.121 to 0.209) | 0.115 to 0.221 | ahead, +0.547 (+0.389 to +0.700), 629 groups | ahead, +0.547 (+0.474 to +0.620) |
| Highest MV | -0.419 (-0.448 to -0.387) | -0.445 to -0.393 | ahead, +1.131 (+0.976 to +1.299), 537 groups | ahead, +1.131 (+1.066 to +1.212) |
| Youngest | 0.335 (0.203 to 0.497) | 0.296 to 0.374 | ahead, +0.377 (+0.188 to +0.564), 210 groups | ahead, +0.377 (+0.323 to +0.436) |
| Age curve | 0.309 (0.141 to 0.495) | 0.275 to 0.344 | ahead, +0.403 (+0.142 to +0.638), 172 groups | ahead, +0.403 (+0.352 to +0.458) |
| Most minutes | -0.180 (-0.245 to -0.094) | -0.202 to -0.159 | ahead, +0.892 (+0.745 to +1.033), 182 groups | ahead, +0.892 (+0.833 to +0.957) |

Growth above the age curve (mean log growth over valued picks with a curve value; the real signing only when it was in the 900-minute pool, so agent minus actual signing is computed on the questions where both have a value, and its row gives how many):

| Strategy | Mean log growth above the age curve (linked-pick interval) | (window, club) interval | Picks | Agent minus this strategy, linked-pick groups | Agent minus this strategy, (window, club) clusters |
|---|---:|---:|---:|---:|---:|
| Agent | +0.226 (+0.120 to +0.335) | +0.197 to +0.254 | 5,639 |  |  |
| Actual signing | +0.016 (-0.012 to +0.044) | -0.013 to +0.049 | 2,632 | ahead, +0.135 (+0.023 to +0.243), 629 groups, paired on 2,526 questions (39.4% of 6,416; groups counted over all questions) | ahead, +0.135 (+0.088 to +0.179), paired on 2,526 questions (39.4% of 6,416; groups counted over all questions) |
| Highest MV | -0.008 (-0.045 to +0.030) | -0.026 to +0.010 | 4,345 | ahead, +0.235 (+0.128 to +0.343), 537 groups | ahead, +0.235 (+0.203 to +0.265) |
| Youngest | -0.056 (-0.273 to +0.159) | -0.094 to -0.016 | 5,128 | ahead, +0.282 (+0.057 to +0.501), 210 groups | ahead, +0.282 (+0.244 to +0.320) |
| Age curve | +0.077 (-0.229 to +0.396) | +0.027 to +0.128 | 5,196 | tie, +0.149 (-0.154 to +0.418), 172 groups | ahead, +0.149 (+0.110 to +0.188) |
| Most minutes | +0.222 (+0.136 to +0.314) | +0.203 to +0.242 | 4,852 | tie, +0.004 (-0.127 to +0.128), 182 groups | tie, +0.004 (-0.027 to +0.035) |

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
| 2018-07-01 | 1,279 | 168 | 68 |
| 2019-07-01 | 1,414 | 179 | 43 |
| 2020-07-01 | 1,183 | 149 | 48 |
| 2021-07-01 | 1,475 | 170 | 55 |
| 2022-07-01 | 1,802 | 186 | 54 |
| 2023-07-01 | 1,956 | 167 | 86 |
| Headline 2020 to 2023 | 6,416 | 672 (602 players) | 86 (86 for one player across windows) |
| All windows | 9,109 | 1,019 (894 players) | 86 (86 for one player across windows) |

Distinct picks by strategy, headline 2020 to 2023 (the same solved questions; fewer distinct picks means one player answers more questions):

| Strategy | Questions with a pick | Distinct (window, player) picks | Distinct players |
|---|---:|---:|---:|
| Agent | 6,416 | 672 | 602 |
| Highest MV | 6,416 | 2,038 | 1,522 |
| Youngest | 6,416 | 313 | 297 |
| Age curve | 6,390 | 221 | 214 |
| Most minutes | 6,416 | 402 | 345 |

## Windows

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); training sizes from the window's model bundle (`train_models(con, as_of)`).

| As of | Signings | Priced | Solved | Empty pool | Distinct agent picks | Buyer in covered league | Signing in 900-min pool | Pool | Pool left | Signing valued over 365 days before | Train rows | Calibration rows | Runtime |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 1,389 | 1,294 | 1,279 | 15 | 168 | 100.0% | 53.6% | 3,987 | 10.4% | 1.7% | 9,543 | 3,129 | 699s |
| 2019-07-01 | 1,550 | 1,431 | 1,414 | 17 | 179 | 100.0% | 50.7% | 4,006 | 11.6% | 1.6% | 13,070 | 3,435 | 731s |
| 2020-07-01 | 1,358 | 1,209 | 1,183 | 26 | 149 | 100.0% | 42.8% | 3,636 | 6.2% | 3.1% | 16,735 | 3,345 | 255s |
| 2021-07-01 | 1,621 | 1,509 | 1,475 | 34 | 170 | 100.0% | 47.1% | 4,141 | 5.9% | 1.7% | 20,308 | 3,454 | 322s |
| 2022-07-01 | 2,045 | 1,874 | 1,802 | 72 | 186 | 100.0% | 42.8% | 3,872 | 18.7% | 2.0% | 23,849 | 3,338 | 549s |
| 2023-07-01 | 2,166 | 2,001 | 1,956 | 45 | 167 | 100.0% | 39.1% | 3,999 | 24.1% | 1.7% | 27,259 | 3,775 | 476s |

Signings: summer movers and loans made permanent into a club in the covered leagues at as_of, with a known sub_position (fee-paid, free, loan, undisclosed or no transfers row). Priced: the player has a valuation before as_of. Empty pool: no candidate at that position within budget. Pool left: pool players with no valuation 24 months on. Signing valued over 365 days before: the real signing's latest valuation is older than the pool's recency limit; it is still priced from it.

## Baselines

Agent against 6 baselines, sign_one, per window. Each figure: questions solved in that window, outcomes 24 months after its as_of. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### As of 2018-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +217.5% | 89.1% | 65.7% | 7.3% | 41.6% | 2.24x | 1185 |
| Actual signing | +42.9% | 66.7% | n/a | 5.0% | 42.2% | 3.45x | 1215 |
| Highest MV | -38.1% | 22.0% | 17.3% | 24.7% | 40.0% | 4.29x | 963 |
| Youngest | +114.3% | 94.6% | 61.9% | 18.6% | 22.4% | 3.59x | 1041 |
| Age curve | +150.0% | 98.7% | 63.1% | 34.5% | 17.4% | 3.31x | 823 |
| Most minutes | +14.3% | 55.7% | 45.0% | 21.4% | 49.3% | 4.12x | 1005 |
| Random (1,000 draws) | +6.7% (+2.0% to +12.2%) | 53.6% | 40.0% | 27.5% | 31.3% | 3.89x | 928 |

### As of 2019-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +186.4% | 81.9% | 63.0% | 9.2% | 40.9% | 2.43x | 1284 |
| Actual signing | +59.1% | 67.0% | n/a | 6.3% | 42.2% | 3.00x | 1325 |
| Highest MV | -28.4% | 24.2% | 18.1% | 26.0% | 39.1% | 3.57x | 1046 |
| Youngest | +397.2% | 93.9% | 75.9% | 19.9% | 28.5% | 2.12x | 1133 |
| Age curve | +253.5% | 83.8% | 70.5% | 11.7% | 18.8% | 2.71x | 1233 |
| Most minutes | +59.1% | 67.2% | 46.4% | 25.3% | 64.6% | 2.85x | 1056 |
| Random (1,000 draws) | +10.4% (+6.1% to +19.3%) | 54.1% | 41.5% | 25.4% | 31.5% | 3.13x | 1055 |

### As of 2020-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +105.1% | 82.0% | 64.9% | 5.2% | 35.3% | 3.69x | 1121 |
| Actual signing | +38.9% | 64.8% | n/a | 1.8% | 40.2% | 4.18x | 1162 |
| Highest MV | -33.3% | 29.7% | 19.9% | 18.1% | 37.7% | 4.74x | 969 |
| Youngest | +196.3% | 75.3% | 65.6% | 4.1% | 40.5% | 3.29x | 1135 |
| Age curve | +344.4% | 87.1% | 73.8% | 4.4% | 30.2% | 3.87x | 1124 |
| Most minutes | +33.3% | 63.2% | 43.5% | 17.3% | 54.0% | 5.14x | 978 |
| Random (1,000 draws) | +20.9% (+14.3% to +26.0%) | 57.5% | 45.6% | 15.3% | 35.6% | 4.46x | 1002 |

### As of 2021-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +100.0% | 75.3% | 56.0% | 3.6% | 31.4% | 2.50x | 1422 |
| Actual signing | +39.3% | 63.4% | n/a | 1.4% | 40.3% | 3.00x | 1455 |
| Highest MV | -25.0% | 28.0% | 19.3% | 15.1% | 36.8% | 3.86x | 1252 |
| Youngest | +50.0% | 80.8% | 52.1% | 1.9% | 24.6% | 3.12x | 1447 |
| Age curve | +35.0% | 61.5% | 43.8% | 2.1% | 16.6% | 3.40x | 1442 |
| Most minutes | -25.0% | 34.4% | 25.4% | 4.5% | 46.8% | 3.62x | 1409 |
| Random (1,000 draws) | +4.6% (+0.0% to +12.5%) | 51.6% | 39.5% | 15.4% | 27.8% | 3.42x | 1248 |

### As of 2022-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +110.5% | 84.2% | 65.9% | 11.9% | 35.3% | 3.60x | 1588 |
| Actual signing | +33.3% | 61.8% | n/a | 5.8% | 40.1% | 3.82x | 1697 |
| Highest MV | -33.3% | 19.9% | 21.9% | 33.2% | 39.1% | 4.73x | 1204 |
| Youngest | +150.0% | 91.9% | 70.9% | 25.0% | 32.0% | 3.62x | 1352 |
| Age curve | +233.3% | 85.3% | 71.0% | 27.8% | 28.9% | 3.18x | 1299 |
| Most minutes | -16.7% | 27.2% | 30.7% | 27.2% | 50.8% | 4.62x | 1311 |
| Random (1,000 draws) | +5.7% (+0.0% to +11.1%) | 52.4% | 44.8% | 37.4% | 32.1% | 4.10x | 1128 |

### As of 2023-07-01

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +166.7% | 93.0% | 67.0% | 21.6% | 31.8% | 2.06x | 1533 |
| Actual signing | +33.3% | 64.4% | n/a | 20.7% | 36.8% | 3.10x | 1552 |
| Highest MV | -33.3% | 24.8% | 18.5% | 44.9% | 35.7% | 3.85x | 1078 |
| Youngest | +107.4% | 76.6% | 59.3% | 21.7% | 31.5% | 3.14x | 1531 |
| Age curve | +166.7% | 95.9% | 72.6% | 31.5% | 18.8% | 2.57x | 1331 |
| Most minutes | -33.3% | 30.4% | 26.5% | 23.9% | 53.1% | 3.80x | 1488 |
| Random (1,000 draws) | +3.5% (+0.0% to +6.7%) | 52.3% | 43.2% | 47.5% | 28.2% | 3.66x | 1027 |

### Pooled, all windows (2018 to 2023)

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +125.0% | 84.3% | 63.6% | 10.7% | 35.7% | 2.66x | 8133 |
| Actual signing | +37.2% | 64.5% | n/a | 7.7% | 40.0% | 3.40x | 8406 |
| Highest MV | -33.3% | 24.7% | 19.3% | 28.5% | 37.9% | 4.18x | 6512 |
| Youngest | +114.3% | 84.9% | 63.7% | 16.1% | 29.9% | 3.17x | 7639 |
| Age curve | +150.0% | 84.0% | 65.0% | 19.8% | 21.7% | 3.15x | 7252 |
| Most minutes | -10.0% | 43.9% | 35.1% | 20.4% | 53.0% | 3.94x | 7247 |
| Random (1,000 draws) | +7.9% (+6.7% to +11.1%) | 53.4% | 42.4% | 29.9% | 30.8% | 3.75x | 6387 |

### Subsets (2020 to 2023)

Median growth, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,416 | +110.0% | +33.3% | -33.3% | +100.0% | +125.0% | -16.7% | +8.2% |
| Buyer in a covered league | 6,416 | +110.0% | +33.3% | -33.3% | +100.0% | +125.0% | -16.7% | +8.2% |
| Actual signing in the 900-minute pool | 2,813 | +110.0% | +7.1% | -33.3% | +100.0% | +125.0% | -16.7% | +5.6% |
| Actual signing in the pool and not already at the buyer | 2,520 | +110.0% | +6.7% | -33.3% | +100.0% | +125.0% | -20.0% | +5.5% |
| Actual signing outside the pool | 3,603 | +110.3% | +68.0% | -33.3% | +100.0% | +125.0% | -16.7% | +10.4% |
| Detected by appearance only | 493 | +105.1% | -16.7% | -38.8% | +87.5% | +87.5% | -11.1% | +13.7% |
| Detected by appearance and transfers row | 2,532 | +110.0% | +16.7% | -33.3% | +100.0% | +125.0% | -16.7% | +6.5% |
| Detected by transfers row only | 3,391 | +110.5% | +66.7% | -33.3% | +100.0% | +125.0% | -16.7% | +8.5% |
| Loan made permanent | 352 | +113.3% | +33.3% | -33.3% | +100.0% | +134.7% | -16.7% | +4.8% |
| Fee paid (fee above 0) | 2,038 | +113.3% | +52.4% | -33.3% | +105.1% | +150.0% | -16.7% | +5.9% |
| No fee (free, loan, undisclosed or no transfers row) | 4,378 | +110.0% | +31.3% | -33.3% | +87.5% | +110.0% | -16.7% | +9.3% |
| Move dated in June, before as_of | 586 | +110.0% | +41.1% | -33.3% | +86.7% | +110.0% | -16.7% | +7.7% |
| Real signing already at the buyer at as_of | 293 | +109.2% | +18.5% | -35.7% | +86.7% | +125.0% | -12.9% | +6.5% |

Share beating the position median, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,416 | 83.9% | 63.5% | 25.4% | 81.2% | 81.8% | 36.9% | 53.3% |
| Buyer in a covered league | 6,416 | 83.9% | 63.5% | 25.4% | 81.2% | 81.8% | 36.9% | 53.3% |
| Actual signing in the 900-minute pool | 2,813 | 84.0% | 53.9% | 25.5% | 81.9% | 79.8% | 33.7% | 52.1% |
| Actual signing in the pool and not already at the buyer | 2,520 | 84.0% | 53.5% | 25.7% | 82.2% | 80.0% | 32.8% | 52.1% |
| Actual signing outside the pool | 3,603 | 83.8% | 71.3% | 25.3% | 80.6% | 83.6% | 39.6% | 54.4% |
| Detected by appearance only | 493 | 80.0% | 37.1% | 23.4% | 80.5% | 76.4% | 42.9% | 55.3% |
| Detected by appearance and transfers row | 2,532 | 84.6% | 57.5% | 25.8% | 80.9% | 80.7% | 34.1% | 52.5% |
| Detected by transfers row only | 3,391 | 83.9% | 71.3% | 25.4% | 81.6% | 83.6% | 38.2% | 53.5% |
| Loan made permanent | 352 | 85.1% | 62.6% | 25.5% | 78.9% | 81.2% | 35.7% | 51.4% |
| Fee paid (fee above 0) | 2,038 | 84.1% | 68.8% | 27.2% | 82.5% | 81.6% | 32.2% | 52.3% |
| No fee (free, loan, undisclosed or no transfers row) | 4,378 | 83.8% | 60.8% | 24.4% | 80.6% | 81.9% | 39.3% | 53.8% |
| Move dated in June, before as_of | 586 | 82.9% | 66.8% | 25.2% | 79.8% | 81.5% | 37.0% | 53.1% |
| Real signing already at the buyer at as_of | 293 | 84.2% | 57.5% | 24.3% | 79.6% | 78.4% | 41.6% | 52.0% |

Share beating the actual signing, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,416 | 63.3% | n/a | 20.0% | 61.5% | 64.0% | 30.7% | 43.1% |
| Buyer in a covered league | 6,416 | 63.3% | n/a | 20.0% | 61.5% | 64.0% | 30.7% | 43.1% |
| Actual signing in the 900-minute pool | 2,813 | 69.3% | n/a | 20.5% | 67.3% | 69.5% | 35.6% | 48.8% |
| Actual signing in the pool and not already at the buyer | 2,520 | 69.4% | n/a | 19.9% | 68.1% | 69.9% | 35.6% | 49.4% |
| Actual signing outside the pool | 3,603 | 57.7% | n/a | 19.4% | 56.1% | 58.9% | 26.3% | 37.5% |
| Detected by appearance only | 493 | 79.5% | n/a | 30.2% | 78.0% | 77.7% | 53.5% | 65.2% |
| Detected by appearance and transfers row | 2,532 | 67.2% | n/a | 20.5% | 65.6% | 67.5% | 32.9% | 46.0% |
| Detected by transfers row only | 3,391 | 57.9% | n/a | 18.0% | 55.8% | 59.2% | 25.7% | 37.3% |
| Loan made permanent | 352 | 64.9% | n/a | 15.5% | 60.7% | 65.7% | 30.0% | 41.3% |
| Fee paid (fee above 0) | 2,038 | 59.0% | n/a | 16.3% | 57.5% | 60.4% | 24.9% | 37.9% |
| No fee (free, loan, undisclosed or no transfers row) | 4,378 | 65.8% | n/a | 22.2% | 63.7% | 66.0% | 33.9% | 46.0% |
| Move dated in June, before as_of | 586 | 61.1% | n/a | 21.8% | 57.6% | 61.0% | 28.8% | 40.7% |
| Real signing already at the buyer at as_of | 293 | 68.0% | n/a | 25.7% | 61.6% | 66.8% | 35.7% | 44.1% |

Share leaving the covered leagues, every pick, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,416 | 11.7% | 8.6% | 29.8% | 14.8% | 18.7% | 19.2% | 31.4% |
| Buyer in a covered league | 6,416 | 11.7% | 8.6% | 29.8% | 14.8% | 18.7% | 19.2% | 31.4% |
| Actual signing in the 900-minute pool | 2,813 | 3.9% | 6.3% | 19.0% | 7.7% | 11.9% | 14.4% | 24.0% |
| Actual signing in the pool and not already at the buyer | 2,520 | 3.7% | 6.7% | 19.2% | 7.9% | 12.0% | 14.4% | 24.2% |
| Actual signing outside the pool | 3,603 | 17.8% | 10.4% | 38.3% | 20.3% | 24.0% | 22.9% | 37.1% |
| Detected by appearance only | 493 | 8.5% | 23.9% | 29.0% | 10.5% | 12.0% | 16.8% | 24.1% |
| Detected by appearance and transfers row | 2,532 | 7.0% | 5.5% | 22.5% | 10.0% | 15.1% | 14.5% | 27.1% |
| Detected by transfers row only | 3,391 | 15.7% | 8.6% | 35.4% | 19.1% | 22.4% | 23.0% | 35.6% |
| Loan made permanent | 352 | 2.8% | 2.8% | 18.8% | 7.1% | 10.8% | 15.6% | 22.9% |
| Fee paid (fee above 0) | 2,038 | 4.9% | 2.7% | 20.3% | 9.4% | 13.5% | 14.2% | 26.4% |
| No fee (free, loan, undisclosed or no transfers row) | 4,378 | 14.9% | 11.3% | 34.3% | 17.4% | 21.1% | 21.5% | 33.7% |
| Move dated in June, before as_of | 586 | 13.3% | 9.6% | 31.7% | 17.1% | 22.1% | 20.6% | 32.3% |
| Real signing already at the buyer at as_of | 293 | 5.1% | 2.7% | 17.1% | 6.5% | 11.6% | 14.7% | 21.6% |

Minutes share, valued picks, every strategy:

| Subset | Questions | Agent | Actual signing | Highest MV | Youngest | Age curve | Most minutes | Random (1,000 draws) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All questions | 6,416 | 33.3% | 39.1% | 37.3% | 31.7% | 23.2% | 51.2% | 30.5% |
| Buyer in a covered league | 6,416 | 33.3% | 39.1% | 37.3% | 31.7% | 23.2% | 51.2% | 30.5% |
| Actual signing in the 900-minute pool | 2,813 | 39.6% | 46.4% | 43.8% | 35.7% | 25.0% | 56.1% | 33.7% |
| Actual signing in the pool and not already at the buyer | 2,520 | 39.5% | 47.6% | 43.6% | 35.9% | 25.0% | 55.8% | 33.6% |
| Actual signing outside the pool | 3,603 | 28.4% | 33.5% | 32.1% | 28.6% | 21.9% | 47.3% | 28.1% |
| Detected by appearance only | 493 | 28.8% | 37.1% | 34.0% | 28.2% | 24.4% | 46.0% | 29.9% |
| Detected by appearance and transfers row | 2,532 | 37.9% | 46.7% | 41.9% | 34.8% | 23.9% | 54.0% | 32.6% |
| Detected by transfers row only | 3,391 | 30.5% | 33.8% | 34.2% | 29.9% | 22.5% | 49.8% | 29.1% |
| Loan made permanent | 352 | 41.4% | 53.6% | 44.0% | 38.7% | 26.1% | 56.3% | 34.8% |
| Fee paid (fee above 0) | 2,038 | 38.3% | 46.3% | 43.2% | 35.9% | 24.6% | 55.5% | 33.2% |
| No fee (free, loan, undisclosed or no transfers row) | 4,378 | 31.0% | 35.8% | 34.5% | 29.8% | 22.6% | 49.2% | 29.3% |
| Move dated in June, before as_of | 586 | 32.0% | 25.4% | 36.5% | 29.6% | 22.0% | 50.1% | 29.7% |
| Real signing already at the buyer at as_of | 293 | 40.6% | 35.9% | 45.8% | 33.8% | 25.0% | 58.7% | 34.3% |

The agent chooses only from the 900-minute pool; most real signings come from outside it. The row "Actual signing in the pool and not already at the buyer" compares like with like: every strategy could pick the same players.

Movers questions only have buyers in the covered leagues, so there is no "outside" row. Detected by: the first league appearance for a new club (appearance), the same plus a `transfers` row into that club (appearance and transfers row), or a `transfers` row alone. Fee: the `transfers` row's fee; free, loan, undisclosed and no-row moves have none. A move dated in June sits before as_of, so the player is usually already at the buyer in the as-of data: when he is in the 900-minute pool he counts as the buyer's own player and is excluded from every strategy's pool for that question (row "Real signing already at the buyer at as_of"). So "Actual signing in the 900-minute pool" does not mean every strategy could have picked him; the row "Actual signing in the pool and not already at the buyer" does. A loan made permanent (his latest summer row goes to a club he played for in the 12 months before 1 July) counts as transfers row only.

#### Like for like with intervals (2,813 questions whose real signing was in the pool)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +110.0% (+92.9 to +150.0) | 84.0% (79.7 to 88.1) | 69.3% (66.1 to 72.2) | 3.9% (2.1 to 6.0) | 39.6% (36.0 to 43.8) | 2.72x (2.33 to 3.20) |
| Actual signing | +7.1% (+5.0 to +11.1) | 53.9% (52.1 to 55.9) | n/a | 6.3% (5.3 to 7.1) | 46.4% (45.5 to 47.4) | 3.69x (3.56 to 3.84) |
| Highest MV | -33.3% (-35.7 to -28.6) | 25.5% (22.7 to 28.7) | 20.5% (18.6 to 22.3) | 19.0% (16.5 to 21.6) | 43.8% (42.0 to 45.9) | 4.20x (3.93 to 4.40) |
| Youngest | +100.0% (+60.0 to +166.7) | 81.9% (72.5 to 90.2) | 67.3% (60.7 to 73.4) | 7.7% (3.1 to 13.6) | 35.7% (28.8 to 42.5) | 3.37x (2.89 to 3.80) |
| Age curve | +125.0% (+53.8 to +211.1) | 79.8% (66.2 to 91.1) | 69.5% (60.7 to 77.4) | 11.9% (5.7 to 21.6) | 25.0% (17.6 to 33.0) | 3.32x (2.72 to 3.85) |
| Most minutes | -16.7% (-33.3 to -9.5) | 33.7% (24.6 to 42.9) | 35.6% (30.5 to 40.3) | 14.4% (9.3 to 20.6) | 56.1% (50.1 to 61.7) | 4.03x (3.47 to 4.53) |
| Random (1,000 draws) | +5.6% (+4.0 to +7.2) | 52.1% (51.6 to 52.6) | 48.8% (47.6 to 50.0) | 24.0% (22.3 to 25.5) | 33.7% (33.1 to 34.3) | 3.73x (3.35 to 4.09) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +102.9 pp, 95% interval +86.2 to +140.2 | ahead, +30.1 pp, 95% interval +25.6 to +34.2 | ahead, +19.3 pp, 95% interval +16.1 to +22.2 | ahead, -2.4 pp, 95% interval -4.4 to -0.2 | behind, -6.8 pp, 95% interval -10.4 to -2.6 | ahead, -0.97x, 95% interval -1.33 to -0.67 |
| Highest MV | ahead, +143.3 pp, 95% interval +126.2 to +183.4 | ahead, +58.5 pp, 95% interval +53.2 to +63.4 | ahead, +48.8 pp, 95% interval +45.0 to +52.3 | ahead, -15.1 pp, 95% interval -18.3 to -11.7 | tie, -4.2 pp, 95% interval -8.2 to +0.0 | ahead, -1.48x, 95% interval -1.83 to -1.10 |
| Youngest | tie, +10.0 pp, 95% interval -45.0 to +57.8 | tie, +2.1 pp, 95% interval -6.3 to +11.9 | tie, +1.9 pp, 95% interval -4.3 to +8.2 | tie, -3.9 pp, 95% interval -9.0 to +0.1 | tie, +3.9 pp, 95% interval -1.9 to +10.0 | ahead, -0.65x, 95% interval -1.06 to -0.26 |
| Age curve | tie, -15.0 pp, 95% interval -97.8 to +52.6 | tie, +4.2 pp, 95% interval -6.2 to +15.2 | tie, -0.2 pp, 95% interval -7.6 to +7.3 | ahead, -8.1 pp, 95% interval -15.4 to -1.8 | ahead, +14.7 pp, 95% interval +5.9 to +23.1 | ahead, -0.61x, 95% interval -1.05 to -0.17 |
| Most minutes | ahead, +126.7 pp, 95% interval +107.1 to +182.2 | ahead, +50.3 pp, 95% interval +40.6 to +58.4 | ahead, +33.7 pp, 95% interval +28.1 to +39.5 | ahead, -10.5 pp, 95% interval -16.7 to -4.5 | behind, -16.5 pp, 95% interval -21.8 to -10.8 | ahead, -1.31x, 95% interval -1.82 to -0.90 |
| Random (1,000 draws) | ahead, +104.4 pp, 95% interval +88.6 to +143.2 | ahead, +31.9 pp, 95% interval +27.6 to +36.1 | ahead, +20.4 pp, 95% interval +17.4 to +23.4 | ahead, -20.1 pp, 95% interval -22.2 to -17.9 | ahead, +5.9 pp, 95% interval +2.4 to +10.0 | ahead, -1.01x, 95% interval -1.36 to -0.72 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +107.4% (+86.7 to +125.0) | 80.8% (76.2 to 84.9) | 68.8% (65.7 to 71.9) | 3.9% (2.1 to 6.0) | 39.6% (36.0 to 43.8) | 2.79x (2.40 to 3.28) |
| Actual signing | +0.0% (+0.0 to +6.7) | 50.6% (48.7 to 52.5) | n/a | 6.3% (5.3 to 7.1) | 46.4% (45.5 to 47.4) | 3.83x (3.67 to 4.00) |
| Highest MV | -42.9% (-46.7 to -40.0) | 20.7% (18.4 to 23.3) | 19.5% (17.8 to 21.2) | 19.0% (16.5 to 21.6) | 43.8% (42.0 to 45.9) | 4.43x (4.25 to 4.65) |
| Youngest | +86.7% (+50.0 to +150.0) | 75.5% (66.4 to 84.8) | 64.6% (57.9 to 71.1) | 7.7% (3.1 to 13.6) | 35.7% (28.8 to 42.5) | 3.50x (3.00 to 4.00) |
| Age curve | +87.5% (+35.0 to +166.7) | 70.3% (56.1 to 82.2) | 63.6% (53.9 to 71.9) | 11.9% (5.7 to 21.6) | 25.0% (17.6 to 33.0) | 3.50x (2.95 to 3.99) |
| Most minutes | -29.8% (-40.0 to -16.7) | 28.8% (21.3 to 36.5) | 34.1% (29.5 to 38.3) | 14.4% (9.3 to 20.6) | 56.1% (50.1 to 61.7) | 4.12x (3.60 to 4.53) |
| Random (1,000 draws) | -20.3% (-22.8 to -17.8) | 39.6% (38.7 to 40.5) | 40.1% (39.0 to 41.2) | 24.0% (22.3 to 25.5) | 33.7% (33.1 to 34.3) | 3.93x (3.54 to 4.27) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +107.4 pp, 95% interval +86.6 to +125.0 | ahead, +30.2 pp, 95% interval +25.8 to +34.3 | ahead, +18.8 pp, 95% interval +15.7 to +21.9 | ahead, -2.4 pp, 95% interval -4.4 to -0.2 | behind, -6.8 pp, 95% interval -10.4 to -2.6 | ahead, -1.05x, 95% interval -1.37 to -0.72 |
| Highest MV | ahead, +150.3 pp, 95% interval +129.0 to +169.8 | ahead, +60.1 pp, 95% interval +54.6 to +64.9 | ahead, +49.4 pp, 95% interval +45.6 to +52.8 | ahead, -15.1 pp, 95% interval -18.3 to -11.7 | tie, -4.2 pp, 95% interval -8.2 to +0.0 | ahead, -1.64x, 95% interval -2.04 to -1.34 |
| Youngest | tie, +20.7 pp, 95% interval -36.7 to +59.3 | tie, +5.2 pp, 95% interval -3.3 to +14.8 | tie, +4.3 pp, 95% interval -1.6 to +10.5 | tie, -3.9 pp, 95% interval -9.0 to +0.1 | tie, +3.9 pp, 95% interval -1.9 to +10.0 | ahead, -0.71x, 95% interval -1.07 to -0.37 |
| Age curve | tie, +19.9 pp, 95% interval -62.7 to +65.0 | tie, +10.5 pp, 95% interval -1.4 to +22.2 | tie, +5.2 pp, 95% interval -3.0 to +13.0 | ahead, -8.1 pp, 95% interval -15.4 to -1.8 | ahead, +14.7 pp, 95% interval +5.9 to +23.1 | ahead, -0.71x, 95% interval -1.11 to -0.29 |
| Most minutes | ahead, +137.2 pp, 95% interval +112.5 to +165.5 | ahead, +51.9 pp, 95% interval +43.3 to +59.6 | ahead, +34.8 pp, 95% interval +28.8 to +40.1 | ahead, -10.5 pp, 95% interval -16.7 to -4.5 | behind, -16.5 pp, 95% interval -21.8 to -10.8 | ahead, -1.34x, 95% interval -1.71 to -0.98 |
| Random (1,000 draws) | ahead, +127.7 pp, 95% interval +106.3 to +146.3 | ahead, +41.2 pp, 95% interval +36.5 to +45.5 | ahead, +28.8 pp, 95% interval +25.5 to +31.9 | ahead, -20.1 pp, 95% interval -22.2 to -17.9 | ahead, +5.9 pp, 95% interval +2.4 to +10.0 | ahead, -1.14x, 95% interval -1.47 to -0.82 |

#### Like for like with intervals (2,520 questions whose real signing was in the pool and not already the buyer's own player, so every strategy could pick him)

Valued picks:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +110.0% (+92.8 to +157.1) | 84.0% (79.2 to 87.9) | 69.4% (65.7 to 72.4) | 3.7% (2.0 to 5.7) | 39.5% (35.4 to 43.5) | 2.62x (2.32 to 3.03) |
| Actual signing | +6.7% (+3.7 to +11.1) | 53.5% (51.5 to 55.5) | n/a | 6.7% (5.8 to 7.5) | 47.6% (46.6 to 48.6) | 3.67x (3.50 to 3.84) |
| Highest MV | -33.3% (-35.8 to -28.6) | 25.7% (22.5 to 28.9) | 19.9% (17.7 to 22.0) | 19.2% (16.5 to 21.9) | 43.6% (41.5 to 45.5) | 4.14x (3.88 to 4.36) |
| Youngest | +100.0% (+59.9 to +166.7) | 82.2% (72.9 to 90.1) | 68.1% (61.2 to 73.9) | 7.9% (3.2 to 15.0) | 35.9% (29.2 to 43.2) | 3.33x (2.86 to 3.78) |
| Age curve | +125.0% (+53.8 to +211.1) | 80.0% (67.8 to 91.4) | 69.9% (61.9 to 77.9) | 12.0% (4.8 to 20.4) | 25.0% (17.3 to 33.7) | 3.27x (2.74 to 3.77) |
| Most minutes | -20.0% (-33.3 to -6.7) | 32.8% (24.7 to 42.0) | 35.6% (30.4 to 40.9) | 14.4% (9.3 to 20.1) | 55.8% (49.5 to 61.5) | 4.00x (3.44 to 4.53) |
| Random (1,000 draws) | +5.5% (+3.9 to +7.0) | 52.1% (51.5 to 52.6) | 49.4% (48.3 to 50.8) | 24.2% (22.5 to 25.8) | 33.6% (33.1 to 34.3) | 3.69x (3.34 to 4.06) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +103.3 pp, 95% interval +85.7 to +146.1 | ahead, +30.5 pp, 95% interval +25.4 to +34.8 | ahead, +19.4 pp, 95% interval +15.7 to +22.4 | ahead, -2.9 pp, 95% interval -5.0 to -1.0 | behind, -8.1 pp, 95% interval -11.7 to -4.4 | ahead, -1.04x, 95% interval -1.34 to -0.68 |
| Highest MV | ahead, +143.3 pp, 95% interval +123.8 to +190.5 | ahead, +58.3 pp, 95% interval +53.0 to +63.6 | ahead, +49.6 pp, 95% interval +45.3 to +53.2 | ahead, -15.5 pp, 95% interval -19.3 to -12.4 | tie, -4.1 pp, 95% interval -7.9 to +0.1 | ahead, -1.51x, 95% interval -1.84 to -1.09 |
| Youngest | tie, +10.0 pp, 95% interval -42.6 to +56.8 | tie, +1.8 pp, 95% interval -6.4 to +12.0 | tie, +1.4 pp, 95% interval -4.4 to +8.8 | tie, -4.2 pp, 95% interval -9.4 to +0.2 | tie, +3.6 pp, 95% interval -2.8 to +9.8 | ahead, -0.71x, 95% interval -1.10 to -0.27 |
| Age curve | tie, -15.0 pp, 95% interval -101.2 to +59.5 | tie, +4.0 pp, 95% interval -6.5 to +15.4 | tie, -0.4 pp, 95% interval -7.6 to +6.8 | ahead, -8.3 pp, 95% interval -15.6 to -1.7 | ahead, +14.6 pp, 95% interval +5.9 to +22.6 | ahead, -0.65x, 95% interval -1.08 to -0.20 |
| Most minutes | ahead, +130.0 pp, 95% interval +108.6 to +188.9 | ahead, +51.2 pp, 95% interval +41.9 to +60.2 | ahead, +33.9 pp, 95% interval +28.1 to +39.7 | ahead, -10.6 pp, 95% interval -16.9 to -5.1 | behind, -16.3 pp, 95% interval -21.1 to -11.2 | ahead, -1.38x, 95% interval -1.78 to -0.89 |
| Random (1,000 draws) | ahead, +104.5 pp, 95% interval +86.6 to +150.9 | ahead, +31.9 pp, 95% interval +27.1 to +36.0 | ahead, +20.0 pp, 95% interval +16.5 to +23.1 | ahead, -20.5 pp, 95% interval -22.6 to -18.3 | ahead, +5.9 pp, 95% interval +2.1 to +9.5 | ahead, -1.06x, 95% interval -1.38 to -0.71 |

Leavers counted as losses:

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +107.4% (+86.7 to +125.2) | 80.9% (76.0 to 85.1) | 69.2% (65.7 to 72.4) | 3.7% (2.0 to 5.7) | 39.5% (35.4 to 43.5) | 2.73x (2.33 to 3.25) |
| Actual signing | +0.0% (-2.2 to +5.0) | 49.9% (48.0 to 51.9) | n/a | 6.7% (5.8 to 7.5) | 47.6% (46.6 to 48.6) | 3.80x (3.64 to 4.00) |
| Highest MV | -42.9% (-46.7 to -40.0) | 20.8% (18.2 to 23.4) | 19.1% (17.2 to 21.0) | 19.2% (16.5 to 21.9) | 43.6% (41.5 to 45.5) | 4.40x (4.20 to 4.67) |
| Youngest | +86.7% (+50.0 to +150.0) | 75.7% (66.0 to 84.8) | 65.2% (58.1 to 71.7) | 7.9% (3.2 to 15.0) | 35.9% (29.2 to 43.2) | 3.47x (2.96 to 4.00) |
| Age curve | +87.5% (+35.0 to +166.7) | 70.4% (58.5 to 82.5) | 64.0% (55.1 to 72.4) | 12.0% (4.8 to 20.4) | 25.0% (17.3 to 33.7) | 3.45x (2.94 to 3.93) |
| Most minutes | -33.3% (-40.0 to -16.7) | 28.1% (20.9 to 35.9) | 34.3% (29.9 to 38.8) | 14.4% (9.3 to 20.1) | 55.8% (49.5 to 61.5) | 4.10x (3.60 to 4.53) |
| Random (1,000 draws) | -20.8% (-23.2 to -18.2) | 39.5% (38.6 to 40.4) | 40.5% (39.5 to 41.7) | 24.2% (22.5 to 25.8) | 33.6% (33.1 to 34.3) | 3.89x (3.54 to 4.25) |

| Agent minus | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +107.4 pp, 95% interval +84.9 to +128.1 | ahead, +31.0 pp, 95% interval +25.7 to +35.5 | ahead, +19.2 pp, 95% interval +15.7 to +22.4 | ahead, -2.9 pp, 95% interval -5.0 to -1.0 | behind, -8.1 pp, 95% interval -11.7 to -4.4 | ahead, -1.07x, 95% interval -1.46 to -0.74 |
| Highest MV | ahead, +150.3 pp, 95% interval +129.1 to +177.1 | ahead, +60.1 pp, 95% interval +55.1 to +65.3 | ahead, +50.2 pp, 95% interval +46.4 to +53.8 | ahead, -15.5 pp, 95% interval -19.3 to -12.4 | tie, -4.1 pp, 95% interval -7.9 to +0.1 | ahead, -1.67x, 95% interval -2.09 to -1.37 |
| Youngest | tie, +20.7 pp, 95% interval -27.3 to +58.3 | tie, +5.2 pp, 95% interval -3.4 to +15.7 | tie, +4.0 pp, 95% interval -2.0 to +11.2 | tie, -4.2 pp, 95% interval -9.4 to +0.2 | tie, +3.6 pp, 95% interval -2.8 to +9.8 | ahead, -0.73x, 95% interval -1.15 to -0.36 |
| Age curve | tie, +19.9 pp, 95% interval -66.7 to +71.1 | tie, +10.5 pp, 95% interval -2.0 to +22.2 | tie, +5.2 pp, 95% interval -3.5 to +13.0 | ahead, -8.3 pp, 95% interval -15.6 to -1.7 | ahead, +14.6 pp, 95% interval +5.9 to +22.6 | ahead, -0.72x, 95% interval -1.17 to -0.32 |
| Most minutes | ahead, +140.7 pp, 95% interval +112.7 to +166.7 | ahead, +52.8 pp, 95% interval +44.2 to +61.1 | ahead, +34.9 pp, 95% interval +29.5 to +40.4 | ahead, -10.6 pp, 95% interval -16.9 to -5.1 | behind, -16.3 pp, 95% interval -21.1 to -11.2 | ahead, -1.36x, 95% interval -1.73 to -0.99 |
| Random (1,000 draws) | ahead, +128.2 pp, 95% interval +106.6 to +150.4 | ahead, +41.4 pp, 95% interval +36.2 to +45.8 | ahead, +28.7 pp, 95% interval +25.1 to +31.8 | ahead, -20.5 pp, 95% interval -22.6 to -18.3 | ahead, +5.9 pp, 95% interval +2.1 to +9.5 | ahead, -1.16x, 95% interval -1.54 to -0.82 |

## Squad fill

One question per club with 2 or more priced fee-paid signings dated 1 July to 31 August (the same set whatever the sign_one questions): slots are their positions, the budget their total proxied price. Every strategy works to that one shared budget: the agent solves the MILP; each baseline fills the slots in signing order, taking its rule's best candidate (Random: a uniform draw) among those whose price still leaves enough budget to fill the remaining slots with the cheapest players at their positions; no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. Intervals: club-windows share players (see Pick concentration), so the bootstrap resamples club-windows and (window, player) picks together, 1,000 resamples, seed 0; see Definitions. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### Pooled (2020 to 2023), 769 club-windows

Valued members only (members that left are dropped from growth and beat rate; regret only where no member left):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +198.1% (+156.5 to +246.1) | 85.8% (80.4 to 90.0) | 68.8% (60.8 to 76.6) | 12.8% (8.5 to 18.0) | 33.4% (29.9 to 37.7) | 4.63x (3.72 to 5.45) |
| Actual signing | +76.4% (+63.2 to +102.2) | 71.7% (67.2 to 75.0) | n/a | 2.7% (1.4 to 4.4) | 30.3% (27.4 to 34.4) | 6.15x (5.46 to 6.63) |
| Highest MV | -20.0% (-28.9 to -8.0) | 30.2% (24.8 to 36.8) | 17.4% (12.1 to 23.3) | 43.1% (36.7 to 49.6) | 30.3% (26.8 to 33.7) | 5.92x (4.55 to 7.25) |
| Youngest | +137.9% (+99.6 to +184.5) | 82.6% (76.5 to 87.2) | 61.0% (50.9 to 69.1) | 10.9% (6.6 to 16.3) | 33.7% (28.9 to 38.2) | 5.72x (4.76 to 6.54) |
| Age curve | +159.6% (+82.7 to +213.0) | 81.1% (70.4 to 88.4) | 63.6% (50.0 to 74.8) | 15.5% (9.0 to 22.3) | 24.6% (20.6 to 28.7) | 5.76x (4.94 to 6.75) |
| Most minutes | -14.5% (-24.0 to -4.8) | 32.9% (25.9 to 40.2) | 19.5% (13.8 to 25.5) | 19.1% (14.3 to 25.1) | 50.5% (46.3 to 55.1) | 6.52x (5.35 to 7.86) |
| Random (1,000 draws) | +14.2% (+12.1 to +16.7) | 51.5% (50.6 to 52.3) | 30.9% (26.8 to 34.8) | 27.4% (23.0 to 31.0) | 33.3% (32.3 to 34.7) | 6.27x (5.36 to 7.08) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +121.7 pp, 95% interval +50.6 to +186.9 | ahead, +14.1 pp, 95% interval +5.0 to +23.6 | ahead, +18.8 pp, 95% interval +6.7 to +30.1 | behind, +10.2 pp, 95% interval +5.0 to +16.8 | tie, +3.0 pp, 95% interval -4.0 to +9.1 | ahead, -1.52x, 95% interval -2.66 to -0.43 |
| Highest MV | ahead, +218.1 pp, 95% interval +154.2 to +288.5 | ahead, +55.6 pp, 95% interval +42.5 to +65.7 | ahead, +51.4 pp, 95% interval +38.3 to +65.6 | ahead, -30.3 pp, 95% interval -38.3 to -22.6 | tie, +3.1 pp, 95% interval -1.9 to +9.6 | tie, -1.29x, 95% interval -3.88 to +0.79 |
| Youngest | tie, +60.2 pp, 95% interval +0.0 to +128.9 | tie, +3.2 pp, 95% interval -5.3 to +12.5 | tie, +7.8 pp, 95% interval -3.5 to +21.2 | tie, +1.9 pp, 95% interval -4.5 to +8.8 | tie, -0.4 pp, 95% interval -6.7 to +7.2 | tie, -1.09x, 95% interval -2.36 to +0.00 |
| Age curve | tie, +38.5 pp, 95% interval -40.3 to +141.5 | tie, +4.7 pp, 95% interval -3.7 to +13.8 | tie, +5.2 pp, 95% interval -7.5 to +21.6 | tie, -2.6 pp, 95% interval -9.3 to +4.6 | ahead, +8.8 pp, 95% interval +2.7 to +15.0 | ahead, -1.13x, 95% interval -2.57 to -0.09 |
| Most minutes | ahead, +212.6 pp, 95% interval +155.7 to +279.9 | ahead, +52.9 pp, 95% interval +40.4 to +63.6 | ahead, +49.3 pp, 95% interval +36.8 to +65.1 | tie, -6.3 pp, 95% interval -14.4 to +0.6 | behind, -17.1 pp, 95% interval -23.0 to -10.2 | ahead, -1.89x, 95% interval -3.67 to -0.45 |
| Random (1,000 draws) | ahead, +183.9 pp, 95% interval +142.5 to +231.4 | ahead, +34.3 pp, 95% interval +28.7 to +38.7 | ahead, +37.9 pp, 95% interval +30.9 to +45.5 | ahead, -14.6 pp, 95% interval -18.1 to -10.6 | tie, +0.0 pp, 95% interval -3.1 to +3.6 | ahead, -1.63x, 95% interval -2.49 to -0.93 |

Leavers counted as losses (a member that left is worth 0 at 24 months, never beats, creates minus its price):

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Agent | +181.9% (+145.9 to +224.9) | 74.2% (69.3 to 79.0) | 66.4% (58.2 to 74.5) | 12.8% (8.5 to 18.0) | 33.4% (29.9 to 37.7) | 5.25x (4.41 to 6.00) |
| Actual signing | +72.2% (+56.5 to +100.0) | 69.8% (65.3 to 73.0) | n/a | 2.7% (1.4 to 4.4) | 30.3% (27.4 to 34.4) | 6.28x (5.64 to 6.74) |
| Highest MV | -33.3% (-41.6 to -19.6) | 17.1% (13.9 to 21.1) | 15.9% (10.9 to 21.5) | 43.1% (36.7 to 49.6) | 30.3% (26.8 to 33.7) | 7.44x (6.73 to 8.12) |
| Youngest | +123.0% (+87.6 to +171.3) | 73.8% (66.6 to 79.5) | 59.3% (49.4 to 67.5) | 10.9% (6.6 to 16.3) | 33.7% (28.9 to 38.2) | 6.26x (5.22 to 7.26) |
| Age curve | +125.4% (+67.9 to +183.6) | 67.3% (59.1 to 74.3) | 59.8% (46.6 to 70.5) | 15.5% (9.0 to 22.3) | 24.6% (20.6 to 28.7) | 6.34x (5.29 to 7.28) |
| Most minutes | -25.0% (-33.4 to -13.1) | 26.3% (20.8 to 32.7) | 17.0% (11.6 to 23.3) | 19.1% (14.3 to 25.1) | 50.5% (46.3 to 55.1) | 7.23x (6.23 to 8.04) |
| Random (1,000 draws) | -6.3% (-10.1 to -1.2) | 37.3% (35.4 to 39.5) | 25.7% (22.3 to 29.4) | 27.4% (23.0 to 31.0) | 33.3% (32.3 to 34.7) | 7.09x (6.04 to 7.93) |

| Agent minus | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) |
|---|---:|---:|---:|---:|---:|---:|
| Actual signing (beats actual: agent minus 50%) | ahead, +109.7 pp, 95% interval +37.8 to +185.6 | tie, +4.4 pp, 95% interval -5.0 to +15.3 | ahead, +16.4 pp, 95% interval +5.3 to +28.1 | behind, +10.2 pp, 95% interval +5.0 to +16.8 | tie, +3.0 pp, 95% interval -4.0 to +9.1 | ahead, -1.04x, 95% interval -1.94 to -0.09 |
| Highest MV | ahead, +215.2 pp, 95% interval +153.2 to +288.0 | ahead, +57.0 pp, 95% interval +48.4 to +64.1 | ahead, +50.6 pp, 95% interval +37.9 to +64.0 | ahead, -30.3 pp, 95% interval -38.3 to -22.6 | tie, +3.1 pp, 95% interval -1.9 to +9.6 | ahead, -2.20x, 95% interval -3.30 to -1.19 |
| Youngest | tie, +58.9 pp, 95% interval -5.9 to +126.5 | tie, +0.4 pp, 95% interval -7.7 to +8.8 | tie, +7.2 pp, 95% interval -4.2 to +20.2 | tie, +1.9 pp, 95% interval -4.5 to +8.8 | tie, -0.4 pp, 95% interval -6.7 to +7.2 | ahead, -1.01x, 95% interval -2.01 to -0.11 |
| Age curve | tie, +56.5 pp, 95% interval -26.9 to +143.0 | tie, +6.9 pp, 95% interval -3.2 to +16.4 | tie, +6.6 pp, 95% interval -7.0 to +22.1 | tie, -2.6 pp, 95% interval -9.3 to +4.6 | ahead, +8.8 pp, 95% interval +2.7 to +15.0 | ahead, -1.10x, 95% interval -2.01 to -0.24 |
| Most minutes | ahead, +206.9 pp, 95% interval +153.9 to +280.2 | ahead, +47.9 pp, 95% interval +37.3 to +58.0 | ahead, +49.4 pp, 95% interval +35.7 to +64.1 | tie, -6.3 pp, 95% interval -14.4 to +0.6 | behind, -17.1 pp, 95% interval -23.0 to -10.2 | ahead, -1.99x, 95% interval -3.13 to -1.16 |
| Random (1,000 draws) | ahead, +188.2 pp, 95% interval +149.0 to +231.3 | ahead, +36.8 pp, 95% interval +31.5 to +41.9 | ahead, +40.8 pp, 95% interval +33.9 to +47.9 | ahead, -14.6 pp, 95% interval -18.1 to -10.6 | tie, +0.0 pp, 95% interval -3.1 to +3.6 | ahead, -1.85x, 95% interval -2.53 to -1.29 |

Club-windows where a strategy left a slot empty (no feasible candidate under the shared budget): Agent 0, Highest MV 0, Youngest 0, Age curve 2, Most minutes 0.

By window, valued members only (point estimates):

| As of | Club-windows | Agent growth | Actual growth | Youngest growth | Random growth | Agent beats actual | Agent regret | n | Actual regret | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 163 | +333.9% | +141.3% | +150.0% | +12.9% | 78.4% | 3.95x | 124 | 5.79x | 159 |
| 2019-07-01 | 209 | +182.7% | +91.3% | +287.8% | +15.9% | 65.4% | 3.02x | 163 | 4.19x | 190 |
| 2020-07-01 | 77 | +181.9% | +147.2% | +140.9% | +23.3% | 55.8% | 5.92x | 67 | 6.19x | 76 |
| 2021-07-01 | 177 | +123.6% | +92.6% | +94.7% | +12.6% | 56.5% | 4.65x | 145 | 4.93x | 174 |
| 2022-07-01 | 230 | +189.9% | +66.2% | +125.4% | +14.9% | 73.7% | 5.30x | 161 | 7.40x | 226 |
| 2023-07-01 | 285 | +253.1% | +72.3% | +189.5% | +13.0% | 76.3% | 3.79x | 151 | 5.94x | 234 |

Valued-members regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it); the leavers-as-losses table above has no such gap.

## Calibration

p_beat_pool is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months). Players who left the covered leagues have no label; their share is reported beside each table. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets), outcomes 24 months after each window's as_of.

### Agent picks, all windows (2018 to 2023), one row per window and player

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 15.3% | 0.0% | 3 |
| 0.2 to 0.4 | 32.5% | 83.3% | 6 |
| 0.4 to 0.6 | 54.3% | 75.0% | 20 |
| 0.6 to 0.8 | 72.8% | 79.7% | 369 |
| 0.8 to 1.0 | 83.0% | 81.9% | 520 |

Left share of agent picks (no label, excluded above): 10.7% of 9,109 picks (every question).
Mean predicted p_left of those picks: 7.0%.

### Agent picks, every question (a player picked for several questions counts each time)

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 13.8% | 0.0% | 7 |
| 0.2 to 0.4 | 35.5% | 97.4% | 38 |
| 0.4 to 0.6 | 54.2% | 68.4% | 79 |
| 0.6 to 0.8 | 73.2% | 81.7% | 2664 |
| 0.8 to 1.0 | 82.8% | 85.9% | 5345 |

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
| p_beat_pool, agent picks | 0.105 | 457 | 0.044 | 461 |
| p_fit, whole cohort | 0.033 | 10,475 | 0.020 | 10,747 |
| p_left, whole pool | 0.020 | 11,629 | 0.118 | 12,012 |

Higher ECE in 2018 to 2020 than in 2021 to 2023 for: p_beat_pool, whole pool; p_beat_pool, agent picks; p_fit, whole cohort. Lower in 2018 to 2020 for: p_left, whole pool. The early bundles also train on fewer cohorts (3 to 5 against 6 to 8), so for the predictions that calibrate worse early, this split cannot tell a choice tuned to the later years from thinner training.

| As of | p_beat_pool, whole pool | p_beat_pool, agent picks | p_fit, whole cohort | p_left, whole pool |
|---|---:|---:|---:|---:|
| 2018-07-01 | 0.026 | 0.046 | 0.032 | 0.011 |
| 2019-07-01 | 0.046 | 0.098 | 0.046 | 0.046 |
| 2020-07-01 | 0.054 | 0.165 | 0.038 | 0.050 |
| 2021-07-01 | 0.036 | 0.064 | 0.025 | 0.009 |
| 2022-07-01 | 0.024 | 0.036 | 0.033 | 0.157 |
| 2023-07-01 | 0.025 | 0.047 | 0.012 | 0.192 |

### 80% interval coverage

| As of | Whole pool | n | Agent picks | n | Calibration cohort (out of fold) |
|---|---:|---:|---:|---:|---:|
| 2018-07-01 | 82.3% | 3,573 | 68.9% | 1,185 | 80.1% |
| 2019-07-01 | 79.5% | 3,541 | 75.0% | 1,284 | 80.3% |
| 2020-07-01 | 74.3% | 3,410 | 64.8% | 1,121 | 80.0% |
| 2021-07-01 | 81.6% | 3,896 | 75.0% | 1,422 | 80.1% |
| 2022-07-01 | 79.8% | 3,147 | 83.1% | 1,588 | 80.0% |
| 2023-07-01 | 79.2% | 3,036 | 79.6% | 1,533 | 80.0% |
| Pooled | 79.5% | 20,603 | 75.2% | 8,133 |  |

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
- Price: as-of market value x median fee/value ratio over fee-paid transfers before as_of (`backend/data/price.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.

## Caveats

- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on 3,129 rows (2018), 3,435 rows (2019) (bundle cohort sizes).
- Two Task 5 choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so the reader can see whether those choices hold outside the years used to make them.
- The objective weights (lam 0.5, kappa 0.5) were tuned on the 2018 and 2019 windows (reports/sweep.md). Those outcomes were realised up to 2021-09-29, so 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not. They were tuned on the fee-paid question set, with prices from the flat fee/value ratio, and are kept fixed here.
- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.
- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it (see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like.
- The agent repeats players: one strong, cheap player can be the pick for many questions at his position (see Pick concentration); Youngest reuses more than the agent (20.5 questions per pick against 9.5). The effective sample is the number of distinct picks, not the number of questions; the intervals resample a reused player as one block, for both sides of each comparison, and the "once per distinct pick" table reweights them. Reliability tables show distinct picks.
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
