# Pricing p_left and aligning the calibration window: design and pre-registered test

Date: 26 Nov 2026. Written before either change is coded and before any outcome is read with it.

## Why

Two findings against the current method (backtest of 25 Nov, `reports/backtest.md`):

1. **Leavers are not priced.** The objective is `c_i = ev_i - price_i + lam p_fit_i price_i - kappa downside_i`. `ev_i` is the median 24-month value forecast, a forecast for a player who is still valued in a covered league then. The models also estimate `p_left_i` (P(no valuation in the horizon window)), but only the optional beat floor reads it. The agent's picks leave the covered leagues more often than the real signings: 12.2% against 8.6% (+3.7 pp, 95% interval +1.4 to +6.0). In the headline a leaver counts as a loss, so an objective that ignores leaving is optimising a different quantity from the one it is scored on.
2. **The calibration cohort's outcome window is shorter than the training and test windows.** The horizon value is the latest valuation in `[as_of + 640, as_of + 821)` days (`backend/models/cohorts.py`, `growth_window`). Training cohorts (`as_of <= test_as_of - 3 years`) see the full window. The calibration cohort (`as_of = 1 July, test_as_of - 2 years`) is clipped at `test_as_of`, about `as_of + 731`, so its labels come from `[640, 731)` and some rows are censored. The CQR offset and the isotonic maps are therefore fitted on a label that differs from the one they are applied to. Pooled 80% interval coverage is 78.8% on the whole pool and 76.7% on the agent's picks (`reports/backtest.md`, Coverage).

## Change 1: calibration window (a correctness fix, adopted unconditionally)

`calibration_offset_years(horizon_days)` becomes the smallest whole number of years that puts the calibration cohort's whole outcome window before the test date:

    k = max(2, ceil((horizon_days + GROWTH_WINDOW_DAYS + 1) / 365))       (3 at the default 24-month horizon)

The calibration cohort moves one year earlier (1 July, `test_as_of - 3 years`), its growth window is no longer clipped, and training cohorts are the years before it, as today. Cost: one training cohort fewer per test date (the 2018 window trains on 2013 and 2014 only, the minimum of two). This is not tuned on outcomes and is adopted whatever it does to the headline; the rerun reports coverage, ECE and the headline before and after, side by side.

The fit and left labels follow the same cohort; their windows were already complete at offset 2, and stay complete at 3.

## Change 2: price the chance of leaving (tested before adoption)

    c_i = (1 - p_left_i) * ev_i - price_i + lam p_fit_i price_i - kappa downside_i

A leaver is valued at zero, matching how the headline scores him (a lower bound: in reality the asset still has some value outside the covered leagues). A missing `p_left` counts as 0 (today's objective for that row). Departures, slots, budget, the beat floor and every constraint are unchanged. It is a solver option, `Weights.price_left` (bool), so both forms can be run on the same pools; `lam`, `kappa` and `theta` keep their meaning.

### Pre-registered test (2018 and 2019 tune windows only)

Same frame, metric and statistic as the beat-floor test (`docs/superpowers/specs/2026-11-26-beat-floor-design.md`), on the models of the rerun (Change 1 applied to both arms):

- Comparator: lam 0.5, kappa 0, theta 0, `price_left` false. Candidate: the same with `price_left` true. Same questions, pools, prices and budgets.
- Step 0, ex ante (reads no outcomes): share of tune picks that change, mean `p_left`, age and price/budget of the picks in each arm. Written to its own file before Step 1 loads any outcome column.
- Step 1, adoption: metric is the sign_one beat rate with leavers counted as losses, per tune year. Statistic: candidate minus comparator, paired linked-pick cluster bootstrap (1,000 resamples, seed 0). Adopt as the default only if the 95% interval is above zero in 2018 and in 2019 separately.
- Guards, per tune year, a breach in either year blocks adoption: value per budget EUR not behind (interval of the difference not entirely below zero); minutes share not behind (same reading). Also reported, not a guard: left share difference (expected to fall).
- If both point estimates are positive and the guards hold but an interval includes zero: not the default; it ships as a user-set option ("count the chance he leaves the covered leagues") and the tune result is shown beside it.
- No later window (2020 to 2023) is read before the decision.

## The one rerun

All edits that change the backtest's cache key (`backend/data/*.py`, `backend/models/*.py`) land together and the backtest runs once:

1. Change 1 (calibration offset), `fetch.py` reading the gzip with `encoding="utf-8"`, and the tactical family if its own pre-registered test adopts it (`docs/superpowers/specs/2026-11-26-tactical-fit-design.md`; decided first, on its own frame).
2. Tune windows 2018 and 2019: Change 2's Step 0 then Step 1.
3. Holdout 2020 to 2023, once, with the adopted defaults, reported whatever it says: the headline, the Youngest comparison, the fee-paid subset (questions whose real signing has a recorded fee) beside the headline, coverage and calibration before and after Change 1.

## Limits

- `p_left` under-predicts in 2022 and 2023 (ECE 0.157 and 0.192 in the current bundles); Change 2 uses its level, not only its ranking, so a mis-calibrated `p_left` misprices leavers there. The rerun reports `p_left` ECE per year with Change 1 applied.
- Valuing a leaver at zero is conservative and favours players already in big leagues.
- The 2020 and 2021 holdout windows are not strictly out of time for a choice made on tune outcomes (realised up to 29 Sep 2021); 2022 and 2023 are.
