**English** · [Español](README.es.md)

# Transfer Decision Agent

A club describes a recruitment need in plain words ("we need a left back under 3M EUR who fits LaLiga"); the agent turns it into a formal optimisation, solves it with a trained value model and a MILP on data as of the decision date, and explains the pick with a calibrated confidence and a source for every figure.

**Headline.** For every euro of budget, the agent's picks created EUR 0.38 of market value over two years; the players the clubs actually signed created EUR 0.12. That is on 6,511 real summer signings from 2020 to 2023, with the same budget and the same price model on both sides, and a pick that left the covered leagues counted as worth nothing (agent ahead by EUR 0.26 per budget euro, 95% interval 0.18 to 0.35; [reports/backtest.md](reports/backtest.md), section "Value per budget euro", snapshot 2026-06-12, generated 2026-11-26). This is close to what the solver maximises (forecast value minus price), so the agent is partly graded on its own objective, and clubs also sign for other reasons; the outside check is minutes share, where the agent's picks play as much as the real signings (39.3% against 38.7%) and more than the youngest-player rule (+8.0 points). On percentage growth the lead is narrower, and head to head it is close to a coin flip: see [Results](#results-honest) for where it holds and where it is a tie.

**Built to take xTV.** The solver ranks players on a value forecast (`ev_i` and `downside_i` in [milp.py](backend/solver/milp.py)) that it reads as plain inputs. Swapping in SoccerSolver's Expected Transfer Value means replacing that one model ([value.py](backend/models/value.py)); the solver, the backtest and the panel stay as they are, and the same 6,511 questions would then score xTV-driven picks.

Submission for SoccerSolver's "AI Engineer, Agents" challenge, option 4.

## Live demo

Try it without installing anything: **https://transferdesk.aiwithtalha.com**

| Login | |
|---|---|
| User | `soccersolver` |
| Password | `LtGYAppg8WnLHqrz20l15rMB` |

- It runs this repository's code on the same pinned data, with a live Anthropic key, so asks are read and explained by Claude (about 5 to 7 US cents each, shown in **Activity**).
- The clock is set to 1 July 2022, so every answer uses only data from before that date and **Reveal what happened** can show the next two years.
- Visitors share one clock, one set of runs and one Approvals queue: what you ask, approve or replay, the next visitor sees.
- Follow the four steps under [Quickstart](#quickstart) from "Then, in the panel", starting at step 2.

## What the challenge asked for, and where it is

| Ask | How it is met | Where |
|---|---|---|
| Formalise | Claude parses the request into a typed Spec (objective, constraints, variables). A deterministic validator checks every field against the data and asks back when the request is vague. | [spec.py](backend/agent/spec.py), [validator.py](backend/agent/validator.py) |
| Solve | Quantile value model plus a PuLP/HiGHS MILP. The LLM never picks players or produces numbers; any figure in its explanation that is not in the solver output is rejected. | [value.py](backend/models/value.py), [milp.py](backend/solver/milp.py), [llm.py](backend/agent/llm.py) (`ungrounded_numbers`) |
| Backtest | Walk-forward, windows as of 1 July 2018 to 2023, models retrained per window on rows dated before it. Present-day columns are kept out of the database; tests check it. | [backend/backtest/](backend/backtest/), [test_leaks.py](tests/data/test_leaks.py), [backtest.md](reports/backtest.md) |
| Calibrated confidence | Isotonic-calibrated P(beats the position pool) and a conformal 80% growth interval, with reliability tables. | [beat.py](backend/models/beat.py), [Calibration](reports/backtest.md#calibration) |
| Architecture diagram | Below, with one paragraph per component in the architecture doc. | [docs/architecture.md](docs/architecture.md) |
| Proactivity | A job every 6 hours checks the upstream dataset and re-solves watched problems; the replay clock (+30 d) replays real dated rows. A proposal is queued only when a pick changes. | [backend/scheduler/](backend/scheduler/) |
| Human in the loop | Approve, edit or reject in the Approvals page only. "Send" writes `outbox/<id>.md`; nothing leaves. The MCP server has no approve tool. | [approvals.py](backend/approvals/approvals.py), [server.py](backend/mcp_server/server.py) |
| Observability, cost per run | Every run stores trigger, tokens, cost, latency and the full tool-call trace; the Activity page shows them. | [schema.sql](backend/store/schema.sql), [runs.html](frontend/templates/runs.html) |
| Evaluation | Parsing eval on three request sets, a follow-up eval, an offline-reader eval and the backtest. | [evals/](evals/), [reports/](reports/) |
| Cited public data | Pinned, sha256-checked snapshot. Every figure carries table, row key, as-of date and data version. | [citation.py](backend/data/citation.py), [manifest.json](data/manifest.json) |

## Quickstart

You need [uv](https://docs.astral.sh/uv/) and an internet connection. uv installs Python 3.12 if it is missing.

```sh
git clone https://github.com/MuhammadTalhaMT/transfer-desk.git transfer-decision-agent && cd transfer-decision-agent
uv sync                              # pinned dependencies
uv run tda fetch                     # pinned data, sha256-checked, builds the DuckDB
export ANTHROPIC_API_KEY="<your key>"  # optional, see below
uv run tda serve                     # panel at http://localhost:8000
```

- **Without a key**, skip the `export`. The whole panel works: the offline reader parses the request with patterns and the explanation becomes a summary from the figures. Check its "Understood as" chips, since it is less accurate (see Results).
- `uv run tda serve --demo` (after `tda fetch`) opens a throwaway copy of three stored live runs with their explanations, no key needed. Your own state is not touched.
- The key is read from the shell only; the app never loads a `.env` file. `uv run pytest -q` runs the tests with no API calls.
- **Time.** The target is 10 minutes. From a fresh clone with an empty uv cache (2026-11-28), setup plus the 2022 models and a first answer from the offline reader took about 3.6 minutes. The live ask with a key was not timed, and a slower connection mainly stretches `uv sync`, which took 7 min 10 s on 2026-11-24 ([details](docs/details.md#quickstart-10-minute-target)).

Then, in the panel (pages in the left sidebar: Ask, Approvals, Track record, Replay, Activity):

1. Open the clock menu at the foot of the sidebar, pick `1 July 2022` in the date picker and press **Save**. A SIMULATED CLOCK strip appears and that month's models train (40 to 100 s, `backend/api/warm.py`).
2. On **Ask**, type `we need a left back under 3M EUR who fits LaLiga`. You get the parsed Spec, the formal problem, the pick and runner-up, the confidence and the sources. Press **Change this pick** to open the Transfer Agent and ask "what if the budget is 5M?" or "why not X?".
3. Press **Reveal what happened by 2024-07-01** to see the pick's real value 24 months later.
4. Press **Watch this problem**, then **+30 d** in the clock menu. When the pick changes, a draft lands in **Approvals** to approve, edit or reject. **Activity** shows tokens, cost and the trace. The left-back pick above holds for 90 days, so nothing new appears for it. To see a change on the live demo (Claude reads the question), ask `we need a left winger under 6M EUR who fits LaLiga` and watch that one: its pick changed at +30 d when checked there on 2026-11-29. Without a key, ask `we need a striker under 10M EUR who fits Serie A` instead: with the keyless reader 5 of 8 test questions, this one included, changed within 30 days on macOS and on the Linux server (7 on macOS). Claude and the keyless reader can turn the same words into slightly different constraints, so a question that changes under one may hold under the other. Which player comes in can differ between machines: close calls can turn on tiny numerical differences, so the names are not given here.

## Results, honest

Source for this section, unless a line says otherwise: [reports/backtest.md](reports/backtest.md), sections "Headline" and "What the agent is and is not better at", snapshot `2026-06-12-c629edba`, windows as of 1 July 2020 to 2023, outcomes 24 months later, generated 2026-11-26. Prices on both sides come from the same fee model; the agent's budget is the real signing's price. Growth is net of the season's median; picks that left the covered leagues are excluded from growth and counted in the last column.

| Strategy (6,511 questions) | Value per budget EUR | Median 2-year growth | Minutes share | Left covered leagues |
|---|---:|---:|---:|---:|
| Agent | 0.384 | +53.8% | 39.3% | 11.3% |
| Clubs' actual signing | 0.121 | +33.3% | 38.7% | 8.6% |
| Youngest affordable player | 0.082 | +87.5% | 31.3% | 15.6% |
| Random affordable player | not computed | +1.0% | 31.5% | 29.9% |

Value per budget EUR is the sum of (value 24 months on minus price) over the sum of budgets, a pick that left counting as worth 0 (section "Value per budget euro"). It is close to what the solver maximises, so the agent is partly scored on its own objective; minutes share is the outside check.

- **The lead over the clubs is thin.** Question by question, the agent's pick grew more than the real signing in 50.8% of cases (48.4 to 53.1): a coin flip. Split three ways over the 5,361 questions where both players have a 24-month value, the pick was ahead in 2,721 (50.8%), level in 361 (6.7%) and behind in 2,279 (42.5%); 285 of the ties are the agent picking the real signing himself. The rate counts a tie as a loss, which biases it against the agent ([reports/backtest_cases.parquet](reports/backtest_cases.parquet), generated 2026-11-26, sign_one, solved questions, counted 2026-11-28). Counting picks that left as losses, median growth is a tie (+8.3 pp, 95% interval +0.0 to +25.0).
- **On fee-paid signings the agent is behind.** In the 2,046 of these questions whose real signing paid a fee, median growth is a tie (+4.4 pp, -12.4 to +22.2), but the pick beats the real signing in only 46.7% (43.6 to 49.9) and leaves the covered leagues more often (7.0% against 2.7%). Split three ways over the 1,858 of them where both players have a 24-month value: ahead in 867 (46.7%), level in 190 (10.2%), behind in 801 (43.1%); 166 of the ties are the agent picking the real signing himself, and counting ties as losses biases the 46.7% against the agent (same parquet, counted 2026-11-28). So any lead comes from moves with no recorded fee: free moves, loans and undisclosed fees. A separate backtest of 3,365 fee-paid signings by any buyer agrees: a tie on growth, 47.0% against the real signing, 10.7% against 3.1% leaving (sections "Headline questions whose real signing paid a fee" and "Fee-paid questions only"). That 47.0% uses the same tie rule; its ties were not counted.
- **A one-line rule wins on percentage growth.** "Sign the youngest affordable player" beats the agent on median growth (agent behind by 33.7 pp, -73.4 to -8.4). The agent wins on euros created per budget euro (0.384 against 0.082; section "Value per budget euro") and on minutes share (+8.0 pp, +3.4 to +12.0).
- **Its picks leave the covered leagues more often** than the real signings: 11.3% against 8.6% (+2.7 pp, +0.5 to +5.2). Part of that gap is how the questions were chosen (section "Caveats").
- **Filling several slots under one budget (squad_fill) is a tie** with the clubs' actual squads (+34.3 pp, -19.4 to +88.9, 771 club-windows), and agent squads lose more players (16.1% against 2.7%).
- **It measures market value, not on-pitch quality.** The target is Transfermarkt's crowd estimate; minutes share is the only playing-time check, and there is no event data, so "fits LaLiga" means "likely to play 900+ league minutes", not playing style.

**Calibration.** The 80% growth intervals cover 80.3% of the pool and 78.7% of the agent's picks (section "Coverage", same windows). **Parsing.** On a held-out set of 30 requests (written blind, but one of its phrases was in the parser prompt when it was scored and others have reached the parser code since; see [Parsing eval](docs/details.md#parsing-eval)), Claude read 224/224 fields right and the keyless offline reader 185/224 (82.6%) ([eval_blind_v2.md](reports/eval_blind_v2.md), [eval_offline.md](reports/eval_offline.md), run 2026-11-26, decision date 2022-07-01).

Full tables, intervals and what failed: [docs/details.md, Results](docs/details.md#results) and [What failed](docs/details.md#what-failed).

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

## Cost per run

A live ask (parse plus explanation) cost $0.0450 to $0.0697 in the three runs stored in `demo/demo_state.db` (recorded 2026-11-26, `runs.cost_usd`), at list prices in `backend/config.py` (USD per million tokens: input 4.00, output 20.00, cache read 0.20, cache write 5.00; Anthropic pricing, Nov 2026). A parse alone is about $0.009 to $0.010 (derived from [eval.md](reports/eval.md) and the two held-out reports, run 2026-11-26). The backtest, the Reveal, MCP calls and the keyless mode cost $0. Details: [Cost per run](docs/details.md#cost-per-run).

## Data sources

- Transfermarkt via [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), CC0-1.0. Snapshot `2026-06-12-c629edba`, nine tables pinned by sha256 in `data/manifest.json`.
- EA FC ratings (FIFA 15 to 23) from [jsulz/FIFA23](https://huggingface.co/datasets/jsulz/FIFA23): MIT on the compilation only, ratings are EA's. "Plays like" filter and player profile only.
- Injury history from [salimt/football-datasets](https://github.com/salimt/football-datasets): no licence stated. Profile only, never a model input (survivor-biased).
- Citizenship from [Wikidata](https://www.wikidata.org/wiki/Property:P2446), CC0. Non-EU cap only.
- Odds from [football-data.co.uk](https://www.football-data.co.uk/data.php): private use only. Tested as a feature, not adopted.
- Football Manager Wonderkids lists from [FMScout](https://www.fmscout.com), read through [Wayback Machine](https://web.archive.org) captures dated before each decision date. Tested as a feature, not adopted ([reports/fm.md](reports/fm.md)).
- Player photos and club crests from [API-Football](https://www.api-football.com/documentation-v3)'s media server, loaded by id. Display only.
- Optional: the API-Football API, with your own key and its terms. Display only.

External files pinned 26 Nov 2026. Rejected sources and why: [Data sources](docs/details.md#data-sources).

## Assumptions and limits

- **Pool** is players with 900+ league minutes in the year before the decision, about 10 full games; public analyses use cutoffs from about 500 to 1,000 minutes ([Sportmonks](https://www.sportmonks.com/glossary/goals-per-90-minutes/), [DataMB](https://datamb.football/glossary), checked 2026-11-28). The sweep tried 450 to 1,800 and the beat rate moved by under 2 points ([sweep.md](reports/sweep.md)). Breaks for academy players and signings from leagues the data does not cover, which is where the agent loses to real signings (45.6% against 56.6% inside the pool; [backtest.md](reports/backtest.md), Subsets).
- **Price** is market value times a fitted fee/value ratio. Breaks with release clauses, contracts near expiry or bidding wars.
- **Value** is the median forecast of Transfermarkt value 24 months on, minus price. Breaks if the club cares more about sporting output than resale, or holds for a different horizon.
- **Fit** is P(900+ league minutes next season). Breaks if the club's depth chart differs from a typical club in that league.
- **No valuation after 24 months** is read as leaving the covered leagues. Breaks if the source simply updated values less often; this share rose to 24.1% of the 2023 pool, cause not verified (reports/backtest.md, Caveats).
- **The backtest covers 14 leagues.** The snapshot has 31 top divisions, but 17 of them (Brazil, MLS, Saudi Arabia and Austria among them) have games only from the 2024 season, so none of their windows has a known 24-month outcome yet; the 14 with games from 2012 are the ones scored (`games` table, snapshot `2026-06-12-c629edba`, counted 2026-11-27). Second divisions are not in the dataset. Breaks if the agent does better or worse in those leagues than in the 14 European ones.
- **Wages, agent fees, contract length and injuries** are not modelled. Breaks whenever one of them decides the signing.
- **Summer questions take signings dated June to September**, but the 2020 window ran into October. 224 `transfers` rows dated 1 to 6 October 2020 (221 players) move a player into a club with 2020 league games, 68 of them with a fee (EUR 510m in total), and up to 177 of those players are missing from the 2020 window's questions; in 2019 and 2021 the same check finds 3 rows each, none with a fee (`transfers` and `games` tables, snapshot `2026-06-12-c629edba`, counted 2026-11-28). This weakens the 2020 window as a sample of that summer, above all its large fee-paid moves. The effect on the results is not measured.
- **A real signing whose club on 1 July is already the buyer is priced as a sale from the buyer to itself** (moves dated in June, or dated later when he already belonged to the buyer in the as-of data). In the 2022 window that is 190 of 1,874 questions (187 of the 1,840 solved): 157 moves dated in June, 32 dated on or after 1 July, 1 loan made permanent. Against pricing him with his real selling club, the fee/value ratio, which sets the question's budget and the real signing's price, moves by a mean +14% (interquartile range -4% to +23%) and by more than 10% in 110 of them (`_buyer_prices` in `backend/backtest/run.py`, snapshot `2026-06-12-c629edba`, counted 2026-11-28). Other windows were not counted, and the effect on growth and hit rate is not measured.

All assumptions and the open questions: [details](docs/details.md#assumptions-and-what-breaks-them), [open questions](docs/details.md#open-questions).

## How I built this

Built from 24 to 28 Nov 2026 with Claude Code as the pair programmer. The parts that kept it honest:

1. **Design before code.** Each large change started as a written design in [docs/specs/](docs/specs/) (the agent, the data upgrade, the beat floor, leaving and calibration, tactical fit), then a task plan.
2. **Contracts first, then parallel work.** The Spec model, the SQLite schema and the tool signatures (every tool takes `as_of`) were written one at a time. After that, parallel agents each owned their own files, so no two edited the same code. I ran the full suite and made each commit, each with What, Why, Verified and Limits.
3. **Leakage as a rule, not a hope.** [.claude/rules/data-leakage.md](.claude/rules/data-leakage.md) states the as-of discipline, and [test_leaks.py](tests/data/test_leaks.py) checks it, because one future row in training would make the backtest worthless.
4. **Tests first, no API calls.** 2,363 tests (562 in `tests/api`, 1,801 elsewhere) pass with no keys set, in about 12 minutes (run 2026-11-28).
5. **Numbers from reports.** Every figure in this README names the generated report it comes from; review agents read the larger changes before they were committed.

What did not work is written down too: [What failed](docs/details.md#what-failed).

## Links

- Full technical write-up: [docs/details.md](docs/details.md)
- Reports: [reports/](reports/)
- Design spec: [docs/specs/2026-11-24-transfer-decision-agent-design.md](docs/specs/2026-11-24-transfer-decision-agent-design.md)
