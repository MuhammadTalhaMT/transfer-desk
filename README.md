# Transfer Decision Agent

A club describes a recruitment problem in plain language ("we need a left back under 3M EUR who fits LaLiga"). The agent turns it into a typed optimisation problem, solves it with a trained value model and a MILP, checks the method against six past transfer windows, and explains the decision with a calibrated probability and a source for every figure. Anything that would leave the building waits in an approval queue.

Submission for SoccerSolver's "AI Engineer, Agents" challenge, option 4. Data: Transfermarkt via [transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), pinned snapshot `2026-06-12-c629edba` (valuations up to 2026-06-12, pinned 2026-11-24, see `data/manifest.json`).

## Quickstart (10-minute target)

You need [uv](https://docs.astral.sh/uv/) and an internet connection (the data download, the HTMX script the panel loads from unpkg.com, and the Anthropic API). uv installs Python 3.12 if it is missing (`.python-version`).

```sh
git clone <repo-url> transfer-decision-agent
cd transfer-decision-agent

uv sync                      # install the pinned dependencies
uv run tda fetch             # download the pinned snapshot and build its DuckDB
export ANTHROPIC_API_KEY="<your key>"
uv run tda serve             # control panel at http://localhost:8000
```

- `tda fetch` downloads 9 files, 115,304,362 bytes in total (`data/manifest.json`), checks each against its pinned sha256, and builds a read-only DuckDB under `data/`. Files already present with the right hash are not downloaded again.
- The Anthropic key is needed only for two steps: parsing the request into a Spec and writing the explanation. Scoring, solving, the backtest, the Queue, Runs and Backtest pages, the MCP server and the tests need no key. Without one, an ask returns an error card that says the key is missing and how to set it.
- The key is read from the `ANTHROPIC_API_KEY` environment variable of the shell that starts the app. The app never loads a `.env` file (`backend/cli.py`, `serve`; `backend/agent/orchestrator.py`, module docstring). Restart `tda serve` after setting it.
- On startup the panel trains the model bundle for the current decision month in the background (40 to 100 s, `backend/api/warm.py`); an ask that arrives first gets a "still training" message. `state/` is not in git, so a fresh clone always trains.
- Measured on 2026-11-24 (UTC) from a fresh clone with an empty uv cache, on one home connection (Apple silicon): clone 0.2 s; `uv sync` 7 min 10 s (426 MB of packages); `tda fetch` 26 s; the 2022 bundle about 60 s; the first live ask 5 min 7 s until the page showed anything. Total about 13.8 minutes, over the 10-minute target. Parse, data queries and solve took under 4 s of that ask; the rest was the written explanation. Since commits afb8e10 and c70f105 the answer renders as soon as the solve finishes and the explanation loads after it (240 s deadline, a Retry button if it fails), so the explanation no longer delays the answer. That flow was re-timed on 2026-11-25 (UTC) on the same machine with a warm install (not a fresh clone): the answer page returned in 4.0 s and the explanation in 9.3 s, and it passed the number check on the first attempt (`runs` rows 1 and 2 of a scratch state database; the left-back request in Quickstart, answered "Premier League" when the agent asked for the club's league). With a warm uv cache, `uv sync` is the step that shrinks most. On that fresh clone the first `tda serve` printed nothing for about 11 minutes; it was stopped and restarted (with `PYTHONUNBUFFERED=1` set) and came up in 2 s. The cause was not identified, nor whether the variable mattered, and those 11 minutes are not in the 13.8. If your first start sits silent for more than a minute or two, stop it and start it again.

Then, in the panel:

1. Set **Clock** (top bar) to `2022-07-01`. A "SIMULATED CLOCK" banner appears and the 2022 model bundle trains (another 40 to 100 s). Before you set it, the banner already shows `2026-06-12`: the snapshot ends there, so with no clock set every ask is decided as of that date.
2. On **Ask**, type `we need a left back under 3M EUR who fits LaLiga`. You get the parsed Spec, the formal problem (LP text), the shortlist, the confidence figures, the rigor block and its citations. Claude's written explanation fills in below the answer once it is ready.
3. Press **Reveal what happened by 2024-07-01** to see the pick's real value 24 months later.
4. Press **Watch this problem**, then **+30 d** in the top bar a few times. The replay advances through real dated valuation and transfer rows, re-solves the watch, and puts a proposal in **Queue** when the pick changes. A press that crosses into a new month trains that month's models inside the request (40 to 100 s), plus the explanation when the pick changes; the clock controls stay disabled until it finishes, and a second press elsewhere gets "a replay is already running". **+30 d** needs a set clock in the past.
5. In **Queue**, approve, edit or reject the drafts (every solved ask also queues a draft shortlist for the club). Approving writes `outbox/<id>.md`; nothing is sent.
6. **Runs** shows every run with its trigger, tokens, estimated cost, latency and the full tool-call trace. **Backtest** shows the walk-forward results.

Other commands (all in `backend/cli.py`):

| Command | What it does |
|---|---|
| `uv run pytest -q` | test suite (uses the fetched snapshot; no API calls) |
| `uv run tda backtest` | walk-forward backtest; resumes from checkpoints in `state/backtest/`. Window compute was 31.0 minutes in total (`reports/backtest.md`, line 3), so it is outside the 10 minutes; its outputs are committed in `reports/` |
| `uv run tda eval` | NL-to-Spec eval on `evals/nl_to_spec.jsonl` with the live model; billed, writes `reports/eval.md` with its own cost. The other two sets run through `run(cases_path, out_path)` in `evals/run_eval.py` |
| `uv run tda mcp` | MCP server on stdio for Claude Desktop or Claude Code |

## What it does

The request above, decided as of 1 July 2022:

1. **Parse.** Claude turns the text into a typed Spec: `sign_one`, one Left-Back, budget EUR 3,000,000, target league ES1, with the assumption "'fits LaLiga' read as the buying club playing in LaLiga (ES1)." The deterministic validator checks every field against the snapshot. Vague asks get a clarifying question; style asks ("plays like Alba") are refused as unsupported, with the measurable proxy offered.
2. **Formalise and solve.** Pool: 303 Left-Backs with 900+ minutes in the 365 days before the decision date. Objective: maximise expected 24-month value minus price, plus a fit term `lam x p_fit x price`, minus `kappa x downside`, subject to the budget. The fit term is scaled by price, so at the default `lam = 1` the net weight on price is `1 - p_fit`: a player with `p_fit = 0.9` costs a tenth of his price in the objective. Solved by PuLP with HiGHS.
3. **Answer.** Pick: Bjorn Meijer (FC Groningen, NL1, age 19), proxied price EUR 3,000,000, expected value in 24 months EUR 4,137,722 with an 80% range of EUR 1,650,545 to EUR 19,182,738, P(900+ LaLiga minutes next season) 0.678, P(beats the position pool) 0.832. Runner-up: Bradley Locko (Stade Reims, FR1, EUR 2,000,000). Deciding constraint, as the app states it: "budget: Oleg Reabciuk scores EUR 2,279,577 against EUR 1,927,317 for Bjorn Meijer but costs EUR 4,000,000, EUR 1,000,000 over the EUR 3,000,000 available."
4. **Rigor block.** Formulation as solved, sources, disagreements (none found for this pick), assumptions with what breaks them, and open questions, including: "The pick changes in 8 of 12 weight settings" and "Bjorn Meijer's adaptation rate into ES1 rests on 19 past movers from his league."
5. **Reveal.** Meijer's value went from EUR 3.0M to EUR 6.0M by 2024-06-04, log growth 0.69 against a Left-Back median of -0.26 over 248 valued players: he beat the pool. The runner-up did better: Locko went from EUR 2.0M to EUR 12.0M by 2024-06-03.

Source for steps 2 to 5: an offline run on 2026-11-24 of `run_request` with the parse step stubbed to the Spec in step 1 (the stub in `tests/agent/test_orchestrator.py`, which is also the expected Spec of the `pdf` case in `evals/nl_to_spec.jsonl`) and the real snapshot `2026-06-12-c629edba`, models and solver; the Reveal figures from `realised_outcome` in `backend/tools/reveal.py`. Models are seeded, so the panel should show the same figures; a live run adds Claude's own parse and explanation.

## Architecture

The diagram and one paragraph per component are in [docs/architecture.md](docs/architecture.md).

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
| Observability | `runs` (trigger, model, tokens including cache, estimated cost, latency, status, data_version) and `tool_calls` (arguments, result hash, rows, citations, duration); Runs and run-detail pages | `backend/store/schema.sql`, `backend/tools/registry.py` (`ToolLog`), `frontend/templates/runs.html`, `frontend/templates/run_detail.html` |
| Evaluation | NL-to-Spec eval on three sets with its own cost; walk-forward backtest with baselines, intervals and calibration | `evals/run_eval.py`, `backend/backtest/`, `reports/` |
| Real public data with citations | pinned, sha256-checked Transfermarkt snapshot; every figure carries table, row key, as-of date and data_version | `backend/data/fetch.py`, `backend/data/citation.py`, `backend/agent/rigor.py` |

## Results

### Backtest

From `reports/backtest.md` (snapshot `2026-06-12-c629edba`; windows as of 1 July 2020 to 2023; outcomes 24 months later; generated 2026-11-25). For each real fee-paid summer signing, the agent solves `sign_one` at the signing's position with the signing's own proxied price as the budget, and is compared with the real signing and four baselines from the same affordable pool. A difference counts as a lead only when its 95% cluster-bootstrap interval excludes zero; otherwise it is a tie. The headline, as the report states it (lines 11 to 19):

> - Against the clubs' real signings the agent leads them on median growth: +110.5% against +65.0% (+45.5 pp, 95% interval +26.2 to +78.5). Counting picks that left as losses it leads them: +90.5% against +60.0% (+30.5 pp, 95% interval +11.1 to +57.6).
> - Question by question the margin is thin. The agent's pick grew more than the real signing in 55.9% (52.6 to 59.1) of questions where both were still valued (more often than not), and in 51.8% (48.4 to 55.1) when a pick that left counts as a loss (no more often than a coin flip). Its picks leave the covered leagues more often than the real signings (9.8% against 3.1%; +6.7 pp, 95% interval +3.7 to +10.0).
> - Against the one-line rule "sign the youngest affordable player" the agent is statistically tied on growth, beat rate and hit rate, with leavers excluded and with leavers as losses. Leavers excluded: tie on median growth (+10.5 pp, 95% interval -52.4 to +46.7); share beating the position median (-0.7 pp, 95% interval -8.8 to +9.3); share beating the actual signing (-0.7 pp, 95% interval -7.0 to +5.6); ahead on none; behind on none. Leavers as losses: tie on median growth (+12.7 pp, 95% interval -40.0 to +50.0); share beating the position median (+3.5 pp, 95% interval -5.4 to +13.6); share beating the actual signing (+2.2 pp, 95% interval -4.2 to +8.6); ahead on none; behind on none.
> - Counted once per distinct pick, Youngest's median growth is +90.5% against the agent's +77.8% (agent minus Youngest -12.7 pp, 95% interval -38.5 to +7.1, tie).
> - Where the intervals support a real edge over Youngest: minutes share (+6.6 pp, 95% interval +0.5 to +13.3). Ties: share leaving the covered leagues (-4.9 pp, 95% interval -12.5 to +1.4); median regret (-0.50x, 95% interval -0.95 to +0.08). Behind: none. Regret with leavers as losses: ahead (-0.67x, 95% interval -1.11 to -0.16). Weighted once per distinct pick: ahead on share leaving the covered leagues (-13.1 pp, 95% interval -17.7 to -8.6); minutes share (+14.0 pp, 95% interval +10.1 to +17.7); tie on none; behind on median regret (+0.72x, 95% interval +0.32 to +1.21).
> - Against the other baselines: Highest MV: ahead on growth, beat rate and hit rate in both views; Most minutes: ahead on growth, beat rate and hit rate in both views; Random (1,000 draws): ahead on growth, beat rate and hit rate in both views.
> - squad_fill (769 club-windows, every strategy on the same shared budget), median portfolio growth with leavers as losses: the agent is ahead of the clubs' actual squads (+104.1 pp, 95% interval +31.4 to +178.4) and tied with Youngest (+53.3 pp, 95% interval -18.5 to +116.3). Agent squads lose a larger share of members than the actual squads (14.5% against 2.7%; +11.8 pp, 95% interval +6.1 to +19.0) and about the same share of members as Youngest, a tie (14.5% against 10.9%; +3.5 pp, 95% interval -3.1 to +11.9).
> - squad_fill against Youngest, valued members: +57.6 pp, 95% interval -15.7 to +117.7 (tie). The interval resamples players shared across club-windows (one agent pick sits in up to 58 portfolios). By window, the agent's median squad growth is above Youngest's in 4 of 4 headline windows; too few windows to test, so this is not evidence of a lead.
> - The agent reuses players: 3,346 questions are answered by 863 distinct (window, player) picks; the top 10% of picks (86) answer 36.2% of questions, one player up to 35. Youngest reuses more than the agent (12.6 questions per pick against 3.9). Every interval resamples a reused player as one block, on both sides of a comparison, so this reuse widens the intervals instead of counting as independent evidence.

Like for like, on the 1,298 questions whose real signing was in the agent's pool (`reports/backtest.md`, line 316, same snapshot and windows): agent minus actual signing on median growth is +75.0 pp (95% interval +49.2 to +93.3), and on share beating the actual signing +9.4 pp over a coin flip (95% interval +5.4 to +13.1).

Growth is ln(value 24 months on / as-of value) less the season median over the pool; price on both sides is the same proxy (as-of market value times a fee/value ratio fitted on fees before the decision date). Full definitions are at the end of `reports/backtest.md`.

### Calibration and coverage

From `reports/backtest.md` (snapshot `2026-06-12-c629edba`, outcomes 24 months after each window's 1 July as_of). `p_beat_pool` is P(24-month growth above the median of the same sub_position in the as-of pool | still valued at 24 months).

Reliability, whole pool, all windows 2018 to 2023 (lines 431 to 435):

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 12.4% | 13.8% | 3770 |
| 0.2 to 0.4 | 30.8% | 31.8% | 3465 |
| 0.4 to 0.6 | 50.4% | 53.7% | 5063 |
| 0.6 to 0.8 | 68.3% | 67.5% | 6842 |
| 0.8 to 1.0 | 83.1% | 78.5% | 1457 |

Reliability, the agent's own picks, all windows, one row per window and player (lines 408 to 412):

| Bin | Mean predicted | Observed | n |
|---|---:|---:|---:|
| 0.0 to 0.2 | 17.2% | 50.0% | 4 |
| 0.2 to 0.4 | 33.1% | 41.7% | 12 |
| 0.4 to 0.6 | 52.7% | 69.8% | 53 |
| 0.6 to 0.8 | 72.0% | 77.0% | 566 |
| 0.8 to 1.0 | 83.0% | 81.4% | 587 |

8.9% of 4,874 agent picks (every question) left the covered leagues and have no label; their mean predicted `p_left` was 6.0% (lines 414 to 415).

Expected calibration error by year group (lines 443 to 446):

| Prediction | ECE 2018 to 2020 | n | ECE 2021 to 2023 | n |
|---|---:|---:|---:|---:|
| p_beat_pool, whole pool | 0.031 | 10,519 | 0.015 | 10,078 |
| p_beat_pool, agent picks | 0.092 | 576 | 0.025 | 646 |
| p_fit, whole cohort | 0.037 | 11,526 | 0.010 | 11,889 |
| p_left, whole pool | 0.020 | 11,629 | 0.118 | 12,012 |

80% interval coverage of the CQR growth interval: 78.8% on the whole pool and 74.7% on the agent's picks, pooled over the headline windows 2020 to 2023 (line 169); 79.5% (n 20,603) and 73.7% (n 4,442) pooled over all windows 2018 to 2023 (line 469). The agent's picks are a selected subset (the solver favours high forecasts), so their intervals under-cover.

### Parsing eval

Natural-language requests scored field by field against labelled Specs, after the validator, with `claude-opus-5-5`, decision date 2022-07-01, run 2026-11-24 (`reports/eval*.md`).

| Set | Role | Field accuracy | Cases fully correct | Estimated cost | Source |
|---|---|---:|---:|---:|---|
| Dev (25 requests) | the set the parser prompt was built against | 174/174 (100.0%) | 25/25 | $0.2070 | `reports/eval.md` |
| Held-out v1 (30) | written blind, but some of its wording reached the parser during development (commits f9e7679, 790b0cb, b478e65), so it is now a seen regression set | 217/220 (98.6%) | 27/30 | $0.2792 | `reports/eval_heldout.md` |
| Blind v2 (30) | written by an agent that never read the prompt, the dev set or v1; 15 cases carry a club-profile memory line, 3 are not in English (commit 775f42a). This is the reported parsing score | 224/224 (100.0%) | 30/30 | $0.2431 | `reports/eval_blind_v2.md` |

The three held-out v1 misses are the only three cases in that file labelled `ok`. None names the buying club's league (expected `target_league` is null in `evals/nl_to_spec_heldout.jsonl`), and the validator asks for it whenever it is missing (`backend/agent/validator.py`, line 80: "Which league does your club play in?"). The app returned `needs_clarification`, which is what the current rules require, so these read as labels written before that rule rather than parser errors.

The eval scores parsing only. Explanations are not scored; they are guarded by a deterministic check (`llm.ungrounded_numbers`) that every number in them exists in the solver JSON in the same unit (a probability may be quoted as a percentage, an age or a count may not; money must match a money field), and that flags invented odds ("9 in 10") and ratios ("twice", "half the"). It is a membership check, not attribution: a real figure pinned on the wrong player still passes. The parser's own assumptions, clarification question and unsupported reason are checked the same way against the request text, and a parsed budget that is not a figure in the request is asked back (`llm.check_parsed`).

## Cost per run

Cost is recorded per run, not estimated after the fact: `_Meter` in `backend/agent/orchestrator.py` sums the tokens of every billed call in the run (including calls that failed after billing) and writes `runs.cost_usd`, using `backend/agent/cost.py` and the list-price table in `backend/config.py` (USD per million tokens for `claude-opus-5-5`: input 4.00, output 20.00, cache read 0.20, cache write 5.00; source noted there as Anthropic pricing, Nov 2026). The Runs page shows it per run. It is an estimate; actual billing may differ.

What has been measured so far:

- Parse step: the three eval runs above cost $0.2070 for 25 requests, $0.2792 for 30 and $0.2431 for 30 (`reports/eval.md`, `reports/eval_heldout.md`, `reports/eval_blind_v2.md`). Derived, not measured per run: $0.2070 / 25 = $0.0083, $0.2792 / 30 = $0.0093 and $0.2431 / 30 = $0.0081 per parse.
- Measured live ask (parse plus explain), one run: 4,121 input, 1,213 output and 4,584 cache-write tokens, $0.0637 (`runs` row 1 of the fresh-clone check on 2026-11-24 UTC, the left-back request in Quickstart). By subtraction from the parse figures above, the explain step is about $0.055 of that. One run is a single measurement, not an average. A second measurement on 2026-11-25 (UTC), with the answer-first flow: the parse that ended in the league question cost $0.0292 (81 input, 297 output, 4,584 cache-write tokens); the answered ask cost $0.0442, of which parse $0.0067 (reading the cached prompt) and explain $0.0376 (4,585 input, 961 output tokens, check passed, no rewrite). Total $0.0734 for the two asks (`runs` rows 1 and 2, `tool_calls` cost_usd).
- An ask is one parse call plus one explain call, or two explain calls when the first text quotes a number the check cannot find in the solver JSON and is rewritten once (`llm.explain`, at most two). Both are metered into the same run. A timed-out explain request is recorded at zero cost because no usage came back, although the API may have billed it.
- No LLM cost: the backtest, the Reveal, MCP tool calls, and any watch re-solve whose pick did not change, including the re-confirm draft after a new upstream snapshot (`explain_when` in `backend/scheduler/replay.py`). The six-hour background job never calls the model: when a re-solve's pick changes, its explanation is stored as pending and written once, when someone opens that run (`orchestrator.explain_run`). A replay step started from the panel (+30 d) explains a changed pick straight away.

## Data sources

**Used:** Transfermarkt data from [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets) (CC0-1.0), fetched as `.csv.gz` from the project's public R2 bucket (`upstream_base` in `data/manifest.json`). Snapshot `2026-06-12-c629edba`: nine tables (appearances, club_games, clubs, competitions, game_events, games, player_valuations, players, transfers), each pinned by sha256. The data_version is the last valuation date plus a hash of the file contents, so every run and citation names exactly which data it read.

Leakage rules (`.claude/rules/data-leakage.md`, checked by `tests/data/test_leaks.py`): present-day columns (current market value, current club, contract expiry, the club and league columns of `player_valuations`, the static league of `clubs`) are left out of the DuckDB entirely. Value at a date is the latest valuation before it; club at a date is the latest transfer or appearance before it; a club's league in a season comes from its domestic-league games.

**Rejected** (design doc `docs/superpowers/specs/2026-11-24-transfer-decision-agent-design.md`, section 4, checked 24 Nov 2026):

- FBref: lost its Opta advanced data on 20 Jan 2026, and scrapers hit CAPTCHAs.
- StatsBomb open data: about 35 LaLiga matches per season, too thin for a market model.
- FotMob: its terms forbid scraping.
- Understat: unreachable, and covers xG only.

With no event data, "fits LaLiga" means adaptation (will he play 900+ league minutes), not playing style.

## Assumptions and what breaks them

The first eight are attached to every answer by `backend/agent/rigor.py`; the rest come from the backtest caveats in `reports/backtest.md`.

| Assumption | Breaks if |
|---|---|
| Price is the as-of market value times the median fee/value ratio of fee-paid transfers before as_of. | the selling club prices above market (release clauses, contract length, bidding wars). |
| Value created is the median forecast of market value 24 months ahead minus price. | the club values sporting output over resale value, or holds the player for a different horizon. |
| The fit term refunds `lam x p_fit` of the price. In the backtest the agent's pick costs a median 92.3% of the budget, and at least 99% of it in 44.0% of questions; Youngest's pick costs a median 50.0% (`reports/backtest_cases.parquet`, sign_one, windows 1 July 2020 to 2023, 3,346 solved questions, snapshot `2026-06-12-c629edba`). | the club wants surplus (value created per euro), not gross value: the agent spends close to the whole budget. At `lam = 2` (a cell of the sensitivity grid) the price weight is `1 - 2 p_fit`, negative for `p_fit` above 0.5, so a dearer player scores higher. |
| Fit is P(900+ league minutes next season), learned from past movers and stayers. | the club's own depth chart differs from a typical club in that league; `p_fit` is not recalibrated. |
| Growth intervals and `p_beat_pool` are conditional on the player still being valued in 24 months. | the player leaves the covered leagues, which the backtest counts as its own outcome. |
| Weights lam and kappa are stated, not learned. | the club's risk appetite sits outside the swept grid (lam 0 to 2, kappa 0 to 1). |
| Sub-position and foot are the player's recorded ones, stable over his career. | the player has been retrained to a new position. |
| Models are trained once per month, on outcomes dated before the first of the decision month. | the market moved sharply between the first of the month and the decision date. |
| Wages, agent fees, contract length and injuries are not modelled. | any of them is decisive for the signing. |
| Transfermarkt market value is a fair measure of value. | it is a crowd estimate, so the target is partly circular; minutes share and paid fees are the outside checks. |
| The agent's backtest pick would have played and been valued as he was at his real club. | the buying club would have used him differently; agent picks are counterfactual. |
| A player with no valuation 24 months on has left the covered leagues. | the snapshot simply updated values less often in recent years (not verified either way). |

## What failed

Each item names its source in `reports/backtest.md` (snapshot `2026-06-12-c629edba`, windows 2020 to 2023 unless stated).

- **The agent ties a one-line rule.** Against "sign the youngest affordable player" it is statistically tied on growth, beat rate and hit rate, with leavers excluded and as losses (line 13). Counted once per distinct pick, Youngest's median growth is higher (+90.5% against +77.8%, still a tie, line 14), and the agent is behind Youngest on median regret in that view (+0.72x, 95% interval +0.32 to +1.21, line 95). In squad_fill it also ties Youngest (line 17). Most of the agent's edge over real signings could come from preferring young, cheap players.
- **Question by question, the edge over real signings is about a coin flip** once picks that left count as losses: 51.8% (48.4 to 55.1), a tie with 50% (lines 12 and 105). Weighted once per distinct pick, median growth against the real signing is also a tie (+13.2 pp, 95% interval +0.0 to +26.7, line 93). By window, 2020 and 2021 are ties with the real signings on median growth (lines 111 to 112).
- **The agent's picks leave the covered leagues more often**: 9.8% against 3.1% for the real signings in sign_one (line 12), and agent squads lose 14.5% of members against 2.7% for the clubs' actual squads (line 17).
- **Most real signings were not in the agent's pool.** The agent chooses only from players with 900+ minutes in the prior year. In the headline windows only 29.4% to 40.3% of real signings were in that pool (Windows table, lines 179 to 182); 2,048 of 3,346 questions had a real signing from outside it (line 277). The like-for-like row above is the fair comparison.
- **Pick reuse.** 3,346 questions are answered by 863 distinct picks; one player answers up to 35 questions (line 19). The effective sample is the number of distinct picks, and the intervals are wide because of it.
- **Minutes.** The agent's picks play less than the "most minutes" baseline's (behind by 11.9 pp, line 72), and in squad_fill (behind by 14.9 pp, line 363).
- **Confidence is overstated on early windows.** Picks given 0.8 to 1.0 beat the pool 81.4% of the time against 83.0% predicted (line 412), but agent-pick ECE is 0.092 in 2018 to 2020 against 0.025 in 2021 to 2023 (line 444), and 0.186 in 2020 alone (line 454). The 80% interval covers 74.7% of the agent's picks in the headline windows (line 169).
- **`p_left` calibrates badly in recent years**: ECE 0.118 for 2021 to 2023 (line 446), 0.157 in 2022 and 0.192 in 2023 (lines 456 to 457). The share of pool players with no valuation 24 months on rose to 18.7% (2022) and 24.1% (2023), and the cause is not verified (line 495).
- **Two modelling choices were made on headline years**: `p_beat_pool` conditional on still being valued, and `p_fit` shipped uncalibrated, were chosen on 2021 to 2023 ECE (line 491). The ECE split by year group lets a reader check them, but cannot separate tuning from thinner early training.
- **The squad_fill baselines are greedy**; the agent optimises all slots jointly, so a jointly optimised baseline could do better (line 496).
- **The example pick is fragile to its weights.** For the left-back request, the pick changes in 8 of 12 weight settings, and the runner-up grew more than the pick (see What it does).
- **Live cost per ask is measured twice**: $0.0637 on 2026-11-24 and $0.0734 for an ask plus its clarification on 2026-11-25 (see Cost per run); the spread across requests is unknown.

## One more month

- **Playing-style fit.** Add event data (a licensed provider, since the free sources above were rejected) so "plays like Alba" becomes a measured similarity instead of an unsupported request.
- **Beat the simple rule, or say why not.** Add age and price structure explicitly to the value model and test whether the agent then separates from Youngest; add a jointly optimised squad_fill baseline.
- **Model leaving.** Put `p_left` into the objective as a cost and recalibrate it on recent windows, and find out whether the rising "left" share is players leaving or valuations updating less often.
- **Widen the pool.** Score players under 900 minutes (most real signings come from there) with a separate model and its own calibration.
- **Wages and contracts.** Add a wage and contract-length source so value created is net of the full cost of a signing.
- **Rescale the fit term.** Scale it by something other than price (a fixed euro value of a fit, or the forecast value), or cap `lam` below 1, then rerun the backtest (31 minutes of window compute) and compare budget spend and value created per euro.
- **Learn the weights.** Fit lam and kappa per club from its past decisions instead of stating them.
- **Operations.** Re-host the pinned snapshot (for example as a release asset) so the fetch cannot break when upstream republishes; vendor HTMX so the panel works offline; record per-call LLM cost as its own row instead of per run.

## Open questions

- Is Transfermarkt market value the right target for a club, or should the objective weigh minutes and sporting output more? The value target is partly circular (`reports/backtest.md`, line 497).
- How much of the edge over real signings is youth and price rather than the model? The tie with Youngest says it could be most of it.
- What horizon does a club decide on? Everything here is 24 months.
- Is "no valuation 24 months on" really leaving the covered leagues, or a change in how often the source updates values?
- How should the price proxy handle release clauses, contracts near expiry and fee-paid loans (`reports/backtest.md`, line 498)?
- When the pick changes in most weight settings, as in the left-back example, should the agent show a set of near-equal picks instead of one?
- What should the agent do with clubs outside the covered leagues, whose questions have no target league (`reports/backtest.md`, line 500)?
