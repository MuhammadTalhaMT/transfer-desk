# Style similarity and the style test

Sources and licences:
- Transfermarkt data: [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), licence CC0-1.0, pinned snapshot `2026-06-12-c629edba`.
- EA FC ratings: the pinned EA FC legacy player file (FIFA 15 to 23), [jsulz/FIFA23](https://huggingface.co/datasets/jsulz/FIFA23) on Hugging Face. Licence: MIT declared on the compilation only; the ratings are EA's and were scraped from sofifa.com. They are editors' judgements, not measurements.

Generated 2026-11-26 by:

```
OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python scripts/style_test.py
```

That command writes `reports/style.json`, which holds every figure in the test sections below (`attrition`, `result`, `no_controls`, `per_year`, `grid`, `decision`). This page was written from it by hand. The run took about 10 s on a warm cohort cache.

**Decision: `STYLE_THRESHOLD = 0.3`, shipped as a user constraint. The style test finds no evidence that similarity predicts a replacement's playing time.** The similarity coefficient is -0.41 (95% interval -1.31 to +0.50, 302 replacement moves at 133 clubs, 2018 and 2019 pooled). Similarity describes how alike two players' EA profiles are. It is not shown to predict success, and the app says so wherever the filter appears (the Spec's assumptions, the formulation block and the explanation payload).

## What "plays like X" means here

`backend/models/style.py`. For a decision dated `as_of`:

1. **Ratings.** Each player's latest EA FC row dated strictly before `as_of` (`backend/data/ea.py`, `ea_as_of`): 34 attribute ratings (crossing, short passing, tackling, acceleration and so on). Goalkeeping speed is left out: EA rates it for keepers only, so it is missing for 93% of the 1 July 2018 pool. Outfield players use the 29 outfield attributes; keepers use those and the 5 goalkeeping ones.
2. **Standardise within position group.** Each attribute becomes (rating - mean) / sd, mean and sd taken over one population: the as-of pool with 900+ minutes in the 365 days before `as_of`, all positions, matched to EA (3,576 players at 1 July 2022). Groups come from the Transfermarkt sub-position: goalkeeper, centre-back, full-back, central midfield (defensive and central), attacking and wide (attacking midfield, wide midfield, wingers), forward (second striker, centre-forward). So an attribute every midfielder rates highly, such as passing, counts no more than any other.
3. **Remove the player's own level.** Each player's mean over his standardised attributes is subtracted. Without this step a player above his group on everything has a vector dominated by that constant, and two good players look alike whatever their shape. With it, similarity is the correlation of two standardised profiles: the same shape scores near 1 at any overall level. `tests/models/test_style.py` checks this with synthetic players: A and C share a shape 20 rating points apart, B has A's level and the opposite shape; A is closer to C (above 0.9) than to B (below 0). Plain z-scores rank B above C on the same numbers.
4. **Cosine** against the reference player's vector. A keeper is never compared with an outfield player (NaN), and the app refuses a keeper reference for outfield slots, or the reverse. A candidate with no EA row has no vector and cannot pass the filter. Across outfield groups the number is defined but means less: each profile is relative to its own group, so a full-back compared with a forward reference reads as "stands out from full-backs the way he stands out from forwards", not "has his ratings".

The same population is used in the test below and when serving, so the threshold means the same thing in both.

Example (pinned snapshot, as of 1 July 2022; Jordi Alba's ratings from the EA edition dated 2021-09-23): among the 277 other left-backs in the 900+ pool, the closest are Juan Bernat (0.81), Renan Lodi (0.72), Caio Henrique, Angeliño and Gerardo Arteaga (0.69 each). 45 of the 277 (16%) are at or above 0.3. These figures come from `similarity_to` run on that date; they are an illustration, not part of the threshold choice.

## The style test

Question: when a club replaces a departed starter, does the newcomer's similarity to the player he replaces predict that the newcomer plays 900+ league minutes for his new club in his first season, once EA overall and market value are held fixed?

Definitions, fixed in `scripts/style_test.py` before the first run. Years: 2018 and 2019 only (`TUNE_YEARS`), `as_of` = 1 July of the year.
- **Starter.** At club C and Transfermarkt sub-position P, the player with the most league minutes for C in the season before (domestic-league games of season Y-1), at least 900 of them; ties to the lower player id. Sub-position is the `players` column the candidate pool uses, assumed stable over a career.
- **Departed.** That starter has a summer-mover row for season Y out of C (`backend/data/movers.py`, `summer_movers`), or a `transfers` row dated 1 June to 30 September Y from C to another club.
- **Newcomer.** A summer-mover row for season Y into C, for a player in the open cohort at `as_of` (`build_cohort`: the as-of pool with 900+ minutes in the year before, the backtest pool) whose label club is C and whose label is known.
- **Outcome.** The cohort's `y_fit`: 900+ league minutes for C in season Y, counted from 1 July Y to 31 August Y+1.
- **Replacement move.** A newcomer into C at sub-position P where C's starter at P departed. One pair per move.
- **Model.** Unpenalised logistic regression of the outcome on similarity, the newcomer's EA overall and the log of his as-of market value, with a 2019 indicator. Interval: club-clustered bootstrap on the destination club (1,000 resamples, seed 0, refit on each), 95% percentile interval. This is the repo's rung 3 resampling (`scripts/feature_selection.py`, `cluster_resamples`).

### Sample

| Step | 2018 | 2019 |
|---|---:|---:|
| Summer movers (all) | 1,640 | 1,793 |
| In the 900+ cohort at 1 July | 792 | 759 |
| Labelled at the destination club | 792 | 758 |
| Departed starters at any club (context) | 517 | 470 |
| Replacement moves | 177 | 153 |
| Both players have an EA vector (modelled) | 161 | 141 |

Pinned snapshot `2026-06-12-c629edba`, EA editions dated before 1 July of each year. Of the 302 modelled moves, 72.5% reached 900 minutes. Similarity between newcomer and departed starter: median 0.10, 10th percentile -0.32, 90th percentile 0.50.

### Result

| Fit | Moves | Clubs | Similarity coefficient (log-odds per 1.0) | 95% interval | Odds ratio per +0.1 |
|---|---:|---:|---:|---|---:|
| **Pooled, with controls (the test)** | 302 | 133 | **-0.41** | **-1.31 to +0.50** | 0.96 |
| Pooled, no controls | 302 | 133 | -0.29 | -1.17 to +0.61 | 0.97 |
| 2018 only, with controls | 161 | 91 | -0.42 | -1.75 to +0.69 | 0.96 |
| 2019 only, with controls | 141 | 86 | -0.40 | -1.74 to +0.85 | 0.96 |
| Robustness: plain within-group z-scores, level not removed, with controls | 302 | 133 | -0.09 | -0.89 to +0.73 | 0.99 |

Source: `reports/style.json`, pinned snapshot `2026-06-12-c629edba`, as-of dates 1 July 2018 and 1 July 2019.

The robustness row refits the test on the plain measure (step 3 skipped); it is information only and did not feed the threshold. Every interval includes zero, and the point estimates lean slightly negative. A newcomer who resembles the man he replaces is not shown to be more likely to hold a place. With 302 moves the test can only rule out large effects: an odds ratio per +0.1 of similarity outside roughly 0.88 to 1.05.

### Threshold grid

"At or above" and "below" split the 302 modelled replacement moves by their similarity. "Kept" is how much of a reference player's same-position population the filter keeps: for each of the 263 departed starters used as a reference, the share (and count) of the 900+ pool at his sub-position at or above the value, median over references (median position size 370).

| Threshold | Moves at or above | 900+ rate at or above | Moves below | 900+ rate below | Median share kept | Median players kept |
|---:|---:|---:|---:|---:|---:|---:|
| 0.0 | 187 | 72.2% | 115 | 73.0% | 51.1% | 201 |
| 0.1 | 150 | 73.3% | 152 | 71.7% | 39.3% | 145 |
| 0.2 | 110 | 72.7% | 192 | 72.4% | 28.0% | 102 |
| **0.3** | **85** | **72.9%** | **217** | **72.4%** | **17.4%** | **65** |
| 0.4 | 54 | 70.4% | 248 | 73.0% | 9.4% | 37 |
| 0.5 | 31 | 58.1% | 271 | 74.2% | 3.9% | 14 |
| 0.6 | 13 | 53.8% | 289 | 73.4% | 1.0% | 4 |
| 0.7 | 4 | 50.0% | 298 | 72.8% | 0.0% | 0 |

Source: `reports/style.json` (`grid`), as-of dates 1 July 2018 and 2019. Rates above 0.4 rest on few moves and are not evidence either way.

### How the threshold was chosen

The rule was set before the run:
- if the coefficient's interval lay above zero, take the grid value with the largest gap in 900+ rate (at or above minus below), among values with at least 30 moves on each side;
- otherwise similarity is a description only, and the threshold is the highest grid value at which the median reference still keeps at least 10% of his position: "closer than nine in ten players at his position", loose enough that budget and age limits usually leave a choice.

The interval includes zero, so the second branch applies: 0.3 keeps 17.4% of the median reference's position, 0.4 keeps 9.4%. `STYLE_THRESHOLD = 0.3`. No year after 2019 was read to choose it.

## How the app uses it

- The parse writes the named player into `similar_to_name` ("plays like Jordi Alba" gives "Jordi Alba"). The validator resolves the name to a Transfermarkt player with a valuation or appearance before the decision date (`similar_to`) only when exactly one player matches it. When several match, it always asks which one, and nothing is dropped from the options: they are ordered by the requested position group, then by as-of market value, highest first, and up to 5 are listed with the highest-valued match always among them ("Busquets" at 12 June 2026 lists Sergio Busquets, who has no valuation in the year before, ahead of Uri Busquets). Players with the same name are told apart by the birth date the question shows. Once resolved, `similar_to_name` holds the player's full name, so the chip, the payload and the formulation name the player actually used. It refuses the request (`unsupported`, offering the minutes proxy) when the name matches nobody, when that player has no EA row dated before the decision date, or when a goalkeeper reference meets any outfield slot (or the reverse). Style described only in words ("good at pressing") is still refused.
- The pool leaves the reference player out, a logged `style_similarity` tool adds each candidate's similarity with its EA citations, and the MILP keeps only candidates at or above 0.3 (a filter named `style`, relaxed by name when it makes the problem infeasible).
- The answer says what the filter left out: the result card and the explanation's input carry the EA date read and the number of candidates at the asked positions and ages with no comparable EA FC profile (no row, an ambiguous match, or a row missing more than half its attributes): "Style match uses EA FC ratings dated 2021-09-23; 25 of 302 candidates at these positions and ages have no comparable EA FC profile and were left out" (the Jordi Alba left-back ask at 1 July 2022, pinned snapshot).

## Limits and open questions

- **Not a predictor.** The test asks one narrow question (first-season minutes of a like-for-like replacement). Similarity might matter for something it does not measure (value growth, team results); that is untested.
- **EA coverage.** At 1 July 2022, 88% (Serie A) to 97% (Premier League) of the as-of pool in the big-five leagues matches an EA row, 59% in Russia and 22% in Ukraine (pinned snapshot, `ea_as_of`, all players valued in the year before, any minutes). Unmatched players can never pass the filter, and a request naming one of them is refused. The last EA edition is dated 2022-09-26, so a decision after it compares players on ratings that age with every month.
- **Coverage falls after the last edition, most for young players.** Share of the as-of pool (900+ minutes in the 365 days before, all positions) with an EA row before the date: 92.4% at 1 July 2022, 88.9% (2023), 83.5% (2024), 75.7% (2025) and 68.3% at 12 June 2026, the default decision date. At 12 June 2026 by age in years (as of that date), the share with no EA row is:

  | Age | Players | No EA row |
  |---|---:|---:|
  | Under 21 | 217 | 99.1% |
  | 21 to 23 | 853 | 59.1% |
  | 24 to 27 | 1,461 | 27.0% |
  | 28 and over | 1,581 | 11.9% |

  Source: pinned snapshot `2026-06-12-c629edba` (Transfermarkt, CC0-1.0) and the EA FC file (jsulz/FIFA23, MIT on the compilation, ratings are EA's), `candidate_pool` and `ea_as_of` on each date. So at the default date a "plays like X" ask is in practice "plays like X among players EA rated by September 2022", and almost no one under 21 can pass. The filter is kept (a player with no ratings cannot be compared) and every answer states the count it left out.
- **Retired references.** A reference who has retired is compared on his last playing rating ("Andrea Pirlo" at 1 July 2022 uses a row from before his 2017 retirement). The Spec's assumption names the edition date, so this is stated, not hidden.
- **Positions.** Sub-positions are Transfermarkt's present-day values carried back in time; a player retrained from winger to full-back is grouped by his later position.
- **Departures missed.** A starter who left for a league outside the snapshot with no transfer row, or retired, is not counted as departed, so some replacement moves are missing.
- **Small sample.** 302 moves over two summers. The test could be rerun on 2020 and 2021 as a confirmation, without changing the threshold.
- **Level removed by design.** Two players with the same shape at very different levels score as alike; quality is left to the value model and to EA overall, which the test controls for.
