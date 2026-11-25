# NL-to-Spec eval

Run 2026-11-25 12:23 UTC. Cases: `evals/nl_to_spec_heldout.jsonl` (30 requests), decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Specs are scored after the validator.

**Field accuracy: 216/220 (98.2%).** Cases fully correct: 26/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 30/30 | 100.0% |
| slots | 29/29 | 100.0% |
| budget_eur | 26/27 | 96.3% |
| age_min | 18/18 | 100.0% |
| age_max | 25/25 | 100.0% |
| foot | 20/20 | 100.0% |
| target_league | 18/18 | 100.0% |
| source_leagues | 19/19 | 100.0% |
| status | 27/30 | 90.0% |
| proxy_offered | 4/4 | 100.0% |

## Misses

| Tag | Request | Wrong fields (got) |
|---|---|---|
| sign_one | Lookng for a centre half, rigth footed, no oldr than 24, budjet 6m. no league preferance | status='needs_clarification' |
| squad_fill | Lost three starters in the summer. We want a LB, a CM and a LW, all left-footed, shared budget of 25,000,000 EUR, no more than one over 29. | status='needs_clarification' |
| squad_fill | Necesitamos dos extremos, uno por cada banda (extremo izquierdo y extremo derecho), presupuesto conjunto de 16 millones de euros, menores de 24 años. | status='needs_clarification' |
| hard | Shortlist me some strikers. We are only buying one though. 20m, between 24 and 28, from the Prem. | budget_eur=0 |

## Tokens and cost

| Model | Input | Output | Cache read | Cache write | Cost (USD) |
|---|---|---|---|---|---|
| claude-opus-5-5 | 2455 | 12344 | 153840 | 0 | 0.2875 |

**Total estimated cost: $0.2875**, at list prices in `backend/config.py` (Anthropic pricing, Nov 2026). Actual billing may differ.
