# Context feature selection (rung 3)

Source: pinned snapshot `2026-06-12-c629edba` of transfermarkt-datasets, test windows 1 July 2018 and 1 July 2019 (TUNE_YEARS). Generated 2026-11-26, after the appearance-detected movers landed and after the stayer label fix in `cohorts.py` (a stayer whose label club plays no target-league game in season Y has no fit label), by:

```
OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python scripts/feature_selection.py
```

That command writes `reports/features.json`, which holds every figure below: value model under `results`, fit model under `fit_results`, the calls under `decisions`. This page was written from that file by hand. The last run took 95.1 s with warm cohort caches (`seconds` in the JSON), most of it in the club-clustered bootstraps. Two runs gave identical figures. The value-model figures are identical to the run before the label fix, to the last digit: that section does not read y_fit.

**Decision for rung 3: no family is wired into either model.** Every family is "tested, not adopted".
- Value model: unchanged. Target club passes the rule on point estimates only and is not adopted; club context and trajectory fail.
- Fit model: the stayer label fix flipped the rule on point estimates. Before it, only target club passed, and club context and trajectory failed. Now all three pass: movers' log loss falls in both 2018 and 2019. The bar for adopting a fit-model family is a movers' interval that excludes zero in both tuning years. None meets it: all three are below zero in 2019 and all three include zero in 2018. The calls are also fragile: they have flipped twice with changes to the training rows alone (the mover definition, then the label fix), with no feature changing. So none is adopted.
- Next step: club context on the fit model is the strongest candidate. On stayers whose club keeps its league it lowers log loss by 0.017 and 0.020, with intervals below zero in both years. Serving it needs a definition for in-league candidates, whose label club is the buyer, not their own club.

## Value model

| Family | Features | Under-22 change, 2018 | Under-22 change, 2019 | Rule (better in both years) | Call |
|---|---|---:|---:|---|---|
| 1. Club context | rel_club_mv, club_ppg, club_euro_games | -0.009 [-0.072, +0.053] | +0.077 [+0.024, +0.144] | fail | tested, not adopted |
| 2. Trajectory | mv_slope_rel | -0.030 [-0.065, +0.003] | +0.008 [-0.027, +0.045] | fail | tested, not adopted |
| 3. Target club (movers only) | peers_richer, incumbent_minutes_share | +0.0004 [-0.122, +0.127] | +0.043 [-0.154, +0.226] | passes on point estimates | tested, not adopted |
| Information: 1 and 2 together | all four | -0.002 [-0.073, +0.066] | +0.070 [+0.020, +0.128] | fail | tested, not adopted |
| Information: elo_rel (rung 4's, not a rung 3 family) | elo_rel of the as-of club, added beside log_club_strength and log_league_strength (replacement not tested) | -0.029 [-0.079, +0.020] | +0.012 [-0.036, +0.059] | fail | for rung 4 to judge |

Change is the Spearman with the family minus the Spearman of the base value model, on the same test rows. Brackets are 95% club-clustered paired bootstrap intervals (see Method).

Club context is the only family with an interval above zero in any year (2019, +0.077). It is slightly worse in 2018, so it fails the rule. Target club passes only on point estimates: its 2018 gain is +0.0004 on 88 players, against an interval of about ±0.12. The rule is a necessary condition, not a sufficient one, and three facts argue against adding target club to the value model:
- the 2018 gain is zero in practice;
- it was measured on a model trained on movers only, not on the shipped model;
- serving it needs a per-buyer scoring pass.

Single-year under-22 intervals are about ±0.06 for the all-rows arms and ±0.12 to ±0.19 for movers. A real gain of +0.01 to +0.02 would not show up.

### Metric

The repo had no rank metric, so it is defined here. Under-22 rank skill is the Spearman rank correlation between the value model's predicted q50 growth and realised 24-month log growth (`y_growth`, `cohorts.py`). It is computed over test-cohort players aged under 22 at as_of who are still valued at 24 months.
- Pooled across positions.
- The test cohort is `build_cohort(con, as_of)`: the as-of pool with 900+ previous minutes, the backtest's pool definition.
- The CQR offset does not move q50, so the calibration cohort plays no part.

Sanity anchor: the base model scores 0.273 (2018) and 0.158 (2019) on 333 and 315 under-22s, trained on 9,543 and 13,070 rows. A separate research harness on the same snapshot reported 0.269 and 0.166 on those same counts. That harness is in unpublished research notes outside this repo, run against `data/2026-06-12-c629edba-s2.duckdb`. `features.json` also carries an under-23 cut (n 553 and 563, base 0.248 and 0.146) for information. It is not used for the rule.

### Method

- Training follows `score.train_models` for the value model:
  - training cohorts from `cohort_dates(as_of)`: 1 July 2013 to 2015 for 2018, 2013 to 2016 for 2019;
  - each cohort built with `outcome_before = as_of`;
  - category lists from those cohorts;
  - the real `QuantileValueModel` (HGB, pinball loss, 300 trees) on rows with `y_growth`.
- Each arm adds columns to `VALUE_FEATURES` through `feature_frame`, which passes extra numeric columns through. `value.py`, `asof.py` and `run.py` are not edited.
- Features come from `context_features(con, ids, cohort_as_of)` (`backend/data/context_features.py`), read strictly before each cohort's own as_of. `elo_rel` comes from `club_elo_rel(con, cohort_as_of)` for the as-of club.
- Interval: paired, club-clustered bootstrap (1,000 resamples, seed 0, no refit).
  - Each resample draws the player's as-of club with replacement and keeps all of that club's test rows. A player with no club is his own cluster.
  - Club features take one value per club, so resampling players would understate their uncertainty. Every family and the fit model use the same scheme, so all intervals are comparable.
  - Both Spearmans are recomputed on each resample from the same predictions. The interval covers which clubs were sampled, not refit variance.
  - HGB here is deterministic (no subsampling, no early stopping). Reruns gave identical point estimates.
- Family 3 and the value model:
  - Target-club features need a buyer. In value-model training, only summer movers have one: the destination club, read from transfers after as_of.
  - Training on all rows would turn "has a target" into a "moved this summer" flag, which is post-as_of information.
  - So both family-3 arms are trained on movers only and scored on test movers only. The rows are the same and the only difference is the two columns.
  - Mover here: the player's latest transfer dated in [1 July, 1 September) goes to a real club (not Without Club, Unknown, Retired or Career break) other than his as-of club. Any club change counts, because the target club is the point. The fit-model section uses the cohort's own definition (a change of league, with the destination from `backend/data/movers.py`), a different set.

| | 2018 | 2019 |
|---|---:|---:|
| Training rows with y_growth | 9,543 | 13,070 |
| Test rows with y_growth | 3,573 | 3,541 |
| of which under 22 | 333 | 315 |
| Mover training rows | 650 | 1,013 |
| Mover test rows (under 22) | 572 (88) | 577 (88) |
| Coverage on test rows: rel_club_mv, club_ppg, club_euro_games | 97.8% | 97.5% |
| Coverage: mv_slope_rel | 96.1% | 96.0% |
| Coverage on test movers: peers_richer, incumbent_minutes_share | 97.7%, 75.2% | 99.5%, 76.8% |

### All-ages context (not the rule)

| Arm | 2018 | 2019 |
|---|---:|---:|
| Base, Spearman all ages | 0.501 | 0.479 |
| Club context | +0.004 [-0.006, +0.013] | +0.009 [-0.000, +0.020] |
| Trajectory | +0.001 [-0.004, +0.006] | -0.005 [-0.010, +0.001] |
| Club context and trajectory | +0.006 [-0.004, +0.014] | +0.007 [-0.003, +0.017] |
| elo_rel (rung 4) | -0.002 [-0.010, +0.005] | -0.012 [-0.020, -0.004] |
| Target club, movers (base 0.325, 0.235) | +0.034 [-0.004, +0.072] | +0.013 [-0.030, +0.053] |

Club context moves all-ages rank skill by under 0.01. elo_rel is worse in both years on all ages, with an interval below zero in 2019. This row adds Elo beside club and league strength. Replacing them with Elo, the other way rung 4 could use it, was not tested here.

## Fit model

Same snapshot (`2026-06-12-c629edba`), command, windows and training cohorts as above.
- Label: the existing `y_fit`, 900 or more minutes for the label club in the target league in season Y (`cohorts.py`).
- Model: `CalibratedHGB` from `fit.py`, left uncalibrated because `p_fit` ships raw.
- Trained on `fit_rows` of the training cohorts, with `FIT_FEATURES` plus each family.
- Scored out of time on the test cohort's mover rows (`moved`), the population the solver's fit term mostly prices.
- Movers and destinations are the cohort's own, on the appearance-detected mover definition (`backend/data/movers.py`, see Method notes).
- Rule, set for this check (an adoption rule had been fixed in advance only for the value model): keep a family only if log loss on movers falls in both 2018 and 2019. A family that passes is adopted only if its movers' interval excludes zero in both years.

| Family (columns) | Movers' log loss change, 2018 | Movers' log loss change, 2019 | Brier change, 2018 | Brier change, 2019 | Rule | Call |
|---|---:|---:|---:|---:|---|---|
| Target club (peers_richer, incumbent_minutes_share at the label club) | -0.0001 [-0.0208, +0.0205] | -0.0231 [-0.0407, -0.0038] | -0.0005 [-0.0087, +0.0079] | -0.0093 [-0.0163, -0.0014] | passes on point estimates | tested, not adopted (2018 interval includes zero) |
| Club context (rel_club_mv, club_ppg, club_euro_games at the label club) | -0.0040 [-0.0347, +0.0253] | -0.0329 [-0.0578, -0.0093] | -0.0038 [-0.0159, +0.0075] | -0.0134 [-0.0232, -0.0035] | passes on point estimates | tested, not adopted (2018 interval includes zero) |
| Trajectory (mv_slope_rel) | -0.0123 [-0.0252, +0.0003] | -0.0125 [-0.0236, -0.0010] | -0.0042 [-0.0096, +0.0006] | -0.0062 [-0.0108, -0.0014] | passes on point estimates | tested, not adopted (2018 interval includes zero) |
| Information: elo_rel of the label club (rung 4's) | -0.0169 [-0.0427, +0.0055] | -0.0185 [-0.0317, -0.0056] | -0.0063 [-0.0155, +0.0027] | -0.0082 [-0.0134, -0.0028] | passes on point estimates | for rung 4 |

Negative is better: each figure is the family's loss minus the base fit model's, on the same rows. Brackets are 95% intervals from a club-clustered paired bootstrap that resamples the label club (1,000 resamples, seed 0, no refit).

| Base fit model on movers | 2018 | 2019 |
|---|---:|---:|
| Log loss | 0.6317 | 0.6099 |
| Brier | 0.2179 | 0.2088 |
| Share reaching 900 minutes (n) | 0.669 (366) | 0.699 (399) |

Before the label fix the same rows gave base log loss 0.6327 and 0.5942, and family changes of -0.0035 (target club), +0.0229 (club context) and +0.0078 (trajectory) in 2018, -0.0009, -0.0089 and +0.0031 in 2019. The movers and their labels are identical before and after; only the training rows changed (1,095 and 1,472 stayers with y_fit 0 at relegated clubs left the training cohorts).

What changed and what did not:
- All three families now pass the rule on point estimates, and in 2019 each interval is below zero. In 2018 each interval includes zero, so no family is shown to help movers in both tuning years.
- Part of the 2019 gain is the base model getting worse on movers (0.5942 to 0.6099) when the artifact rows left training. Club context (0.5771) and target club (0.5869) are below the old base too, so their gain is not only that; trajectory (0.5975) is not.
- The flip from fail to pass for club context and trajectory, with no feature or mover changing, is a reminder that these mover figures move with the training rows. Under the earlier label, target club and trajectory had already swapped pass and fail once, when the appearance-detected mover definition replaced the transfers-based one.
- Not adopted: no movers' interval excludes zero in both years, and the calls have flipped twice with training-row changes alone. Club context is the strongest candidate for a next step (the largest 2019 gain, and the gain on stayers below, with intervals below zero in both years); serving it needs the label club, which for an in-league candidate is the buyer.

Constant-forecast reference on movers. Constant minus base:
- predicting every mover at the training movers' rate: +0.0041 [-0.0333, +0.0433] in 2018 and +0.0031 [-0.0357, +0.0399] in 2019, i.e. log loss 0.6358 and 0.6131 against 0.6317 and 0.6099;
- at the test movers' own rate, with hindsight: 0.6346 and 0.6115.

The base fit model beats a constant on movers on point estimates in both years, by 0.004 and 0.003 nats, and both intervals include zero. So it is still not shown to beat a constant. The family changes above are differences among models whose own skill over a constant on movers is not established.

### All fit rows (movers and stayers; context, not the rule)

| Family | Log loss change, 2018 (n 3,581) | Log loss change, 2019 (n 3,573) | Brier change, 2018 | Brier change, 2019 |
|---|---:|---:|---:|---:|
| Base log loss, Brier | 0.5908, 0.2030 | 0.6009, 0.2065 | | |
| Target club (NaN for stayers) | +0.0014 [-0.0020, +0.0049] | -0.0028 [-0.0059, +0.0007] | +0.0003 | -0.0011 |
| Club context | -0.0160 [-0.0239, -0.0085] | -0.0212 [-0.0279, -0.0141] | -0.0072 [-0.0105, -0.0041] | -0.0093 [-0.0121, -0.0062] |
| Trajectory | -0.0017 [-0.0055, +0.0018] | -0.0004 [-0.0036, +0.0030] | -0.0008 | -0.0004 |
| elo_rel (rung 4) | -0.0025 [-0.0079, +0.0030] | -0.0052 [-0.0094, -0.0009] | -0.0010 | -0.0024 |

Fit rows are now 3,581 and 3,573 (3,949 and 3,963 before the label fix). The 368 and 390 stayers whose label club plays no target-league game in season Y (relegated in May, or a club whose new division is not covered) have y_fit NaN, so they are neither trained on nor scored. Before the fix they all had y_fit 0 by construction, and club context lowered their log loss by 0.45 and 0.47, which was most of its all-rows gain (-0.054 and -0.049 then). On the fixed label, club context still lowers all-rows log loss by 0.016 and 0.021, with intervals below zero in both years, and that gain no longer comes from the artifact rows.

Split by whether the stayer's label club plays its target league in season Y (an evaluation-side read of later games, diagnostics only):

| Stayers' log loss change | 2018 | 2019 |
|---|---:|---:|
| Label club plays the target league in season Y (n 3,215 and 3,174; base rate 0.646 and 0.619): club context | -0.0173 [-0.0248, -0.0104] | -0.0198 [-0.0261, -0.0129] |
| Same rows: elo_rel | -0.0009 [-0.0062, +0.0039] | -0.0036 [-0.0080, +0.0007] |
| Label club does not | 0 rows (stayers whose club leaves the target league are excluded from fit training since the label fix) | 0 rows (same) |

Among stayers whose club keeps its league, club context lowers log loss in both years with intervals below zero. Before the fix the same rows gave -0.017 [-0.036, +0.003] and -0.002 [-0.025, +0.028]: a plausible reading is that, with the artifact rows in training, the club-context splits were spent on picking out relegated clubs rather than ranking stayers. Not tested.

Method notes:
- **Mover and destination.** The cohort's definitions after the appearance-detected movers landed (`cohorts.py`, `backend/data/movers.py`).
  - A mover is a row whose label league (`fit_target`) differs from his as-of league.
  - The destination is the label club (`fit_club_id`), the club y_fit counts minutes for. It is his `summer_movers` destination when he has a summer move with a covered origin, else his first season-Y league club before 16 October.
  - `summer_movers` has one row per player and season, so no move date is needed to choose among rows. The harness reads `fit_club_id` directly instead of rebuilding a destination table.
  - Every mover in all 7 cohorts has a label club. Source of the label club (`destination_check` in the JSON):

| Cohort | Movers (earlier definition) | Summer move into the label club: appearance, both, transfer row | First-appearance branch | Label club is his as-of club |
|---|---:|---|---:|---:|
| 2013 (training) | 247 (73) | 173, 53, 16 | 5 | 2 |
| 2014 (training) | 282 (118) | 168, 77, 27 | 10 | 0 |
| 2015 (training) | 326 (167) | 161, 116, 26 | 23 | 0 |
| 2016 (training, 2019 only) | 337 (180) | 162, 125, 29 | 21 | 0 |
| 2018 (test) | 366 (266) | 103, 181, 43 | 39 | 1 |
| 2019 (test) | 399 (311) | 95, 227, 37 | 40 | 3 |

  - "Label club is his as-of club" is a mover labelled at his 1 July club, so his club's league changed over the summer (promotion or relegation). His target-club features read his own club's roster. Six rows in all, so this is left as is.
- **Training movers:** 608 fit-row movers for 2018 and 945 for 2019 (earlier definition 285 and 465), out of 10,264 and 13,871 fit rows (11,359 and 15,343 before the stayer label fix).
- **Club context** is measured at the label club for movers and stayers (`club_context_for`). rel_club_mv for a mover is his as-of value over the label club squad's median.
- **Target club** is the label club for movers and NaN for stayers. The NaN adds no new mover flag, because `FIT_FEATURES` already has one: `adaptation_rate` is NaN exactly for stayers.
- **The label club** is read from games and transfers after as_of. That is the label side (it fixes the target league, as `cohorts.py` already does), not a feature read.
- **Coverage on test movers (2018, 2019):** club context 87.4% and 90.2% to 90.7% (club_ppg and club_euro_games, then rel_club_mv); trajectory 97.8% and 96.0%; peers_richer 100%; incumbent_minutes_share 86.6% and 88.7%; elo_rel 98.4% and 99.2%.
- **Reproducibility.** Two runs on the fixed label gave identical figures. The value-model figures are identical, to the last digit, to the runs before the movers landed and before the label fix: that section reads its own transfers-based movers, does not read y_fit, and the pool did not change.

## Feature definitions

Full definitions are in the module docstring of `backend/data/context_features.py`. In short:
- The reference population for every median and roster is the whole as-of valued set (`candidate_pool(con, as_of, [], None, 0)`), never the requested ids.
- rel_club_mv: his value over the median value of his club's squad.
  - The squad is valued players at the club who played for it in the past 365 days.
  - Without that filter the median drops sharply, because loan returnees and stale transfer rows land on a club around 1 July. At 2021-07-01, Inter has 51 valued players by as-of club and 26 squad players, with medians of 3.5m and 9.0m.
- club_ppg and club_euro_games: his club's domestic-league points per game, and its UEFA club games (qualifiers and the Super Cup included), over the past 365 days. Both are NaN for a club with no league game in that window.
- mv_slope_rel: his 12-month log slope minus the median slope of his sub_position and whole-year age band (clipped to 17 to 35, at least 20 players per band).
- peers_richer and incumbent_minutes_share: defined in `backend/data/context_features.py`. Both read the whole as-of roster, not the squad: a loan returnee or June signing who has not yet played still competes for places. Incumbents must still be at the target club at as_of.

## Open questions

- Club context is +0.077 in 2019 and -0.009 in 2018 on the value model. The harness cannot tell a 2019-only effect from noise. Testing it on 2020 to 2023 would spend the holdout, so the tune-year rule stands.
- These null results say little about trajectory or club strength as concepts. mv_slope_rel is mv_slope_12m minus a median per (sub_position, age band), and mv_slope_12m, age and sub_position are already value features: the only new information is that median at each as_of. Likewise, rel_club_mv overlaps log_mv and log_club_strength (the club's mean as-of value).
- Fit model, next step: club context is the strongest candidate. It lowers stayers' log loss by 0.017 and 0.020 where the club keeps its league (intervals below zero in both years) and movers' by 0.004 and 0.033 (2018 interval includes zero). Not adopted at rung 3 because no movers' interval excludes zero in both years and the calls are fragile. Before wiring it, decide what the label club is at serve time: for an in-league candidate it is the buyer, not his own club, so training and serving would read different clubs.
- The stayer label artifact is fixed in `cohorts.py`: a stayer whose label club plays no target-league game in season Y has no fit label.
