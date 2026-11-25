# NL-to-Spec eval

Run 2026-11-25 12:25 UTC. Cases: `evals/nl_to_spec_blind_v2.jsonl` (30 requests), decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Specs are scored after the validator.

**Field accuracy: 224/224 (100.0%).** Cases fully correct: 30/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 28/28 | 100.0% |
| slots | 24/24 | 100.0% |
| budget_eur | 22/22 | 100.0% |
| age_min | 21/21 | 100.0% |
| age_max | 23/23 | 100.0% |
| foot | 20/20 | 100.0% |
| target_league | 22/22 | 100.0% |
| source_leagues | 20/20 | 100.0% |
| status | 30/30 | 100.0% |
| proxy_offered | 4/4 | 100.0% |
| applied_from_memory | 10/10 | 100.0% |

## Misses

None.

## Tokens and cost

| Model | Input | Output | Cache read | Cache write | Cost (USD) |
|---|---|---|---|---|---|
| claude-opus-5-5 | 2885 | 10850 | 153840 | 0 | 0.2593 |

**Total estimated cost: $0.2593**, at list prices in `backend/config.py` (Anthropic pricing, Nov 2026). Actual billing may differ.
