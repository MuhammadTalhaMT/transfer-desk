# Product

<!-- impeccable:product-schema 1 -->

> Interview note: this file was written by a build agent with no answer channel to the owner. Every fact below comes from the design doc (`docs/superpowers/specs/2026-11-24-transfer-decision-agent-design.md`), the plan, and the controller's task brief. Facts marked **(inferred)** are the agent's reading of those sources, not a confirmed answer; confirm or correct them before the next design round.

## Platform

web

## Stack

Server-rendered Jinja templates with HTMX partials, served by FastAPI (`backend/api/`). Hand-written CSS: the shared `frontend/static/app.css` and `sidebar.css`, plus one sheet per page (`ask.css`, `queue.css`, `runs.css`, `backtest.css` and the older feature sheets), and plain JS (`js/shell.js` on every page, one script per page). See frontend/DESIGN.md, Shell seams. HTMX 2.0.4 is pinned from unpkg with an SRI hash in `base.html` (vendoring it is open, see the task 7 report). No build step, no JS framework. Decided in the design doc, section 6.

## Users

- **Primary: sporting director or head of recruitment at a sell-on club** (Eredivisie, Primeira Liga, Belgian Pro League, Ligue 1 mid-table and similar). Their job in this tool: state a recruitment problem in plain words ("a left back under 3M EUR who fits LaLiga"), check that the agent understood it, read the pick and the runner-up with the confidence behind them, and approve or reject what goes out. They think in assets, fees, resale and minutes, not in models. **(inferred from the design doc's "football-business judgment" and "sell-on" framing)**
- **Secondary: the club's data analyst**, who audits the formal problem, the LP, the sources and the run trace before the director trusts a number. **(inferred)**
- **Evaluation audience: a hiring panel at a football-analytics company** that will watch a recorded demo and may clone the repo. They build valuation models for a living and will read every number, interval and citation critically. This audience is real and binding for now.

## Product Purpose

Turn a natural-language recruitment problem into a formal optimisation, solve it with a trained value model and a MILP over as-of data, and show the decision with calibrated confidence, cited sources and a human approval step. Success: the director can defend the pick in a board meeting using only what is on screen, and the analyst can reproduce every figure from its citation.

## Positioning

A decision process, not a chatbot. The LLM only parses, clarifies and explains; every number comes from a tool and carries its source table, key, as-of date and data version. The method is backtested walk-forward on 2018 to 2023 windows, and the "reveal" shows what actually happened 24 months later, misses included.

## Operating Context

- Used at a desk on a laptop or external monitor during a transfer window, often alongside Transfermarkt, a video platform and a spreadsheet. Phone use is checking the approval queue between meetings. **(inferred)**
- Demo ritual: the clock is set to summer 2022, the left-back query is asked, the formal problem, shortlist, confidence and citations are shown, then 2024 is revealed against the club's actual signing. A "SIMULATED CLOCK" banner must be visible whenever the clock is not today.
- Pages: Ask (query, Spec, LP, shortlist, rigor block, reveal), Approvals (proposals and watches), Activity (log, cost, trace), and in Review: Track record (the backtest) and Replay.
- Navigation is a left sidebar (no top header): the wordmark, the pages in two groups (Decide: Ask, Approvals; Review: Track record, Replay, Activity), then a club card showing the stored club profile (club, league, non-EU places, squad places, default budget) with Edit and Switch club, which open the club profile form in a drawer, and the clock and theme menu. It collapses to an icon rail (`[`), and on a phone it is a top bar with the pages as one scrolling row.

## Naming

Decided by the owner for the teal shell: the pages are called **Ask**, **Approvals**, **Track record** and **Activity**, with **Replay** in the Review group. Only the visible labels changed. The URLs stay `/`, `/queue`, `/backtest`, `/runs` and `/replay`, so links, tests and the README keep working, and code names (templates, routes, CSS and JS files) keep the old words (`queue`, `backtest`, `runs`). New copy uses the new labels; page titles in the page templates follow in a later pass.

## Capabilities and Constraints

- Problem types: `sign_one` (pick one player under budget) and `squad_fill` (fill k slots under one budget).
- Spec statuses the UI must handle: `ok`, `needs_clarification` (show the agent's question), `unsupported` (show the reason and the offered proxy). Solution status `infeasible` names the binding constraint and a relaxation. Errors (for example a missing API key) are a clear card while the rest of the panel works.
- Confidence is P(the pick's 24-month value growth beats the median of its eligible pool), isotonic-calibrated, shown with the CQR 80% interval (q10 to q90) on growth.
- Price is a proxy: as-of market value times a fitted fee/value ratio. The real fee is shown only as a disagreement check.
- Approval actions (approve, edit, reject) exist only in the UI, never over MCP. "Send" writes to an outbox file. Stale proposals (older data_version) cannot be sent.
- Memory: the player of a rejected single-player draft and the club's league become default constraints, shown as "applied from memory". The rejection reason is kept with the decision.
- Out of scope: playing-style fit (no event data), wages, injuries, line-ups, real outbound messaging.
- Terminology: as-of date, data version, pool, beat-pool, sub-position, proxied price, watch, proposal, run, tool call.

## Brand Commitments

- Name: Transfer Decision Agent (page titles, README). The sidebar carries the Transfer Desk wordmark (two arrows passing on a navy square, frontend/DESIGN.md, Layout: Sidebar); do not invent another logo.
- Voice: practitioner, precise, plain. No hype words. No em dashes anywhere.
- Never claim to replicate any vendor's own model.

## Evidence on Hand

- Real data: the pinned Transfermarkt-derived dataset under `data/raw/*.csv.gz` (players, player_valuations, transfers, appearances, clubs, competitions). CC0.
- Real solver output: `tests/solver/fixtures/solution_2022_lb.json` once Task 6 lands. Until then preview score fields are labelled preview values.
- Absences that must not be fabricated: customers, testimonials, accuracy claims beyond the backtest report, any number without a citation.

## Product Principles

1. **Every number shows where it came from.** Source table, key, as-of date and data version are one hover or one glance away. An uncited figure is a defect.
2. **Show the problem before the answer.** The formal problem (objective, constraints, LP) sits next to the pick so the reader checks the framing first.
3. **Uncertainty is part of the answer.** Intervals, calibrated probabilities, the runner-up and the deciding constraint are first-class, not footnotes.
4. **Nothing leaves without a human.** Proposals are drafts until approved in the UI; stale ones say so and cannot be sent.
5. **Failure is a state, not a crash.** Clarification, refusal, infeasibility and errors are designed screens.

## Accessibility & Inclusion

WCAG 2.2 AA as the floor **(inferred, no explicit requirement given)**. Citations must be reachable by keyboard and screen reader, not hover-only. Status (pending, stale, approved) must never be conveyed by colour alone. Respect `prefers-reduced-motion`.
