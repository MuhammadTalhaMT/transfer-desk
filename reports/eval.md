# NL-to-Spec eval

Run 2026-11-24 14:44 UTC. Cases: `evals/nl_to_spec.jsonl` (20 requests), decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Specs are scored after the validator.

**Field accuracy: 118/118 (100.0%).** Cases fully correct: 20/20.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 13/13 | 100.0% |
| slots | 13/13 | 100.0% |
| budget_eur | 13/13 | 100.0% |
| age_min | 12/12 | 100.0% |
| age_max | 12/12 | 100.0% |
| foot | 12/12 | 100.0% |
| target_league | 20/20 | 100.0% |
| status | 20/20 | 100.0% |
| proxy_offered | 3/3 | 100.0% |

## Misses

None.

## Tokens and cost

| Model | Input | Output | Cache read | Cache write | Cost (USD) |
|---|---|---|---|---|---|
| claude-opus-5-5 | 1497 | 5627 | 72618 | 3822 | 0.1522 |

**Total estimated cost: $0.1522**, at list prices in `backend/config.py` (Anthropic pricing, Nov 2026). Actual billing may differ.
