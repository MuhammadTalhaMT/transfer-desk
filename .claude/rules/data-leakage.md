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
- `players.country_of_citizenship` (scrape-date: a later naturalisation is written back in time). Passthrough for the non-EU registration cap only (`citizenship`, `is_eu`, `citizenship_source` in the pool): never a model feature, never set on a backtest Spec. Only `backend/data/duck.py`, `asof.py`, `eu.py` and `citizenship.py` may name it.
- `wikidata_citizenship` (Wikidata P27 as of the export date, same limit): registration-cap passthrough only. Only `duck.py`, `fetch.py`, `citation.py`, `asof.py`, `eu.py` and `citizenship.py` may name it.
- `data/pinned/wikidata_photos.csv.gz` (Wikidata P18 player photos): display only, read by `backend/data/photos/` and the page view models, shown whatever their date with the date stated against as_of in the credit. Never a model feature, never read by `backend/data`, `backend/models`, `backend/backtest` or `backend/solver` code outside `backend/data/photos/`.

Use instead:
- value at a date: latest `player_valuations` row with `date < as_of`
- club at a date: the latest of `transfers.to_club_id` (`transfer_date < as_of`) and `appearances.player_club_id` (`date < as_of`)
- league of a club in a season: `games.competition_id` with `competition_type = 'domestic_league'` for that club and season
- `transfers`: always filter `transfer_date < as_of` (the table holds dates up to 2030)
- `ea_players`: one row per player per edition (FIFA 15 to 23; the last update is dated 2022-09-26), each dated by its edition's `fifa_update_date`. Every column, including contract (`club_contract_valid_until_year`), `wage_eur`, `release_clause_eur`, club (`club_name`, `club_team_id`) and EA value (`value_eur`), is as EA recorded it on that date, so they are dated by edition, not present-day. Read only rows with `fifa_update_date < as_of` (the latest such row per player). Any code reading `ea_players` must also name `fifa_update_date` (`fetch.py` and `citation.py` only name the table). `sofifa_id` is EA's id, not a Transfermarkt id.
- `injuries`: rows with `from_date < as_of`; for an injury still open on `as_of` (`end_date` on or after `as_of`, or null: a null end counts as open), clip `end_date` and `days_missed` at `as_of` and treat `games_missed` as unknown. Limit: Transfermarkt injury rows can be entered after the fact and carry no entry date, so this filter assumes a row was knowable on its `from_date`; an injury recorded later can still leak into an earlier `as_of`.
- `odds`: rows with `date < as_of` (closing odds are known at kick-off, results after the match).
- `games` formation and manager columns (`home_club_formation`, `away_club_formation`, `home_club_manager_name`, `away_club_manager_name`; raw `games.csv.gz`, not in the DuckDB build, read only by `backend/data/tactics/`): rows with `date < as_of`. A club's system and the manager of its season come from its last completed season: a league-season is completed only when its last domestic-league game is dated before `as_of`, decided on dates (calendar-year leagues: Transfermarkt labels MLS season 2024 by the year before the one it is played in). After the snapshot's last game (serving), a league's latest season counts as completed only when the league's next season is in the data, or every club played the same whole number of rounds, or its clubs played at least 80% as many games as in the previous season (so an in-progress calendar-year season is not used). The manager at `as_of` is the one named in the club's latest league game before `as_of`; a summer change shows only after its first league game.
- `game_lineups` (raw `game_lineups.csv.gz`, not in the DuckDB build, read only by `backend/data/tactics/`): starting line-ups with `date < as_of`, counted only in completed league-seasons (each competition's two latest completed seasons, and of those the player's own two latest).
- API-Football `/players` cache (`data/raw-ext/api-football/players/`, gitignored, fetched with the user's key, read only by `backend/data/tactics/`): season totals with no dates inside a season, so an API league-season is usable only after its season is over, which the Transfermarkt games alone do not show: play-off and split rounds (BE1, DK1, SC1, NL1, GR1 and others) are not in the snapshot while API totals include them. Its ready date is the later of the tied Transfermarkt league-season's last game and the season-end floor: 30 June of the year after the season starts for a season played across two years (August to May), 31 December of its year for a calendar-year season (first and last Transfermarkt game in the same year); with no Transfermarkt games for it, 30 June after its year. Used only when the ready date is before `as_of`, and a player-season only when every league-season it comes from is usable. Limit: a season with no Transfermarkt games that ran past 30 June of its second year (2019/20 in leagues the snapshot does not cover then) would leak into a 1 July 2020 `as_of`; check before any 2020 window is read. At an `as_of`, only the usable league-seasons' pages are read and matched to Transfermarkt ids, so later pages never change earlier features; standardisation uses only profiles usable at `as_of`. Only complete league-seasons on disk (all pages) are read. Names and dates of birth are used to join players to Transfermarkt ids and are never features.

Model training and calibration cohorts need outcomes realised before the test `as_of`: the calibration cohort's whole growth window (to `as_of + horizon + 91` days) must end before the test `as_of`, so it sits 3 years earlier at the 24-month horizon (`score.calibration_offset_years`).

Price on both sides is the fee model's prediction at `as_of`. The agent's pick, the baselines and the real signing are all priced as as-of market value times the fee/value ratio from `backend/data/fee_model.py`, fitted on fee-paid transfers dated before `as_of`, through `backend/data/price.py` (`ratio_for` in `candidate_pool` and `proxy_price`, `model_ratio` for the backtest's per-buyer table). In a backtest question all of them are priced for the same buyer, the question's buying club (`buyer_club_id`), and the budget is the real signing's price for that buyer. Its features are read as of the transfer date (training) or `as_of` (pricing): club strength and league come from `asof.club_strength_as_of`, never from a present-day column. `price.PRICE_MODEL` selects "fee_model" or the older flat median ratio; whichever it is, both sides use the same one. Real fees are reported beside it, never mixed in.

`tests/data/test_leaks.py` checks the DuckDB include-list and greps the source for the columns above; keep it green.
