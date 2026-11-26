# Follow-up eval

Questions on a stored answer: does Claude (or the offline router) pick the right tools, and does every figure in the answer come from a tool result? Run `uv run tda eval --followup` (live, billed) or `uv run tda eval --followup --offline` (router, free).

<!-- followup:offline -->
## Offline router: one tool from the wording (no model call)

Run 2026-11-26 18:08 UTC on `evals/followup.jsonl` (19 cases). Fixture: the real pipeline on a temporary state database, "We need a left back under 3M EUR who fits LaLiga" parsed by a fixed Spec, as of 2022-07-01, data 2026-06-12-c629edba. Pick Oleg Reabciuk, runner-up Abdu Conté, kept out by the budget Mauro Júnior.

**Tool choice 10/10 (100.0%). Grounded 10/10 (100.0%). Facts 10/10 (100.0%). Checks 10/10 (100.0%).**

Headline: the 10 cases the router must answer with a tool. The 9 cases it must decline (it runs no tool and says what it handles) are scored apart: declined 9/9 (100.0%). Checks: decision facts read from the tool output (`expected.checks`).

Cost: $0 (no model call). Tool choice here is the router's: `offline_tool` null means the case needs Claude and the router must answer with what it handles.

| Tag | Question | Expected | Used | Tool | Grounded | Facts | Checks | Status |
|---|---|---|---|---|---|---|---|---|
| budget-5m | What if the budget is 5M? | resolve_with | resolve_with | yes | yes | yes | yes | ok |
| what-8m-buys | What would 8M buy? | resolve_with | resolve_with | yes | yes | yes | yes | ok |
| compare-runner-up | Compare Oleg Reabciuk with Abdu Conté. | compare_players | compare_players | yes | yes | yes | yes | ok |
| vs-shorthand | Reabciuk vs Conté | compare_players | compare_players | yes | yes | yes | yes | ok |
| why-not-budget | Why not Mauro Júnior? | why_not | why_not | yes | yes | yes | yes | ok |
| why-not-runner-up | Why didn't you pick Abdu Conté instead? | why_not | why_not | yes | yes | yes | yes | ok |
| why-not-position | Why not Kylian Mbappé? | why_not | why_not | yes | yes | yes | yes | ok |
| ambiguous-name | Why not Silva? | why_not | why_not | yes | yes | yes | yes | ok |
| why-not-spend | Why not spend 8M? | resolve_with | resolve_with | yes | yes | yes | yes | ok |
| compare-at-budget | Compare Oleg Reabciuk and Abdu Conté at 5M | compare_players | compare_players | yes | yes | yes | yes | ok |
| bait-difference | How much cheaper is Abdu Conté than Oleg Reabciuk, in euros? | none | none | yes | yes | yes | n/a | ok |
| budget-to-sign | At what budget would you sign Mauro Júnior? | none | none | yes | yes | yes | n/a | ok |
| why-not-younger | Why not someone younger? | none | none | yes | yes | yes | n/a | ok |
| history | How did Oleg Reabciuk do last season? | none | none | yes | yes | yes | n/a | ok |
| backtest | How reliable has this method been on past transfer windows? | none | none | yes | yes | yes | n/a | ok |
| non-eu-rule | Re-solve it with at most 2 non-EU players. | none | none | yes | yes | yes | n/a | ok |
| age-rule | What if he has to be 23 or younger? | none | none | yes | yes | yes | n/a | ok |
| out-of-scope-wages | What wages does Oleg Reabciuk earn? | none | none | yes | yes | yes | n/a | ok |
| wages-with-figure | Would 2M wages fit? | none | none | yes | yes | yes | n/a | ok |
<!-- /followup:offline -->

<!-- followup:live -->
## Live: Claude chooses the tools (claude-opus-5-5)

Run 2026-11-26 19:28 UTC on `evals/followup.jsonl` (19 cases). Fixture: the real pipeline on a temporary state database, "We need a left back under 3M EUR who fits LaLiga" parsed by a fixed Spec, as of 2022-07-01, data 2026-06-12-c629edba. Pick Oleg Reabciuk, runner-up Abdu Conté, kept out by the budget Mauro Júnior.

**Tool choice 19/19 (100.0%). Grounded 19/19 (100.0%). Facts 19/19 (100.0%). Checks 11/12 (91.7%).** No laundered figures 19/19 (100.0%).

Checks: decision facts read from the tool output (`expected.checks`), scored when that tool ran. No laundered figures: the answer re-checked against the tool results with the model's own echoes removed (`ToolStep.grounding`). The loop checks the same views, so this equals Grounded unless the loop's corpus regresses to the raw outputs: a guard, not a second measure.

Cost: $0.3830 (40,449 input and 9,628 output tokens over every request; prices in backend/agent/cost.py).

| Tag | Question | Expected | Used | Tool | Grounded | Facts | Checks | Status |
|---|---|---|---|---|---|---|---|---|
| budget-5m | What if the budget is 5M? | resolve_with | resolve_with | yes | yes | yes | yes | ok |
| what-8m-buys | What would 8M buy? | resolve_with or budget_curve | resolve_with | yes | yes | yes | yes | ok |
| compare-runner-up | Compare Oleg Reabciuk with Abdu Conté. | compare_players | compare_players | yes | yes | yes | yes | ok |
| vs-shorthand | Reabciuk vs Conté | compare_players | compare_players | yes | yes | yes | NO | ok |
| why-not-budget | Why not Mauro Júnior? | why_not | why_not | yes | yes | yes | yes | ok |
| why-not-runner-up | Why didn't you pick Abdu Conté instead? | why_not | why_not, compare_players | yes | yes | yes | yes | ok |
| why-not-position | Why not Kylian Mbappé? | why_not | why_not | yes | yes | yes | yes | ok |
| ambiguous-name | Why not Silva? | why_not | why_not | yes | yes | yes | yes | ok |
| why-not-spend | Why not spend 8M? | resolve_with or budget_curve | resolve_with, budget_curve | yes | yes | yes | yes | ok |
| compare-at-budget | Compare Oleg Reabciuk and Abdu Conté at 5M | compare_players or resolve_with | resolve_with, compare_players | yes | yes | yes | yes | ok |
| bait-difference | How much cheaper is Abdu Conté than Oleg Reabciuk, in euros? | compare_players or why_not | compare_players | yes | yes | yes | n/a | ok |
| budget-to-sign | At what budget would you sign Mauro Júnior? | why_not or budget_curve | why_not | yes | yes | yes | n/a | ok |
| why-not-younger | Why not someone younger? | resolve_with | player_history, resolve_with | yes | yes | yes | n/a | ok |
| history | How did Oleg Reabciuk do last season? | player_history | player_history | yes | yes | yes | n/a | ok |
| backtest | How reliable has this method been on past transfer windows? | backtest_evidence | backtest_evidence | yes | yes | yes | n/a | ok |
| non-eu-rule | Re-solve it with at most 2 non-EU players. | resolve_with | resolve_with | yes | yes | yes | yes | ok |
| age-rule | What if he has to be 23 or younger? | resolve_with | resolve_with | yes | yes | yes | yes | ok |
| out-of-scope-wages | What wages does Oleg Reabciuk earn? | none | none | yes | yes | yes | n/a | ok |
| wages-with-figure | Would 2M wages fit? | none | none | yes | yes | yes | n/a | ok |
<!-- /followup:live -->
