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
- `player_valuations.current_club_id` and `player_valuations.player_club_domestic_competition_id`: the id is often the present-day club back-filled onto old rows (44% of the 2015 pool), and the league is that club's static league
- `clubs.domestic_competition_id` (static, ignores relegation and promotion)
- `players.country_of_citizenship` (scrape-date: a later naturalisation is written back in time). Passthrough for the non-EU registration cap only (`citizenship`, `is_eu` in the pool): never a model feature, never set on a backtest Spec. Only `backend/data/duck.py`, `asof.py` and `eu.py` may name it.

Use instead:
- value at a date: latest `player_valuations` row with `date < as_of`
- club at a date: the latest of `transfers.to_club_id` (`transfer_date < as_of`) and `appearances.player_club_id` (`date < as_of`)
- league of a club in a season: `games.competition_id` with `competition_type = 'domestic_league'` for that club and season
- `transfers`: always filter `transfer_date < as_of` (the table holds dates up to 2030)

Model training and calibration cohorts need outcomes realised before the test `as_of`: with a 24-month horizon, cohort `as_of` must be at least 24 months earlier.

Price on both sides of any comparison is the same proxy: as-of market value times the fee/value ratio fitted on fee-paid transfers before `as_of`. Real fees are reported beside it, never mixed in.

`tests/data/test_leaks.py` checks the DuckDB include-list and greps the source for the columns above; keep it green.
