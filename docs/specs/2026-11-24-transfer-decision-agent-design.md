# Transfer Decision Agent: design

Date: 2026-11-24. Status: approved approach; submission target 26-27 Nov 2026.

## 1. Intent and why

This is a submission for SoccerSolver's "AI Engineer, Agents" technical challenge, option 4: "Algorithm/Solution Agent Creator". A club user describes a recruitment problem in natural language, for example "we need a left back under 3M EUR who fits LaLiga". The agent then:

1. formalises it (objective, constraints, variables);
2. solves it with a real model and optimiser, not LLM text;
3. backtests the method on past seasons;
4. explains the decision with a calibrated confidence level.

It behaves as a decision process, not a chatbot.

SoccerSolver sells player valuation as finance: players are assets, signings are EV+ decisions under budget and risk, and squads are portfolios. Their own proof is a historical counterfactual of a club's decisions. This agent speaks that language: the objective is value created under budget and risk, and the headline evidence is a no-leakage backtest against what clubs actually did.

The evaluators reward, in their words:
- a real working agent over slides;
- sound engineering (state, memory, evaluation, cost) over feature count;
- football-business judgment;
- rigor: cite sources, say where they disagree, state assumptions and what breaks them, list open questions.

Rule zero: no mock data, and every data point shown carries its source.

## 2. Goals, non-goals, anti-goals

**Goals**
- G1. Problem type "sign one player under budget" works end to end in full depth. The PDF's left-back query is a first-class example.
- G2. Problem type "fill k positions under one budget" runs as a real MILP on the same scores and the same backtest harness.
- G3. All six required pillars are real:
  - architecture with diagram
  - proactivity
  - human in the loop
  - observability with cost per run
  - evaluation
  - cited public data
- G4. A reviewer can clone the repo and run it in under 10 minutes.
- G5. A "time travel" demo for the video: set the clock to a past window, solve, then reveal what actually happened.

**Non-goals**
- Playing-style fit. There are no event stats; see section 4. The README names this as the first extension.
- A sell-or-keep backtest. At most a clearly labelled decision rule over the same forecast; it may be dropped.
- Wages, injuries, line-ups, and real outbound messaging.

**Anti-goals** (failure even if it "works")
- The LLM chooses players or produces numbers.
- Any feature dated after the decision date (leakage).
- An uncalibrated "confidence" number.
- Any uncited or mock number.
- A decorative scheduler or approval queue.
- A README that does not run.
- Claiming to replicate SoccerSolver's own model.

## 3. Constraints

- **Timeline:** ship as fast as possible, with no fixed day; the results must be commendable. Speed comes from parallel build agents and cutting breadth, never from cutting the leakage guards, baselines, calibration table, cost log or fresh-clone run.
- **Language and models:** Python 3.12, pinned with uv. Claude via the `anthropic` SDK; the reviewer supplies `ANTHROPIC_API_KEY`, and the README states the expected cost per run.
- **Data:** public and reproducible. Pin a snapshot of the dataset (CC0 allows re-hosting) so the backtest numbers reproduce.
- **Writing:** no em dashes in any repo text, UI copy or video script.
- **Domain voice:** the repo is written in an expert's voice.
- **Commits:** small and frequent, each fully detailed.
  - Use a conventional-commit subject (`feat(backend/solver): ...`).
  - The body says what changed, why, how it was verified (tests or numbers), and any known limits.
  - The reviewers will read the git history. A `.claude/rules/commits.md` rule enforces this.
- **Repo conventions** (Claude Code best practice):
  - root `CLAUDE.md`;
  - `.claude/rules/` with scoped rules (backend, frontend, data/leakage, writing style);
  - clearly separated `backend/` and `frontend/` code.

## 4. Data (decided)

**Source:** Transfermarkt via `dcaribou/transfermarkt-datasets` (CC0-1.0, last push 2026-09-05), tables as `.csv.gz` from its public R2 bucket. Tables used:
- players, player_valuations, appearances, games, club_games, clubs, competitions, transfers
- skip game_lineups (128 MB) unless a feature needs it

**Coverage:**
- 50,149 players
- valuations from 2000 to 2026-06
- appearances from 2012-07 to 2026-06
- 31 domestic leagues, including ES1 (LaLiga)

**Rejected sources** (documented in the README):
- FBref lost its Opta advanced data on 20 Jan 2026, and its scrapers hit CAPTCHAs.
- StatsBomb open data has about 35 LaLiga matches per season.
- FotMob's terms forbid scraping.
- Understat was unreachable, and covers xG only.

**Leakage facts (verified on the local copy, 24 Nov):**
- `players` is a 2026 snapshot. Its market_value, highest_value, current_club and contract_expiration are never used as historical features.
- `appearances.player_current_club_id` is a snapshot (one value per player). The as-of club is `appearances.player_club_id`.
- `player_valuations.current_club_id` and `player_club_domestic_competition_id` are NOT safe as-of (corrected 24 Nov after the data-layer review): the id is often the present-day club back-filled onto old rows, and the league is that club's static league. The as-of club is the latest of `transfers.to_club_id` and `appearances.player_club_id` before as_of; a club's league in a season comes from its domestic-league `games`.
- `transfers` contains dates up to 2030, so filter by as-of date.
- Fees: only about 17.5k of 175k transfers have fee > 0. Price is proxied by as-of market value, with a fee/value ratio fitted on the fee-paid subset and labelled as such.

**Citation:** every number the agent shows carries table, row key, as-of date and dataset URL/version.

## 5. Approaches considered

1. **Deep core plus squad solver (chosen).** Sign-one is done in depth, and the k-position MILP reuses the same scores and backtest. Chosen because a single-slot "optimiser" is only a sort, while the knapsack is where optimisation does real work, at small marginal cost.
2. **Sign-one only.** Safest, but the optimisation looks thin to a reviewer who builds valuation models.
3. **All three problem types** (sign-one, squad fill, sell-or-keep). Rejected: three shallow backtests in 2-3 days fail "engineering over feature count".

## 6. How it works (decided)

```
 NL request (UI or MCP)          Scheduler
        |                        - simulated clock replay of real dated rows (labelled)
        v                        - real trigger: upstream CSV ETag / Last-Modified change
 [LLM] classify -> parse to typed Spec (Pydantic) -> deterministic validator
        |      status: ok | needs_clarification | unsupported
        v
 ORCHESTRATOR (plain Python state machine)
   formalize -> score (value model) -> solve (MILP) -> backtest -> explain [LLM] -> propose
        |                                                                     |
 TOOLS (pure Python, every call takes as_of)                       APPROVAL QUEUE
 query_players, player_history, estimate_value,                    approve / edit / reject
 solve_spec, backtest_spec, propose_action, list_watches           (UI only)
        |                       \
 DuckDB (football data,        MCP server exposing the same tools
 read-only)                    (no approve tool)
                               SQLite (WAL): specs, solutions, runs, tool_calls,
                               proposals, decisions, preferences, watches
 Web control panel: FastAPI + HTMX + Jinja, designed with the impeccable skill
```

**LLM role:** Claude does exactly three things:
- parse the request into a typed `Spec` (structured output);
- ask a clarifying question when the request is ambiguous;
- write the explanation from solver output.

It never ranks players or emits numbers that the tools did not produce.

**Spec:**
- problem_type (`sign_one` | `squad_fill`), objective, constraints and variables;
- assumptions;
- status.

Constraints cover:
- budget
- position(s) and counts
- age range
- foot
- target league
- minimum prior-season minutes
- as_of date

Each Spec carries an `assumptions` list.

**Validator:** checks every field against real columns, competition ids and value ranges. Requests outside scope (for example "plays like Alba" as style) return `unsupported`, with the proxy offered.

**"Fits <league>":** an adaptation model. It estimates P(player reaches >= 900 league minutes next season), from historical movers by source league into the target league. It shows the sample size, applies shrinkage, and abstains when the sample is too small.

Reference figures (2015-2023 summer movers into ES1 reaching 900 minutes):

| Source league | Movers | Reached 900 min |
|---|---|---|
| Premier League | 173 | 58% |
| Serie A | 100 | 56% |
| Outside covered leagues | 707 | 20% |

**Value model:** scikit-learn HistGradientBoosting with quantile loss at the 10th, 50th and 90th percentiles. The target is log(MV at t+24 months / MV at t). A classifier estimates P(>= 900 minutes next season).

Features, all computed as-of:
- age and age squared, sub-position, foot, height
- MV level, MV slope over 6, 12 and 24 months
- minutes, starts share, goals and assists per 90, cards
- league and club strength
- the adaptation rate

**Confidence:** split conformal (CQR) wrapped around the quantiles. Training and calibration cohorts both have outcome dates before the test as-of date, which means as-of at least 24 months earlier. The confidence shown is the calibrated probability that the pick beats the baseline pick, and a reliability table checks it.

**Solver:** PuLP with HiGHS. The generated LP is shown as the "formal problem" artefact.
- sign_one: choose x_i in {0,1}, sum x_i = 1. Maximise E[V_i(t+24m)] - price_i + lambda * P(fit_i) - kappa * downside_i, subject to price_i <= B and the filters. Return the top 5 and a runner-up explanation.
- squad_fill: the same objective summed over players, with sum price_i * x_i <= B and per-position counts n_p. Optional age caps.
- lambda and kappa are stated assumptions, with a sensitivity sweep showing whether the pick survives.

**Backtest:**
- **Windows:** as-of 1 July of 2018 to 2023.
- **Candidate pool:** defined by prior-season appearances.
- **Comparison:** for each real fee-paid signing at that position, the agent picks from the pool at the same or lower price.
- **Baselines:** the actual signing, highest current MV under budget, youngest, most minutes, and random (1,000 draws).
- **Metrics:** median value change at 24 months (deflated by season median), minutes share, 80% interval coverage per year, and regret against the hindsight optimum.
- **Missing later data:** "left covered leagues" is its own outcome, not zero.

**Rigor block in every answer**, generated from run state:
- formulation as solved
- sources
- disagreements (for example value vs paid fee)
- assumptions and what breaks them
- open questions for a human
- runner-up and the deciding constraint

**Memory:** rejected players and stated preferences ("no one over 28") become default constraints in later Specs. They are shown as "applied from memory" and can be removed.

**Proactivity:** saved problems become watches.
- The simulated-clock replay advances through real dated rows (valuation updates, transfers, minutes), re-solves the watches, and enqueues a proposal only when the answer changes. A banner reads "SIMULATED CLOCK".
- The real trigger polls the upstream dataset's ETag / Last-Modified and re-solves on change.
- No injury events: the data has none.

**Human in the loop:**
- Anything leaving the system is a draft until approved in the UI: sending a shortlist to a club, contacting a player's agent, a bid recommendation.
- Even then, "send" writes to an outbox file; nothing is really sent.
- Re-solving runs automatically.

**Observability:**
- `runs`: trigger, spec version, model, tokens including cache, estimated cost, latency, status.
- `tool_calls`: run id, tool, arguments, result hash, row count, citation, duration.
- Cost uses a price table in config and is labelled an estimate.
- A run-detail page shows the full trace.

**Evaluation:**
1. About 20 natural-language queries with expected Specs, scored per field, including clarification and refusal cases. Runs with one command and reports its own cost.
2. The backtest report: tables plus a calibration table.

**UI:** three pages. Designed with impeccable (Operate mode: precise, scannable).
- **Ask:** query, Spec, LP, shortlist, rigor block, "reveal" for past windows.
- **Queue:** proposals and watches.
- **Runs:** log, cost, trace.

**Video demo flow:**
1. Set the clock to summer 2022.
2. Ask the left-back query.
3. Show the formal problem, shortlist, confidence, citations, and one rejected candidate with the reason.
4. Reveal 2024 against the club's actual signing, including one miss.
5. Show the backtest hit rate and cost per run.
6. Show a proactive proposal arriving in the queue.

Do not mention MIT Sloan placement (the sources conflict).

## 6b. Decisions settled after the builder check (builder's calls, open to change)

1. **Confidence.** The headline confidence is P(the pick's realised 24-month value growth beats the median growth of its eligible pool). The pool is the same position, same budget and same as-of date.
   - A direct classifier estimates it, calibrated with isotonic regression on the calibration cohort.
   - The backtest reports a reliability table for it.
   - The CQR 80% interval on growth is shown next to it, with its own coverage table.
   - "Beats the market of affordable options" is defined the same way live and in the backtest.
2. **Real trigger.** A new upstream file becomes a new versioned snapshot (`data_version`). Watches re-solve on the latest version, and every run and citation records its `data_version`. The backtest stays pinned to the frozen submission snapshot so its numbers reproduce.
3. **squad_fill backtest unit.** The unit is one club's summer window:
   - positions and counts are the club's actual fee-paid incoming signings;
   - the budget is their total proxied price.

   The agent builds a portfolio from the pool under that budget. It is compared with the club's actual portfolio and the same baselines applied per slot. This uses the same harness, grouped by club-window.
4. **Fit term.** P(fit_i) is the output of the minutes classifier: P(>= 900 target-league minutes next season). The source-to-target adaptation rate is one of its features, and it is not a value-model feature, so nothing is counted twice.
   - Candidate already in the target league: the stay rate replaces the move rate.
   - No league named: the candidate's current league is the target.
5. **Price on both sides.** Agent picks and actual signings both use the same proxied price: as-of market value times the fitted fee/value ratio. The real fee is reported next to the proxy as a disagreement check, never mixed into the comparison.
6. **Window depth.** Windows run 2018 to 2023.
   - Each window reports its training and calibration cohort sizes.
   - Windows with thin calibration (expected: 2018, 2019) are shown with a caveat.
   - The headline numbers use 2020 to 2023, and the full range is also reported.

## 7. Repo shape

```
transfer-decision-agent/
  CLAUDE.md                  project map, commands, rules index
  .claude/rules/             backend.md, frontend.md, data-leakage.md, writing.md
  backend/                   Python package: data/, models/, solver/, backtest/,
                             agent/ (orchestrator, spec, llm), store/ (SQLite),
                             scheduler/, mcp_server/, api/ (FastAPI routes)
  frontend/                  Jinja templates, HTMX partials, CSS, design docs (PRODUCT.md, DESIGN.md)
  evals/                     NL-to-Spec test set and runner
  reports/                   generated backtest and calibration outputs
  docs/                      architecture diagram, specs, plans
  scripts/                   fetch_data, run_backtest, demo
  tests/
  README.md                  10-minute run, diagram, results, assumptions, failures, next month
```

## 8. Left to the builder

- Exact feature engineering details and hyperparameters.
- Default values of lambda and kappa, and the abstain threshold for the adaptation model.
- The scheduler library (for example APScheduler), and how the simulated clock is stored.
- The exact MCP SDK calls: spike first, since v2 `MCPServer` is unverified. The same applies to `messages.parse`.
- Snapshot hosting location: a GitHub release asset, or a fetch from upstream with checksum verification.
- Which Claude model handles each LLM step, chosen for cost. The README reports the cost per run.
- UI details, through impeccable.

## 9. Open questions (for the README)

- Transfermarkt values are crowd estimates; the target is partly circular. Mitigation: minutes share and paid fees as outside checks.
- Price is proxied by market value. This breaks with release clauses, and with contracts near expiry.
- "Fit" means adaptation, not style. Style needs event data (first extension).
- Survivorship: players who leave covered leagues.
