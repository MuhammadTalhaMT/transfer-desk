# Tactical fit: design and pre-registered test

Date: 26 Nov 2026. Written before any tactical feature is computed or any outcome is read with it.

## Why

`p_fit` (P(900+ league minutes at the buying club next season)) is calibrated overall (ECE 0.033 and 0.020 by year group) but is not shown to beat a constant forecast on movers: log loss 0.6317 and 0.6099 against 0.6358 and 0.6131 in 2018 and 2019, both intervals including zero (`reports/features.md`, Fit model). The fit model knows nothing about how the buying club plays or how the player has been used. Two sources the app does not read yet describe exactly that:

- Transfermarkt `games.csv` (same pinned snapshot): the starting formation and manager of each league game (formation filled on about 99% of domestic-league games from 2014), and `game_lineups.csv`: each player's listed position in each game, starter or substitute.
- API-Football `/players` season statistics (Pro plan, fetched once and cached): per player, club, league and season: minutes, position, passes (total, key, accuracy), tackles, interceptions, duels (total, won), dribbles (attempts, success), rating. Player-stat coverage starts in 2014 to 2016 for 23 of the 31 snapshot leagues and in 2019 to 2023 for the other 8 (BE1, C1, DK1, GR1, KR1, PL1, RO1, RSK1, SC1, SER1, TS1, UKR1). A sample of six league-seasons (2015 and 2018) gave 90% to 100% of 900-minute players with passes, duels, tackles and dribbles filled, except Greece 2018 (0%) and pass accuracy in LaLiga (34% to 53%).

## What "tactical fit" means here

The overlap between how the buying club plays and how the player has been used and plays, measured only from data dated before `as_of`. Four parts:

1. **System familiarity.** The buyer's system is its formation family in its domestic-league games of the last completed season: defensive line (3, 4 or 5 at the back) and number of central strikers (1 or 2), from the formation string. Familiarity is the share of the player's league starts in his last two completed seasons that came in the buyer's main family.
2. **Role familiarity.** The share of the player's starts at his position in a formation with the buyer's defensive-line type, with the role read from the lineup position and the formation (a Transfermarkt "Left Midfield" start in a back three or five is a left wing-back; a "Left-Back" start in a back four is a full-back). The mapping is one explicit table in code.
3. **Manager continuity.** Whether the buyer's manager at `as_of` (latest league game before it) is the manager of most of its last completed season's games. When he is new, his main formation family at his previous club (his games before `as_of`) is reported beside the club's.
4. **Style match.** Player profile: per-90 API-Football rates (passes, key passes, tackles, interceptions, duels, duels won share, dribble attempts, dribble success share) in his last completed season with 900+ minutes, standardised within position group and season, with the player's own mean removed (as `backend/models/style.py` does for EA ratings). Role template: the minutes-weighted mean profile of the players who started at that position for the buyer in its last completed season; when fewer than 900 minutes exist, the league template for that position and formation family. Style match is the cosine of profile and template. Team style: the buyer's team passes per 90 relative to its league that season, beside the player's pass rate relative to his position.

A missing part is missing (NaN), never imputed as a fit or a misfit.

## As-of rules

- A season is "completed" for `as_of` only if its last domestic-league game (from `games.csv`) is dated before `as_of`. This covers calendar-year leagues (MLS, Brazil, Japan, Korea, Scandinavia), whose season Y ends in December Y.
- API-Football season totals are used only for completed seasons: they cannot be split by date inside a season.
- Formations, managers and lineups: rows with `date < as_of`.
- API-Football players are joined to Transfermarkt `player_id` by date of birth and name tokens, with the club and season breaking ties; the join and its match rate are reported per league-season. Unmatched players have NaN style features.
- `.claude/rules/data-leakage.md` gets entries for `games` formation and manager columns, `game_lineups`, and the API-Football cache, and `tests/data/test_leaks.py` keeps passing.

## Pre-registered test (2018 and 2019 tune windows only)

Same frame as the fit-model checks in `reports/features.md`: label `y_fit`, training cohorts, out-of-time scoring on the test cohort's movers, `CalibratedHGB` from `backend/models/fit.py` left uncalibrated, club-clustered paired bootstrap on the label club (1,000 resamples, seed 0, no refit). For a mover, "the buyer" is his label club.

- Arms: base fit model; base plus the tactical family (all four parts). Information only, not used to decide: base plus parts 1 to 3 (Transfermarkt only) and base plus part 4 (API-Football only); share of movers with each part filled.
- Rule, unchanged from the fit-model checks: the family passes if movers' log loss falls in both 2018 and 2019; it is adopted only if the movers' interval excludes zero (below) in both years.
- Also reported: Brier change, the constant-forecast reference (base and tactical arm against predicting the training movers' rate), and AUC on movers.
- No later window (2020 to 2023) is read before the decision. No feature definition changes after the first read of 2018 or 2019 results; any change made afterwards is reported as post hoc, with both results.

## What ships either way

- **Adopted:** the tactical family joins `FIT_FEATURES`; the full backtest is rerun and reported whatever it says; the panel shows the parts as the reasons behind `p_fit`.
- **Not adopted:** a "Tactical fit" panel on each candidate and on the player page shows the four parts in plain words with their sources and dates (for example "Real Betis started a back four in 34 of 38 league games in 2021/22 under Manuel Pellegrini; he started 28 games at left-back in a back four"), labelled as a description that the test did not show to predict playing time. It does not enter the score.

## Data licence and reproducibility

API-Football raw responses are not committed. They are fetched with the user's own key (`API_FOOTBALL_KEY`) into a gitignored cache. Without a key, parts 1 to 3 (Transfermarkt, in the pinned snapshot) still work and part 4 shows "not fetched". What, if anything, derived from API-Football may be committed is decided after reading its terms, and stated in the README.

## Limits known now

- Formation strings are the listed starting shape, not the shape in play; two 4-3-3 teams can play very differently.
- Season totals carry no pitch locations, pressing or runs.
- API-Football stats start in 2014 to 2016 in most leagues, so the earliest training cohorts have NaN style features.
- Whether a signing plays also depends on price, competition for the place and the manager's choice, which this family does not see.
- 26 Nov 2026 (review I5): role familiarity ignores the buyer's back line for 8 of 14 positions. The role table changes role with the line only for centre-backs, full-backs and wide midfielders; goalkeeper, defensive, central and attacking midfield, both wingers, second striker and centre-forward keep one role whatever the line, so for those players role familiarity measures how consistently he played his position, not fit to the buyer's system. `tac_club_family_share` and `tac_new_manager_same_family` are dropped from every model arm and kept in the description only.

## Addendum, 26 Nov 2026, before the first test run

Written after the features and their coverage were computed (no outcomes read with them) and before `scripts/tactical_test.py` has run on real outcomes. It changes which arm decides.

- **Deciding arm:** base plus parts 1 to 3 (Transfermarkt: system, role, manager) plus the club context family (`rel_club_mv`, `club_ppg`, `club_euro_games` at the label club, as in `scripts/feature_selection.py`). Rule unchanged: movers' log loss falls in both 2018 and 2019, adopted only if the interval is below zero in both years.
- **Why the change:** coverage of part 4 (API-Football style) on the training cohorts is 0% for the 2018 window (cohorts 2013 to 2015) and 42.7% of one cohort for 2019, so the model cannot learn it there; adding it mostly adds variance. A model that needs API-Football inputs also cannot be rebuilt by someone without a paid key. Parts 1 to 3 are filled for 87.4% and 90.2% of 2018 and 2019 movers.
- **Disclosure:** club context was tested on these same 2018 and 2019 movers before (`reports/features.md`, Fit model: -0.0040 [-0.0347, +0.0253] and -0.0329 [-0.0578, -0.0093]); it is included because it was the strongest family there, so this arm is partly chosen on seen tune results. To show what the tactical parts add on their own, the report also gives base plus club context (as before) and the increment of the deciding arm over it, with its interval.
- **Information only, not used to decide:** base plus parts 1 to 3 alone; base plus part 4 alone; base plus all four parts plus club context; base plus `incumbent_minutes_share` (depth chart, also tested before: -0.0001 and -0.0231 within the target club family).
- If adopted, part 4 still ships as the description panel only, never as a model input.
