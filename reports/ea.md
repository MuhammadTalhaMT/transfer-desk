# EA FC as-of join and the EA value-model variant (rung 5)

Sources and licences:
- Transfermarkt data: [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), licence CC0-1.0, pinned snapshot `2026-06-12-c629edba` (database `data/2026-06-12-c629edba-s3.duckdb`).
- EA FC ratings: the pinned EA FC legacy player file (FIFA 15 to 23), [jsulz/FIFA23](https://huggingface.co/datasets/jsulz/FIFA23) on Hugging Face. Licence: MIT declared on the compilation only; the ratings are EA's and were scraped from sofifa.com.

Generated 2026-11-26 by:

```
OMP_NUM_THREADS=4 env -u ANTHROPIC_API_KEY uv run python scripts/ea_value_variant.py
```

That command writes `reports/ea.json`, which holds every figure below (`match_rates`, `sizes`, `results`, `decision`). This page was written from it by hand. The run took 199.7 s.

**Decision: EA overall, potential and headroom are tested, not adopted into the value model.** The under-22 change is +0.008 in 2018 and +0.039 in 2019, positive in both years on the point estimates, but both intervals include zero. Nothing from EA is wired into any model by this change.

## The join

`backend/data/ea.py`, `ea_as_of(con, player_ids, as_of)`:
- reads, for every EA player id, only his latest row with `fifa_update_date < as_of` (strictly before);
- takes as candidates the EA rows with his exact date of birth that share at least one name token with him (accents folded, tokens of 3+ letters, particles such as "van" and "dos" dropped), and scores each pair by the number of shared tokens;
- accepts a pair only when its score is strictly the highest on both sides: above his score with every other candidate EA id, and above every other Transfermarkt player's score with that EA id, counted over the players known on as_of (a valuation or appearance before it);
- sets every EA column to NaN when the top is tied on either side (`ea_match` = ambiguous). A player not known on as_of never takes an EA id that a known player is a candidate for. The reference set is fixed, so a player's row does not depend on who else is requested.

## Match rate per as_of

Pool: the backtest pool, `build_cohort(con, as_of)` (as-of pool with 900+ previous minutes). Valued under-22s: the rows the rank metric scores (under 22 at as_of, valued 24 months on). "Older edition" is the share of matched pool rows read from an edition before the latest one dated before as_of (the player was missing from the latest edition, so he keeps his last earlier row).

| as_of | Latest edition before as_of (update) | Pool | Matched | Ambiguous | No match | Matched, older edition | Valued under-22s | Matched | Ambiguous |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2016-07-01 | FIFA 16 (2015-09-21) | 4,010 | 86.1% | 0.2% | 13.7% | 3.7% | 321 | 84.4% | 0.6% |
| 2017-07-01 | FIFA 17 (2016-09-20) | 4,057 | 87.0% | 0.1% | 12.8% | 2.3% | 344 | 82.6% | 0.3% |
| 2018-07-01 | FIFA 18 (2017-09-18) | 3,987 | 90.2% | 0.2% | 9.6% | 2.9% | 333 | 85.9% | 0.3% |
| 2019-07-01 | FIFA 19 (2018-08-21) | 4,006 | 90.5% | 0.2% | 9.3% | 8.5% | 315 | 87.3% | 0.0% |
| 2020-07-01 | FIFA 20 (2019-09-19) | 3,636 | 91.0% | 0.2% | 8.8% | 7.2% | 287 | 87.1% | 0.0% |
| 2021-07-01 | FIFA 21 (2020-09-23) | 4,141 | 91.1% | 0.2% | 8.7% | 8.7% | 370 | 85.4% | 0.3% |
| 2022-07-01 | FIFA 22 (2021-09-23) | 3,872 | 92.4% | 0.2% | 7.5% | 6.8% | 298 | 87.9% | 0.3% |
| 2023-07-01 | FIFA 23 (2022-09-26) | 3,999 | 88.9% | 0.2% | 10.9% | 8.7% | 311 | 78.5% | 0.3% |

Ambiguous share of the pool: 0.1% to 0.2% per as_of (6 to 9 players; 8 of 4,141 at 2021-07-01). An earlier version of the join refused every player with two candidates, which left 1.8% to 2.5% of the pool ambiguous (95 players at 2021-07-01; earlier run of this script, same snapshot, same day). A hand check of the join read all 166 players the best-overlap rule gains at 2018-07-01 and 2021-07-01 (79 and 87) and found each matched to the right row. They include players with an unrelated EA namesake born the same day who shares only a first name, often on a row from an older edition (Ivan Rakitic, David Luiz, Nicolas Otamendi), and twins (Lars and Sven Bender). A test pins Rakitic and the Bender twins to their own rows. What stays ambiguous is a real tie, for example a player whose two candidates share the same number of tokens with him. Why players go unmatched was not measured here; an earlier research check found EA nearly absent for Greece, Ukraine and, from FIFA 19, Russia.

The pool match rates are 1.9 to 7.8 points above the research go/no-go check's (an unpublished research note; same pools, s2 database). Likely reasons: a player missing from the latest edition keeps his last earlier row here, where the check read one edition per cohort; and here an EA id is refused only on a tie, where the check also dropped every EA row claimed by two players. The gap is largest in the years with the most older-edition rows (2019 on), which fits, but it was not decomposed.

## Value-model variant (rung 5)

Same harness as `scripts/feature_selection.py` (imported, not copied): training cohorts 1 July 2013 to 1 July T-3, the real `QuantileValueModel`, under-22 Spearman of predicted q50 growth against realised 24-month log growth on the test cohort's valued under-22s, paired club-clustered bootstrap (1,000 resamples, seed 0, no refit). The variant adds `ea_overall`, `ea_potential` and `ea_headroom`, each training cohort joined as of its own as_of. Base under-22 Spearman reproduces `reports/features.json` exactly (0.273 and 0.158).

| Test as_of | Under-22s (with EA) | Training rows (with EA) | Under-22 training rows with EA | Base | Base + EA | Change [95% interval] |
|---|---:|---:|---:|---:|---:|---|
| 2018-07-01 | 333 (286) | 9,543 (2,803) | 258 | 0.273 | 0.280 | +0.008 [-0.034, +0.054] |
| 2019-07-01 | 315 (275) | 13,070 (5,861) | 529 | 0.158 | 0.197 | +0.039 [-0.018, +0.094] |

All ages: +0.001 [-0.006, +0.007] in 2018 and +0.006 [-0.001, +0.012] in 2019 (n 3,573 and 3,541).

Rule, set before the run: adopt only if the change is above zero in both years with both intervals above zero. Both point estimates are positive, but neither interval is above zero, so it fails. Call: **tested, not adopted**. The 2019 change moved from -0.003 to +0.039 when the join's ambiguity rule changed, which added 10 under-22 training rows with EA and 5 scored under-22s: the variant is sensitive to a few rows at this sample size, which is what the intervals say. This agrees with the research check, which found +0.011 [-0.010, +0.033] on average over 2018 to 2023.

Limits:
- In 2018 and 2019 the model learns the EA effect from 258 and 529 under-22 training rows with EA, because EA starts with the 2015 cohort. A gain of about +0.02 would not show up with intervals of about plus or minus 0.05.
- A single shared token can still give a wrong match when the right EA row carries a wrong birth date. Known case: at 2021-07-01 Germán Sánchez (Transfermarkt 95963, defender, born 1986-12-12) is matched to Pedro Antonio Sánchez Moñino (sofifa 190542, a winger, last row 2019-09-19) on "sanchez". EA dated Germán Sánchez Barahona 1986-10-31 until FIFA 22 and corrected it only in FIFA 23 (2022-09-26). A hand audit of every single-token match on an older-edition row (33 at 2021-07-01, 13 at 2018-07-01; not in `ea.json`), found only this one; single-token matches on current-edition rows (about 320 per as_of) were not audited.
- Contract years, wage, release clause (present from FIFA 18 on), positions and attributes were not tested in the value model. They are for the fee model, style and the profile.

## Open questions

- Whether rows from an older edition (up to 8.8% of matched pool rows) should carry their age as a flag wherever EA is shown.
