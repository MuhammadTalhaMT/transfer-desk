# NL-to-Spec eval

Run 2026-11-24 14:52 UTC. Cases: `evals/nl_to_spec.jsonl` (30 requests), decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Specs are scored after the validator.

**Field accuracy: 193/206 (93.7%).** Cases fully correct: 21/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 30/30 | 100.0% |
| slots | 29/29 | 100.0% |
| budget_eur | 27/27 | 100.0% |
| age_min | 18/18 | 100.0% |
| age_max | 24/25 | 96.0% |
| foot | 20/20 | 100.0% |
| target_league | 15/23 | 65.2% |
| status | 26/30 | 86.7% |
| proxy_offered | 4/4 | 100.0% |

## Misses

| Tag | Request | Wrong fields (got) |
|---|---|---|
| sign_one | Looking for a 9. No older than 27, right foot, max 12m euros, should be playing in the Eredivisie now. | target_league=None; status='needs_clarification' |
| sign_one | Buscamos un lateral derecho, diestro, de 25 años o menos, con un presupuesto máximo de 4 millones de euros. Que juegue ahora mismo en la Primeira Liga. | target_league=None |
| sign_one | Our number one has retired. Need a new GK, right footed, over 28 so he has some experience, budget €2.5m, coming from the Prem. | target_league=None; status='needs_clarification' |
| sign_one | Want a 10 currently playing in Ligue Un. Two-footed, between 21 and 25, three million euros max. | target_league=None; status='needs_clarification' |
| sign_one | Need a left winger out of the Austrian Bundesliga. U21, €1.5m tops. | target_league=None |
| squad_fill | We need a DM and a CF. Total pot is 18m euros for both. Both U26, from La Liga. | age_max=25 |
| ambiguous | Need a left back from MLS, budget $3m, U25. | target_league=None |
| style | We need a press-resistant DM, €10m, from Serie A. | target_league=None |
| hard | Summer window 2022. We want a GK born in 2000 or later, budget 2m euros, left foot, from the Primeira. | target_league=None; status='needs_clarification' |

## Tokens and cost

| Model | Input | Output | Cache read | Cache write | Cost (USD) |
|---|---|---|---|---|---|
| claude-opus-5-5 | 2455 | 15249 | 114660 | 0 | 0.3377 |

**Total estimated cost: $0.3377**, at list prices in `backend/config.py` (Anthropic pricing, Nov 2026). Actual billing may differ.
