---
paths:
  - "backend/data/**"
  - "backend/models/**"
  - "backend/backtest/**"
  - "backend/solver/**"
---

# As-of discipline

Every function that reads football data takes an `as_of` date and returns only what was knowable before it.

Never read these as historical features (they are present-day snapshots):
- `players.market_value_in_eur`, `players.highest_market_value_in_eur`
- `players.current_club_id`, `players.contract_expiration_date`
- `appearances.player_current_club_id`

Use instead:
- value at a date: latest `player_valuations` row with `date < as_of`
- club and league at a date: `player_valuations.current_club_id` / `player_club_domestic_competition_id`, or `appearances.player_club_id`
- `transfers`: always filter `transfer_date < as_of` (the table holds dates up to 2030)

Model training and calibration cohorts need outcomes realised before the test `as_of`: with a 24-month horizon, cohort `as_of` must be at least 24 months earlier.

Price on both sides of any comparison is the same proxy: as-of market value times the fee/value ratio fitted on fee-paid transfers before `as_of`. Real fees are reported beside it, never mixed in.

`tests/data/test_leaks.py` greps for the snapshot columns above; keep it green.
