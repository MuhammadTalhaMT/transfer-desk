# NL-to-Spec eval

Run 2026-11-24 15:23 UTC. Cases: `evals/nl_to_spec.jsonl` (25 requests), decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Specs are scored after the validator.

**Field accuracy: 174/174 (100.0%).** Cases fully correct: 25/25.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 18/18 | 100.0% |
| slots | 18/18 | 100.0% |
| budget_eur | 18/18 | 100.0% |
| age_min | 16/16 | 100.0% |
| age_max | 16/16 | 100.0% |
| foot | 16/16 | 100.0% |
| target_league | 25/25 | 100.0% |
| source_leagues | 17/17 | 100.0% |
| status | 25/25 | 100.0% |
| proxy_offered | 3/3 | 100.0% |
| applied_from_memory | 2/2 | 100.0% |

## Misses

None.

## Tokens and cost

| Model | Input | Output | Cache read | Cache write | Cost (USD) |
|---|---|---|---|---|---|
| claude-opus-5-5 | 1934 | 7716 | 110016 | 4584 | 0.2070 |

**Total estimated cost: $0.2070**, at list prices in `backend/config.py` (Anthropic pricing, Nov 2026). Actual billing may differ.
