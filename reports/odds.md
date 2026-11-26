# Odds-implied team strength (rung 4 candidate)

Sources: football-data.co.uk results and closing 1X2 odds (the `odds` table, 13 leagues, seasons 2012/13 to 2025/26, https://www.football-data.co.uk/data.php; licence note: site terms, for private individuals only, a product would need a licensed odds feed) and the pinned Transfermarkt snapshot `2026-06-12-c629edba` (games, clubs, cohorts). Test windows 1 July 2018 and 1 July 2019 (TUNE_YEARS); training cohorts 1 July 2013 to 1 July 2015 (2018) and to 1 July 2016 (2019). Generated 2026-11-26 by:

```
OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python -m scripts.odds_selection
```

That command writes `reports/odds.json`, which holds every figure below (`results`, `pairs`, `sizes`, `decision`). This page was written from that file by hand. The run took 228.1 s with warm cohort caches.

**Decision: odds_rel is not added to rung 4's features.** It does not beat Elo alone on TUNE_YEARS. Against `elo_rel` it is better on point estimates in both years, but both intervals include zero. Against the within-league Elo (`elo_lg`) it is worse in 2018 and level in 2019.

## The rating

`backend/data/odds.py`, `odds_strength(con, as_of) -> club_id, implied_rating`.

- **Window**: matches dated in [as_of - 365 days, as_of). Closing odds are known at kick-off, so `date < as_of` is the whole as-of rule.
- **Prices**: one complete home/draw/away triple per match, first present wins: Pinnacle closing (`ps_close_*`), then market-average closing (`avg_close_*`), then market-average pre-closing (`avg_*`, labelled `avg_pre`). A leg of 1.0 or less, or a missing leg, skips that source.
- **Price mix in the windows used**: Pinnacle closing 98.7% to 99.97% of matches; market-average closing 0% to 0.13%; pre-closing 0.03% to 0.73%; no usable price 0% to 0.61% (the 1 July 2015 window). See `sizes.*.odds_sources_*` in the JSON.
- **De-vig**: proportional, p_k = (1/o_k) / sum of 1/o over home, draw and away.
- **Model**: Davidson's draw-aware Bradley-Terry, the outcome model `elo.py` already scores matches with. Under it, log(P(home) / P(away)) = r_home + h - r_away, whatever the draw parameter is.
- **Fit**: least squares of that log ratio, one equation per match, per league. One home advantage per league; ratings sum to zero over the league's rated clubs. It is closed form and deterministic.
- **Effect of the de-vig on the fit**: proportional de-vig leaves the home/away ratio unchanged, so it does not move the ratings.
- **Scale**: Elo points (r x 400 / ln 10). A gap of d points gives the same home/away odds ratio as `elo.py` with that gap.
- **Fitted home advantage**: 51 (Scotland) to 113 (Greece) Elo points in the 1 July 2018 and 2019 windows.
- **Within-league only**: the table holds domestic league matches, so clubs of different leagues never meet in it and nothing links one league's scale to another's. `implied_rating` is relative to the league mean (the rated clubs, equally weighted). Putting leagues on one scale would need another source, such as Elo's European games, and the rating would no longer come from odds alone. That was not done.
- **Coverage**: a club needs 10 priced matches in the window to be rated. A club promoted on 1 July has none and is absent. Ukraine is not in the odds table. On test rows, odds_rel covers 93.8% (2018) and 93.7% (2019), against 98.8% and 98.9% for elo_rel. The missing test rows are Ukrainian (143 and 134) or have no as-of league (79 and 88): the as-of club played no covered domestic league game in the 365 days before as_of, so it has no top-flight odds either; one row each year also has no as-of club. elo_lg misses those same no-league rows; elo_rel rates such clubs through their other games. Under-22 coverage is 91.9% and 92.4%.
- **Agreement with Elo**: within-league Spearman between `implied_rating` and Elo minus league mean is 0.55 (Turkey) to 0.99 (Scotland) at 1 July 2018, and 0.66 to 0.99 at 1 July 2019. Twelve of thirteen leagues are 0.74 or higher in both years. The odds spread is wider: per-league standard deviation 91 to 172 points, against 78 to 148 for Elo.

## Club-name map

`data/pinned/football_data_club_map.csv` maps a football-data.co.uk team name to a Transfermarkt club_id, per league and run of seasons. It has 418 rows, 417 names and 412 clubs. `build_club_map(con)` builds it from `games` (`python -m backend.data.odds` rewrites it), and a test checks that the committed file equals a rebuild.

- **Votes**: each odds row is matched to the snapshot's games of the same league with the same score, dated within a day. Only rows with exactly one such game vote. Each (league, name, season) takes its majority club. Every mapped row has a share of at least 0.9 and at least 10 votes.
- **Seasons without a vote**: these are a lower-tier side's relegation play-off rows, which Transfermarkt files apart. They take the nearest voted season of the same name, earlier first. This identifies a name only; no result reaches a rating through it.
- **Name splits**: Belenenses is CF Os Belenenses (68608) for 2013 to 2017 and B SAD (2457) from 2018.
- **Renames**: these map to one club, e.g. Mouscron-Peruwelz and Mouscron, OFI and OFI Crete, T. Moscow and Torpedo Moscow.
- **Unmapped**: three names have no Transfermarkt club, all Russian second-tier sides seen only in relegation play-offs: Spartak Nalchik 2012, Volgar-Astrakhan 2015, Rodina Moscow 2022 (six matches). A test checks that none of their odds rows matches any snapshot game of that league. Each keeps its own key and is never returned. With two play-off matches each, all three fall under the 10-match minimum, so in practice their matches are dropped before the fit.
- **Coverage tests**: every odds team-season resolves to one map row; every club with domestic league games in a league-season the odds table holds is mapped; no two names share a club in a league-season.

## Comparison on the value model

The method is that of `scripts/feature_selection.py`, imported rather than copied: training cohorts, `with_extras`, `fit_predict`, the real `QuantileValueModel`, and Spearman rank skill on test-cohort under-22s. The paired, club-clustered bootstrap uses B = 1000 and seed 0; the cluster is the as-of club. Every column is read at each cohort's own as_of for the player's as-of club.

Arms add columns to the base features:
- `elo_rel` (the existing rung 4 column): Elo minus one mean over every covered-league club, so it keeps the league's level;
- `elo_lg`: Elo minus its own league's mean (`league_elo`, league from the cohort's `league_id`), the like-for-like comparator for odds_rel;
- `odds_rel`: `implied_rating`.

Wiring check: base under-22 rank skill is 0.273 (2018, 333 players) and 0.158 (2019, 315). The elo_rel row is -0.029 [-0.079, +0.020] and +0.012 [-0.036, +0.059]. Both match `reports/features.md` exactly.

Under-22 rank skill (Spearman of predicted q50 growth against realised 24-month log growth):

| Arm | 2018 | 2019 |
|---|---:|---:|
| base | 0.273 | 0.158 |
| base + elo_rel | 0.244 | 0.171 |
| base + elo_lg | 0.282 | 0.199 |
| base + odds_rel | 0.258 | 0.205 |
| base + elo_rel + odds_rel | 0.286 | 0.186 |
| base + elo_lg + odds_rel | 0.267 | 0.215 |

Paired changes on the same under-22 rows, with 95% club-clustered intervals:

| Change | 2018 | 2019 | Better in both years, interval above zero |
|---|---:|---:|---|
| (b) odds_rel minus (a) elo_rel: **the rule** | +0.014 [-0.044, +0.075] | +0.035 [-0.019, +0.087] | no (point estimates only) |
| odds_rel minus elo_lg (like for like) | -0.024 [-0.085, +0.037] | +0.007 [-0.043, +0.057] | no |
| (c) elo_rel + odds_rel minus (a) elo_rel | +0.042 [-0.012, +0.098] | +0.016 [-0.028, +0.063] | no (point estimates only) |
| elo_lg + odds_rel minus elo_lg | -0.014 [-0.055, +0.031] | +0.016 [-0.022, +0.055] | no |
| elo_rel minus base | -0.029 [-0.079, +0.020] | +0.012 [-0.036, +0.059] | no |
| elo_lg minus base | +0.009 [-0.051, +0.067] | +0.040 [-0.008, +0.093] | no (point estimates only) |
| odds_rel minus base | -0.015 [-0.069, +0.035] | +0.047 [-0.008, +0.106] | no |
| elo_rel + odds_rel minus base | +0.013 [-0.048, +0.076] | +0.028 [-0.032, +0.086] | no |
| elo_lg + odds_rel minus base | -0.005 [-0.069, +0.062] | +0.057 [+0.005, +0.109] | no |

All ages (3,573 and 3,541 rows), for information:
- odds_rel minus elo_rel: +0.005 [-0.004, +0.013] in 2018 and +0.023 [+0.012, +0.034] in 2019;
- odds_rel minus elo_lg: -0.000 [-0.008, +0.007] and +0.002 [-0.006, +0.010];
- elo_lg minus base: +0.003 [-0.005, +0.011] and +0.009 [+0.001, +0.017].

## Reading

- **Rule outcome**: odds_rel beats elo_rel on point estimates in both years, but both under-22 intervals cross zero, so it fails the rule. Adding odds_rel to elo_rel, arm (c), is also positive on point estimates in both years, with intervals crossing zero.
- **Where the gain comes from**: most of the edge over elo_rel comes from centring on the league, not from the odds. Elo centred the same way (elo_lg) does as well as odds_rel in 2019 (+0.007 between them) and better in 2018 (-0.024 for odds). On all ages the two are level in both years (within 0.002).
- **What the odds add**: odds and Elo rank clubs within a league much alike (Spearman 0.74 to 0.99 in most leagues). On this data, the market's view of club strength adds nothing measurable to the in-house Elo once both are centred on the league.
- **Coverage**: odds_rel has the lower coverage, 93.8% (2018) and 93.7% (2019) of test rows against 97.8% and 97.5% for elo_lg. Ukraine has no odds, and clubs without a covered top-flight season in the past year have no top-flight odds.
- **Side finding for rung 4**: elo_lg beats elo_rel on point estimates in both years, on under-22s and on all ages (+0.038 and +0.028 under-22, from the table). That pair was not bootstrapped here. A rung 4 that uses Elo may do better with the within-league version beside log_league_strength. That is a separate test, not run here.
- **Power**: single-year under-22 intervals are about ±0.05 to ±0.06. A real difference of 0.01 to 0.02 between the two strength measures would not show up.

## Limits and open questions

- **Map built from all seasons**: the committed map is a name identity built from every season's games, and a season without a vote borrows the nearest voted season's club, which can be a later season. Measured: a map rebuilt only from `odds` and `games` dated before as_of gives identical ratings (`DataFrame.equals`) at all 25 dates checked, 1 July 2013 to 2025 and 15 January 2014 to 2025. A later season borrowed at a January as_of has already started, so the identity is knowable then. `test_club_map_built_before_as_of_gives_the_same_ratings` holds this at 1 July 2018 and 15 January 2019.
- **No recency weighting**: the 365-day window weights a match from last August the same as one from May. A form-weighted fit was not tried.
- **Clubs with few matches**: a club with exactly 10 matches gets a rating as firm-looking as one with 38. The fit has no shrinkage toward the mean.
- **One scale only through another source**: putting leagues on one scale would need Elo's European games or a market for European ties. Both would mix sources, so neither was attempted.
- **Licence**: football-data.co.uk's terms cover private use. A product shipping this feature would need a licensed odds feed. That is moot while the feature is not adopted.
