# Beat-probability floor: design and pre-registered test

Date: 26 Nov 2026. Written before any floor run reads an outcome.

## Why

The solver maximises euro surplus (`ev - price + lam p_fit price - kappa downside`); the headline metric is a scale-free share of picks beating their position median. On the 2020 to 2023 backtest (lam 0.5, kappa 0) the agent creates EUR 0.361 of value per budget EUR against Youngest's 0.080, yet trails Youngest on beat rate (71.5% against 83.1%). The models already estimate `p_beat_pool` and `p_left` per candidate; the solver reads neither. No (lam, kappa) cell exceeds 73.5% on the holdout, so reweighting cannot close this.

## Formula

    w_i   = (1 - p_left_i) * p_beat_pool_i        P(valued at the horizon and above the position median)
    W(p)  = max w over candidates at position p that pass every filter and whose price is within the budget
    maximise   sum_i c_i x_i   (c_i unchanged, departures unchanged)
    subject to every existing row, plus
    beat_floor: sum_i (w_i - theta * W(pos_i)) x_i >= 0,   0 <= theta <= 1

theta = 0 is today's solver. theta = 1 takes the most likely beater, ties broken by euro surplus. The floor is relative because the classifier's top value moves by bundle (0.75 to 0.89 across 2018 to 2023), so an absolute floor would be infeasible in some windows. This is the safety-first form (Roy, 1952): maximise expected return subject to a bound on the chance of falling short of a benchmark.

## Pre-registered test (2018 and 2019 tune windows only)

Comparator: lam 0.5, kappa 0, theta 0, same questions, pools and prices.

Step 0, ex-ante (reads no outcomes): for theta in {0.80, 0.90, 0.95, 1.00} report the share of tune picks that change, feasible-set size, age and price/budget of the new pick, and the share equal to Youngest's pick. Primary theta is 0.90; if it changes fewer than 30% of tune picks, the primary becomes 0.95. Decided before any outcome is read.

Step 0b, diagnostic, never used to choose: beat rate and age of the pure ratio pick (argmax of `growth_q50 - ln(price / mv)` in the affordable pool).

Step 1, adoption, one theta only:
- Metric: sign_one beat rate with leavers counted as losses, per tune year.
- Statistic: candidate minus comparator on the same questions, paired linked-pick cluster bootstrap (1,000 resamples, seed 0).
- Adopt as the default only if the 95% interval is above zero in 2018 and in 2019 separately.
- Guards on the tune years: left share no more than 2 points above the comparator's; value per budget EUR not behind (interval of the difference not entirely below zero); minutes share not behind.
- Other theta values are a sensitivity table only.
- If both point estimates are positive and the guards hold but an interval includes zero: not adopted as default; the floor ships as a user-set option and its frontier is shown per run.

Step 2, only if adopted: rerun the holdout once and report it whatever it says, with the Youngest comparison and the once-per-distinct-pick table. 2020 and 2021 are not strictly out of time for a choice made on tune outcomes (realised up to 29 Sep 2021); 2022 and 2023 are.

## Limits

- `p_left` under-predicts in 2022 and 2023 (ECE 0.157 and 0.192); the floor uses the ranking of w, not its level, so w is not presented as a calibrated promise there.
- A smaller feasible set concentrates picks on fewer players; the once-per-distinct-pick table is shown beside the headline.
- If step 0 shows the floor's pick equals Youngest's in most questions, it is described as such.
- Squad_fill: the row holds on average across signings; not part of the adoption test.

## Addendum, 26 Nov 2026, before the tune-year floor run

Readings of the Step 1 guards, fixed here before any 2018 or 2019 floor outcome is read:
- Every guard is checked per tune year, 2018 and 2019 separately, like the adoption interval. A breach in either year blocks adoption. (Stricter than a pooled reading; it cannot make adoption easier.)
- Left share: candidate minus comparator, point estimate, no more than 2 points, per year.
- Value per budget EUR and minutes share: "not behind" means the 95% interval of candidate minus comparator is not entirely below zero, per year.
- The comparator is the default cell, asserted to be lam 0.5, kappa 0, theta 0.
- Step 0 (primary theta) is written to its own file before Step 1 loads any outcome column.

Disclosure: while building the floor, an implementation smoke check ran the Step 1 code on the 2021 window (relabelled as tune years) and printed "not adopted"; the golden test fixture also holds 2021 floor outcomes. 2021 is a holdout window, not a tune year, and the decision rule above the addendum is unchanged from commit c4343fc. The guard readings were set after that smoke check; each is the stricter of the two readings.
