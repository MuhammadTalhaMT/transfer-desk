# NL-to-Spec eval

Run 2026-11-26 19:26 UTC. Cases: `evals/nl_to_spec.jsonl` (33 requests), decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Specs are scored after the validator.

**Field accuracy: 264/264 (100.0%).** Cases fully correct: 33/33.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 29/29 | 100.0% |
| slots | 29/29 | 100.0% |
| budget_eur | 29/29 | 100.0% |
| age_min | 24/24 | 100.0% |
| age_max | 24/24 | 100.0% |
| foot | 24/24 | 100.0% |
| target_league | 33/33 | 100.0% |
| source_leagues | 28/28 | 100.0% |
| status | 33/33 | 100.0% |
| applied_from_memory | 2/2 | 100.0% |
| max_non_eu | 5/5 | 100.0% |
| squad_places_free | 3/3 | 100.0% |
| similar_to | 1/1 | 100.0% |

## Misses

None.

## Tokens and cost

| Model | Input | Output | Cache read | Cache write | Cost (USD) |
|---|---|---|---|---|---|
| claude-opus-5-5 | 2528 | 10761 | 179232 | 5601 | 0.2892 |

**Total estimated cost: $0.2892**, at list prices in `backend/config.py` (Anthropic pricing, Nov 2026). Actual billing may differ.
