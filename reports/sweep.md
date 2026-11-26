# Sweep of the fixed numbers

Source: transfermarkt-datasets snapshot 2026-06-12-c629edba, summer windows as of 1 July 2018 and 2019 (tune) and 2020 to 2023 (holdout), generated 2026-11-26T08:53:16+00:00.

Price (`PRICE_MODEL = "fee_model"`): as-of market value x fee model prediction at as_of for the question's buying club: HistGradientBoosting median on log(fee/value) trained on fee-paid transfers before as_of (`backend/data/fee_model.py`).

Each fixed number in the backtest was tried against alternatives on the 2018 and 2019 windows, the best taken by a rule set before looking, and the headline years 2020 to 2023 kept as the holdout. Beat rate throughout is the headline metric: share of sign_one picks still valued at the horizon whose log value growth beats the median of the same sub_position in the window's 900-minute pool. Picks that left the covered leagues carry no label and are reported separately in reports/backtest.md.

## Objective weights lam and kappa

lam prices the fit probability (lam = 1 values a certain fit at the fee), kappa prices the downside (q50 minus q10 value). Hand-set prior lam 1.0, kappa 0.5 (the default the rule measures from). Tried: the solver's 4 x 3 grid, lam in {0, 0.5, 1, 2}, kappa in {0, 0.5, 1}. Every cell is a re-solve of the same questions over the same as-of pool, scored with the agent's own outcome rules.

Beat rate drops picks that left the covered leagues, so a cell that loses many picks could win on its survivors alone. The rule therefore caps the left share: Among cells whose tune left share is no higher than the default's tune left share plus 2 percentage points, pick the highest pooled tune beat. Ties, and the case where no cell qualifies, go to the default; other ties go to grid order.

| lam | kappa | tune beat | tune n | tune left | holdout beat | holdout n | holdout left |
|---|---|---|---|---|---|---|---|
| 0 | 0 | 72.6% | 2,420 | 296 (10.9%) | 73.5% | 5,459 | 1,057 (16.2%) |
| 0 | 0.5 | 72.0% | 1,992 | 724 (26.7%) | 71.9% | 4,637 | 1,879 (28.8%) |
| 0 | 1 | 65.2% | 1,253 | 1,463 (53.9%) | 63.1% | 3,722 | 2,794 (42.9%) |
| 0.5 | 0 | 70.6% | 2,486 | 230 (8.5%) | 71.5% | 5,719 | 797 (12.2%) |
| 0.5 | 0.5 | 69.9% | 2,437 | 279 (10.3%) | 71.1% | 5,621 | 895 (13.7%) |
| 0.5 | 1 | 68.9% | 1,965 | 751 (27.7%) | 66.4% | 4,769 | 1,747 (26.8%) |
| 1 | 0 | 68.7% | 2,495 | 221 (8.1%) | 69.7% | 5,770 | 746 (11.4%) |
| 1 (prior) | 0.5 | 67.5% | 2,486 | 230 (8.5%) | 68.5% | 5,793 | 723 (11.1%) |
| 1 | 1 | 66.0% | 2,382 | 334 (12.3%) | 62.3% | 5,766 | 750 (11.5%) |
| 2 | 0 | 66.9% | 2,505 | 211 (7.8%) | 65.7% | 5,769 | 747 (11.5%) |
| 2 | 0.5 | 64.9% | 2,490 | 226 (8.3%) | 62.7% | 5,764 | 752 (11.5%) |
| 2 | 1 | 60.3% | 2,421 | 295 (10.9%) | 56.0% | 5,730 | 786 (12.1%) |

Excluded by the left-share cap (6 of 12 cells, more than 2 points above the prior's 8.5%): (0, 0) at 72.6%, (0, 0.5) at 72.0%, (0, 1) at 65.2%, (0.5, 1) at 68.9%, (1, 1) at 66.0%, (2, 1) at 60.3%.

Choice by the rule: lam 0.5, kappa 0 (70.6% on tune against 67.5% for the prior, a gap of 3.1 points; one standard error of the prior's rate is about 0.9 points). Its holdout rate is in the table for honesty and played no part in the choice. The 2020 and 2021 holdout windows are not strictly out of time for it (see Leakage).

Adopted: lam 0.5, kappa 0 is the `Weights()` default in backend/agent/spec.py, so the backtest headline and the default rows of the two parts below use it. Of its holdout years, 2022 and 2023 are strictly out of time for this choice; 2020 and 2021 are not (see Leakage).

## Pool threshold min_prev_minutes

A candidate needs this many league minutes in the 365 days before the decision date. Default 900. Tried 450, 900, 1350 and 1800. Only the agent's candidate pool changes: the questions, the baselines and the beat benchmark stay on the 900-minute pool, so every value faces the same bar. A threshold above 900 can leave a question with no affordable candidate, so n falls.

Beat rate counts valued picks only, so the left column matters: a looser pool can raise the rate by picking players who then leave the covered leagues.

| min minutes | tune beat | tune n | questions answered | picks that left | mean agent pool |
|---|---|---|---|---|---|
| 450 | 70.8% | 2492 | 2716 of 2725 | 224 | 4,862 |
| 900 (default) | 70.6% | 2486 | 2716 of 2725 | 230 | 3,996 |
| 1350 | 69.3% | 2440 | 2705 of 2725 | 265 | 3,114 |
| 1800 | 71.0% | 2411 | 2690 of 2725 | 279 | 2,334 |

Choice by the rule: 1800. Before adopting it, compare the answered counts: a stricter pool can raise the rate by answering fewer questions.

## Outcome horizon

The horizon defines success (value growth to 24 months), so it is not tuned. As a robustness check, the whole method was rerun at 12 and 36 months: models retrained on that horizon's labels (calibration cohort at least max(2, horizon) years before the decision), picks and real signings scored at that horizon.

| horizon | agent beat | actual signing beat | agent n |
|---|---|---|---|
| 12 months | 58.8% | 60.8% | 2605 |
| 24 months (default) | 70.6% | 67.1% | 2486 |
| 36 months | 78.8% | 68.2% | 2489 |

The agent's beat rate is above the actual signings' at 2 of 3 horizons on the tune years.

Bundles per horizon (training cohorts; calibration cohort):

- 12 months, 2018: 2013-07-01, 2014-07-01, 2015-07-01; 2016-07-01
- 12 months, 2019: 2013-07-01, 2014-07-01, 2015-07-01, 2016-07-01; 2017-07-01
- 24 months, 2018: 2013-07-01, 2014-07-01, 2015-07-01; 2016-07-01
- 24 months, 2019: 2013-07-01, 2014-07-01, 2015-07-01, 2016-07-01; 2017-07-01
- 36 months, 2018: 2013-07-01, 2014-07-01; 2015-07-01
- 36 months, 2019: 2013-07-01, 2014-07-01, 2015-07-01; 2016-07-01

## Leakage and limits

- Every variant decides through the same `decide_window`, which reads only rows dated before each window's as_of; outcomes are read through the evaluation connection only.
- The choices read 2018 and 2019 outcomes, realised up to 29 September 2021 at 24 months. A chosen value that differs from the prior is therefore not strictly out of time for the 2020 and 2021 holdout windows; 2022 and 2023 are clean. Keeping the prior would have had no such issue: it was fixed before the sweep.
- The trainer needs at least two training cohorts; the bundle list above shows how many each horizon had.
- The 36-month row changes more than the horizon: its calibration cohort must sit 3 years back, so it also trains on fewer and older cohorts (for 2018, 2013 and 2014 against 2013 to 2015 at 24 months). Read a gap between the 24 and 36-month rows as the two effects together.
- The tune years hold 2725 priced questions and 2,486 labelled prior picks: one standard error of the prior's beat rate is about 0.9 points, so gaps of that size between cells are noise.
- Each non-default weight cell takes the solver's raw optimum; the lowest-player_id tie-break the agent's own pick gets is not applied to it. Exact objective ties were measured at zero in the 2021 pool.
- Squad_fill is not swept.
