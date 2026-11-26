# NL-to-Spec eval

Run 2026-11-26 05:24 UTC. Cases: `evals/nl_to_spec_heldout.jsonl` (30 requests), decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Specs are scored after the validator.

**Field accuracy: 218/221 (98.6%).** Cases fully correct: 27/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 30/30 | 100.0% |
| slots | 29/29 | 100.0% |
| budget_eur | 27/27 | 100.0% |
| age_min | 18/18 | 100.0% |
| age_max | 25/25 | 100.0% |
| foot | 20/20 | 100.0% |
| target_league | 19/19 | 100.0% |
| source_leagues | 19/19 | 100.0% |
| status | 27/30 | 90.0% |
| proxy_offered | 3/3 | 100.0% |
| similar_to | 1/1 | 100.0% |

Cases added with the style feature (written alongside the parse prompt, so not blind; not in the figures above): field accuracy 15/17 (88.2%), fully correct 1/2.

## Misses

| Tag | Request | Wrong fields (got) |
|---|---|---|
| sign_one | Lookng for a centre half, rigth footed, no oldr than 24, budjet 6m. no league preferance | status='needs_clarification' |
| squad_fill | Lost three starters in the summer. We want a LB, a CM and a LW, all left-footed, shared budget of 25,000,000 EUR, no more than one over 29. | status='needs_clarification' |
| squad_fill | Necesitamos dos extremos, uno por cada banda (extremo izquierdo y extremo derecho), presupuesto conjunto de 16 millones de euros, menores de 24 años. | status='needs_clarification' |
| similar_to (added with style) | a box-to-box 8 like N'Golo Kante, up to 10m | target_league=None; status='needs_clarification' |

## Tokens and cost

| Model | Input | Output | Cache read | Cache write | Cost (USD) |
|---|---|---|---|---|---|
| claude-opus-5-5 | 2629 | 13483 | 177184 | 0 | 0.3156 |

**Total estimated cost: $0.3156**, at list prices in `backend/config.py` (Anthropic pricing, Nov 2026). Actual billing may differ.
