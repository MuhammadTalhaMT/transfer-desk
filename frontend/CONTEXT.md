# Template contexts and routes

This file is the contract between the templates in `frontend/templates/` and the routes in `backend/api/` (Task 11). Routes pass exactly these keys and contain no business logic.

How to verify it: `uv run python frontend/preview/render.py` renders every template under `StrictUndefined`, with both plain dicts and Pydantic objects.
- A missing required key fails there.
- Optional keys are read with `is defined`.

## Types

Every template accepts dicts and objects, because Jinja attribute access covers both.

| Type | Meaning |
|---|---|
| `date` | A `datetime.date` or an ISO string. Templates print the first 10 characters. |
| `Spec` | `backend.agent.spec.Spec` |
| `Solution` | `backend.solver.solution.Solution` |
| `Pick` | `backend.solver.solution.Pick` |
| `Citation` | `backend.data.citation.Citation`: `{table, key, as_of, data_version, url}` |

## Base keys: every page, every route

`base.html` reads these on every page. The clock form and the banner render from them on every page, including Runs and Run detail.

| Key | Type | Required | Meaning |
|---|---|---|---|
| `sim_clock` | date | yes | The replay clock. |
| `today` | date, or a callable returning one | yes | The real date. |
| `decision_date` | date or None | no | The as-of date an ask would use now (`routes.decision_date`): the clock when set, else the data end or today, whichever is earlier. |
| `simulated` | bool | no | True when the clock is set. |
| `data_version` | str | yes | Pinned snapshot id, shown on the band. |
| `page` | str | no | Nav highlight: `ask`, `queue`, `runs`, `run`, `backtest`. Each page template sets its own; routes may omit it. |
| `pending_count` | int | no | Badge on the Queue tab. |
| `static_url` | str | no | Default `/static`. |
| `preview_note` | str | no | Preview renders only. Routes pass `None` or omit it. |

The SIMULATED CLOCK banner shows when the date asks are decided as of differs from `today`: `sim_clock` when the clock is set, else `decision_date` (with `simulated` false the banner says the clock is not set and the data ends on that date).
- It fails closed: when either key is missing, it shows "CLOCK UNKNOWN".
- Recommended wiring: inject `sim_clock`, `today` and `data_version` as Jinja globals, or through one dependency that every route merges in. Then no route can forget them.

## Ask: `ask.html` (`GET /`), with `partials/result.html` as the HTMX partial

Base keys, plus:

| Key | Type | Required | Meaning |
|---|---|---|---|
| `spec` | Spec or None | yes | `None` shows the empty state. |
| `solution` | Solution or None | yes | |
| `explanation` | str or None | yes | The model's text as stored. Printed from `explanation_blocks` when present, else split on `\n`. |
| `explanation_blocks` | list[dict] or None | no | `explanation` parsed into a safe markdown subset by `backend/agent/prose.py`: `{kind: "p", runs}`, `{kind: "ul", items: [runs, ...]}` or `{kind: "ol", start, items}` (`start` is the first number the model wrote), each run `{text, style: None, "b" or "code"}`. Every run prints through autoescaping. |
| `explanation_check` | str | no | `pending`, `running`, `passed`, `failed`, `unavailable` or `skipped`. `pending` and `running` render the waiting state of "Why this pick", which asks `POST /explain/{run_id}` on load. |
| `explanation_issue` | str or None | no | Why there is no explanation (`failed` or `unavailable`), written for the user. Renders the warn card in place of "Why this pick". |
| `rigor` | dict or None | yes | Values are str, list, mapping or Citation. |
| `reveal` | dict or None | yes | See Reveal below. |
| `error` | str or None | yes | Renders the error card. |
| `run_id` | int or None | no | The stored run. Reveal needs it. |
| `pool_points` | list[dict] or None | no | Feeds the pool scatter. Omit it and the scatter is hidden. |
| `target_league_name` | str | no | Display name next to `constraints.target_league`. |
| `model_bundle` | str | no | Model bundle id, for example `test_as_of=2022-07-01`. It is shown in the derivation of every model figure. Without it, the line reads "trained on outcomes realised before <as_of>". |

`pool_points` item:

```
{player_id: int, name: str, sub_position: str, price_eur: float, ev_eur: float,
 p_beat_pool: float, is_pick: bool, is_runner_up: bool}
```

Use one item per eligible pool player at the Spec's positions and age range. Each item uses the same price and EV columns the solver used.

### Why this pick: `partials/explain.html`

`POST /ask` renders the decision as soon as the solve and the deterministic steps finish; the run is stored with `explanation_check: "pending"`. `result.html` includes `partials/explain.html`, which in that state shows a status line and posts `/explain/{run_id}` on load (`hx-swap="outerHTML"` on `#explain`). The route runs the explanation once per run (`orchestrator.explain_run`), stores it with its check, adds its tokens, cost and duration to the run, and returns the same partial with the keys `run_id`, `explanation`, `explanation_blocks`, `explanation_check`, `explanation_issue` (from `context.explain_context`). A re-render of a run (`GET /?run_id=`) shows whatever is stored.

States: text present prints the explanation; `pending` or `running` prints the waiting line (`running` polls again after 3 s, while another request holds the call); `failed` or `unavailable` with an issue prints the warn card with a "Retry the explanation" button (`POST /explain/{run_id}/retry`); anything else prints nothing.

Billing: one model call per pending state. A claim is never taken over; one older than `CLAIM_STALE_S` (480 s) ends as `unavailable` without a call. Only the user's Retry starts another call, and only from `failed` or `unavailable`.

### Reveal

- **sign_one:** pass one dict for the pick.
- **squad_fill:** pass `{"picks": [dict, ...]}`, one dict per pick, each with `player_id`.

Each dict:

```
{player_id: int (squad_fill), actual_mv_eur: float, realised_growth: float (log),
 beat_pool: bool, minutes_next_season: int, as_of_outcome_date: date,
 pool_median_growth: float (log, optional), citations: list[Citation] (optional)}
```

`beat_pool` compares the pick's realised log growth with the median of its own position pool.

`reveal_for` in `backend/api/context.py` also adds these optional keys; the partial falls back to `citations` when they are missing:
- `value_citations`: the pick's own `player_valuations` rows (the realised value and its change cite these);
- `pool_citations`: the cohort-median `player_valuations` row (key starts with `cohort `);
- `minutes_citations`: the `appearances` rows;
- `outcome_data_version`: the snapshot the outcome was read from (the active one, which can be newer than the run's);
- `mv_then_eur`: the as-of market value the change is measured from;
- `pool_valued_n`: how many players at the position were still valued.

`partials/reveal.html` is called as `reveal_block(pick, reveal, n, prov)`. `prov` is the run's `{as_of, data_version, model_bundle, solver}`; the block prints one line naming the outcome snapshot and, when it differs, the run's.

The Reveal button shows only when all of these hold:
- `run_id` is set;
- `sim_clock` < `today`;
- `reveal` is None.

For squad_fill, one button above the slots reveals every pick.

### Value figures and their sources

**Value base.** `Pick` has no `mv_eur`. Templates derive the as-of value base as `ev_eur / exp(growth_q50)`, so the median always equals EV. The 80% interval is `base * exp(growth_q10)` to `base * exp(growth_q90)`.

**Citation matching.** Each figure's source mark shows only the citations whose `table` starts with that figure's prefix:

| Figure | Matching tables |
|---|---|
| Proxied price | `player_valuations` |
| EV, interval, value change | `model:value`, `value_model` |
| Fit | `model:fit`, `fit_model` |
| Confidence | `model:beat`, `beat_model` |

Model citations from Task 9 should use these table names.

**Derivation fallback.** When nothing matches, the mark shows a derivation instead:
- model output with `model_bundle`, as-of and `data_version`;
- solver output with `solution.solver`;
- or the price proxy.

Objective figures always show the solver derivation.

## Queue: `queue.html` (`GET /queue`), with `partials/proposal_row.html` as the HTMX partial

Base keys, plus:

| Key | Type | Meaning |
|---|---|---|
| `proposals` | list[dict] | One dict per proposal. |
| `watches` | list[dict] | One dict per watch. |

Proposal dict:

```
{id: int, run_id: int, kind: str, payload: dict (parsed payload_json), data_version: str,
 status: "pending"|"approved"|"sent"|"rejected"|"stale", created_at, decided_at,
 reason: str (optional, the last decision's reason),
 excluded: [{name, active}] (rejected only: the exclusions that rejection put in memory)}
```

`payload` keys the row reads, all optional:
- `title`, `reason`, `player_name`, `previous_pick`, `price_eur`, `p_beat_pool`, `note`, `as_of`, `total_price_eur`;
- `picks`: list of `{name, sub_position, price_eur, p_beat_pool, citations}` (from `backend/approvals/payload.py`). With more than one pick the row shows a per-pick table (price and P(beat pool), each with a source mark) and a Total; with one pick its `citations` back the Price and Beats pool marks.

The outbox markdown (`outbox_markdown` in `backend/approvals/approvals.py`) lists each pick of a squad with its proxied price and P(beat pool), then one line naming both sources.

Watch dict:

```
{id, spec_id, active: bool, created_at, position (optional), budget_eur (optional),
 query (optional), current_pick (optional), last_solved_at (optional)}
```

## Runs: `runs.html` (`GET /runs`)

Base keys, plus `runs: list[dict]`. Each run:

```
{id, trigger: "user"|"schedule"|"event", status, model (None when no model call), input_tokens,
 output_tokens, cache_read_tokens, cost_usd, latency_ms, data_version, error, created_at, spec_id}
```

## Run detail: `run_detail.html` (`GET /runs/{id}`)

Base keys, plus:
- `run: dict`, the same shape as one item of `runs`;
- `tool_calls: list[dict]`, in call order.

Each tool call:

```
{id, tool, args (dict, optional), args_json, citation (Citation, optional), citation_json,
 row_count, result_hash, duration_ms, result_summary (optional)}
```

Model calls are tool calls too: `parse_request` and `explain` rows carry `args` `{model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd}` (plus `explanation_check` and `error` on `explain`), no citation, and their own `duration_ms`, so parse and explain latency read separately. A deferred `explain` row is logged when `POST /explain/{run_id}` runs, after the data tools.

## Backtest: `backtest.html` (`GET /backtest`)

Base keys, plus:

| Key | Type | Meaning |
|---|---|---|
| `available` | bool | False shows the empty state with `uv run tda backtest`. |
| `windows` | list[dict] | One per window. |
| `calibration` | list[dict] | Reliability bins for p_beat_pool, all windows. |
| `coverage_80` | float or None | Share of picks whose realised log growth fell inside [q10, q90]. |
| `headline_years` | (int, int) | `backend.backtest.windows.HEADLINE_YEARS`, currently (2020, 2023). A `"2020 to 2023"` string is also read. Headline figures average only these windows. |
| `caveat` | str | Printed under the totals. |
| `generated` | date or None | When `reports/backtest.json` was written. It is cited with `data_version`. |
| `backtest_data_version` | str or None | Optional. The snapshot the report was built on. Backtest citations name it; without it they fall back to `data_version`. |
| `verdicts` | dict or None | Optional. The verdict band at the top of the page. None or missing hides it. See Verdicts below. |
| `beat_rates` | dict or None | Optional. `{agent, agent_ll, actual, actual_ll}`: pooled headline share beating the position median, picks still valued and with leavers counted as losses. Missing falls back to the mean of the headline windows' `beat_rate`. |
| `coverage` | dict or None | Optional. `{pool, picks, all_windows_picks}`: 80% interval coverage over the headline windows for the whole pool and for agent picks, and agent picks over all windows (`panel.coverage_80`). Missing falls back to `coverage_80`. |

### Verdicts

`backend/api/context.py` (`_verdicts`) shapes it from `reports/backtest.json`. sign_one rows come from `panel.comparison` (falling back to `headline.intervals.sign_one`), squad_fill rows from `headline.intervals.squad_fill`. The template never decides a verdict: it prints `verdict` as written and styles by the word (`ahead`, `tie`, `behind`; any other word is neutral, like a tie).

```
{groups: [{problem: "sign_one"|"squad_fill", title: str, n: float|None, n_source: str, unit: str,
           method: str|None (this group's interval method; every figure in it cites this),
           tiles: [{id: "sign_one-actual"|..., baseline: "actual"|"youngest", base_name: str, title: str,
                    hero: Row, rows: [Row, ...]}]}],
 scales: {growth: Scale|None, rate: Scale|None},
 resamples: int|None, seed: int|None, method: str|None, source: str|None}

Row:   {metric: "growth"|"beat_rate"|"hit_rate"|"left_share", view: "valued"|"leavers_lost",
        family: "growth"|"rate", label: str, view_text: str, agent: float|None, baseline: float|None,
        difference: float, lo: float, hi: float, verdict: str, source: str (the JSON key path),
        baseline_is_coin: bool (hit_rate: the baseline is a coin flip, 50%),
        interval_note: "includes zero"|"excludes zero" (a fact about lo and hi, printed beside the verdict)}
Scale: {lo: float, hi: float, ticks: [float, ...]}   fractions; zero is always a tick
```

- Figures are fractions; the band prints differences in percentage points.
- Group `method`: sign_one from `panel.comparison.method` (else `report.intervals_method.cluster_sign_one`), squad_fill from `report.intervals_method.cluster_squad_fill`.
- `hero` is always median growth with picks still valued. On a tie (or an unknown word) the tile leads with the verdict and the interval, and the point estimate is demoted. A tile is dropped when its hero is missing; a row is dropped when its difference, interval or verdict is missing.
- Every row in one family shares one scale, so every interval bar puts zero at the same place.

Window dict. It mirrors `WindowResult.metrics`, with fractions, not logs:

```
{as_of: date, metrics: {strategy: {growth: float, beat_rate: float, ...}}}
```

- Strategies: `agent`, `actual`, `max_mv`, `youngest`, `most_minutes`, `random`.
- `actual_signing` is read as `actual`, because `backend/backtest/baselines.py` names it that way today.
- A missing strategy, or a NaN or None figure, draws as a dashed gap mark and "no data" in the table.

Calibration bin:

```
{bin_mid: float, predicted: float, observed: float, n: int}
```

## Routes the templates call

| Method | Path | Form fields | Returns |
|---|---|---|---|
| GET | `/` | none | `ask.html` |
| POST | `/ask` | `query`, `clarification` (optional) | `partials/result.html`: Ask keys minus the page chrome, plus `sim_clock`, `today`, `data_version` |
| POST | `/explain/{run_id}` | none | `partials/explain.html` (see Why this pick). Always 200 for a stored run, a timeout or a server error included; 404 for an unknown run. |
| POST | `/explain/{run_id}/retry` | none | `partials/explain.html`. Moves a failed or unavailable explanation back to pending (the returned partial then posts `/explain/{run_id}`); the ask is not re-run. A passed or running explanation is returned as it stands. 404 for an unknown run. |
| POST | `/reveal/{run_id}` | none | `partials/result.html` with `reveal` filled. 400 when the clock is today (see Errors). |
| GET | `/queue` | none | `queue.html` |
| POST | `/proposals/{id}/approve` | none | `partials/proposal_row.html` with `p` and `data_version` |
| POST | `/proposals/{id}/edit` | `note` | `partials/proposal_row.html` |
| POST | `/proposals/{id}/reject` | `reason` | `partials/proposal_row.html` |
| POST | `/proposals/{id}/send` | none | `partials/proposal_row.html`. 400 or 409 when stale. |
| POST | `/clock` | `date` with `action=set`, or `advance_days` | Either the header `HX-Refresh: true` with an empty body, or the full current page. The form swaps `body`. One clock change at a time: 409 while another runs. `advance_days`: 400 when the clock is not set, when it is already at the data end, or outside 1 to 366; 500 with a sentence naming where the clock now is when the replay fails part-way. |
| POST | `/preferences/remove` | `note`: the exact `applied_from_memory` string | An empty 200 body. HTMX replaces the note's `<li>`. |
| GET | `/runs` | none | `runs.html` |
| GET | `/runs/{id}` | none | `run_detail.html` |
| GET | `/backtest` | none | `backtest.html`. It reads `reports/backtest.json`. When the file is missing, `available=False`. |
| GET | `/favicon.ico` | none | `frontend/static/favicon.svg` as `image/svg+xml` (base.html also links it). |

`/backtest` and `/preferences/remove` are not in the plan's Task 11 route list. Task 11 must add them.

### Errors

HTMX does not swap 4xx or 5xx responses. `base.html` listens for `htmx:responseError` and shows the reason in the `#flash` alert under the band:
- from FastAPI's `{"detail": "..."}` JSON;
- or from a plain-text or HTML body.

Return a short, human `detail`. Example: `"Reveal needs the clock in the past; it is 2026-11-24."`.
