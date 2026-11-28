# Data upgrade design (25 Nov 2026)

Builds on `2026-11-24-transfer-decision-agent-design.md`. Research behind every figure here: four read-only reports
(snapshot signal, external sources, football judgment, models and proof), kept with their scripts outside the repo.

## Why

The agent ties the "Youngest affordable" baseline, and an audit of the snapshot found three things that make
today's comparison unfair or wrong:

- **Survivor filter.** `transfers` mostly holds players still active recently. Players whose last appearance was
  2014 to 2021 have transfer rows 1% to 10% of the time; for 2024 and later it is 85% to 95% (measured on the
  pinned snapshot). Every backtest question, every adaptation rate and every fit-model mover row comes from that
  filtered table.
- **Flat price.** One median fee/value ratio prices everyone, but fee/value is 1.29 at 21 and under and 0.60 at
  29 and over (n=6,547 fees, 2023 to 2026).
- **Non-EU rule.** The cap as built calls about 89% of real LaLiga squads illegal, because the data keeps one
  citizenship per player.

## Goals

1. Fix the three problems above and the `agent_p_left` export bug.
2. Give the value model signal that separates two players of the same age: competition for places, value
   trajectory and peers, club Elo, EA FC potential and contract years, injury history.
3. Measure "plays like X" as cosine similarity on standardised EA FC attributes, and test it.
4. Prove the result with fairer metrics, and show each player as a profile.

Non-goals: wages and FFP, loans and deal types, sell-or-keep questions, sporting value in euros (named as next
steps in the README).

## Decisions

- **Question set.** A question is a real summer move into a club in the 14 covered leagues, detected from
  `appearances`: the player's first league appearance in season Y is for a different club than his last
  appearance in the 12 months before 1 July Y, by 15 October Y. `transfers` adds the date and fee where a row
  exists. The fee-paid `transfers` question set is kept as a secondary table, so the change is visible.
- **Price.** A fee model replaces the flat ratio on both sides of every comparison: agent pick, baselines and the
  real signing. Budget = ceil(model price of the real signing). Real fees are reported beside it, never mixed in.
  This rule goes into `.claude/rules/data-leakage.md`.
- **Movers.** `adaptation.py` and the fit cohort's mover rows use appearance-detected movers.
- **Selection years.** New features and the lam/kappa grid are chosen on 2018 and 2019 only. 2020 and 2021
  confirm, and 2022 and 2023 are strictly out of time. The old grid result is void once price changes.
- **No sealed 2024 window.** 1 July 2024 + 24 months passes the snapshot end (12 June 2026), and the EA file ends
  13 January 2023. State this as a limit.
- **External data is as-of.**
  - EA FC: use the edition dated before `as_of`.
  - Injuries: only those with `from_date < as_of`, with open injuries clipped at `as_of`.
  - Wikidata second citizenship and EA nationality: passthrough for the non-EU cap only, like
    `country_of_citizenship`.
- **Survivor guard on new sources.** A source scraped in 2026 is used as a feature only if its coverage does not
  depend on whether the player stayed active. This is measured per source before wiring it in.
- **Ablation ladder.** One backtest per rung, in order: baseline, survivor fix, fee model, in-snapshot features,
  Elo, EA, injuries. Each rung is committed with its headline numbers, so every change in the result has a cause.
- **Style.** The Spec gains `similar_to` (a player id, resolved by the validator) and the solver keeps candidates
  whose cosine similarity to that player is at least a threshold. The threshold is chosen on 2018 and 2019 with
  the style test. Style requests stop being refused when EA attributes exist for the reference player; they are
  still refused otherwise.
- **Style test.** For real moves that replace a departed starter at the same position: does the newcomer's
  similarity to the departed player predict his 900+ minutes, controlling for EA overall and log value?
- **Profile.** One page per player:
  - from Transfermarkt: value history, monthly minutes, goals, assists, cards, clubs;
  - from FBref (Big 5) and EA FC: style attributes and the most similar players;
  - from API-Football: display-only performance stats, when a key is present. The page renders without it.

## Sources

| Source | Use | Join | Licence (stated in README) |
|---|---|---|---|
| EA FC legacy file (jsulz/FIFA23 on Hugging Face, 91 MB, FIFA 15 to 23) | potential, overall, contract year, attributes | date of birth plus name token, 82% to 88% of the pool | grey, his call |
| Transfermarkt injuries (salimt/football-datasets) | injury features, profile | Transfermarkt `player_id` | none stated |
| Wikidata (P2446 to P27) | second citizenship | Transfermarkt id, 99.9% | CC0 |
| football-data.co.uk | closing odds, implied team strength | club name map | site terms |
| In-house Elo from `games` | club and league strength | club id | derived |
| Archived FBref Big 5 (JaseZiv/worldfootballR_data) | profile style stats | FBref to Transfermarkt map | grey |
| API-Football | profile display only | name, birth date | needs a key |
