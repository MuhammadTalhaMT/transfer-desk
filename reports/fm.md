# FM Wonderkids lists and the value model (pre-registered test)

Sources and licences:
- Transfermarkt data: [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), licence CC0-1.0, pinned snapshot `2026-06-12-c629edba`.
- FM Wonderkids lists: FMScout's yearly "Football Manager YYYY Wonderkids" pages (fmscout.com, by the site's editor "Stam"), read only from Wayback Machine captures (web.archive.org) dated before each as_of. Use of these public lists is permitted for this challenge. The recommendation rating R is FMScout's judgement; the potential-ability classes are FMScout's reading of Sports Interactive's FM database. Neither is a measurement.
- Pinned parse: `data/pinned/fm_wonderkids.csv.gz`, 8,595 rows (as_of 2013 to 2023; only 2013 to 2019 are read here), sha256 `92b3be2fe4acec03b6bb6f94fc7fd96b32156814361b6197b5046fa0dc01f967`. Raw captures are cached under `state/fm/` (gitignored).

Generated 2026-11-26 by:

```
env -u ANTHROPIC_API_KEY -u API_FOOTBALL_KEY uv run python scripts/fm_wonderkids_fetch.py
env -u ANTHROPIC_API_KEY -u API_FOOTBALL_KEY OMP_NUM_THREADS=4 uv run python scripts/fm_value_variant.py
```

The second command writes `reports/fm.json`, which holds every figure below (`match_rates`, `sizes`, `results`, `decision`). This page was written from it by hand. The run took 20.4 s (cohorts from the cache).

**Decision: FM Wonderkids listing, rating and potential band are tested, not adopted.** The under-22 change is -0.057 [-0.104, -0.009] in 2018 and -0.033 [-0.075, +0.010] in 2019: negative in both years, and in 2018 the whole interval is below zero. Nothing from FM is wired into any model.

## Pre-registration (written before the run)

Features, fixed before any outcome was read (`scripts/fm_value_variant.py`):
- `fm_listed`: 1 when the player is matched to the edition's list; 0 when he is not listed and is eligible by the list's own age cap (Transfermarkt age on 1 July of the year before the edition at most 20, the cap every page states or shows); NaN when his match is ambiguous, he is not eligible, has no birth date, or the as_of has no list.
- `fm_rating`: FMScout's recommendation rating R of the matched entry, else NaN. FM13 has no rating column, so NaN for the 2013 cohort.
- `fm_pa_band`: the row's potential-ability colour class, mapped through each edition's own legend to 0 (PA -8, fixed below 150, or unmarked), 1 (PA -85, or fixed 150-159 from FM18), 2 (PA -9 or better, or fixed 150+ in FM15 to FM17, 160+ from FM18). NaN in FM13 and FM14 (no classes) and for unlisted players.

Rule, fixed before the run:

> Same metric and bootstrap as reports/ea.md (under-22 Spearman of predicted q50 growth vs realised 24-month log growth on TUNE_YEARS 2018 and 2019, paired club-clustered bootstrap, 1,000 resamples, seed 0). Adopt only if the change is above zero in both years with both 95% intervals above zero. No window 2020-2023 is read. Base Spearman must reproduce reports/features.json (0.273, 0.158) or explain why not.

Decided from the pages and the join before the run (no outcome read): the age reference date, the age tolerance, the PA band mapping, and the candidate rule (a lone shared name token counts only with club agreement). Each is described below with the check that set it.

## As-of rule and the captures read

The live pages are edited after release (the FM20 page reads "Updated on Sep 08, 2020"), so they are never read. For each as_of (1 July), `scripts/fm_wonderkids_fetch.py`:
- lists every status-200 capture of each edition's page from the Wayback CDX API (editions 2012 to 2024; the index holds no 2025 page);
- takes the newest edition with a capture dated strictly before as_of 00:00 UTC, and its latest such capture;
- fetches that capture by its exact timestamp (`/web/<ts>id_/<url>`) and refuses the reply unless the Memento-Datetime header equals the requested timestamp (Wayback redirects a timestamp it does not hold to the nearest capture, which can be after as_of);
- requires the edition named in `<title>` and at least 150 player rows, else falls back to the next older capture.

Every cohort from 2013 has a list: pages exist from FM2012, so FM2013 to FM2016 cover the training cohorts. Requests were sequential, 3 s apart, with a generic User-Agent.

| as_of | Edition | Capture (UTC) | Capture URL |
|---|---|---|---|
| 2013-07-01 | FM2013 | 2013-05-29 11:02:00 | http://web.archive.org/web/20130529110200/http://www.fmscout.com:80/a-football-manager-2013-wonderkids.html? |
| 2014-07-01 | FM2014 | 2014-06-20 18:25:33 | http://web.archive.org/web/20140620182533/http://www.fmscout.com:80/a-football-manager-2014-wonderkids.html |
| 2015-07-01 | FM2015 | 2015-05-26 17:20:17 | http://web.archive.org/web/20150526172017/http://www.fmscout.com:80/a-football-manager-2015-wonderkids.html |
| 2016-07-01 | FM2016 | 2016-06-29 19:53:55 | http://web.archive.org/web/20160629195355/http://www.fmscout.com:80/a-football-manager-2016-wonderkids.html |
| 2017-07-01 | FM2017 | 2017-06-26 21:38:18 | http://web.archive.org/web/20170626213818/http://www.fmscout.com:80/a-football-manager-2017-wonderkids.html |
| 2018-07-01 | FM2018 | 2018-06-27 15:14:29 | http://web.archive.org/web/20180627151429/https://www.fmscout.com/a-football-manager-2018-wonderkids.html |
| 2019-07-01 | FM2019 | 2019-06-02 20:34:23 | http://web.archive.org/web/20190602203423/https://www.fmscout.com/a-football-manager-2019-wonderkids.html |

The URLs are copied from `capture_url` in the pinned file (the 2013 capture's original URL ends in `?`, as the Wayback index records it). The first fetch refused all 32 FM2013 captures because the parser required a rating column, which FM2013 does not have. The parser was fixed and FM2013's latest capture was then accepted; no other capture was refused. The 2020 to 2023 lists were fetched and pinned (FM2020 2020-04-10, FM2021 2021-03-17, FM2022 2022-05-28, FM2023 2023-06-11) but nothing here reads them or any 2020 to 2023 cohort.

What the pages hold (read from each capture, no outcome involved):
- Age cap: every edition lists ages 15 to 20, and FM2017 to FM2023 state the rule as "not older than 20 years old by July 1st, <year before the edition>, in-game". One FM2017 row lists age 80 (Barboza Facundo, Argentinos Jrs.), a typo on the page; it matches nobody.
- Rating R: absent in FM2013; 65 to 92 in FM2014 to FM2019. Its scale is tied to English divisions (FM2019: "81+ world-class", "68-71 top player for League Two").
- PA colour classes: none in FM2013 and FM2014. From FM2015 the classes change meaning by edition, so each is mapped through its own legend (`BAND` in the script): FM2015 gold "PA -9 or 150+", green "PA < 150"; FM2016 adds blue "-85"; FM2017 blue "-85", gold "-9, -95 or 150+"; FM2018 blue "-85 or 150-159", green "-9 or 160-169", gold "-95, -10 or 170+"; FM2019 adds purple "PA 149-". The light green class means "PA below 150" in FM2015 and FM2016 and "PA -9" from FM2018.

## The join

`fm_join(con, as_of)` in `scripts/fm_value_variant.py`, against Transfermarkt players known on as_of (a valuation or an appearance dated before it):
- An FM entry is one (name, listed age, club) of the edition; a player in two position tables is one entry with the higher rating and band (3 in FM2015, 1 in FM2017, 2 in FM2018).
- Age: listed age is compared with Transfermarkt age on 1 July of the year before the edition (the in-game start date the pages state), with a tolerance of plus or minus 1. Set by a check on unique pairs sharing 2+ name tokens (no outcome read): listed age equals age on that date for 97% to 99% of them (190 of 196 in FM2013, 501 of 509 in FM2019), against 1% to 8% for age at the capture date, where the listed age is one less for most. Age at the capture date was the other candidate; the page's own rule fits the data better. The plus or minus 1 keeps the 1% to 3% of true pairs whose birth dates differ by a year.
- Names: `name_tokens` from `backend/data/ea.py` (accents folded, 3+ letters, particles dropped); overlap is the shared token count.
- Club: the Transfermarkt club at the capture date (latest of `transfers.to_club_id` before it and `appearances.player_club_id` before it), named by `transfers.to_club_name` or `clubs.name`. Clubs agree when a non-generic token of one is a prefix of a token of the other ("man" and "manchester").
- Candidate: a full name match (at least min(2, entry tokens, player tokens) shared tokens, so a one-word name such as "Gerson" needs its one token), or one shared token with agreeing clubs. Score is 2 x overlap + club agreement, so the club breaks ties only.
- Mutual best: a pair is accepted only when its score is strictly the highest on both sides; a tie is refused. An unmatched Transfermarkt player is `ambiguous` when he is among the top scorers of an entry nobody matched (NaN features), else `not_listed`.

The candidate rule was tightened before the run. With any shared token accepted, a hand check of 40 random single-token matches at 2018-07-01 found about 10 wrong, all without club agreement: a youth missing from Transfermarkt taken by a namesake of the same age ("Coman, Florinel" to Marius Coman, "Jones, Curtis" to Curtis Lyle, "Gibson, Lewis" to Lewis Ferguson). After the change, a second hand check at 2018-07-01 (25 random single-token matches, 15 random full matches without club agreement) found 2 doubtful: "Ronald" (Internacional) to Ronald Hernández, and "Rodrigues, Pedro" (Benfica) to Pedro Amaral. The other 38 look right, judged by eye on name, age and club; one-word names without club agreement (Leandrinho, Pepelu, Lincoln, Kuki) rest on name and age alone. Other as_of were not audited.

End-to-end check of the merged columns on the 2018 and 2019 test cohorts (no outcome read): Mbappé, de Ligt, Havertz, Donnarumma, Alexander-Arnold, Pulisic and Rashford are listed in both years with the expected ratings (Mbappé 88 in FM2018, 92 in FM2019) and band 2, Sancho and Vinícius Júnior in 2019; Frenkie de Jong (2019) and Timo Werner (2018) are NaN as over the cap. Every matched row has `fm_listed` 1 and every not-listed eligible row 0.

The birth date is the weak point compared with the EA join: EA matches on the exact date of birth, while FM gives only an age in whole years.

## Match rates per as_of

List: share of the edition's FM entries matched, ambiguous, or with no candidate. Unmatched entries are mostly youths not yet known to Transfermarkt on as_of (no valuation or appearance), and their players, if in the pool, get `fm_listed` 0. Pool: the backtest pool, `build_cohort(con, as_of)` (as-of pool, 900+ previous minutes). Valued under-22s: the rows the rank metric scores.

| as_of | Edition | Entries | Matched | Ambiguous | No candidate | Matched: exact age | Matched: one token | Matched: clubs agree | Pool | Listed | Ambiguous | Not listed | Valued under-22s | Listed | Ambiguous | Not listed |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2013-07-01 | FM2013 | 269 | 84.8% | 2.2% | 13.0% | 95.6% | 13.6% | 64.5% | 3,903 | 83 | 2 | 268 | 309 | 81 | 2 | 226 |
| 2014-07-01 | FM2014 | 1,387 | 55.6% | 5.0% | 39.4% | 95.6% | 12.1% | 63.9% | 3,785 | 180 | 16 | 195 | 342 | 175 | 9 | 158 |
| 2015-07-01 | FM2015 | 899 | 65.2% | 3.3% | 31.5% | 96.6% | 10.2% | 65.7% | 3,941 | 153 | 8 | 186 | 312 | 144 | 5 | 163 |
| 2016-07-01 | FM2016 | 813 | 65.1% | 4.7% | 30.3% | 97.4% | 9.1% | 60.5% | 4,010 | 135 | 12 | 193 | 321 | 131 | 12 | 178 |
| 2017-07-01 | FM2017 | 671 | 67.8% | 3.6% | 28.6% | 98.7% | 10.3% | 71.2% | 4,057 | 145 | 2 | 211 | 344 | 144 | 0 | 200 |
| 2018-07-01 | FM2018 | 674 | 69.6% | 2.2% | 28.2% | 96.8% | 11.3% | 72.1% | 3,987 | 144 | 2 | 199 | 333 | 143 | 2 | 188 |
| 2019-07-01 | FM2019 | 744 | 75.5% | 2.2% | 22.3% | 98.4% | 9.1% | 71.0% | 4,006 | 163 | 3 | 164 | 315 | 161 | 3 | 150 |

The rest of each pool is not eligible (older than the list's cap, or no birth date): `fm_listed` is NaN there. One valued under-22 in 2019 is not eligible. Among valued under-22s, 41% to 51% are listed in 2014 to 2019 (26% in 2013, when FM2013 listed only 269 players). The FM2014 list is the longest (1,387 entries) and the least matched (55.6%).

## Value-model variant

Same harness as `scripts/ea_value_variant.py`, imported from `scripts/feature_selection.py`: the real `QuantileValueModel`, under-22 Spearman of predicted q50 growth against realised 24-month log growth on the test cohort's valued under-22s, paired club-clustered bootstrap (1,000 resamples, seed 0, no refit). Training cohorts are 1 July 2013 to 1 July T-3, as in `reports/features.json` and `reports/ea.json`. The variant adds `fm_listed`, `fm_rating` and `fm_pa_band`, each training cohort joined as of its own as_of. Base under-22 Spearman reproduces `reports/features.json` exactly (0.273 and 0.158), with the same training rows as EA (9,543 and 13,070).

| Test as_of | Under-22s (listed / not listed) | Training rows | Under-22 training rows: listed / not listed / with rating / with band | Base | Base + FM | Change [95% interval] |
|---|---:|---:|---:|---:|---:|---|
| 2018-07-01 | 333 (143 / 188) | 9,543 | 400 / 547 / 319 / 144 | 0.273 | 0.216 | -0.057 [-0.104, -0.009] |
| 2019-07-01 | 315 (161 / 150) | 13,070 | 531 / 725 / 450 / 275 | 0.158 | 0.126 | -0.033 [-0.075, +0.010] |

All ages: -0.008 [-0.014, -0.003] in 2018 and -0.005 [-0.009, +0.000] in 2019 (n 3,573 and 3,541).

Rule (pre-registered above): adopt only if the change is above zero in both years with both intervals above zero. Both point estimates are below zero, so it fails. Call: **tested, not adopted**.

Disclosed change to the harness before any FM result. The first run used `score.cohort_dates`, which since commit 3a69e45 (2026-11-26) stops training at T-4 because the calibration cohort moved to T-3. That gave only 2013 and 2014 for the 2018 test, where `fm_pa_band` is all NaN (FM2013 and FM2014 have no classes), and the FM arm's first fit crashed. Only the base arm had been fitted and no Spearman had been printed. The script now sets the training cohorts to 1 July 2013 to 1 July T-3 explicitly, as the EA and feature-selection runs used. The rank metric uses no calibration cohort, and the T-3 cohort's growth window ends before the test date (`build_cohort` also clips at `outcome_before`). Under the current `cohort_dates`, the 2018 test would train on 2 cohorts and this test would need `fm_pa_band` dropped for 2018.

Limits:
- The model learns the FM effect from few rows: in 2018, 400 listed under-22 training rows, 319 with a rating (FM2013 has none) and 144 with a band (FM2015 only). The band mixes three legends, and in FM2015 to FM2017 "fixed 150+" sits in band 2 while from FM2018 fixed 150-159 is band 1.
- `fm_listed` 0 means "eligible and not matched". It includes listed youths the join missed (13% to 39% of each list's entries have no candidate; some are youths Transfermarkt did not know on as_of, some are spelling or birth-year misses; the split was not measured). A wrong 0 is a likely source of noise.
- Why the arm hurts was not examined; a per-feature ablation was not pre-registered and was not run. A guess, not tested: most listed under-22s are already ranked high by value and minutes, and three sparse, edition-dependent columns let the 24-month fit split on noise.
- Only 40 matches at one as_of were audited by hand.

## Open questions

- The 2020 to 2023 lists are pinned but unread. Reading them for any FM feature would need a new pre-registration first, since this one failed on the tune years.
- Whether a cleaner single feature (for example `fm_listed` alone, or the rating on a fixed scale) would behave differently is open; testing it now would be post hoc on 2018 and 2019.
