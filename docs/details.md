# Transfer Decision Agent

> This is the full technical write-up, linked from the short [README](../README.md). It was the README until 27 Nov 2026 and is kept here, updated since with later counts and limits.

A club describes a recruitment problem in plain language ("we need a left back under 3M EUR who fits LaLiga"). The agent turns it into a typed optimisation problem, solves it with a trained value model and a MILP, checks the method against six past transfer windows, and explains the decision with a calibrated probability and a source for every figure. Anything that would leave the building waits in an approval queue.

Submission for SoccerSolver's "AI Engineer, Agents" challenge, option 4. Data: Transfermarkt via [transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), pinned snapshot `2026-06-12-c629edba` (valuations up to 2026-06-12, pinned 2026-11-24, see `data/manifest.json`), plus four pinned external sources listed under Data sources.

## Quickstart (10-minute target)

You need [uv](https://docs.astral.sh/uv/) and an internet connection (the data download, the two web fonts the panel loads from Google Fonts, and the Anthropic API if you set a key). uv installs Python 3.12 if it is missing (`.python-version`).

```sh
git clone https://github.com/MuhammadTalhaMT/transfer-desk.git transfer-decision-agent
cd transfer-decision-agent

uv sync                      # install the pinned dependencies
uv run tda fetch             # download the pinned snapshot and build its DuckDB
export ANTHROPIC_API_KEY="<your key>"
uv run tda serve             # control panel at http://localhost:8000
```

- `tda fetch` downloads the 9 snapshot files, 115,304,362 bytes in total, and 158 external files, 118,764,592 bytes in total, and unpacks the Wikidata export shipped gzipped in `data/pinned/` (all counts from `data/manifest.json`, sections `versions` and `external`). It checks each file against its pinned sha256 and builds a read-only DuckDB under `data/`. Files already present with the right hash are not downloaded again.
- The Anthropic key is needed only for two steps: parsing the request into a Spec and writing the explanation. Scoring, solving, the backtest, the Approvals, Activity and Track record pages, the MCP server and the tests need no key. Without one, an ask is answered by the offline reader (see Without a key below). A key that the API rejects still returns an error card that says so and how to set it.
- The key is read from the `ANTHROPIC_API_KEY` environment variable of the shell that starts the app. The app never loads a `.env` file (`backend/cli.py`, `serve`; `backend/agent/orchestrator.py`, module docstring). Restart `tda serve` after setting it. An optional `API_FOOTBALL_KEY` adds display-only rows to the player profile (`backend/data/api_football.py`); the page renders without it.
- On startup the panel trains the model bundle for the current decision month in the background (40 to 100 s, `backend/api/warm.py`); an ask that arrives first gets a "still training" message. `state/` is not in git, so a fresh clone always trains.
- Measured on 2026-11-28 (UTC) on one home connection (Apple silicon), from a fresh clone of `port/teal-ui` with an empty uv cache and no uv-managed Python, no API keys set: clone under 1 s (cloned from a local copy, so it skips the network); `uv sync` 14 s, including the Python download (421 MB of packages in the uv cache); `tda fetch` 59 s (the snapshot and the external files); the first `tda serve` answered in 53 s. Setting the clock to 1 July 2022 trained the 2022 bundle, and the Quickstart's left-back ask was accepted 91 s later; the offline reader answered it in 1.1 s. Total about 3.6 minutes. The download steps vary most with the connection: on 2026-11-24 `uv sync` alone took 7 min 10 s. With a key, the answer still renders as soon as the solve finishes and Claude's explanation loads after it (commits 62b755f and 229bc12, 240 s deadline, a Retry button if it fails); that path needs a key and was not timed in this run.

Then, in the panel:

1. Open the clock menu at the foot of the sidebar, pick `1 July 2022` in the date picker and press **Save**. A "SIMULATED CLOCK" strip appears and the 2022 model bundle trains (another 40 to 100 s). Before you set it, the banner already shows `2026-06-12`: the snapshot ends there, so with no clock set every ask is decided as of that date.
2. On **Ask**, type `we need a left back under 3M EUR who fits LaLiga`. You get the parsed Spec, the formal problem (LP text), the shortlist, the confidence figures, the rigor block and its citations. Claude's written explanation fills in below the answer once it is ready.
3. Press **Reveal what happened by 2024-07-01** to see the pick's real value 24 months later.
4. Press **Watch this problem**, then **+30 d** in the clock menu a few times. The replay advances through real dated valuation and transfer rows, re-solves the watch, and puts a proposal in **Approvals** when the pick changes. A press that crosses into a new month trains that month's models inside the request (40 to 100 s), plus the explanation when the pick changes; the clock controls stay disabled until it finishes, and a second press elsewhere gets "a replay is already running". **+30 d** needs a set clock in the past.
5. In **Approvals**, approve, edit or reject the drafts (every solved ask also queues a draft shortlist for the club). Approving writes `outbox/<id>.md`; nothing is sent.
6. **Activity** shows every run with its trigger, tokens, estimated cost, latency and the full tool-call trace. **Track record** shows the walk-forward results.

Other commands (all in `backend/cli.py`):

| Command | What it does |
|---|---|
| `uv run pytest -q` | test suite (uses the fetched snapshot; no API calls) |
| `uv run tda backtest` | walk-forward backtest; resumes from checkpoints in `state/backtest/`. Window compute was 51.1 minutes in total (`reports/backtest.md`, header, generated 2026-11-26), so it is outside the 10 minutes; its outputs are committed in `reports/` |
| `uv run tda sweep` | tunes the fixed numbers on the 2018 and 2019 windows and writes `reports/sweep.md` and `reports/sweep.json`; run `tda backtest` first. `--part weights`, `minutes`, `horizon` or `floor` runs one part, `--assemble` merges them, `--estimate` prints the expected runtime |
| `uv run tda eval` | NL-to-Spec eval on `evals/nl_to_spec.jsonl` with the live model; billed, writes `reports/eval.md` with its own cost. The other two sets run through `run(cases_path, out_path)` in `evals/run_eval.py`. `--offline` scores the offline reader on all three sets instead, with no API calls, and writes `reports/eval_offline.md` (refused when that file exists, since it holds the first score); `--offline --rescore` appends one "after review fixes" section to it and leaves the first score as written |
| `uv run tda mcp` | MCP server on stdio for Claude Desktop or Claude Code |

### Seeing a watch change

The left-back pick in step 2 holds for 90 days, so nothing new appears for its watch at **+30 d**. Two questions whose pick did change within 30 days:

- **With Claude reading the question** (a key set, as on the live demo): `we need a left winger under 6M EUR who fits LaLiga`. Its pick changed at +30 d when checked on the live demo on 2026-11-29.
- **Without a key:** `we need a striker under 10M EUR who fits Serie A`. With the keyless reader, 5 of 8 test questions, this one included, changed within 30 days on macOS and on the Linux server (7 on macOS).

Claude and the keyless reader can turn the same words into slightly different constraints, so a question that changes under one may hold under the other. Which player comes in can differ between machines. Close calls can turn on tiny numerical differences, so the names are not given here.

### Without a key

With `ANTHROPIC_API_KEY` unset or blank, the whole panel works and an ask still gets an answer: the shortlist, the formal problem, the confidence figures, the rigor block and the citations come from the data and the solver, which never needed a model. Two steps change:

- **Reading the question.** The offline reader (`backend/agent/offline_parse.py`) reads the request with regular expressions and synonym tables into the same Spec the model fills, and goes through the same checks (`llm.check_parsed`, `validator.validate`). It reads positions and their abbreviations (LB, CB, DM, ST...), counts, fees in euros ("3M", "€3m", "3 million euros", "9M each"), age limits ("under 26" is 25, "U23" is 23), foot, the club's league and the candidates' current league for 31 top divisions, non-EU and free squad places, the over-29 cap and "plays like <player>". It follows the live parser's rules: "full back" or "winger" with no side, "Superliga", a fee in pounds, a who/that/which/with clause it cannot read, a figure it did not use (an age range written another way, a goal count, a birth year), a place it cannot match to a league, a league the request rules out, a stated total that disagrees with the positions it read and an unresolved "like <Name>" are asked about. Other words it does not know are dropped without a question ("homegrown", "lefty"), and a position the club sold or lost is read as context, not a signing. A style described only in words is solved without it, with an assumption line saying the shortlist ignores it and that "plays like <player>" filters on EA FC ratings; wages, contract terms and injury history are declined with the minutes proxy offered. The answer page says "Read by the offline reader (pattern matching, no Claude key set)" under the parsed Spec.
- **The explanation.** It is replaced by a summary from the figures: fixed sentences that quote the pick, price, expected value, value range, the two probabilities and the runner-up straight from the solver output, labelled "Summary from the figures (no Claude key set)". It passes the same number check as Claude's text.

Both are logged in Activity as model `offline-rules` at $0. `TDA_PARSER=offline` forces the offline reader with a key set. Scores, from `uv run tda eval --offline` (`reports/eval_offline.md`, run 2026-11-26, decision date 2022-07-01), same scoring as the live eval:

| Set | Offline reader, fields | Offline reader, cases fully correct | Claude reader, fields (`reports/eval*.md`) |
|---|---:|---:|---:|
| Dev (33), the set its rules were written against, so in-sample | 264/264 (100.0%) | 33/33 | 264/264 (100.0%) |
| Held-out v1 (30), scored once; some of its wording has reached the parser since (see Parsing eval) | 186/221 (84.2%) | 16/30 | 218/221 (98.6%) |
| Blind v2 (30), scored once on 2026-11-26; its labels and the parser prompt have changed since, so a re-run would not be blind (see Parsing eval) | 185/224 (82.6%) | 11/30 | 224/224 (100.0%) |

After review fixes (informed by the misses, so not a clean held-out measure; the scored-once rows above stay the headline): held-out v1 185/221 (83.7%), 16/30; blind v2 182/224 (81.2%), 12/30; dev still 258/258 (`reports/eval_offline.md`, section "After review fixes", run 2026-11-26). The fixes trade answers for questions: solved Specs with a wrong field fell from 9 to 1 on v2 (1 to 1 on v1), while requests that should have solved but were asked about rose from 7 to 14 on v2 (3 to 3 on v1), counted from the two sections' miss tables. A fresh unseen set is the only clean measure from here.

On unseen requests it gets about one case in two (v1) or three (v2) fully right. Its weakest field is the candidates' current league (source_leagues 10/19 on v1, 14/20 on v2: "from the Prem", country names, two leagues joined by "or"); it also misses non-English requests, typos and some age phrasings (age_max 20/25 and 18/23). It returned a solved Spec with a wrong field once on v1 and 9 times on v2, for example "aged 30 or above" read as a minimum age and "two centre halves and a holdng mid" read as two centre-backs, and several of its questions come back with a stated field already dropped. Check the "Understood as" chips before trusting an offline answer, and set the key for real use.

## What it does

The request above, decided as of 1 July 2022. The figures in steps 2 to 5 come from an offline run on 2026-11-25, when the defaults were lam 0.5, kappa 0.5 and the price was the flat median fee/value ratio. The defaults are now lam 0.5, kappa 0 and the per-buyer fee model, and this example has not been rerun at them, so the panel may show a different pick, price and sensitivity count.

1. **Parse.** Claude turns the text into a typed Spec: `sign_one`, one Left-Back, budget EUR 3,000,000, target league ES1, with the assumption "'fits LaLiga' read as the buying club playing in LaLiga (ES1)." The deterministic validator checks every field against the snapshot. Vague asks get a clarifying question. A "plays like" ask ("plays like Alba") is resolved to one player and becomes a filter on EA rating similarity, when that player has an EA row dated before the decision date; otherwise it is refused, with the measurable proxy offered. Style described only in words ("good at pressing") is not filtered on: the run goes ahead with an assumption line saying the shortlist ignores it (`reports/style.md`).
2. **Formalise and solve.** Pool: 303 Left-Backs with 900+ minutes in the 365 days before the decision date. Objective: maximise expected 24-month value minus price, plus a fit term `lam x p_fit x price`, minus `kappa x downside`, subject to the budget. The default weights today are lam 0.5, kappa 0 (see How the defaults were chosen; `Weights` in `backend/agent/spec.py`). The fit term is scaled by price, so at lam 0.5 the net weight on price is `1 - 0.5 p_fit`: a player with `p_fit = 0.9` costs 55% of his price in the objective. Solved by PuLP with HiGHS.
3. **Answer.** Pick: Bradley Locko (Stade Reims, FR1, age 20), proxied price EUR 2,000,000, expected value in 24 months EUR 3,903,374 with an 80% range of EUR 1,286,968 to EUR 14,463,784, P(900+ LaLiga minutes next season) 0.568, P(beats the position pool) 0.821. Runner-up: Bjorn Meijer (FC Groningen, NL1, EUR 3,000,000). Deciding constraint, as the app stated it: "budget: Victor Kristiansen scores EUR 1,664,930 against EUR 1,163,008 for Bradley Locko but costs EUR 4,000,000, EUR 1,000,000 over the EUR 3,000,000 available."
4. **Rigor block.** Formulation as solved, sources, disagreements (none found for this pick), assumptions with what breaks them, and two open questions: "The pick changes in 8 of 12 weight settings (lam=0, kappa=1 -> Oleksandr Drambayev, lam=0.5, kappa=1 -> Adam Montgomery, lam=1, kappa=0 -> Bjorn Meijer, lam=1, kappa=0.5 -> Bjorn Meijer). Which weighting of fit and downside reflects the club?" and "Wages, contract length and medical history are outside the data. Are they acceptable for the pick?" Locko's adaptation rate into ES1 rests on 63 past movers from his league, above the 30 below which the rigor block raises it as an open question (`SMALL_ADAPTATION_N` in `backend/agent/rigor.py`).
5. **Reveal.** Locko's value went from EUR 2.0M to EUR 12.0M by 2024-06-03, log growth 1.79 against a Left-Back median of -0.26 over 248 valued players: he beat the pool. The runner-up also beat it, by less: Meijer went from EUR 3.0M to EUR 6.0M by 2024-06-04, log growth 0.69. The pick did better than the runner-up.

Source for steps 2 to 5: an offline run on 2026-11-25 of `run_request` with the parse step stubbed to the Spec in step 1 (the stub in `tests/agent/test_orchestrator.py`, which is also the expected Spec of the `pdf` case in `evals/nl_to_spec.jsonl`) and the real snapshot `2026-06-12-c629edba`, models and solver; the Reveal figures from `realised_outcome` in `backend/tools/reveal.py`. Models are seeded; a live run adds Claude's own parse and explanation.

## Architecture

The diagram and one paragraph per component are in [docs/architecture.md](architecture.md).

```mermaid
flowchart LR
    ui["Control panel<br/>backend/api"] --> orch["Orchestrator<br/>backend/agent/orchestrator.py"]
    mcp["MCP server<br/>backend/mcp_server"] --> tools
    orch --> llm["LLM parse and explain<br/>backend/agent/llm.py"]
    orch --> tools["Tool registry<br/>backend/tools/registry.py"]
    tools --> models["Models<br/>backend/models"]
    tools --> solver["MILP<br/>backend/solver"]
    tools --> duck[("DuckDB, pinned snapshot<br/>backend/data")]
    orch --> db[("SQLite state and memory<br/>backend/store")]
    sched["Scheduler, replay clock<br/>backend/scheduler"] --> orch
    orch --> queue["Approval queue<br/>backend/approvals"] --> outbox["outbox/"]
```

Where each challenge requirement lives:

| Requirement | Where | Code |
|---|---|---|
| Orchestrator | plain Python state machine, every outcome a stored run | `backend/agent/orchestrator.py` |
| Tools / MCP | seven decision tools, each takes `as_of` and returns citations; the same tools over MCP, with no approve tool | `backend/tools/registry.py`, `backend/mcp_server/server.py` |
| Persistent memory and state | SQLite in WAL mode: runs, tool calls, specs, solutions, proposals, decisions, preferences, watches | `backend/store/schema.sql`, `backend/store/repo.py`, `backend/agent/memory.py` |
| Proactivity | scheduled job every 6 hours polls the upstream dataset's ETag and Last-Modified and re-solves watches on a new snapshot (first check one interval after startup); the simulated clock replays real dated rows on demand (+30 d) and queues a proposal only when a watch's pick changes | `backend/scheduler/__init__.py`, `backend/scheduler/upstream.py`, `backend/scheduler/replay.py`, `backend/scheduler/clock.py` |
| Human in the loop | approval queue (approve, edit, reject); approval only in the panel; "send" writes `outbox/<id>.md`; rejecting a single-player draft excludes that player in memory (the reason is kept with the decision) | `backend/approvals/approvals.py`, `backend/api/routes.py` (`/queue`, `/proposals/...`) |
| Observability | `runs` (trigger, model, tokens including cache, estimated cost, latency, status, data_version) and `tool_calls` (arguments, result hash, rows, citations, duration); Activity and run-detail pages | `backend/store/schema.sql`, `backend/tools/registry.py` (`ToolLog`), `frontend/templates/runs.html`, `frontend/templates/run_detail.html` |
| Evaluation | NL-to-Spec eval on three sets with its own cost; walk-forward backtest with baselines, intervals and calibration | `evals/run_eval.py`, `backend/backtest/`, `reports/` |
| Real public data with citations | pinned, sha256-checked Transfermarkt snapshot and external files; every figure carries table, row key, as-of date, data_version and, for external tables, the source's licence note | `backend/data/fetch.py`, `backend/data/citation.py`, `backend/agent/rigor.py` |

## Results

### Backtest

From `reports/backtest.md` (snapshot `2026-06-12-c629edba`; windows as of 1 July 2020 to 2023; outcomes 24 months later; generated 2026-11-26). The questions are the real summer moves into clubs in the covered leagues: 6,511 sign_one questions over the four windows. For each one, the agent solves `sign_one` at the signing's position with the signing's own price as the budget, and is compared with the real signing and five baselines from the same affordable pool. Price on both sides is the as-of market value times a fee/value ratio from the fee model, one model fitted on fee-paid transfers dated before the decision date and predicted for each player and buying club (`backend/data/fee_model.py`). A difference counts as a lead only when its 95% cluster-bootstrap interval excludes zero; otherwise it is a tie.

Headline, valued picks (picks that left the covered leagues are excluded from growth and beat rate and counted in the left share). Brackets are 95% intervals. Source: `reports/backtest.md`, sections "Headline (2020 to 2023)" and "Value per budget euro, growth above the age curve, pick reuse" (value per budget counts a pick that left as worth 0).

| Strategy | Median growth vs season | Beats position median | Left covered leagues | Value per budget EUR |
|---|---:|---:|---:|---:|
| Agent | +53.8% (+39.5 to +66.7) | 71.4% (68.2 to 74.7) | 11.3% (9.1 to 13.8) | 0.384 (0.300 to 0.473) |
| Real signings | +33.3% (+33.3 to +40.6) | 64.0% (62.7 to 65.2) | 8.6% (7.9 to 9.3) | 0.121 (0.082 to 0.162) |
| Youngest affordable | +87.5% (+66.7 to +134.7) | 83.3% (75.6 to 90.0) | 15.6% (9.9 to 21.6) | 0.082 (-0.021 to 0.215) |
| Age curve | +100.0% (+68.7 to +166.7) | 83.5% (75.5 to 91.2) | 17.3% (10.6 to 24.6) | 0.085 (-0.032 to 0.218) |
| Most minutes | -20.0% (-33.3 to -11.1) | 31.8% (24.6 to 40.7) | 17.9% (12.9 to 23.6) | -0.142 (-0.197 to -0.082) |
| Highest market value | -37.5% (-40.0 to -33.3) | 19.6% (17.3 to 21.9) | 20.6% (18.5 to 22.9) | -0.305 (-0.336 to -0.273) |

Value per budget euro is close to what the solver maximises (forecast value minus price), so the agent is partly graded on its own objective, and clubs also sign for other reasons. The outside check is minutes share, where the agent's picks play as much as the real signings (39.3% against 38.7%) and more than Youngest's (+8.0 pp, +3.4 to +12.0; `reports/backtest.md`, Headline and "Agent minus each baseline").

What this says, in plain words:

- **Against the clubs' real signings the agent leads on growth.** Agent minus real signings on median growth is +20.5 pp (95% interval +5.6 to +33.3), a lead, on the movers question set (on fee-paid signings alone it does not lead; see What failed). Its beat rate is 71.4% (68.2 to 74.7) against 64.0% (+7.4 pp, +4.1 to +10.8, a lead). With picks that left counted as losses, median growth becomes a tie (+8.3 pp, +0.0 to +25.0). Question by question it is a coin flip: the agent's pick grew more than the real signing in 50.8% (48.4 to 53.1) of questions. Source: `reports/backtest.md`, "What the agent is and is not better at" and "Agent minus each baseline". That rate scores an exact tie as a loss (`_hit` in `backend/backtest/stats.py`, `x > actual`), which biases it against the agent. Split three ways: of the 5,361 headline questions where both players have a 24-month value, the pick is ahead in 2,721 (50.8%), level in 361 (6.7%) and behind in 2,279 (42.5%); of the 1,858 such questions whose real signing paid a fee, ahead in 867 (46.7%), level in 190 (10.2%), behind in 801 (43.1%). Most ties are the agent picking the real signing himself (285 of 361, and 166 of 190). Counted 2026-11-28 from `reports/backtest_cases.parquet` (generated 2026-11-26): `problem_type` sign_one, `status` optimal, `as_of` 2020 to 2023, rows with both `agent_dlog` and `actual_dlog`, comparing the two (the fee-paid rows have `fee_check` above 0), the same rows and comparison as `stats.sign_one_arrays`; the two strict rates match the report's 50.8% and 46.7%. The leavers-as-losses rate (49.3%) and the separate fee-paid backtest (47.0%) use the same tie rule; their ties were not counted.
- **It loses on leaving.** 11.3% of the agent's picks left the covered leagues within two years, against 8.6% of the real signings (+2.7 pp, +0.5 to +5.2, a loss). Same source. Part of this gap comes from how the questions were chosen: a question detected from appearances exists only because the real signing played for the buyer by 15 October, which favours him on left share and minutes (`reports/backtest.md`, Caveats).
- **Youngest wins on percentage growth.** Under the one-line rule "sign the youngest affordable player", the picks beat their position median 83.3% of the time against the agent's 71.4% (agent behind by 11.9 pp, -17.7 to -5.1) and is ahead on median growth (-33.7 pp, -73.4 to -8.4). Same source.
- **The agent wins on value per budget euro.** It creates EUR 0.384 of value per budget euro against Youngest's 0.082 (agent ahead by +0.302, +0.162 to +0.415) and the real signings' 0.121 (ahead by +0.263, +0.180 to +0.352). It is also ahead of Youngest on minutes share (+8.0 pp, +3.4 to +12.0) and on left share (-4.3 pp, -9.1 to -0.2). Source: `reports/backtest.md`, "Value per budget euro, growth above the age curve, pick reuse" and "Agent minus each baseline". One reason the two metrics can disagree: the agent spends a median 90.0% of the budget and Youngest 68.8% (`reports/backtest_cases.parquet`, generated 2026-11-26, sign_one, the same 6,511 questions): a percentage-growth metric rewards a cheap pick that doubles as much as a dear one, while value per euro rewards euros created.
- **squad_fill** (771 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: tied with the clubs' actual squads (+34.3 pp, -19.4 to +88.9) and with Youngest (-3.4 pp, -85.2 to +53.5). Agent squads lose 16.1% of members against 2.7% for the actual squads (+13.5 pp, +8.8 to +20.0). Source: `reports/backtest.md`, "What the agent is and is not better at".
- **Pick reuse.** 6,511 questions are answered by 1,929 distinct (window, player) picks, one player up to 45 times. Every interval resamples a reused player as one block, so reuse widens the intervals instead of counting as independent evidence. Source: `reports/backtest.md`, "Pick concentration".

Like for like, on the 2,520 questions whose real signing was in the agent's pool and not already the buyer's own player, so every strategy could have picked him (`reports/backtest.md`, "Like for like with intervals", same snapshot and windows): agent minus real signing on median growth is +53.3 pp (95% interval +39.6 to +66.3), and on share beating the real signing +6.6 pp over a coin flip (+3.6 to +9.3). The agent is behind on minutes share there (-4.7 pp, -7.1 to -2.2).

Growth is ln(value 24 months on / as-of value) less the season median over the pool, shown as a percentage. Full definitions are at the end of `reports/backtest.md`.

### How the defaults were chosen

Source: `reports/sweep.md` (snapshot `2026-06-12-c629edba`, generated 2026-11-26). Each fixed number was tried against alternatives on the 2018 and 2019 windows only, and the choice was made by a rule written before looking. The 2020 to 2023 windows are reported, never tuned on. One caveat stays: the 2018 and 2019 outcomes were realised up to 29 September 2021, so 2022 and 2023 are strictly out of time for these choices and 2020 and 2021 are not.

- **Weights lam 0.5, kappa 0.** lam prices the chance of fitting, kappa prices the downside. All 12 cells of lam in {0, 0.5, 1, 2} and kappa in {0, 0.5, 1} were re-solved on the tune questions. The rule: among cells whose share of picks that left is no more than 2 points above the hand-set prior's (lam 1, kappa 0.5: 8.5%), take the highest tune beat rate. That excluded 6 cells, and picked lam 0.5, kappa 0: 70.6% against 67.5% for the prior, a gap of 3.1 points against a standard error of about 0.9. The holdout column in `reports/sweep.md` played no part in the choice.
- **Pool minutes 900.** A candidate needs this many league minutes in the year before the decision. Tried 450, 900, 1350 and 1800. The rule picked 1800, by 0.4 points (71.0% against 70.6%), but the default stays 900 so the agent chooses from the same 900-minute pool as the baselines and the beat benchmark. The 0.4 points is also inside one standard error, and 1800 answers fewer questions (2,690 against 2,716 of 2,725) with more picks that left (279 against 230).
- **Horizon 24 months.** The horizon defines success, so it is not tuned. As a check, the method was rerun at 12 and 36 months: on the tune years the agent's beat rate is 58.8% against 60.8% for the real signings at 12 months, 70.6% against 67.1% at 24 and 78.8% against 68.2% at 36.

### Feature families tested and not adopted

Each family was tested on the 2018 and 2019 windows only, against the shipped model unless the row says otherwise (target club: a model trained on movers only; odds: against Elo). The rule differs by report, and the Rule column states each one as its report does. For the value-model rows of `reports/features.md` the written rule is a gain on point estimates in both years, a necessary condition; target club, the only family to pass it, was turned down there for other reasons. `reports/ea.md`, `reports/odds.md` and the fit-model rows of `reports/features.md` need a gain in both years whose 95% interval is on the side of improvement. None was adopted, so the value model's inputs are unchanged (`VALUE_FEATURES` in `backend/models/value.py`). Value-model rows use the change in under-22 rank skill (Spearman of predicted against realised 24-month growth; higher is better). Fit-model rows use the change in log loss on players who changed league (lower is better). Brackets are 95% club-clustered paired bootstrap intervals.

| Family | Model and metric | 2018 | 2019 | Rule, as the report states it | Call | Source |
|---|---|---:|---:|---|---|---|
| Club context (club value, points per game, European games) | value, under-22 Spearman | -0.009 [-0.072, +0.053] | +0.077 [+0.024, +0.144] | better in both years | fails: worse in 2018; not adopted | `reports/features.md` |
| Club context | fit, movers' log loss | -0.0040 [-0.0347, +0.0253] | -0.0329 [-0.0578, -0.0093] | log loss falls in both years; adopted only if the movers' interval excludes zero in both years | passes on point estimates; not adopted, 2018 interval includes zero | `reports/features.md` |
| Trajectory (value slope) | value, under-22 Spearman | -0.030 [-0.065, +0.003] | +0.008 [-0.027, +0.045] | better in both years | fails: worse in 2018; not adopted | `reports/features.md` |
| Target club (richer peers, incumbent minutes) | value, under-22 Spearman, movers-only model | +0.0004 [-0.122, +0.127] | +0.043 [-0.154, +0.226] | better in both years | passes on point estimates; not adopted: the 2018 gain is +0.0004 on 88 players, the model is trained on movers only, and serving it needs a per-buyer scoring pass | `reports/features.md` |
| Club Elo (in-house, `elo_rel`, beside club and league strength) | value, under-22 Spearman | -0.029 [-0.079, +0.020] | +0.012 [-0.036, +0.059] | better in both years | fails: worse in 2018; the report leaves the call to a later step, and it is not in the model | `reports/features.md`; call: `VALUE_FEATURES` in `backend/models/value.py` |
| Betting odds (`odds_rel` minus `elo_rel`) | value, under-22 Spearman | +0.014 [-0.044, +0.075] | +0.035 [-0.019, +0.087] | better than Elo in both years, interval above zero | better on point estimates, both intervals include zero; not added | `reports/odds.md` |
| EA ratings (overall, potential, headroom) | value, under-22 Spearman | +0.008 [-0.034, +0.054] | +0.039 [-0.018, +0.094] | above zero in both years with both intervals above zero (set before the run) | fails: neither interval above zero; not adopted | `reports/ea.md` |
| Injuries (days missed) | none | not run | not run | none: never put to an interval test | dropped before testing because the file is survivor-biased (a missing row predicts leaving); not a model feature | `reports/injuries.md` |

Target club and trajectory on the fit model failed the same way as club context (2018 interval crosses zero; `reports/features.md`). Single-year under-22 intervals are about plus or minus 0.06, on about 320 valued under-22s per year, so a real gain of 0.01 to 0.02 would not show up. On all ages, Elo made rank skill worse in 2019 (-0.012, -0.020 to -0.004; `reports/features.md`). EA ratings still feed the "plays like" filter and the player profile, and injuries feed the profile and the explanation's risk line; the Elo and odds ratings are built but nothing in the agent reads them.

### Beat-probability floor (tested, not adopted)

The agent maximises euros created, but the beat rate above asks a different question: did the player's growth beat his position's median? The floor is an optional rule that lets the solver pick only players whose chance of beating the pool and staying in the covered leagues is close to the best available at that position: at least theta times the best chance on offer (theta x best). The chance is `(1 - p_left) x p_beat_pool`, from models that already exist. theta 0 is today's solver.

The test was pre-registered in `docs/specs/2026-11-26-beat-floor-design.md` before any 2018 or 2019 floor outcome was read (the spec's addendum discloses one plumbing check run on the 2021 window). Adoption needed the beat rate, with leavers counted as losses, to rise with a 95% interval above zero in 2018 and in 2019 separately, while the left share rose by no more than 2 points and neither value per budget euro nor minutes share was clearly behind (95% interval entirely below zero), in each year separately. theta 0.90 was the pre-set primary value. It changed 51.7% of tune picks, above the 30% at which the rule would have moved to 0.95, and that step read no outcomes (`reports/sweep.md`, Step 0).

Result at theta 0.90, on 2018 and 2019 (`reports/sweep.md`, section "Beat-probability floor theta", Step 1; snapshot `2026-06-12-c629edba`, generated 2026-11-26):

| Measure, floor minus today's solver | 2018 | 2019 |
|---|---:|---:|
| Beat rate, leavers count as losses | +3.3 pp [-1.2, +7.9] | +1.7 pp [-8.1, +10.2] |
| Minutes share | -4.8 pp [-7.7, -2.0] | -10.0 pp [-17.5, -1.8] |
| Left share | +1.9 pp (limit +2) | +4.7 pp (limit +2) |

Both beat-rate intervals cross zero, minutes share fell in both years, and the left share rose past its limit in 2019, so the guards failed. The default stays theta 0. The dial (`Weights.theta` in `backend/agent/spec.py`) exists and is off by default; nothing in the panel or the parser sets it. At 0.90 it trades playing time, and in 2019 more leavers, for a beat-rate gain the test could not tell apart from zero. The holdout years were not rerun because nothing was adopted.

### Pricing the chance of leaving (tested, not adopted)

`Weights.price_left` counts each player's forecast value only by the models' chance he stays in a covered league, `(1 - p_left) x ev`, so a likely leaver is worth less to the solver. Same procedure as the floor: rule written first (`docs/specs/2026-11-26-left-and-calibration-design.md`), 2018 and 2019 only, against the default (lam 0.5, kappa 0, theta 0). Source: `reports/left_test.json` and `reports/left_step0.json`, generated 2026-11-26, snapshot `2026-06-12-c629edba`, 2,716 sign_one questions, 1,000 paired bootstrap resamples.

It changed 21.0% of picks and cut the picks' mean predicted `p_left` from 11.9% to 6.4%, but the real outcomes did not follow:

| Candidate minus default | 2018 (1,287 questions) | 2019 (1,429 questions) |
|---|---|---|
| Beat rate, leavers as losses | -2.1 pp [-5.8, +1.8] | -3.0 pp [-6.9, +0.1] |
| Left share | +0.4 pp [-1.5, +2.4] | +2.4 pp [+0.4, +4.6] |
| Minutes share | -1.6 pp [-3.9, +0.7] | -2.7 pp [-5.1, -0.0] |
| Value per budget euro | -0.016 [-0.061, +0.030] | -0.008 [-0.032, +0.016] |

Fewer predicted leavers, more real ones in 2019, and less playing time: the minutes guard failed in 2019, so it stays off. The switch exists on the Spec and nothing in the panel or the parser sets it. The likely cause is the leaving model itself (see the `p_left` calibration below), which is why it is One more month item 4.

### Calibration and coverage

From `reports/backtest.md`, section "Calibration" (snapshot `2026-06-12-c629edba`, outcomes 24 months after each window's 1 July as_of, generated 2026-11-26). `p_beat_pool` is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months).

Reliability, whole pool, all windows 2018 to 2023:

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 11.7% | 14.0% | 3866 |
| 0.2 to 0.4 | 30.8% | 32.9% | 3478 |
| 0.4 to 0.6 | 51.3% | 53.7% | 5298 |
| 0.6 to 0.8 | 67.9% | 67.6% | 6299 |
| 0.8 to 1.0 | 82.7% | 79.5% | 1656 |

Reliability, the agent's own picks, all windows, one row per window and player:

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 15.4% | 17.1% | 35 |
| 0.2 to 0.4 | 32.0% | 37.1% | 116 |
| 0.4 to 0.6 | 52.6% | 52.6% | 397 |
| 0.6 to 0.8 | 69.0% | 70.9% | 1253 |
| 0.8 to 1.0 | 82.9% | 80.8% | 620 |

10.4% of 9,227 agent picks (every question, all windows) left the covered leagues and have no label; their mean predicted `p_left` was 8.4%.

Expected calibration error by year group:

| Prediction | ECE 2018 to 2020 | n | ECE 2021 to 2023 | n |
|---|---:|---:|---:|---:|
| p_beat_pool, whole pool | 0.035 | 10,519 | 0.013 | 10,078 |
| p_beat_pool, agent picks | 0.035 | 1,062 | 0.025 | 1,359 |
| p_fit, whole cohort | 0.037 | 10,475 | 0.021 | 10,747 |
| p_left, whole pool | 0.030 | 11,629 | 0.075 | 12,012 |

80% interval coverage of the CQR growth interval: 80.3% on the whole pool and 78.7% on the agent's picks, pooled over the headline windows 2020 to 2023 ("Coverage"); 80.2% (n 20,603) and 77.7% (n 8,263) pooled over all windows 2018 to 2023 ("80% interval coverage"). The agent's picks are a selected subset (the solver favours high forecasts), so their intervals under-cover a little, most in 2018 (74.3%), 2019 (76.4%) and 2023 (76.9%). Before the calibration fix in commit 29996da (calibration years moved back so they no longer overlap the 24-month outcomes of the training years) the headline coverage was 78.8% on the pool and 76.7% on the picks.

### Parsing eval

Natural-language requests scored field by field against labelled Specs, after the validator, with `claude-opus-5-5`, decision date 2022-07-01, run 2026-11-26 (`reports/eval*.md`).

| Set | Role | Field accuracy | Cases fully correct | Estimated cost | Source |
|---|---|---:|---:|---:|---|
| Dev (33 requests) | the set the parser prompt was built against | 264/264 (100.0%) | 33/33 | $0.2892 | `reports/eval.md` |
| Held-out v1 (30) | written blind, but some of its wording reached the parser during development (commits 83b0cc2, 1353348, cd2a5ea), so it is now a seen regression set | 218/221 (98.6%) | 27/30 | $0.3156 | `reports/eval_heldout.md` |
| Blind v2 (30) | written by an agent that never read the prompt, the dev set or v1; 15 cases carry a club-profile memory line, 3 are not in English (commit 755d07f). This is the reported parsing score | 224/224 (100.0%) | 30/30 | $0.2980 | `reports/eval_blind_v2.md` |

Each held-out file also carries a few "plays like" cases written alongside the style part of the parse prompt, so not blind. They are scored on their own line and kept out of the figures above: 15/17 fields (1/2 cases) in v1 and 22/22 (3/3) in v2. The cost column includes them.

Blind v2 is no longer blind, and was not fully blind when scored. The live run is from 2026-11-26 05:22 UTC (`reports/eval_blind_v2.md`, committed in fc830ac). Commit f758105, 35 minutes earlier, added "a ball-playing centre-back" to the list of style examples in the system prompt, the phrase of blind case 23 (`backend/agent/llm.py`, the `unsupported` rules); it is in the prompt as scored. Commit 84665d0, after the run, changed the four style labels in `evals/nl_to_spec_blind_v2.jsonl`, and added a style word list (`_STYLE_REASON_WORDS`) and a comment quoting blind case 25 ("un meneur de jeu créatif") to `backend/agent/llm.py`. So the 224/224 is against labels since replaced, and a re-run would score a parser that has seen some of the set's phrasings; a clean measure needs a fresh unseen set. The blind v2 live eval has not been re-run since.

`max_over_29` is not in `FIELDS` (`evals/run_eval.py`), so it is never scored: the 5 blind v2 cases and 3 held-out v1 cases that expect it score full marks whatever the parser reads for the over-29 cap, and the 224 and 221 totals leave it out (counted 2026-11-28).

Dev labels changed on 2026-11-26 (style requests now solve with an assumption line instead of offering a proxy), so the dev field count moved from 258 to 264; both readers were re-scored on the new labels (`reports/eval.md`, `reports/eval_offline.md`).

Follow-up questions on a solved run (19 cases in `evals/followup.jsonl`, pick Oleg Reabciuk as of 2022-07-01) are scored separately: Claude chose the right tool 19/19, every answer was grounded in the tool output 19/19, and decision facts matched 11/12 of the checks that applied, for $0.3830 (`reports/eval_followup.md`, live section, run 2026-11-26). The one miss is "Reabciuk vs Conté": its check expects `compare_players` to ask which player is meant, since surnames alone match several players, and in this run the tool compared instead of asking.

The three held-out v1 misses are the only three of its 30 scored cases labelled `ok`. None names the buying club's league (expected `target_league` is null in `evals/nl_to_spec_heldout.jsonl`), and the validator asks for it whenever it is missing (`backend/agent/validator.py`: "Which league does your club play in?"). The app returned `needs_clarification`, which is what the current rules require, so these read as labels written before that rule rather than parser errors.

The eval scores parsing only. Explanations are not scored; they are guarded by a deterministic check (`llm.ungrounded_numbers`) that every number in them exists in the solver JSON in the same unit (a probability may be quoted as a percentage, an age or a count may not; money must match a money field), and that flags invented odds ("9 in 10") and ratios ("twice", "half the"). It is a membership check, not attribution: a real figure pinned on the wrong player still passes. The parser's own assumptions, clarification question and unsupported reason are checked the same way against the request text, and a parsed budget that is not a figure in the request is asked back (`llm.check_parsed`).

## Cost per run

Cost is recorded per run, not estimated after the fact: `_Meter` in `backend/agent/orchestrator.py` sums the tokens of every billed call in the run (including calls that failed after billing) and writes `runs.cost_usd`, using `backend/agent/cost.py` and the list-price table in `backend/config.py` (USD per million tokens for `claude-opus-5-5`: input 4.00, output 20.00, cache read 0.20, cache write 5.00; source noted there as Anthropic pricing, Nov 2026). The Activity page shows it per run. It is an estimate; actual billing may differ.

What has been measured so far:

- Parse step: the three eval runs of 2026-11-26 cost $0.2950 for 33 parses, $0.3156 for 32 and $0.2980 for 33 (each held-out run includes its "plays like" cases; `reports/eval.md`, `reports/eval_heldout.md`, `reports/eval_blind_v2.md`). Derived, not measured per run: about $0.009 to $0.010 per parse.
- Measured live ask (parse plus explain), one run: 4,121 input, 1,213 output and 4,584 cache-write tokens, $0.0637 (`runs` row 1 of the fresh-clone check on 2026-11-24 UTC, the left-back request in Quickstart). One run is a single measurement, not an average. A second measurement on 2026-11-25 (UTC), with the answer-first flow: the parse that ended in the league question cost $0.0292 (81 input, 297 output, 4,584 cache-write tokens); the answered ask cost $0.0442, of which parse $0.0067 (reading the cached prompt) and explain $0.0376 (4,585 input, 961 output tokens, check passed, no rewrite). Total $0.0734 for the two asks (`runs` rows 1 and 2, `tool_calls` cost_usd).
- An ask is one parse call plus one explain call, or two explain calls when the first text quotes a number the check cannot find in the solver JSON and is rewritten once (`llm.explain`, at most two). Both are metered into the same run. A timed-out explain request is recorded at zero cost because no usage came back, although the API may have billed it.
- No LLM cost: the backtest, the Reveal, MCP tool calls, and any watch re-solve whose pick did not change, including the re-confirm draft after a new upstream snapshot (`explain_when` in `backend/scheduler/replay.py`). The six-hour background job never calls the model: when a re-solve's pick changes, its explanation is stored as pending and written once, when someone opens that run (`orchestrator.explain_run`). A replay step started from the panel (+30 d) explains a changed pick straight away.

## Data sources

**Used:** Transfermarkt data from [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets) (CC0-1.0), fetched as `.csv.gz` from the project's public R2 bucket (`upstream_base` in `data/manifest.json`). Snapshot `2026-06-12-c629edba`: nine tables (appearances, club_games, clubs, competitions, game_events, games, player_valuations, players, transfers), each pinned by sha256. The data_version is the last valuation date plus a hash of the file contents, so every run and citation names exactly which data it read. Two things are derived from it in-house: the fee model that prices every player (`backend/data/fee_model.py`) and a club Elo rating (`backend/data/elo.py`, `reports/elo.md`; tested as a feature, not adopted).

**External files** (pinned in the `external` section of `data/manifest.json` on 26 Nov 2026, fetched into `data/raw-ext/` by `uv run tda fetch`, loaded as their own DuckDB tables; origin and licence per table in `backend/data/citation.py`, and every citation of these tables carries its licence note):

- `ea_players`: EA FC (FIFA 15 to 23) legacy player file from [jsulz/FIFA23](https://huggingface.co/datasets/jsulz/FIFA23) on Hugging Face, pinned to a commit. Licence: MIT declared on the compilation only; the ratings are EA's, scraped from sofifa.com. One row per player per edition, each dated by its update date (last 2022-09-26). Used for the "plays like" filter and the player profile; tested in the value model and not adopted (`reports/ea.md`).
- `injuries`: Transfermarkt injury history from [salimt/football-datasets](https://github.com/salimt/football-datasets) (file of 29 Sep 2026), pinned to a commit. Licence: none stated (the GitHub API reports none). Read by `backend/data/injuries.py` for the player profile and the explanation's risk line only, never for `p_fit`, `p_left` or value: the file covers players who stopped early far less often (58% to 62% of regulars who last played in 2014 to 2016 have a row, against 85% to 87% of those still playing in 2022 or later; go/no-go research check of 26 Nov 2026 in the research notes outside this repo, snapshot `2026-06-12-c629edba`), so "no row" predicts leaving. Evidence and per-cohort coverage in `reports/injuries.md`.
- `wikidata_citizenship`: every non-deprecated citizenship (P27) of each Wikidata item with a Transfermarkt id (P2446). [Wikidata](https://www.wikidata.org/wiki/Property:P2446), licence CC0. Used only for the non-EU registration cap. The export is shipped gzipped in `data/pinned/`, because Wikidata changes daily and a fresh query never reproduces the pin; `tda fetch --refresh-wikidata` runs a new export without replacing it.
- `odds`: results, shots and closing 1X2 odds from [football-data.co.uk](https://www.football-data.co.uk/data.php) for 13 of the 14 covered leagues (no Ukrainian file), seasons 2012/13 to 2025/26. Licence: the site's terms allow use by private individuals only; a product would need a licensed odds feed. Tested as a team-strength feature, not adopted (`reports/odds.md`). Odds never block the core build: if a file fails its pin, the DuckDB is built without `odds` and `meta.odds_status` says which files.

**Optional live source:** [API-Football](https://www.api-football.com/documentation-v3) (api-sports.io, v3), only when `API_FOOTBALL_KEY` is set. Display only in the player profile, never a model input or a Spec field; only items dated before the clock are shown. Licence: the key holder's subscription terms (`LICENCE` in `backend/data/api_football.py`).

**Photos and crests (display only, never a model input):** player headshots and club crests are API-Football's, loaded by id from media.api-sports.io; the id map is `data/pinned/api_football_images.csv.gz` (29,765 players and 743 clubs, built 28 Nov 2026 by `python -m backend.data.photos.api_football_ids` from the API-Football `/players` cache), used with the account holder's permission. They cover 98.3% of the 1 July 2022 candidate pool (3,872 players) and 483 of the 528 clubs in each league's latest season (91.5%; most of the rest were promoted after the last cached season). Where API-Football has no headshot, the panel falls back to a Wikimedia Commons photo through Wikidata (P18, `data/pinned/wikidata_photos.csv.gz`, 19,116 players, each credited with its licence and author), which brings the 2022 pool to 99.4%; the rest show initials. Each photo states its source in its credit. The images are current, not as of the decision date.

Leakage rules (`.claude/rules/data-leakage.md`, checked by `tests/data/test_leaks.py`): present-day columns (current market value, current club, contract expiry, the club and league columns of `player_valuations`, the static league of `clubs`) are left out of the DuckDB entirely. Value at a date is the latest valuation before it; club at a date is the latest transfer or appearance before it; a club's league in a season comes from its domestic-league games. External rows are read only when dated before the decision date.

**Rejected** (design doc `docs/specs/2026-11-24-transfer-decision-agent-design.md`, section 4, checked 24 Nov 2026):

- FBref: lost its Opta advanced data on 20 Jan 2026, and scrapers hit CAPTCHAs.
- StatsBomb open data: about 35 LaLiga matches per season, too thin for a market model.
- FotMob: its terms forbid scraping.
- Understat: unreachable, and covers xG only.

With no event data, "fits LaLiga" means adaptation (will he play 900+ league minutes), not playing style. "Plays like" compares EA rating profiles, which is not event data and is not shown to predict success.

## Assumptions and what breaks them

The first eight are attached to every answer by `backend/agent/rigor.py`; the fit-term row comes from `reports/backtest_cases.parquet`; the summer-window and buyer-pricing rows from counts on the snapshot and the backtest code (2026-11-28); the last two rows (pool minutes and league coverage) from the sources each names; and the rest from the caveats in `reports/backtest.md`.

| Assumption | Breaks if |
|---|---|
| Price is the as-of market value times the fee model's fee/value ratio at as_of for the buying club (`backend/data/fee_model.py`, fitted on fee-paid transfers before as_of). | the selling club prices above market (release clauses, contract length, bidding wars). |
| Value created is the median forecast of market value 24 months ahead minus price. | the club values sporting output over resale value, or holds the player for a different horizon. |
| Fit is P(900+ league minutes next season), learned from past movers and stayers. | the club's own depth chart differs from a typical club in that league; `p_fit` is not recalibrated. |
| Growth intervals and `p_beat_pool` are conditional on the player still being valued in 24 months. | the player leaves the covered leagues, which the backtest counts as its own outcome. |
| Weights lam and kappa are tuned on the 2018 and 2019 backtest windows (`reports/sweep.md`), not set for this club; the sensitivity sweep shows whether the pick survives other values. The default lam 0.5, kappa 0 is the rule's choice under fee-model prices; under the earlier flat price it chose lam 0.5, kappa 0.5, and the hand-set starting point was lam 1.0, kappa 0.5 (`backend/agent/spec.py`, `Weights`). Of the headline windows, 2022 and 2023 are strictly out of time for that choice; 2020 and 2021 are not, because the tuning outcomes run to 2021-09-29. | the club's risk appetite differs from the backtest's average question, or sits outside the swept grid (lam 0 to 2, kappa 0 to 1). |
| Sub-position and foot are the player's recorded ones, stable over his career. | the player has been retrained to a new position. |
| Models are trained once per month, on outcomes dated before the first of the decision month. | the market moved sharply between the first of the month and the decision date. |
| Wages, agent fees, contract length and injuries are not modelled. | any of them is decisive for the signing. |
| The fit term refunds `lam x p_fit` of the price (at the default lam 0.5, at most half of it). In the backtest the agent's pick costs a median 90.0% of the budget, and at least 99% of it in 10.8% of questions; Youngest's pick costs a median 68.8% (`reports/backtest_cases.parquet`, generated 2026-11-26, sign_one, windows 1 July 2020 to 2023, 6,511 solved questions, snapshot `2026-06-12-c629edba`). | the club wants a high percentage return on a small fee: the agent spends most of the budget, well above Youngest. At `lam = 2` (a cell of the sensitivity grid) the price weight is `1 - 2 p_fit`, negative for `p_fit` above 0.5, so a dearer player scores higher. |
| Transfermarkt market value is a fair measure of value. | it is a crowd estimate, so the target is partly circular; minutes share and paid fees are the outside checks. |
| The agent's backtest pick would have played and been valued as he was at his real club. | the buying club would have used him differently; agent picks are counterfactual. |
| A player with no valuation 24 months on has left the covered leagues. | the snapshot simply updated values less often in recent years (not verified either way). |
| A summer's questions are the moves dated June to September (`backend/data/movers.py`, `month(transfer_date) between 6 and 9`; the same bounds in `backend/backtest/windows.py`). | the window runs late, as in 2020: 224 `transfers` rows dated 1 to 6 October 2020 (221 players) move a player into a club with 2020 league games, 68 of them with a fee (EUR 510m in total), and up to 177 of those players are missing from the 2020 window's questions (all of October 2020: 263 rows, 78 with a fee, EUR 535m, up to 213 players); 2019 and 2021 have 3 such rows each in 1 to 6 October, none with a fee (`transfers` and `games`, snapshot `2026-06-12-c629edba`, counted 2026-11-28). This weakens the 2020 window as a sample of that summer, above all its large fee-paid moves. The effect on the results is not measured. |
| The real signing is priced as a sale from his as-of club to the buyer (`_buyer_prices` in `backend/backtest/run.py`, seller features from `asof.mv_as_of`). | his as-of club on 1 July is already the buyer (a move dated in June, or a later one when he already belonged to the buyer in the as-of data): the fee model then prices a sale from the buyer to itself. In the 2022 window that is 190 of 1,874 questions (187 of the 1,840 solved; 157 dated in June, 32 on or after 1 July, 1 loan made permanent). Against pricing him with his real selling club, the fee/value ratio, which sets the budget and the real signing's price, moves by a mean +14% (interquartile range -4% to +23%, maximum +214%) and by more than 10% in 110 (snapshot `2026-06-12-c629edba`, counted 2026-11-28). Other windows were not counted; the effect on growth and hit rate is not measured. |
| The candidate pool is players with 900+ league minutes in the year before the decision, about 10 full games. Public analyses use cutoffs from about 500 to 1,000 minutes ([Sportmonks](https://www.sportmonks.com/glossary/goals-per-90-minutes/), [DataMB](https://datamb.football/glossary), checked 2026-11-28). The sweep tried 450 to 1,800 minutes and the beat rate moved by under 2 points (`reports/sweep.md`; see How the defaults were chosen). | the signing is an academy player or comes from a league the data does not cover, which is where the agent loses to real signings: its pick grew more than the real signing in 45.6% of questions whose signing was outside the pool, against 56.6% inside it (`reports/backtest.md`, Subsets; see One more month, item 1). |
| The backtest covers 14 leagues. The snapshot has 31 top divisions, but 17 of them (Brazil, MLS, Saudi Arabia and Austria among them) have games only from the 2024 season, so none of their windows has a known 24-month outcome yet; the 14 with games from 2012 are the ones scored (`games` table, snapshot `2026-06-12-c629edba`, counted 2026-11-27). Second divisions are not in the dataset. | the agent does better or worse in those leagues than in the 14 European ones. |

## What failed

Each item names its source; `reports/backtest.md` figures are on snapshot `2026-06-12-c629edba`, windows 2020 to 2023 unless stated.

Limits of the data and the method:

- **Fit skill is thin for movers.** For players who change league, the fit model beats a constant forecast by only 0.004 and 0.003 nats of log loss in 2018 and 2019, with both intervals including zero (`reports/features.md`, Fit model).
- **Promoted buyers are dropped.** Questions need a buyer in the covered leagues at the decision date, so newly promoted clubs are left out of the backtest (`reports/backtest.md`, Caveats).
- **Injury data is survivor-biased.** Players who stopped early are far less likely to have an injury row, so the file is shown in the profile and never used as a model input (`reports/injuries.md`).
- **No 2024 window.** The snapshot ends 2026-06-12, and a 1 July 2024 window reads its outcomes 640 to 820 days later, a range that runs past that date, so its outcomes would be cut short (`data/manifest.json`; `reports/backtest.md`, Definitions).
- **EA ratings end in September 2022 and are thin for young players.** The last edition is dated 2022-09-26, and at 12 June 2026 99.1% of the under-21s in the pool have no EA row (`reports/style.md`).
- **"Plays like" is not shown to predict success.** Similarity to a departed starter did not predict a replacement's playing time (coefficient -0.41, 95% interval -1.31 to +0.50, 302 moves; `reports/style.md`).
- **The first margin over real signings was mostly a pricing artifact.** An early version priced every player with one flat fee/value ratio. With the questions and weights held fixed (lam 0.5, kappa 0.5), switching to the per-player, per-buyer fee model (`backend/data/fee_model.py`) cut agent minus real signings on median growth from +76.7 pp (+57.1 to +116.7) to +16.7 pp (+0.0 to +26.7), a tie (commit d13f898, `reports/backtest.md` before and after it). The numbers above use the fee model; the lead in them (+20.5 pp) comes after the weights were retuned on 2018 and 2019 (see How the defaults were chosen).
- **The agent loses on left share.** More of its picks leave the covered leagues within two years than real signings do: 11.3% against 8.6% (+2.7 pp, +0.5 to +5.2; `reports/backtest.md`, Headline).

Results that did not go the agent's way:

- **A one-line rule beats it on percentage growth.** "Sign the youngest affordable player" is ahead of the agent on median growth, beat rate and hit rate, with leavers excluded and as losses (`reports/backtest.md`, "What the agent is and is not better at"). Counted once per distinct pick, Youngest's median growth is +77.8% against the agent's +35.0% (-42.8 pp, -54.2 to -20.9). The agent leads Youngest on value per budget euro, minutes share, left share and median regret (valued picks), and squad_fill is a tie. The beat-probability floor was built to close this gap and did not pass its test (see Results).
- **Question by question, the edge over real signings is a coin flip.** With picks that left counted as losses, the agent's pick grew more than the real signing in 49.3% (47.0 to 51.7) of questions; weighted once per distinct pick (valued picks) it is behind a coin flip (-4.3 pp, -6.3 to -2.2). Median growth leads only while leavers are excluded (+20.5 pp); with leavers as losses it is a tie (+8.3 pp, +0.0 to +25.0). By window, 2021, 2022 and 2023 are ties with the real signings on median growth (`reports/backtest.md`, "Agent against each baseline, pooled and by window"). These rates count an exact tie as a loss, which biases them against the agent (see the tie split under Results, Backtest).
- **On fee-paid signings only, the agent does not beat the real signings.** On the 3,365 fee-paid questions (a separate set: fee-paid signings by any buyer, dated 1 July to 31 August; same prices, solver and baselines as the headline), agent minus real signing on median growth is a tie (-3.0 pp, -16.7 to +19.5), and the agent's pick grows more than the real signing in fewer than half the questions (47.0%, -3.0 pp against a coin flip, -6.1 to -0.1). With picks that left counted as losses, median growth is a tie (-21.5 pp, -33.3 to +0.0) and the agent is behind on beat rate (-4.2 pp, -8.1 to -0.2) and share beating the real signing (-6.4 pp, -9.5 to -3.6). It is also behind on left share (10.7% against 3.1%, +7.6 pp, +5.4 to +10.1), and ahead on minutes share (+11.6 pp, +8.9 to +14.4). The same holds inside the headline set: on the 2,046 headline questions whose real signing paid a fee, agent minus real signing is a tie on median growth (+4.4 pp, -12.4 to +22.2) and on beat rate (+2.2 pp, -1.9 to +6.4), and behind on share beating him (-3.3 pp, -6.4 to -0.1): the pick beats the real signing in only 46.7% (43.6 to 49.9), and it leaves the covered leagues more often (7.0% against 2.7%). The lead above comes from moves with no recorded fee: free moves, loans, undisclosed fees and moves with no `transfers` row (`reports/backtest.md`, "Fee-paid questions only" and "Headline questions whose real signing paid a fee"). The share-beating figures count a tie as a loss; in the 2,046-question subset 10.2% of compared pairs are ties (see Results, Backtest).
- **Agent squads lose more players**: 16.1% of members against 2.7% for the clubs' actual squads (`reports/backtest.md`, "What the agent is and is not better at").
- **Most real signings were not in the agent's pool.** The agent chooses only from players with 900+ minutes in the prior year. In the headline windows only 39.1% to 47.1% of real signings were in that pool, and 3,698 of 6,511 questions had a real signing from outside it (`reports/backtest.md`, Windows and Subsets). The like-for-like row above is the fair comparison.
- **Pick reuse.** 6,511 questions are answered by 1,929 distinct picks; one player answers up to 45 questions (`reports/backtest.md`, Pick concentration). The effective sample is the number of distinct picks, and the intervals are wide because of it.
- **Minutes.** The agent's picks play less than the "most minutes" baseline's (behind by 14.2 pp, -19.0 to -9.4), and in squad_fill (37.2% against 53.8%) (`reports/backtest.md`, "Agent minus each baseline" and Squad fill).
- **Confidence is a little overstated on the agent's picks.** Picks given 0.8 to 1.0 beat the pool 80.8% of the time against 82.9% predicted, and agent-pick ECE is 0.035 in 2018 to 2020 against 0.025 in 2021 to 2023 (0.072 in 2023). The 80% interval covers 78.7% of the agent's picks in the headline windows, and 76.9% in 2023 (`reports/backtest.md`, Calibration).
- **`p_left` calibrates badly in 2023**: ECE 0.075 for 2021 to 2023 (0.118 before the calibration fix), 0.084 in 2022 and 0.194 in 2023. The share of pool players with no valuation 24 months on rose to 18.7% (2022) and 24.1% (2023), and the cause is not verified (`reports/backtest.md`, Calibration and Caveats).
- **Two modelling choices were made on headline years**: `p_beat_pool` conditional on still being valued, and `p_fit` shipped uncalibrated, were chosen on 2021 to 2023 ECE (`reports/backtest.md`, Caveats). The ECE split by year group lets a reader check them, but cannot separate tuning from thinner early training.
- **The squad_fill baselines are greedy**; the agent optimises all slots jointly, so a jointly optimised baseline could do better (`reports/backtest.md`, Caveats).
- **The example pick was fragile to its weights.** For the left-back request, the pick changed in 8 of 12 weight settings in the 2026-11-25 run (see What it does); it has not been rerun at today's defaults.
- **Live cost per ask is measured twice**: $0.0637 on 2026-11-24 and $0.0734 for an ask plus its clarification on 2026-11-25 (see Cost per run); the spread across requests is unknown.

## One more month

Ranked by how much each would strengthen the result, with a rough time for one engineer.

1. **More data: second divisions, academies and the newer leagues' history.** (1 to 2 weeks) This is where the coin flip against real signings comes from. When the real signing was in the agent's pool, the agent's pick grew more in 56.6% of questions (2,813 questions); when he was outside it, in 45.6% (3,698) (`reports/backtest.md`, Subsets, 2020 to 2023). Of the 2,850 outside-pool signings where both players were still valued, 1,919 had no league minutes in the covered leagues in the year before: they came from second divisions, academies, or leagues such as Brazil and Japan that the snapshot holds only from 2024. They grew a median +93% and the agent's pick grew more in 40.8% of them (counted 2026-11-28 from `reports/backtest_cases.parquet` joined to the snapshot's `appearances` table). Lowering the 900-minute cutoff does not reach them, because there are no games for them to read. The trap: the snapshot holds a player like this only because he later joined a covered club (Mats Wieffer has 8 valuations and 0 appearances before 1 July 2022), and the ones who never moved up are missing. Adding them as they are would let the agent pick from players already known to have made it. With a month: a source that lists every player in those divisions at each decision date, flops included, with minutes and values (API-Football has the divisions and minutes but no market values; Transfermarkt's terms rule out scraping it), then score them with a separate model and its own calibration.
2. **Trial on one real club's past decisions.** (1 week, plus the club's time) Run the same walk-forward backtest on one club's own past signings and have its scouts judge the picks the agent would have made, including the misses. This is the outside check the market-value target cannot give (see Open questions).
3. **Let the club pick its goal: value for money, growth or play now.** (2 to 4 days) Clubs want different things from a signing, and today the agent serves only the first:

   | Goal | Who wants it | What the agent would prioritise | Today |
   |---|---|---|---|
   | Value for money | Selling clubs that live on resale | The most euros of value created for the price paid | The only goal. Tuned on 2018 and 2019, backtested 2020 to 2023 |
   | Growth | Clubs building assets over years | The biggest percentage rise in value, even if the player costs more | Not built. The "sign the youngest" rule wins on percentage growth (see What failed) |
   | Play now | A club fighting relegation or chasing Europe | A player who will get minutes and perform straight away, even if he will not resell well | Not built. The objective has no minutes term |

   Each new goal gets its own objective term (expected growth; expected minutes from the fit model) and its own weights, tested the way the beat floor was: rule written first, tuned on 2018 and 2019 only, adopted only if the goal's own metric gains in both years without the others falling behind (value per budget euro, minutes share, left share), then reported per goal on 2020 to 2023. A goal that fails stays off the menu, as the beat floor and `price_left` did. Growth is the harder one: the value model ranks young players against each other weakly, and no tested feature family fixed it (see Results). Add a jointly optimised squad_fill baseline at the same time.
4. **Model leaving.** (2 to 3 days) Pricing `p_left` into the objective was tested and made things worse (see Pricing the chance of leaving): fewer predicted leavers, more real ones in 2019. First find out whether the rising "left" share is players leaving or valuations updating less often, recalibrate `p_left` on recent windows, then rerun the same test.
5. **Wages and contracts.** (1 week, mostly finding a source) Add a wage and contract-length source so value created is net of the full cost of a signing; the fee model already has an empty contract-years column for it.
6. **Live data instead of the pinned snapshot.** (1 week) Today every answer reads one pinned, sha256-checked snapshot, so the newest decision date is the snapshot's last day. A scheduled refresh (new snapshot, checks, retrain, then the backtest rerun on the new rows) would let a club use it on this summer's market while keeping every figure reproducible.
7. **Playing-style evidence.** (2 weeks with a licensed provider) Add event data (a licensed provider, since the free sources above were rejected) and test whether a measured style similarity predicts success; the EA-based "plays like" filter does not show that.
8. **Learn the weights per club.** (3 to 4 days, given the club's decisions) The defaults are tuned once, on the average 2018 and 2019 backtest question; fit lam and kappa per club from its own past decisions instead.
9. **Rescale the fit term.** (1 day) Scale it by something other than price (a fixed euro value of a fit, or the forecast value), or cap `lam` below 1 everywhere (the default is 0.5, but the sensitivity grid still tries 2, where the price weight turns negative), then rerun the backtest (51.1 minutes of window compute, `reports/backtest.md`, header) and compare budget spend and value created per euro.
10. **Panel: per-90 percentiles against the pick on the player page.** (1 day) Show where a player sits against the pick on passes, chances created, dribbles, tackles plus interceptions and duels, among players at his position in the covered leagues, as of the decision date (from the API-Football season totals already read by `backend/data/tactics`, under the same as-of rules).
11. **Panel: "who he beat" on the pick card.** (half a day) Name the higher scorers a filter kept out (over the age limit, over budget), stored at ask time, so the card can say why each lost; the follow-up agent already finds them for one player (`backend/agent/followup.py`).
12. **Panel: reply cards in the Transfer Agent chat.** (half a day) Store a display-safe part of each tool's output with the follow-up step (today only its summary is kept) and draw a compare table or why-not list from it, every figure cited.
13. **Panel: one Save button for the club profile.** (half a day) The club drawer saves each field on its own; one Save that checks every field first, and stops on the first refusal, is closer to how a club edits it.
14. **Operations.** (1 to 2 days) Re-host the pinned snapshot (for example as a release asset) so the fetch cannot break when upstream republishes; vendor the two web fonts (Plus Jakarta Sans, Graduate) so the panel works fully offline (HTMX is already vendored); record per-call LLM cost as its own row instead of per run.

## Open questions

- Is Transfermarkt market value the right target for a club, or should the objective weigh minutes and sporting output more? The value target is partly circular (`reports/backtest.md`, Caveats).
- Which scorecard does a club want: percentage growth, where Youngest wins, or value created per budget euro, where the agent wins? Probably it depends on the club (see One more month, item 3).
- What horizon does a club decide on? Everything here is 24 months.
- Is "no valuation 24 months on" really leaving the covered leagues, or a change in how often the source updates values?
- How should the price handle release clauses, contracts near expiry and fee-paid loans (`reports/backtest.md`, Caveats)?
- When the pick changes in most weight settings, as in the left-back example, should the agent show a set of near-equal picks instead of one?
- What should the agent do with clubs outside the covered leagues, whose questions have no target league?
