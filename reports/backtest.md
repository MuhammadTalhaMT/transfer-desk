# Walk-forward backtest

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Windows as of 1 July 2018 to 2023; questions are real fee-paid signings dated 1 July to 31 August; outcomes are `player_valuations` 24 months later (latest value in as_of + 640 to 820 days). Generated 2026-11-24 by `uv run tda backtest`; window compute time 39.7 minutes in total.

Method: for each real signing, the agent solves sign_one over the as-of pool (900+ minutes in the prior 365 days) at the signing's sub_position, with budget = the signing's own proxied price (as-of market value x fee/value ratio fitted on fees before as_of). Baselines choose from the same affordable pool. Models are retrained per window on outcomes dated before its as_of. Definitions are at the end.

## Headline (2020 to 2023)

sign_one, 3,346 questions pooled over the windows as of 1 July 2020 to 2023. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

| Strategy | Median growth vs season | Beats position median | Beats actual signing | Left covered leagues | Minutes share | Median regret (x budget) | Valued picks |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +110.5% | 83.1% | 55.9% | 9.8% | 38.8% | 3.00x | 3018 |
| Actual signing | +65.0% | 71.2% | n/a | 3.1% | 29.0% | 3.53x | 3241 |
| Highest MV | -33.3% | 25.9% | 16.6% | 29.9% | 37.5% | 4.40x | 2344 |
| Youngest | +100.0% | 83.8% | 56.6% | 14.7% | 32.2% | 3.50x | 2854 |
| Most minutes | -20.0% | 32.3% | 23.5% | 16.9% | 50.7% | 4.40x | 2781 |
| Random (1,000 draws) | +7.3% (+3.1% to +11.1%) | 53.3% | 36.8% | 31.6% | 31.0% | 4.07x | 2290 |

- Agent median growth against the season median: +110.5%; actual signings: +65.0%. The agent's pick grew more than the actual signing in 55.9% of questions where both were still valued.
- Agent picks beat their position median in 83.1% of valued cases; 9.8% of picks left the covered leagues (actual signings: 3.1%).
- Pooled, baselines ahead of the agent on median growth: none.
- Windows where at least one baseline is ahead of the agent on median growth: 2020 (behind Actual signing), 2022 (behind Youngest), 2023 (behind Youngest).
- Pooled, baselines ahead of the agent on share beating the position median: Youngest.
- Windows where at least one baseline is ahead of the agent on share beating the position median: 2021 (behind Actual signing, Youngest), 2022 (behind Youngest).
- Pooled, baselines ahead of the agent on share beating the actual signing: Youngest.
- Windows where at least one baseline is ahead of the agent on share beating the actual signing: 2020 (behind Youngest), 2022 (behind Youngest).
- Like for like (1,298 questions whose real signing was in the agent's 900-minute pool): agent +100.0%, actual signing +25.0%; agent ahead in 59.4%; beats position median 81.5% against 60.3%.
- 80% interval coverage, whole pool, pooled: 78.8% (target 80%); on the agent's picks: 74.7%.
- squad_fill, 769 club-windows (regret only where no portfolio member left): agent portfolio growth +195.5% against the clubs' actual portfolios +76.4%; agent ahead in 70.2% of club-windows.

## Windows

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets); training sizes from the window's model bundle (`train_models(con, as_of)`).

| As of | Signings | Priced | Solved | Empty pool | Distinct agent picks | Buyer in covered league | Signing in 900-min pool | Pool | Pool left | Signing valued over 365 days before | Train rows | Calibration rows | Runtime |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 773 | 708 | 698 | 10 | 208 | 65.1% | 40.3% | 3,987 | 10.4% | 1.7% | 9,543 | 3,129 | 343s |
| 2019-07-01 | 905 | 837 | 830 | 7 | 258 | 60.6% | 41.2% | 4,006 | 11.6% | 1.2% | 13,070 | 3,435 | 392s |
| 2020-07-01 | 376 | 343 | 341 | 2 | 149 | 58.0% | 29.4% | 3,636 | 6.2% | 2.3% | 16,735 | 3,345 | 93s |
| 2021-07-01 | 812 | 780 | 767 | 13 | 213 | 63.6% | 40.3% | 4,141 | 5.9% | 0.6% | 20,308 | 3,454 | 352s |
| 2022-07-01 | 1,079 | 1,029 | 1,014 | 15 | 244 | 58.3% | 40.2% | 3,872 | 18.7% | 0.2% | 23,849 | 3,338 | 520s |
| 2023-07-01 | 1,273 | 1,234 | 1,224 | 10 | 257 | 56.2% | 38.0% | 3,999 | 24.1% | 0.6% | 27,259 | 3,775 | 683s |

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

| Subset | Questions | Agent growth | Actual growth | Agent beats actual | Agent beats median | Actual beats median |
|---|---:|---:|---:|---:|---:|---:|
| All questions | 3,346 | +110.5% | +65.0% | 55.9% | 83.1% | 71.2% |
| Buyer in a covered league | 1,978 | +105.1% | +60.0% | 53.8% | 81.1% | 69.9% |
| Buyer outside the covered leagues | 1,368 | +140.0% | +71.4% | 59.4% | 86.3% | 73.0% |
| Actual signing in the 900-minute pool | 1,298 | +100.0% | +25.0% | 59.4% | 81.5% | 60.3% |
| Actual signing outside the pool | 2,048 | +133.3% | +100.0% | 53.3% | 84.2% | 78.2% |

The agent chooses only from the 900-minute pool; most real signings come from outside it. The row "Actual signing in the 900-minute pool" compares like with like.

## Squad fill

One question per club with 2 or more priced signings in the window: slots are their positions, the budget their total proxied price. Baselines fill each slot at that signing's own price, no player twice. Growth is the portfolio's ln(sum of 24-month values / sum of as-of values) less the season median. Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets).

### Pooled (2020 to 2023)

| Strategy | Median growth vs season | Beats position median | Beats actual portfolio | Left | Minutes share | Median regret (x budget) | Club-windows |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent | +195.5% | 85.2% | 70.2% | 14.5% | 35.6% | 4.61x | 769 |
| Actual signing | +76.4% | 71.7% | n/a | 2.7% | 30.3% | 6.15x | 769 |
| Highest MV | -26.4% | 26.1% | 10.7% | 29.4% | 37.7% | 5.94x | 769 |
| Youngest | +138.1% | 83.9% | 61.6% | 14.0% | 31.6% | 5.76x | 769 |
| Most minutes | -13.5% | 32.3% | 21.1% | 16.8% | 50.7% | 6.67x | 769 |
| Random (1,000 draws) | +18.6% | 53.1% | n/a | 30.6% | 31.3% | 6.20x | 769 |

| As of | Club-windows | Agent growth | Actual growth | Random growth | Agent beats actual | Agent regret | n | Actual regret | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018-07-01 | 163 | +302.3% | +141.3% | +14.4% | 77.8% | 4.02x | 122 | 5.79x | 159 |
| 2019-07-01 | 209 | +192.5% | +91.3% | +20.0% | 64.4% | 3.20x | 148 | 4.19x | 190 |
| 2020-07-01 | 77 | +168.6% | +147.2% | +31.1% | 62.3% | 5.40x | 63 | 6.19x | 76 |
| 2021-07-01 | 177 | +130.8% | +92.6% | +14.7% | 60.5% | 4.55x | 136 | 4.93x | 174 |
| 2022-07-01 | 230 | +180.0% | +66.2% | +20.3% | 75.1% | 5.56x | 161 | 7.40x | 226 |
| 2023-07-01 | 285 | +246.1% | +72.3% | +17.5% | 74.5% | 3.51x | 137 | 5.94x | 234 |

Regret is computed only for club-windows where no member of that portfolio left the covered leagues (n beside it).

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
- Random: 1,000 uniform draws per question from the affordable pool, seed 7; each metric is computed per draw and averaged over draws (5th to 95th percentile of the growth in brackets).
- Price: as-of market value x median fee/value ratio over fee-paid transfers before as_of (`backend/data/price.py`), for picks and actual signings alike. Real fees appear only as `fee_check` in backtest.json.

## Caveats

- 2018 and 2019 are outside the headline: their bundles train on 3 and 4 cohorts and calibrate on 3,129 rows (2018), 3,435 rows (2019) (bundle cohort sizes).
- Two Task 5 choices were made on 2021 to 2023 test-year ECE, which are also headline years: p_beat_pool is conditional on the player still being valued (left is NaN, not 0), and p_fit ships uncalibrated (isotonic made 2022 worse). The ECE table above splits 2018 to 2020 from 2021 to 2023 so the reader can see whether those choices hold outside the years used to make them.
- 2020: the summer window ran to 5 October because of COVID; only signings to 31 August are questions, so 2020 has fewer of them.
- The agent's pool is players with 900+ minutes in covered competitions in the prior year; most real signings come from outside it (see the Windows table), so the agent and the club often chose from different sets. The subsets table compares like with like.
- The agent repeats players: one strong, cheap player can be the pick for many questions at his position. Reliability tables show distinct picks.
- Value is Transfermarkt's crowd estimate, so the target is partly circular; minutes share and paid fees are the outside checks.
- The price proxy breaks for release clauses, contracts near expiry and loan fees (a fee-paid loan counts as a signing).
- Agent picks are counterfactual: their minutes and value are at the club they really played for, not at the buying club.
- Clubs outside the covered leagues buy too; their questions have no target league, so p_fit uses the candidate's own league.

## Sources

- Data: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets (https://github.com/dcaribou/transfermarkt-datasets). Tables read: transfers (questions, fee sample), player_valuations (as-of value, 24-month value), appearances and games (pool features, as-of club and league, next-season minutes), players (position, age, foot).
- Models: `backend/models/score.py` `train_models(con, as_of)` per window, cached in state/models/bundles/.
- Solver: `backend/solver/milp.py` `solve`, PuLP with HiGHS.
- Full figures per question and club-window: reports/backtest.json.
