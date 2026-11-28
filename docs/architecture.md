# Architecture

How a club's plain-language request becomes a solved, cited, approved decision. The design is in `docs/superpowers/specs/2026-11-24-transfer-decision-agent-design.md`, section 6; this page shows the code as built.

```mermaid
flowchart TB
    user["Club user (browser)"]
    ext["External agent (Claude Desktop, Claude Code)"]
    upstream[("Upstream dataset<br/>transfermarkt-datasets R2 bucket")]

    subgraph entry["Entry points"]
        panel["FastAPI control panel<br/>backend/api, frontend/templates<br/>Ask, Approvals, Activity, Track record"]
        mcp["MCP server (stdio)<br/>backend/mcp_server/server.py<br/>no approve, reject or send tool"]
    end

    subgraph agent["Agent"]
        orch["Orchestrator, plain state machine<br/>backend/agent/orchestrator.py<br/>parse, validate, pool, score, solve, explain, rigor, store"]
        llm["LLM parse and explain (Claude)<br/>backend/agent/llm.py<br/>numbers in explanations must exist in the solver JSON"]
        val["Spec and deterministic validator<br/>backend/agent/spec.py, validator.py"]
        mem["Memory<br/>backend/agent/memory.py<br/>rejected single picks, club league"]
        rig["Rigor block, no LLM<br/>backend/agent/rigor.py"]
    end

    subgraph tools["Tool registry, every call takes as_of and returns citations"]
        reg["backend/tools/registry.py<br/>query_players, player_history, estimate_value,<br/>style_similarity, squad_as_of, solve_spec, budget_curve,<br/>backtest_spec, propose_action, list_watches"]
        rev["realised_outcome (Reveal)<br/>backend/tools/reveal.py"]
    end

    subgraph compute["Models, solver, backtest"]
        models["Value, fit and beat-pool models<br/>backend/models<br/>quantile GBM with CQR, isotonic beat-pool"]
        solver["MILP, PuLP with HiGHS<br/>backend/solver/milp.py<br/>sign_one and squad_fill"]
        bt["Walk-forward backtest 2018 to 2023<br/>backend/backtest<br/>writes reports/backtest.md and .json"]
    end

    subgraph data["Football data, read-only"]
        fetch["Pinned snapshot fetch, sha256 checked<br/>backend/data/fetch.py, data/manifest.json"]
        duck[("DuckDB over snapshot 2026-06-12-c629edba<br/>backend/data/duck.py, asof.py, price.py, adaptation.py")]
    end

    subgraph state["App state and memory: SQLite, WAL"]
        sqlite[("state/app.db, backend/store<br/>runs, tool_calls, specs, solutions,<br/>proposals, decisions, preferences, watches, meta")]
    end

    subgraph proactive["Proactivity"]
        sched["APScheduler job every 6 h<br/>backend/scheduler/__init__.py"]
        up["Upstream trigger: ETag and Last-Modified<br/>backend/scheduler/upstream.py"]
        clock["Simulated clock and replay of real dated rows<br/>backend/scheduler/clock.py, replay.py"]
    end

    subgraph hitl["Human in the loop"]
        queue["Approval queue<br/>backend/approvals/approvals.py, payload.py<br/>approve, edit, reject"]
        outbox["outbox/&lt;id&gt;.md<br/>nothing leaves the machine"]
    end

    user --> panel
    ext --> mcp
    panel --> orch
    orch --> llm
    orch --> val
    orch --> mem
    orch --> rig
    orch --> reg
    mcp --> reg
    panel --> rev
    reg --> models
    reg --> solver
    reg -->|"reads reports/backtest.json"| bt
    models --> duck
    bt --> models
    bt --> solver
    rev --> duck
    reg --> duck
    upstream --> fetch --> duck
    orch -->|"runs, tool_calls, cost"| sqlite
    mcp -->|"tool_calls"| sqlite
    mem <--> sqlite
    sched --> up
    up -->|"new data_version"| fetch
    up -->|"re-solve watches"| clock
    panel -->|"+30 d, set date"| clock
    clock -->|"re-solve watch through orchestrator"| orch
    clock -->|"proposal only when the pick changes"| queue
    reg -->|"propose_action: pending only"| queue
    panel -->|"approve, edit, reject"| queue
    queue --> outbox
    queue -->|"a rejected single-player draft excludes that player"| mem
    queue --> sqlite
```

## Components

**Control panel.** `backend/api/app.py` builds the FastAPI app that `uv run tda serve` runs, and four route modules serve the pages in the sidebar. `backend/api/routes.py`: Ask (`/`, `/ask`, `/reveal/{run_id}`, `/runs/{id}/resolve`), the clock (`/clock`, one change at a time; a second gets 409) and the deferred explanation (`/explain/{run_id}`, `/explain/{run_id}/retry`). `backend/api/chat.py`: the Transfer Agent chat (`/runs/{id}/followup`, `/runs/{id}/queue`). `backend/api/desk.py`: Approvals (`/queue`, `/proposals/{id}/{action}`), Activity (`/runs`, `/runs/{id}`), the club drawer (`/club/card`, `/club/panel`), watches (`/watches`) and memory (`/preferences`). `backend/api/review.py`: Track record (`/backtest`) and the player report (`/players/{id}`); Replay is `backend/api/replay.py`. Page view models live beside them (`context.py`, `runs_view.py`, `backtest_view.py`, `revision.py`). Templates are Jinja with HTMX partials in `frontend/templates/`. Routes hold no business logic. The app serves only localhost hosts, refuses cross-site writes and refuses to be framed by another page, because it can approve proposals and spend the API key.

**Orchestrator.** `backend/agent/orchestrator.py`, `run_request`, is a plain Python state machine: parse, apply memory, validate, `query_players`, `estimate_value`, `solve_spec`, `player_history` for the pick and runner-up, `backtest_spec`, explain, rigor, store. Every outcome is a stored run with status `ok`, `needs_clarification`, `unsupported` or `error`; no run is left `running`. Steps after the solver degrade on failure instead of failing the run.

**LLM parse and explain.** `backend/agent/llm.py` makes two kinds of call: parse the request into a typed `Spec` (structured output), and write the explanation from the solver JSON. The model (`parse_model` and `explain_model` in `backend/config.py`) never ranks players or produces numbers: every number in an explanation must already be in the JSON it was given, in the same unit (`llm.ungrounded_numbers`; membership, not attribution), or the explanation is dropped and the solver table is shown alone. The key comes from the `ANTHROPIC_API_KEY` environment variable only; no `.env` file is read.

**Spec and validator.** `backend/agent/spec.py` is the contract every tool consumes: problem type, slots, budget, age, foot, target and source leagues, minutes floor, `as_of`, assumptions, status. `backend/agent/validator.py` checks each field against the snapshot's real ids and ranges and only ever moves status toward caution (for example, an `ok` Spec must name the buying club's league).

**Memory.** `backend/agent/memory.py` turns the player of a rejected single-player draft and the club's league into default constraints on later Specs (rejecting a squad or a stale draft adds nothing; the reason text is kept with the decision, not parsed into a constraint), shown as "applied from memory" and removable. It is stored in the `preferences` table.

**Rigor block.** `backend/agent/rigor.py` builds, from run state only, the formulation as solved (objective, constraints, LP text), sources, disagreements (fee paid against market value), assumptions with what breaks them, open questions, and the runner-up with the deciding constraint.

**Tool registry.** `backend/tools/registry.py` holds the decision tools as pure functions that take `as_of` and return data, `Citation`s and a row count. `ToolLog` writes every call to `tool_calls` (arguments, result hash, row count, citations, duration). `backend/tools/reveal.py` (`realised_outcome`) judges a past decision with the same label the beat-pool classifier is trained on.

**Models.** `backend/models/score.py` trains one bundle per decision month on outcomes dated before it: `value.py` (HistGradientBoosting quantile regression at 10/50/90 with split-conformal CQR at 80%), `fit.py` (P(900+ league minutes next season)), `beat.py` (P(24-month growth above the position median of the pool), isotonic-calibrated), on cohorts from `cohorts.py`. Bundles are cached under `state/models/`.

**Solver.** `backend/solver/milp.py` solves `sign_one` and `squad_fill` with PuLP and HiGHS: maximise expected value minus price plus a fit term minus a downside term, under budget, slot, age, foot, exclusion and age-cap constraints. It returns the pick, runner-up, alternatives, binding constraints and a weight sensitivity sweep.

**Backtest.** `backend/backtest/` (`run.py`, `baselines.py`, `stats.py`, `report.py`) replays every fee-paid summer signing from 2018 to 2023 against five baselines with cluster-bootstrap intervals, and writes `reports/backtest.md`, `reports/backtest.json` and `reports/backtest_cases.parquet`. The live `backtest_spec` tool reads the per-position evidence from `reports/backtest.json`.

**Data layer.** `backend/data/fetch.py` downloads the pinned Transfermarkt snapshot and checks every file against the sha256 in `data/manifest.json`. `backend/data/duck.py` materialises it into a read-only DuckDB file with present-day columns left out. `asof.py` (candidate pools as of a date), `price.py` (fee/value price proxy) and `adaptation.py` (league-to-league adaptation rates) are the only readers of football data.

**App state and memory.** `backend/store/db.py` opens `state/app.db` in WAL mode so the web app and the scheduler can share it; `backend/store/schema.sql` defines runs (trigger, model, tokens including cache, estimated cost, latency, status, data_version), tool_calls, specs, solutions, proposals, decisions, preferences, watches and meta. `backend/store/repo.py` is the typed access layer.

**Scheduler and replay clock.** `backend/scheduler/__init__.py` runs one APScheduler job every 6 hours (first run one interval after startup): `upstream.py` compares the upstream files' ETag and Last-Modified with the active snapshot and, on a real content change, pins a new `data_version`, marks pending proposals on the old version stale and re-solves the watches. `clock.py` stores the simulated clock; `replay.py` advances it through real dated rows (valuations, transfers) when the user presses +30 d, re-solves each watch and queues a proposal only when the pick set changes. The panel shows a "SIMULATED CLOCK" banner whenever the clock is set.

**Approval queue and outbox.** `backend/approvals/approvals.py` is the only place a proposal is approved, edited, rejected or sent; `payload.py` builds every shortlist payload from the stored solution, so the panel, the MCP server and the replay cannot disagree on a price. Approving writes `outbox/<id>.md`; nothing is sent anywhere. Rejecting a draft that names one player excludes that player through memory; the Approvals row says what was added.

**MCP server.** `backend/mcp_server/server.py` (`uv run tda mcp`, stdio) exposes `query_players`, `player_history`, `estimate_value`, `style_similarity`, `squad_as_of`, `solve_spec`, `budget_curve`, `backtest_spec`, `propose_action` and `list_watches`. It has no approve, reject or send tool: `propose_action` can only queue a pending draft built from an existing run, which a human decides in the panel. Each MCP session is one run, and its calls land in `tool_calls` like the orchestrator's.
