# Sweep of the fixed numbers

Source: transfermarkt-datasets snapshot 2026-06-12-c629edba, summer windows as of 1 July 2018 and 2019 (tune) and 2020 to 2023 (holdout), generated 2026-11-25T09:45:50+00:00.

Each fixed number in the backtest was tried against alternatives on the 2018 and 2019 windows, the best taken by a rule set before looking, and the headline years 2020 to 2023 kept as the holdout. Beat rate throughout is the headline metric: share of sign_one picks still valued at the horizon whose log value growth beats the median of the same sub_position in the window's 900-minute pool. Picks that left the covered leagues carry no label and are reported separately in reports/backtest.md.

## Objective weights lam and kappa

lam prices the fit probability (lam = 1 values a certain fit at the fee), kappa prices the downside (q50 minus q10 value). Hand-set prior lam 1.0, kappa 0.5 (the default the rule measures from). Tried: the solver's 4 x 3 grid, lam in {0, 0.5, 1, 2}, kappa in {0, 0.5, 1}. Every cell is a re-solve of the same questions over the same as-of pool, scored with the agent's own outcome rules.

Beat rate drops picks that left the covered leagues, so a cell that loses many picks could win on its survivors alone. The rule therefore caps the left share: Among cells whose tune left share is no higher than the default's tune left share plus 2 percentage points, pick the highest pooled tune beat. Ties, and the case where no cell qualifies, go to the default; other ties go to grid order.

| lam | kappa | tune beat | tune n | tune left | holdout beat | holdout n | holdout left |
|---|---|---|---|---|---|---|---|
| 0 | 0 | 85.3% | 1,384 | 144 (9.4%) | 82.4% | 3,053 | 293 (8.8%) |
| 0 | 0.5 | 85.6% | 1,324 | 204 (13.4%) | 82.1% | 2,839 | 507 (15.2%) |
| 0 | 1 | 79.0% | 585 | 943 (61.7%) | 83.1% | 1,375 | 1,971 (58.9%) |
| 0.5 | 0 | 82.5% | 1,418 | 110 (7.2%) | 82.4% | 3,051 | 295 (8.8%) |
| 0.5 | 0.5 | 85.8% | 1,406 | 122 (8.0%) | 85.7% | 3,021 | 325 (9.7%) |
| 0.5 | 1 | 93.5% | 1,255 | 273 (17.9%) | 88.0% | 2,656 | 690 (20.6%) |
| 1 | 0 | 81.7% | 1,440 | 88 (5.8%) | 82.3% | 3,057 | 289 (8.6%) |
| 1 (prior) | 0.5 | 83.3% | 1,424 | 104 (6.8%) | 83.1% | 3,018 | 328 (9.8%) |
| 1 | 1 | 79.2% | 1,401 | 127 (8.3%) | 79.2% | 2,986 | 360 (10.8%) |
| 2 | 0 | 79.8% | 1,435 | 93 (6.1%) | 79.5% | 3,045 | 301 (9.0%) |
| 2 | 0.5 | 78.7% | 1,423 | 105 (6.9%) | 76.5% | 3,032 | 314 (9.4%) |
| 2 | 1 | 71.7% | 1,393 | 135 (8.8%) | 68.5% | 2,955 | 391 (11.7%) |

Excluded by the left-share cap (5 of 12 cells, more than 2 points above the prior's 6.8%): (0, 0) at 85.3%, (0, 0.5) at 85.6%, (0, 1) at 79.0%, (0.5, 1) at 93.5%, (2, 1) at 71.7%.

Choice by the rule: lam 0.5, kappa 0.5 (85.8% on tune against 83.3% for the prior, a gap of 2.6 points; one standard error of the prior's rate is about 1.0 points). Its holdout rate is in the table for honesty and played no part in the choice. The 2020 and 2021 holdout windows are not strictly out of time for it (see Leakage).

Adopted: lam 0.5, kappa 0.5 is the `Weights()` default in backend/agent/spec.py, so the backtest headline and the default rows of the two parts below use it. Of its holdout years, 2022 and 2023 are strictly out of time for this choice; 2020 and 2021 are not (see Leakage).

## Pool threshold min_prev_minutes

A candidate needs this many league minutes in the 365 days before the decision date. Default 900. Tried 450, 900, 1350 and 1800. Only the agent's candidate pool changes: the questions, the baselines and the beat benchmark stay on the 900-minute pool, so every value faces the same bar. A threshold above 900 can leave a question with no affordable candidate, so n falls.

Beat rate counts valued picks only, so the left column matters: a looser pool can raise the rate by picking players who then leave the covered leagues.

| min minutes | tune beat | tune n | questions answered | picks that left | mean agent pool |
|---|---|---|---|---|---|
| 450 | 83.6% | 1431 | 1528 of 1545 | 97 | 4,862 |
| 900 (default) | 85.8% | 1406 | 1528 of 1545 | 122 | 3,996 |
| 1350 | 84.0% | 1384 | 1513 of 1545 | 129 | 3,114 |
| 1800 | 82.0% | 1380 | 1501 of 1545 | 121 | 2,334 |

Choice: keep 900. It has the highest tune beat rate or ties for it, so the rule keeps the default.

## Outcome horizon

The horizon defines success (value growth to 24 months), so it is not tuned. As a robustness check, the whole method was rerun at 12 and 36 months: models retrained on that horizon's labels (calibration cohort at least max(2, horizon) years before the decision), picks and real signings scored at that horizon.

| horizon | agent beat | actual signing beat | agent n |
|---|---|---|---|
| 12 months | 76.4% | 72.9% | 1425 |
| 24 months (default) | 85.8% | 78.1% | 1406 |
| 36 months | 84.5% | 78.4% | 1435 |

The agent's beat rate is above the actual signings' at 3 of 3 horizons on the tune years.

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
- The tune years hold 1545 priced questions and 1,424 labelled prior picks: one standard error of the prior's beat rate is about 1.0 points, so gaps of that size between cells are noise.
- Each non-default weight cell takes the solver's raw optimum; the lowest-player_id tie-break the agent's own pick gets is not applied to it. Exact objective ties were measured at zero in the 2021 pool.
- Squad_fill is not swept.
