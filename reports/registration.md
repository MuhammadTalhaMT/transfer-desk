# Non-EU registration cap on real LaLiga squads

How often the non-EU cap, as the data reads citizenship, calls a real LaLiga squad illegal. LaLiga clubs did
register these squads, so a squad over the cap is mostly an error in the data, not in the club. Some of it is not:
a season squad is not one registration list (mid-season turnover can put two non-EU players who were never
registered together into one squad), and the cap is three or five depending on the source (see Open questions).

Source: Transfermarkt datasets snapshot `2026-06-12-c629edba` (`players.country_of_citizenship`, `appearances`,
`games`) and the pinned Wikidata P27 export (`data/pinned/wikidata_citizenship.csv.gz`, pinned 2026-11-26, sha256
f34a9c9d, country of citizenship of the item carrying each Transfermarkt id, CC0). Status read on 1 September of each season's start year. Computed by
`tests/data/test_eu_replay.py` (print it with `uv run python -m tests.data.test_eu_replay`); the test fails if
this table goes stale.

## Definitions

- Squad: every player with 15 or more LaLiga (ES1) appearances for the club in the season (`games.season`).
- A squad is over the cap when more than 3 of its players count as non-EU (LaLiga's commonly cited figure,
  `rigor.LALIGA_NON_EU_CAP`).
- before: Transfermarkt's one citizenship, `eu.is_eu` (the rule until this change).
- second passport: every recorded citizenship (Transfermarkt plus Wikidata P27, `citizenship.citizenships`),
  `eu.is_eu_any`.
- after: the same plus LaLiga's treatment of Cotonou (ACP) nationals, `eu.cap_status(..., "ES1")`. This is the
  rule the candidate pool and the squad now use for a LaLiga target.

## Result

| Season | Squads | Over 3 non-EU: before | Second passport | After (plus ACP) | Mean non-EU: before | After |
|---|---|---|---|---|---|---|
| 2018/19 | 20 | 85% | 55% | 35% | 5.20 | 3.10 |
| 2019/20 | 20 | 75% | 55% | 40% | 5.20 | 3.25 |
| 2020/21 | 20 | 70% | 50% | 35% | 5.05 | 3.40 |
| 2021/22 | 20 | 70% | 65% | 65% | 6.05 | 4.20 |
| 2022/23 | 20 | 80% | 75% | 60% | 6.10 | 4.25 |
| 2023/24 | 20 | 80% | 70% | 55% | 5.30 | 3.60 |
| 2018 to 2023 | 120 | 77% | 62% | 48% | 5.48 | 3.63 |

Reading it:
- The share of squads over the cap falls from 77% to 48% over the six seasons, and in every season.
- Wikidata's second passports move 157 player-seasons from non-EU to EU. ACP status moves 65 more, mostly
  Ghana (17), Senegal (14) and Nigeria (11).
- No player-season moves the other way: every Transfermarkt citizenship is kept, so a second source can only add.
- With five registered non-EU places instead of three (Goal, 2022), the share over the cap falls from 52% to 14%.

The design note's figure ("about 89% of real LaLiga squads", `docs/superpowers/specs/2026-11-25-data-upgrade-design.md`)
was not reproduced: its squad definition is not recorded, and on the definition above the "before" column is 77%.

## What is still over-counted

After the change, the non-EU player-seasons in these squads are mostly South American: the first recorded
citizenship is Argentina in 90 of them, Brazil 69, Uruguay 65, Serbia 36, Morocco 22 and Colombia 22. Many such
players hold a Spanish or Italian passport that neither Transfermarkt nor Wikidata records. Every one of the 189
players has a Wikidata row, so the gap is in Wikidata's P27 statements, not in the join.

## Assumptions

- Citizenship is static. Both sources are present-day snapshots (Transfermarkt's scrape, Wikidata's export), with
  no start date per citizenship, so a passport gained later reads as held earlier (Vinicius Junior's Spanish
  passport reads as held in 2018). That error lowers the "after" column. Breaks if a club's real registrations
  are compared season by season.
- The ACP treatment applies from 2007-10-06, when UEFA.com reported the Spanish federation's rule change
  (https://www.uefa.com/news-media/news/01c6-0f84b8e918c3-6a5d19c241e7-1000--spain-grants-african-players-eu-status).
  It covers the Cotonou parties (the ACP members less Cuba, which never signed, and South Sudan, not confirmed as
  a party) and has no end date. The list and its sources are
  in `backend/data/eu.py`.
- ACP status counts only for a LaLiga (ES1) target. Other leagues have no such rule on file, so an ACP national
  without an EU passport counts as non-EU there.
- Wikidata P27 values are mapped to Transfermarkt's spelling by QID (`backend/data/wikidata_p27.csv`). Former
  states (Soviet Union, Yugoslavia, East Germany) and non-countries are dropped, never mapped to a successor.
  "United Kingdom" is kept and takes the home nations' dates.
- A Wikidata realm entry (United Kingdom, Kingdom of Denmark, Kingdom of the Netherlands, France) is dropped when
  Transfermarkt records its part. This keeps Faroese players non-EU, as `eu.py` decides.

## Open questions

- Does the Spanish federation still apply the ACP treatment under the Samoa Agreement (provisionally applied from
  2024-01-01)? The code assumes it does, because Chambers Sports Law 2026 (Spain chapter) says the exemption
  continues under Cotonou's successors. It decides nothing before 2024.
- Equatorial Guinea is not a party to the Samoa Agreement (UNCTAD). The code keeps it for every date. South Sudan
  is an ACP member not confirmed as a Cotonou party, and the code leaves it out.
- When did the Spanish federation first apply the treatment? The UEFA report of 2007-10-06 says "from now on"
  and names no season.
- South Africa was a Cotonou party with qualified terms. It is kept, and nothing found says LaLiga treats it
  differently.
- Is the cap three or five? Sources differ: five registered and three per matchday (Goal, 2022). The table uses
  three, as the panel's hint does.

## Next step, measured: EA FC nationality

EA FC's `nationality_name` is not read. `citizenship.citizenships(..., extra=...)` takes it, and nothing passes it
yet. The gain is small:
- A probe joined the 189 still over-counted players to `ea_players` (all editions) on exact date of birth plus a
  shared name token. It found an EU nationality for at most 11 of them (an upper bound, computed 2026-11-26 on the
  snapshot above).
- Several of the 11 are England or Scotland, non-EU after 2020-12-31, and two show two different nationalities,
  which points to a wrong join. The real gain is probably 3 to 6 players, so the 48% would barely move.
- EA's value is the sporting nationality (the national team a player represents), not a list of passports, so it
  cannot find the second passports that make up most of the residual.
- Wiring it needs an edition-dated read of `nationality_name` (`fifa_update_date < as_of`), its own map from EA
  spellings to Transfermarkt names (EA writes "Korea Republic"), and a rerun of this table.
