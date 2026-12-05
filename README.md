# Transfer Decision Agent

An AI agent that turns a club's plain-language recruitment request ("we need a left back under 3M EUR who fits LaLiga") into a formal optimisation, solves it with trained models and a MILP on data as of the decision date, and explains the pick with a calibrated confidence and a source for every figure.

![One question answered: the parsed problem, the pick with its value range and confidence, and the sources](docs/media/ask.gif)

## Live demo

**https://transferdesk.aiwithtalha.com**, no login, nothing to install.

- It runs this repository's code on the same pinned data. The clock is fixed at 1 July 2022, so every answer uses only data from before that date and **Reveal what happened** can show the next two years.
- Claude reads the questions and writes the explanations under a cap of USD 1.00 of API spend per UTC day (`TDA_DAILY_CAP_USD` on the server). Before each Claude request the server sets aside the most that request could cost and settles it at the real cost when the answer comes back: USD 0.18 for reading a question, 0.22 for an explanation and 0.18 for a follow-up step (Opus list prices in `backend/config.py`, Nov 2026; budgets in `backend/agent/llm.py` and `backend/agent/followup.py`, sized from the largest output in the stored runs, read 2026-12-06). Once the spend settled that day passes USD 0.78, which leaves no room for the largest set-aside (an explanation), questions, explanations and follow-ups all go to the built-in rule reader together until midnight UTC (`backend/agent/spend_cap.py`). The page says so. When other visitors' requests in flight hold the rest of the cap for more than 15 s, the built-in reader answers that one and the page says Claude is busy. Each run's cost is shown in **Activity**; see [Cost per run](#cost-per-run).
- Shared demo: everyone sees the same answers. It resets every night at 00:00 UTC.
- Injury history and the API-Football lookups are off there (see [Data sources](#data-sources)). To move the clock, watch a problem over time or use your own key, run it locally.

## What makes it hard

- **Turning loose language into a problem a solver can trust.** Claude parses the request into a typed Spec (objective, constraints, variables). A deterministic validator checks every field against the data and asks back when the request is vague. The LLM never picks players or produces numbers: any figure in its explanation that is not in the solver output is rejected. ([spec.py](backend/agent/spec.py), [validator.py](backend/agent/validator.py), [llm.py](backend/agent/llm.py) `ungrounded_numbers`)
- **Never seeing the future.** Every tool takes an `as_of` date, models are retrained for each decision date on rows dated before it, and present-day columns are kept out of the database. One future row in training would make the backtest worthless, so tests check it. ([data-leakage.md](.claude/rules/data-leakage.md), [test_leaks.py](tests/data/test_leaks.py))
- **Proving it on real decisions.** A walk-forward backtest (windows as of 1 July 2018 to 2023) puts each real summer signing's question to the agent and compares its pick with what the club did and with simple baselines, with bootstrap intervals. The confidence is calibrated: an isotonic P(beats the position pool) and a conformal 80% growth interval, with reliability and coverage tables. ([backend/backtest/](backend/backtest/), [beat.py](backend/models/beat.py), [Calibration](reports/backtest.md#calibration))

## Results

**Headline.** On 6,511 real summer signings (2020 to 2023), the agent's picks created EUR 0.38 of market value per budget euro over two years; the clubs' actual signings created EUR 0.12. The gap is 0.26 (95% interval 0.18 to 0.35; [reports/backtest.md](reports/backtest.md), "Value per budget euro", snapshot 2026-06-12, generated 2026-11-26). That metric is close to the solver's own objective, and head to head it is a coin flip (50.8%), as the lines below the table show.

Source, unless a line says otherwise: [reports/backtest.md](reports/backtest.md), sections "Headline" and "What the agent is and is not better at", snapshot `2026-06-12-c629edba`, windows as of 1 July 2020 to 2023, outcomes 24 months later, generated 2026-11-26. One fee model prices both sides; the budget is the real signing's price. Growth is net of the season median and leaves out picks that left, which the last column counts.

| Strategy (6,511 questions) | Value per budget EUR | Median 2-year growth | Minutes share | Left covered leagues |
|---|---:|---:|---:|---:|
| Agent | 0.384 | +53.8% | 39.3% | 11.3% |
| Clubs' actual signing | 0.121 | +33.3% | 38.7% | 8.6% |
| Youngest affordable player | 0.082 | +87.5% | 31.3% | 15.6% |
| Random affordable player | not computed | +1.0% | 31.5% | 29.9% |

Value per budget EUR is the sum of (value 24 months on minus price) over the sum of budgets, a leaver counting as 0 (section "Value per budget euro"). It is close to the solver's objective, so minutes share is the outside check. The target is Transfermarkt's crowd estimate, not on-pitch quality.

- **Head to head it is a coin flip.** The agent's pick grew more than the real signing in 50.8% of questions (48.4 to 53.1), counting a tie as a loss ([tie split](docs/details.md#backtest)).
- **On fee-paid signings it is behind.** Where the real signing paid a fee (2,046 questions), the pick beats him in only 46.7% (43.6 to 49.9). Any lead comes from free moves, loans and undisclosed fees ([What failed](docs/details.md#what-failed)).
- **The youngest-player rule wins on percentage growth.** The agent is 33.7 pp behind it on median growth (-73.4 to -8.4), and ahead on value per budget euro and minutes share (+8.0 pp, +3.4 to +12.0).
- **Its picks leave the covered leagues more often**: 11.3% against 8.6% (+2.7 pp, +0.5 to +5.2), partly because of how the questions were chosen.

**Calibration and parsing.** The 80% growth intervals cover 80.3% of the pool and 78.7% of the agent's picks (section "Coverage"). On 30 held-out requests, not fully blind ([Parsing eval](docs/details.md#parsing-eval)), Claude read 224/224 fields right and the keyless reader 185/224 ([eval_blind_v2.md](reports/eval_blind_v2.md), [eval_offline.md](reports/eval_offline.md), run 2026-11-26).

Squad fill, full tables and intervals: [Results](docs/details.md#results).

## Architecture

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

| Part | What it does | Where |
|---|---|---|
| Solve | Quantile value model plus a PuLP/HiGHS MILP for one signing or several slots under one budget. | [value.py](backend/models/value.py), [milp.py](backend/solver/milp.py) |
| Proactivity | A job every 6 hours checks the upstream dataset and re-solves watched problems; the replay clock (+30 d) replays real dated rows. A proposal is queued only when a pick changes. | [backend/scheduler/](backend/scheduler/) |
| Human in the loop | Approve, edit or reject in the Approvals page only. "Send" writes `outbox/<id>.md`; nothing leaves. The MCP server has no approve tool. | [approvals.py](backend/approvals/approvals.py), [server.py](backend/mcp_server/server.py) |
| Observability | Every run stores trigger, tokens, cost, latency and the full tool-call trace; the Activity page shows them. | [schema.sql](backend/store/schema.sql), [runs.html](frontend/templates/runs.html) |
| Evaluation | Parsing eval on three request sets, a follow-up eval, an offline-reader eval and the backtest. | [evals/](evals/), [reports/](reports/) |
| Cited data | Pinned, sha256-checked snapshot. Every figure carries table, row key, as-of date and data version. | [citation.py](backend/data/citation.py), [manifest.json](data/manifest.json) |

One paragraph per component: [docs/architecture.md](docs/architecture.md).

## Quickstart

You need [uv](https://docs.astral.sh/uv/) and an internet connection. uv installs Python 3.12 if it is missing.

```sh
git clone https://github.com/MuhammadTalhaMT/transfer-desk.git transfer-decision-agent && cd transfer-decision-agent
uv sync                              # pinned dependencies
uv run tda fetch                     # pinned data, sha256-checked, builds the DuckDB
export ANTHROPIC_API_KEY="<your key>"  # optional, see below
uv run tda serve                     # panel at http://localhost:8000
```

- **Without a key**, skip the `export`. The whole panel works: the offline reader parses the request with patterns and the explanation becomes a summary from the figures. Check its "Understood as" chips, since it is less accurate (see [Results](#results)).
- `uv run tda serve --demo` (after `tda fetch`) opens a throwaway copy of the stored demo runs with their explanations, no key needed. Your own state is not touched.
- The key is read from the shell only; the app never loads a `.env` file. `uv run pytest -q` runs the tests with no API calls.
- **Time.** About 3.6 min from a fresh clone (2026-11-28); a slow connection mainly stretches `uv sync` ([details](docs/details.md#quickstart-10-minute-target)).

Then, in the panel (pages in the left sidebar: Ask, Approvals, Track record, Replay, Activity):

1. (local run) Open the clock menu at the foot of the sidebar, pick `1 July 2022` in the date picker and press **Save**. A SIMULATED CLOCK strip appears and that month's models train (40 to 100 s, `backend/api/warm.py`).
2. On **Ask**, type `we need a left back under 3M EUR who fits LaLiga`. You get the parsed Spec, the formal problem, the pick and runner-up, the confidence and the sources. Press **Change this pick** to open the Transfer Agent and ask "what if the budget is 5M?" or "why not X?".
3. Press **Reveal what happened by 2024-07-01** to see the pick's real value 24 months later.
4. (local run) The left-back pick holds, so ask `we need a left winger under 6M EUR who fits LaLiga`, press **Watch this problem**, then **+30 d** in the clock menu. With Claude reading it, its pick changed at +30 d when checked on 2026-11-29. When a pick changes, a draft lands in **Approvals** and **Activity** shows the cost and trace. Without a key, use another question: [Seeing a watch change](docs/details.md#seeing-a-watch-change).

## Data sources

- Transfermarkt via [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), CC0-1.0. Snapshot `2026-06-12-c629edba`, nine tables pinned by sha256 in `data/manifest.json`.
- EA FC ratings (FIFA 15 to 23) from [jsulz/FIFA23](https://huggingface.co/datasets/jsulz/FIFA23): MIT on the compilation only, ratings are EA's. "Plays like" filter and player profile only.
- Injury history from [salimt/football-datasets](https://github.com/salimt/football-datasets): no licence stated. Profile only, never a model input (survivor-biased). Off in the public demo.
- Citizenship from [Wikidata](https://www.wikidata.org/wiki/Property:P2446), CC0. Non-EU cap only.
- Odds from [football-data.co.uk](https://www.football-data.co.uk/data.php): private use only. Tested as a feature, not adopted.
- Football Manager Wonderkids lists from [FMScout](https://www.fmscout.com), read through [Wayback Machine](https://web.archive.org) captures dated before each decision date. Tested as a feature, not adopted ([reports/fm.md](reports/fm.md)).
- Player photos and club crests from [API-Football](https://www.api-football.com/documentation-v3)'s media server, loaded by id. Display only.
- Optional: the API-Football API, with your own key and its terms. Display only. Off in the public demo.

External files pinned 26 Nov 2026. Rejected sources and why: [Data sources](docs/details.md#data-sources).

## Assumptions and limits

- **Pool:** players with 900+ league minutes in the year before the decision. Breaks for academy players and signings from uncovered leagues, where the agent does worst.
- **Price:** market value times a fitted fee/value ratio. Breaks with release clauses, contracts near expiry or bidding wars.
- **Value:** the median forecast of Transfermarkt value 24 months on, minus price. Breaks if the club values sporting output over resale, or holds for a different horizon.
- **Fit:** P(900+ league minutes next season). Breaks if the club's depth chart differs from a typical club in that league.
- **14 leagues:** the backtest scores the 14 top divisions with games from 2012. The other 17 in the snapshot start in 2024, and second divisions are missing. Breaks if the agent does better or worse there.
- **Not modelled:** wages, agent fees, contract length and injuries. A pick with no valuation 24 months on counts as having left.

The counts behind these, the late 2020 window, real signings priced as a sale from the buyer to itself, and what breaks each one: [Assumptions](docs/details.md#assumptions-and-what-breaks-them), [open questions](docs/details.md#open-questions).

## Cost per run

A live ask (parse plus explanation) cost $0.043 to $0.105 in the four asked runs stored in `demo/demo_state.db` (recorded 2026-12-05 UTC, `runs.cost_usd` where `trigger = 'user'`). A watch re-solve reuses its stored Spec, so it makes no parse call; when its pick changes, only its explanation is billed. Building the whole seed, the replayed re-solves included, cost $0.308 (same file, the sum of `runs.cost_usd`). A parse alone is about $0.009 to $0.010 (derived from [eval.md](reports/eval.md) and the two held-out reports, run 2026-11-26). The backtest, the Reveal, MCP calls and the keyless mode cost $0. List prices and how cost is metered: [Cost per run](docs/details.md#cost-per-run).

## How I built this

Built for an AI engineer hiring challenge at a football analytics startup.

Built from 24 to 28 Nov 2026 with Claude Code as the pair programmer. The parts that kept it honest:

1. **Design before code.** Each large change started as a written design in [docs/specs/](docs/specs/) (the agent, the data upgrade, the beat floor, leaving and calibration, tactical fit), then a task plan.
2. **Contracts first, then parallel work.** The Spec model, the SQLite schema and the tool signatures (every tool takes `as_of`) were written one at a time. After that, parallel agents each owned their own files, so no two edited the same code. I ran the full suite and made each commit, each with What, Why, Verified and Limits.
3. **Leakage as a rule, not a hope.** [.claude/rules/data-leakage.md](.claude/rules/data-leakage.md) states the as-of discipline, and [test_leaks.py](tests/data/test_leaks.py) checks it, because one future row in training would make the backtest worthless.
4. **Tests first, no API calls.** About 2,600 tests, all run with no keys set (counted by `uv run pytest --collect-only -q`, 2026-12-06).
5. **Numbers from reports.** Every figure in this README names the generated report it comes from; review agents read the larger changes before they were committed.

What did not work is written down too: [What failed](docs/details.md#what-failed).

## Links

- Full technical write-up: [docs/details.md](docs/details.md)
- Reports: [reports/](reports/)
- Design spec: [docs/specs/2026-11-24-transfer-decision-agent-design.md](docs/specs/2026-11-24-transfer-decision-agent-design.md)
