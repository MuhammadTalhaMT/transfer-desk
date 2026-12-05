# Template contexts and routes

This file is the contract between the templates in `frontend/templates/` and the routes in `backend/api/`. Routes pass exactly these keys and contain no business logic.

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
| `Citation` | `backend.data.citation.Citation`: `{table, key, as_of, data_version, url, licence}` (`licence` is set for external sources only) |

## Base keys: every page, every route

`base.html` reads these on every page. The sidebar's clock menu (with the clock form inside it), its club card and the banner render from them on every page, including Activity and run detail.

The sidebar names the pages Ask, Approvals, Track record, Replay and Activity. Their paths stay `/`, `/queue`, `/backtest`, `/replay` and `/runs` (run detail is `/runs/{id}`), and so do the template names and the `page` values below.

Scripts: `js/shell.js` (loaded on every page) holds the clock and view menu, the date picker, the help leaf, the sidebar collapse, the club drawer and its save status, the page-link `aria-current`, the error flash and the "Show the working" buttons. Each page adds its own in base.html's `page_js` block, after shell.js, plugging into it through `window.TDA`: `js/ask.js` and `js/chat.js` (Ask), `js/queue.js` (Approvals), `js/runs.js` (Activity and run detail), `js/backtest.js` (Track record), `js/replay.js` (Replay). base.html also loads `js/settle.js`, `js/proactive.js` (the toast and badge pulse after +30 d files proposals, and the club drawer's filter and steppers) and `js/pitch3d.js` on every page.

| Key | Type | Required | Meaning |
|---|---|---|---|
| `sim_clock` | date | yes | The replay clock. |
| `today` | date, or a callable returning one | yes | The real date. |
| `decision_date` | date or None | no | The as-of date an ask would use now (`routes.decision_date`): the clock when set, else the data end or today, whichever is earlier. |
| `simulated` | bool | no | True when the clock is set. |
| `data_start` | date | no | The first day the clock accepts (`settings.data_start`); the date picker disables days and steps before it. |
| `data_version` | str | yes | Pinned snapshot id: named in the strip's cite pop (and the footer). |
| `page` | str | no | Nav highlight: `ask` (Ask), `queue` (Approvals), `backtest` (Track record), `replay` (Replay), `runs` and `run` (both Activity); `player` highlights none. Each page template sets its own; routes may omit it. |
| `pending_count` | int | no | Badge on the sidebar's Approvals link. |
| `club_card` | dict or None | no | The sidebar's club card (`partials/club_card.html`), from `context.club_card` (one SQLite read of the stored preferences): `set`, `name`, `typed`, `club_id`, `league_id`, `league_name`, `initials`, `non_eu`, `squad_places`, `budget_eur`, `budget_m`. Omitted, the card is not drawn. |
| `static_url` | str | no | Default `/static`. |
| `preview_note` | str | no | Preview renders only. Routes pass `None` or omit it. |
| `public` | bool | no | Public mode (`backend/api/public.py`, env `TDA_PUBLIC`), from `routes.base_ctx`, so every full page has it. True: base.html renders no clock form (no date button, +30 d or "Use latest data"), shows the shared-demo note above `main`, and the Approvals empty state says the clock is fixed. Partials rendered without `base_ctx` (`partials/explain.html`, `partials/followup.html`) do not get it. Omitted means false. |

The SIMULATED CLOCK banner shows when the date asks are decided as of differs from `today`: `sim_clock` when the clock is set, else `decision_date` (with `simulated` false the banner says the clock is not set and the data ends on that date).
- It fails closed: when either key is missing, it shows "CLOCK UNKNOWN".
- Recommended wiring: inject `sim_clock`, `today` and `data_version` as Jinja globals, or through one dependency that every route merges in. Then no route can forget them.
- The clock menu button shows a red dot on exactly the same rule (`base.html` computes `_off` from the same keys), and the menu shows "Use latest data" only when `simulated` is true. On phones the menu sheet repeats the strip's label as a red heading (`.hm-clock`) on the same rule.

Sidebar hooks (`header.sb#sidebar`, frontend/DESIGN.md, Layout: Sidebar). These ids are what js/shell.js, the OOB badge and card swaps, `tests/api/test_routes_shell.py` and `tests/api/test_sidebar.py` rely on:

| Hook | Where | Used by |
|---|---|---|
| `#menuBtn` (`aria-haspopup="menu"`, `aria-expanded`, `aria-controls="hmenu"`) | sidebar foot, under the club card | js/shell.js opens and closes the menu |
| `#hmenu` (`role="menu"`) | to the right of the sidebar, bottom-aligned with the button; a full-width sheet at 900px and below | js/shell.js; Esc, outside click and focus leaving close it |
| `#clockForm`, `#clockDate`, `#dateBtn` (`data-cur`, `data-start`, `data-end`, `data-today`), `#dateLbl`, `#plus30` | first group in the menu | the date picker posts the form; `hx-disabled-elt="#clockForm button"` and `hx-indicator="#clockBusy"` are unchanged |
| `.clock-grp` (`role="group"`, "Clock") | inside `#clockForm` (the form itself has no role) | groups the date row and "Use latest data" for assistive tech |
| `#latestBtn` (`data-today`) | menu, only while the clock is set | js/shell.js sets `#clockDate` to today's date and submits the form directly (not through the picker), which clears the clock; `#dateLbl` is left alone |
| `.hm-clock` | top of `#hmenu` while the strip shows | phone-only heading (CSS hides it above 900px), `aria-hidden` |
| `.clock-cite` | end of the strip's line | the strip's source: replay clock or data end, plus `data_version` |
| `#themeSeg` (`menuitemradio` buttons with `data-theme-set`) | menu, "Theme" | Light / Dark; replaces the old `#themeBtn` |
| `nav.sb-nav`, `a.sb-link` (`aria-current="page"`), `#qbadge` | sidebar, the pages in two groups | js/shell.js moves `aria-current` on click and on a back/forward cache restore; the Approvals badge is swapped out of band. Its figure uses `--sb-badge-ink` on the `--warn` amber (white in light, near-black in dark) |
| `#sbCol` (`aria-expanded`, `aria-controls="sidebar"`) | beside the wordmark | collapses the sidebar to the icon rail (also the `[` key); state in `localStorage` `tda-sidebar`, applied before paint as `html[data-sb]` |
| `#sbClub` (`[data-club-open]` links: `edit`, `switch`) | sidebar foot | opens the club drawer; redrawn out of band after a drawer save or forget, after a profile chip is removed under an answer, and from `GET /club/card` after Back restores an htmx snapshot |
| `#clubDrawer`, `#cpBody`, `#cpErr`, `#cpStatus` | body level, after the page | the club drawer: its body comes from `GET /club/panel`; a failed load or save shows in `#cpErr`; `#cpStatus` announces "Saved." or "Removed." |
| `#clockTxt` | the strip | eased in after a clock change |

There is no detail switch (`#modeSeg`, `html.is-expert` and the `tda-mode` key are gone). Both readings live in each "?" and the working panels have their own buttons:

| Hook | Where | Used by |
|---|---|---|
| `m.q(title, body, source, label=none, expert=none)` | `partials/macros.html`, every "?" | `expert` is one line or a list; a string is a sentence, `{"f": "..."}` a formula line. It is written to `data-x` as JSON (unescaped once first, so a line built next to Markup is not escaped twice); `data-h`, `data-b`, `data-s` are unchanged. js/shell.js builds the Expert panel with `textContent`, never `innerHTML`. Every call passes `expert`; `tests/api/test_routes_shell.py` checks every rendered "?" on Ask, Track record and Activity for it. |
| `#pop`, `#popTabs` (`role="tablist"`), `#popTabS` / `#popTabX` (`role="tab"`), `#popB` / `#popX` (`role="tabpanel"`), `#popH` | end of `<body>` in `base.html` | the one shared help leaf; the tabs show only when the button has `data-x`. `#popH` (the leaf's title, which names the dialog) is a `p.pop-h`, not a heading, so the empty leaf never breaks a page's heading order |
| `#showWork` (`aria-controls="askExpert"`) and `#btWork` (`aria-controls="btExpert"`), class `work-btn` with `aria-expanded`, `data-show`, `data-hide` | above `#askExpert` on Ask, above `#btExpert` on Track record | js/shell.js opens and closes the `.expert` panel (height 0 and `inert` while closed) and keeps it open across the `#result` swap and a clock change |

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
| `explained_by` | str or None | no | `"offline"` when the offline reader's figure-only summary (`backend/agent/offline_parse.py` `explain_offline`, no Claude key set or `TDA_PARSER=offline`) wrote the text: "In the agent's words" is retitled "Summary from the figures (no Claude key set)" and no copy says Claude wrote it. None for Claude's text. |
| `explained_by_reason` | str or None | no | `"no_key"`, `"forced"` (`TDA_PARSER=offline`), `"cap"` (the daily spend cap, which also adds the cap line) or `"busy"` (Claude calls in flight held the rest of the cap for over 15 s, which adds the line "Claude is answering other visitors right now, so the built-in reader answered this one."), for the heading's wording. |
| `explain_offline_now` | bool | no | Set by the routes (`context.explain_offline_keys(cfg.explain)`): True when the app uses the default explainer and no key is set (or `TDA_PARSER=offline`), so a pending or offered explanation is worded as the figure-only summary, not as a model call. An injected explainer (tests) keeps the model wording. |
| `explain_offline_reason` | str or None | no | Set with `explain_offline_now`: `"no_key"`, `"forced"` (`TDA_PARSER=offline` with a key set) or `"cap"` (the daily spend cap reached), so the pending line and the re-solve offer name why the summary is offline. None when `explain_offline_now` is False. Never `"busy"`: that is known only once a call is refused, and stored as `explained_by_reason`. |
| `reader` | str or None | no | `"offline"` when the offline reader (pattern matching, no model call) read the question. Shows one line under "Understood as": "Read by the offline reader (pattern matching, no Claude key set). It understands fewer phrasings; set ANTHROPIC_API_KEY for the full reader." From the stored solution, else the run's `parse_request` row (a question or an unsupported request stores no solution). A re-solve carries its source run's reader. |
| `reader_reason` | str or None | no | `"no_key"` (no key set, whatever `TDA_PARSER` says), `"forced"` (`TDA_PARSER=offline` with a key set), `"cap"` (a key set, the daily spend cap `TDA_DAILY_CAP_USD` refused the parse) or `"busy"` (a key set, Claude calls in flight held the rest of the cap for over 15 s); `"forced"` words the line for `TDA_PARSER=offline` instead, `"cap"` words it "Today's AI budget is used up, so answers use the built-in reader until midnight UTC." and `"busy"` words it "Claude is answering other visitors right now, so the built-in reader answered this one." |
| `explanation_requested` | bool | no | False only on a re-solve (`POST /runs/{id}/resolve`): no explanation was asked for, so "In the agent's words" shows a neutral "Write the explanation" card that posts `/explain/{run_id}/retry`. Never auto-loads, never styled as a warning. Missing reads as True. |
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

### Ask display keys (Dressing Room)

`backend/api/context.py` (`ask_context`, then `ask_display`) adds these for a stored `ok` run. Every value is read from the stored solution payload, its `view` block or `reports/backtest.json`; nothing is rescored. A missing key hides its element.

| Key | Shape | Feeds |
|---|---|---|
| `rails` | `[{label: str or None, hangers: [pick, ...], position, noun, plural}]` | The peg rail. sign_one: one rail, the pick first. squad_fill: one rail per slot. `noun`/`plural` are the rail's own position words ("chance to beat a typical centre-forward"); every hanger on a rail shares its pick's position. Per-pick keys (`prev_minutes`, `is_eu`, `citizenship`, foot, league) come from `view.players`, merged by `solution_view`, which also adds `league_flag` (see Country flags below). Each hanger also carries `avail_flag`: `rigor.availability_flag` for a player whose stored league is RU1 or UKR1 on or after 24 February 2022, as `{kind, player_id, player, league_id, label, text, source}`, else None. The card shows the run's stored `rigor.flags` for that player, else `avail_flag`, so an alternative is flagged as the pick is. |
| `verdict` | dict or None | "Why X first" and the Close call chip. |
| `budget_rule` | `{budget, used, total, used_pct, cap_pct, ghost, ghost_pct}` or None | Club rules budget bar. `ghost` (or None): `{name, surname, price, score, pick_score, over, total_with, replaces, replaces_surname, noun, available, sentence}` from the solver's budget sentence; the tick sits at `total_with` (budget plus overspend, the total with him in place of `replaces`), so on squad_fill it is measured against the money left for that pick's slot. `sentence` is cited. |
| `score` | dict or None | Score breakdown under the formal problem (`ev`, `price`, `fit`, `lo`, `lam`, `kappa`, `fee_risk`, `downside`, `total`, `ok`, `full_ev`, `leaving`). With the Spec's `weights.price_left` on, `ev` is (1 - p_left) times `full_ev` and `leaving` is p_left times `full_ev` (the "chance of leaving" line); it is None when the stored pick has no `p_left`. Off, `leaving` is None and `ev` equals `full_ev`. |
| `pitch` | `{zone, tok, others, initials}` or None | "Where X plays". |
| `settle` | dict or None | "Will he settle in?": the move (`from`, `to`, `same`), the shrunk `rate` over `n` movers with its dots, the 80% Beta-posterior range `lo`/`hi`, `compare` (the same rate from each source league into the target with n >= 20, his own always listed) and `examples` (the three most recent movers on his route with first-season minutes), both computed as of the run's as_of in `backend/api/settle.py` and None on old runs or when the recomputed rate differs from the stored one. Flags: `from_flag`, `to_flag`, and `flag` on each `compare.rows` item (None for the "Lower or uncovered leagues" row). |
| `budget_from_profile` | bool | True when the question named no budget and the club profile's figure was used (`spec.applied_from_memory` holds "Budget EUR ... from your club profile."). "Before you decide" then says the budget was assumed. Optional: read with `is defined`. |
| `scatter` | `{w, h, l, r, t, b, xt, yt, dots, n, ...}` or None | Price against value. Pick and runner-up dots carry `label: {x, y, anchor, w}`, already flipped to stay inside the plot. |
| `sens` | `{kappas, rows, changed, total, squad}` or None | The sensitivity grid. `changed` counts the solver's own `changed` flags (the selected set differs from the one at the Spec's weights); cells carry `changed` and `cls` (`k` kept, `r` runner-up wins, `m` other). Old runs without the flag compare top picks. |
| `records` | list of record dicts | One record line per picked position (sign_one: one). From the report: `{position, noun, plural, n, valued, left, agent, actual, actual_valued, years, generated, label ("25 Nov 2026"), data_version, source, from_report: True}`; `agent` is over `valued` picks still in the data, `left` = `n - valued`. Fallback, the run's stored `backtest_spec`: same keys with `valued`, `left`, `actual_valued` None and `from_report` False. |
| `record` | dict or None | `records[0]`, kept for older callers. |
| `record_stale` | bool | True when `reports/backtest.json` is newer than the run (stored backtest on another snapshot or an earlier date, run created before the report's date, or the file modified after the run). With an explanation present, a muted line says it was written against an earlier backtest. |
| `sources` | list of citation dicts | Sources list in the working, deduplicated on (table, key). |
| `formulation` | dict or None | The formal problem minus `lp_text`. |
| `pos_noun`, `pos_plural`, `target_short` | str | Copy. squad_fill: `pos_noun` is "player" and `pos_plural` the pool label; per-pick words come from the rail. |
| `pool_label`, `pool_noun` | str | "centre-backs and centre-forwards", "centre-back or centre-forward": the scatter caption and the pool help. |
| `pool_by_position` | `[{position, noun, plural, n, in_reach}]` | The pool chips, one per position, counted from `view.pool_points`. |
| `pool_n`, `pool_in_reach` | int or None | Pool totals (help text; the chip when `pool_by_position` is empty). |
| `fit_minutes` | int or None | The "plays regularly" threshold: the run's stored `fit_threshold_minutes`, else the orchestrator constant. |
| `source_run_id` | int or None | Set on a re-solve: "Re-solved from R-xxxx". The primary button then posts `/runs/{run_id}/queue`. |
| `queued_proposal_id` | int or None | On a re-solve, the ask draft already filed for this run, if any ("Filed in Approvals as P-xxxx", with "Open in Approvals"). |
| `reveal_ready` | bool | The data reaches the last day of the run's outcome window (`reveal_last_day`, as_of + 820 days), the rule `POST /reveal` checks. The Reveal buttons show only when it is true and the clock is in the past; a context without it shows them on the clock alone. |
| `cap_choices` | `[int]` | Non-EU cap buttons after "No cap": 0 to `MAX_NON_EU` (10, `repo.MAX_NON_EU`, shared with the profile default in memory.py), the range the resolve route accepts, so any saved profile value is a button. Also set when the solve is infeasible, which shows the cap rule on its own. |
| `rules` | dict | Club rules switches from `rules_view` (backend/api/context.py): `age`, `foot`, `over29`, `squad` are lists of `{label, vals, on}` options whose `vals` are the `POST /runs/{id}/resolve` fields that option sends; `squad` carries `locked` and `reason` when the run has no buying club; `eu_hint` is LaLiga's commonly cited non-EU cap when the target is ES1; `leagues` lists the source leagues as `{id, name, flag}`. `change` is `resolve_change` of a re-solve's overrides ("budget: EUR 5.0M; weights: lam 0.5"), naming the Re-solve form's keys and the follow-up's budget, target league and weights; None when it names none, and the "Re-solved from" line then says "with changed rules". The pick card's citizenship badge comes from `eu_badges`: `badges` maps player_id (str) to `{text, kind, flag}`. |
| `deals` | `{panels, squad, budget, n_over, lam, kappa, ru_label}` or None | "Best deals within your budget" on the face (`deals_view`). None when any stored pool point lacks `score_eur`, fewer than 2 points, or no picks; the old scatter then stays in the working. One panel per position (squad_fill: two, each cut at the money left after the other pick, the stretch beyond shaded). A panel: `{position, h, lede (segments), tips ({index: {pid, head, sub, rows [[label, value]], note, src}}), layouts {in, all} x {w, m, n}, table (top 10), aria}`. A layout is a drawn SVG: `{w, h, ml, mt, pw, ph, yt, xt, zero, bud_x, band, strip, dots [{i, pid, x, y, c, r}], labels [{x, y, text, cls, lead}], bud_t, cap_t}`. `in` cuts the log price axis just past the budget and stacks over-budget players in a strip; `all` widens it to every price. Sizes: wide 1120, mid 680, narrow 340 units across, picked by the plot's own width (container queries). |
| `money_curve` | `{sizes {w, m, n}, tips, n, lede, asked, lo, hi, nobody, steps}` or None | "What more budget buys" (`curve_view`), from `view.budget_curve`: the same question re-solved at other budgets. A size: `{w, h, ml, mt, pw, ph, path, xt, yt, dots [{i, pid, x, y, c ("pk" asked, "sp")}], labels [{x, y, anchor, text, cur}], bud_x, zero}`. Labels avoid the step line, the budget line and each other; a change label with no clear spot is dropped. Budgets with `objective_eur` null (nobody can be signed) are not drawn; `nobody` names the highest of them below the line. `steps`: `[{budget, eur, names (surnames, or "same pick"), full, score, asked, pid, i}]` (`budget` the formatted text, `eur` the same budget as a number). None when fewer than 2 budgets solved. |
| `squad_fit` | `{position, plural, as_of, rows, cells, places, held, mode, lede, filial, dep, deps, minutes_source}` or None | "Our squad at this position" (`squad_view`), only when the make-room rule fired (the run stored `view.squad_fit`). `rows`: the signing first, then the club's players at his position by share of league minutes (`share` None for the signing). `deps`: every departure in `squad_fit.departures`, each `{name, sur, player_id, mode ("sold" or "loaned"), age, position, price, ev, share, obj}`; `dep` is the first. `cells`: the registration list, `{pid, name, sur, pos, age, status ("holding", "signing", "sold", "empty"), mode}`; a loaned player is status "sold" with mode "loaned"; a cell with no name and no player is "empty". |
| `steps` | `{stages, n, total_ms}` or None | The closed "Show the steps" panel under a finished answer (`steps_view`), rebuilt from the run's `tool_calls` rows in `progress.STAGES` order, so a run opened later shows it too. Each stage as in Progress below, state "done". |
| `clarify` | dict or None | Set for a `needs_clarification` run from `repo.get_clarify` (`clarify_view`): `{slot, missing (label of the asked slot), question, why, options (first 8 of [{value, label}]), more (the rest), understood [{slot, label, value}], answers, first, later (labels of the other gaps in `missing`)}`. On the league slot each option also carries `flag`, from the league id in the trailing brackets of its value ("LaLiga (ES1)"); the posted value is unchanged. None: the page shows the plain question and a free-text answer. |
| `rails[].photos`, `rails[].photo_credits`, `rails[].photo_credits_api`, `rails[].photo_missing` | dict, list, list, list | Player photos on the rail (`rail_photos` in backend/api/context.py, as of the run's `spec.as_of`). `photos` maps player_id (str) to a `photo_view` dict (see the player profile's `photo`); the pick's thumbnail uses `src` (250px), the others `src_small` (120px). `photo_credits` covers the shown Wikimedia photos only (`source` "wikimedia"), in rail order, each the `photo_view` keys plus `who` (surname), for the credits line under the rail in its short form ("Arteaga: <author>, <licence>", plus " (taken after this date)" when `when` is `after`, or " (uploaded after this date)" when that date is only the upload time (`uploaded_only`); the full date wording stays on the profile). `photo_credits_api`: the shown API-Football headshots (`source` "api_football"), in rail order, each the `photo_view` keys plus `who`; an API-Football image has no author, licence or date (those keys are None), so the line credits each as "Photo: API-Football". `photo_missing`: the hangers without a photo, with `reason_text`. The pick caption, the alternatives line and each player modal branch on `photo_view.source` the same way, and no credit prints "None". |

### Ask: run line, club rules budget, player modal

`cx.ask_context(con, run_id, ...)` also adds these keys:

| Key | Shape | Feeds |
|---|---|---|
| `run_latency_ms`, `run_cost_usd` | number or None | From the runs row. Latency grows by the explanation's time once it lands; cost is 0 for a re-solve. |
| `run_latency_text`, `run_cost_text` | str | The same figures in words (`latency_text`, `cost_text`): "850 ms", "16.5 s" or "2 min 05 s"; "no AI cost", "under $0.01" or "$0.07". The pick card's run line (`#runSummary`, "Run R-0001 · answered in 16.5 s · $0.07 AI cost") reads them, with one cite to the runs row. |
| `rules.budget` | `{value, asked, min, max, step, ticks: [{eur, text, pct}] x3}` or None | The Edit club rules budget slider (`budget_slider(budget, asked)`). The scale runs from a third to double the asked budget (the root of the re-solve chain), in steps of 500k from 2M, 50k from 200k and 10k below that, clamped to `MIN_RESOLVE_BUDGET_EUR` and `MAX_RESOLVE_BUDGET_EUR` (backend/agent/orchestrator.py) and widened to hold the current budget after a re-solve. None without a budget. |
| `AGE_PRESETS` | `((None,21),(None,23),(None,25),(None,27))` | The age switch after "Any" (Any, Up to 21, Up to 23, Up to 25, Up to 27). The asked range is appended when it is different. |
| `deals.panels[*].layouts[lay].w.dots[*].g` | bool | True when the player's `ev_eur > price_eur`: the "Worth more than they cost" segment (`circle.gain`). |
| `money_curve.steps[*].eur` | number | "Try a budget" (`script.tb-steps`): the sentence while the slider moves. |

`POST /runs/{id}/resolve` takes `budget_eur`: whole euros from `MIN_RESOLVE_BUDGET_EUR` (10,000) to `MAX_RESOLVE_BUDGET_EUR`; "" leaves the budget unchanged; a bad value returns 400 with "Not re-solved ... Nothing changed."; the other fields keep the source run's overrides. The Edit club rules slider (`#budgetForm`, `hx-trigger="change"`, so it posts once, on release) and "Try a budget" (`#tryBudget`) both send it alone. `#rulesPanel` starts open on a re-solve or an infeasible run; "Back to your request" links to `source_run_id`.

Client side (js/ask.js):
- **Player modal:** the server renders one `template.pm-data[data-pid]` per shortlist player (the pick and each alternative: the fee, worth, peers and plays tiles, each cited; the 80% range; for an alternative "Why not him?"; "See his full player report"). `.pm-open` buttons clone it into one `dialog.pm`, opened with `showModal`; X, Esc or a backdrop click closes it and focus returns to the opener. There is no modal for other pool dots: they open `/players/{id}?run_id=` (a mouse click at once; on touch the first tap shows the reading and a second tap on the same dot opens it; Enter from the keyboard).
- **Mini pitch:** the card's pitch is flat. It has no `data-p3d`, so `js/pitch3d.js` does nothing on Ask.
- **Send to approvals:** `#toQueue`. On a solved re-solve it is a form posting `/runs/{run_id}/queue` ("Open in Approvals" once `queued_proposal_id` is set; until then the "Re-solved from" line says "Not in Approvals until you send it"); otherwise a link to `/queue`.

### Country flags

`backend/api/flags.py` turns names into flag codes: `country_flag(name)` for a Transfermarkt country name and `league_flag(league_id)` for the country of a domestic league (`competitions.country_name`, so GB1 gives England's `gb-eng`). Codes are ISO alpha-2 plus `gb-eng`, `gb-sct`, `gb-wls`, `gb-nir`; the file is `frontend/static/vendor/flags/{code}.svg`. Every flag key below is a code or None, and every one is optional: a run stored before the key existed, a name with no flag, or a missing snapshot renders the name alone.

| Key | Where it is set | Drawn |
|---|---|---|
| `league_flag` on each pick | `solution_view` | the pick card's tagline, beside the league (the pick only) |
| `flag` in each `rules.badges` value | `eu_badges` (None for an unrecorded citizenship) | the citizenship badge |
| `from_flag`, `to_flag`, `compare.rows[].flag` | `settle_view`, `_settle_history` | "Will he settle in?": the move line and the comparison rows |
| `flag` in each `rules.leagues` item | `rules_view` | the source-league chips |
| `flag` in each `clarify.options` / `clarify.more` item (league slot only) | `clarify_view` | the quick answers |

Templates read them with `.get` and draw them with `m.flag(code, static)`; `result.html` passes `static_url` (default `/static`).

`rigor` list items that are mappings with `text` print the text, then a muted line built from `breaks_if`, `source` and `citations`. Other mappings print as `key value` pairs.

### Progress: `partials/progress.html`

`POST /ask` with `HX-Request` starts the pipeline as a job and returns this partial at once (header `X-Job-Id`). Its root is `<div id="result" class="result progress" hx-get="/ask/job/{job}" hx-trigger="every 500ms">`. Context (`backend/api/progress.py` `progress_context`):

| Key | Shape | Meaning |
|---|---|---|
| `job` | str | The job id the partial polls. |
| `query` | str | What was asked; after a clarification, the question, then "Answer to your question:" and each answer. The partial shows "You asked" and one "Your answer" line per answer. |
| `stages` | `[{key, label, state, ms, detail, source}]` | Pipeline order. `state`: done, running, waiting or skipped (skipped stages are not shown). `source`: "tool_calls row N" or "tool_calls rows N to M". A `detail` starting "Failed" marks the step in the warn colour. |
| `done` | bool | Always False here: the finished poll returns `partials/result.html` instead. |

The steps are drawn by `partials/steps.html` (`list(stages)`, `dur(ms)`), shared with the `steps` panel of a finished answer. The heading is the running step's label (`aria-live`); a side box holds the run time (ticked by the shell clock, started from js/ask.js's `load` hook) and "You asked". js/ask.js applies each running poll in place (only the step rows that changed and the heading), keeps Find player (`#solveBtn`) disabled and spinning while the partial is on screen, and replaces it with an error card on a failed poll (404 after a server restart or after 10 minutes, a 500, no answer), which ends the polling. Back to a history entry saved mid-ask reloads the page.

### Why this pick: `partials/explain.html`

`POST /ask` renders the decision as soon as the solve and the deterministic steps finish; the run is stored with `explanation_check: "pending"`. `result.html` includes `partials/explain.html`, which in that state shows a status line and posts `/explain/{run_id}` on load (`hx-swap="outerHTML"` on `#explain`). The route runs the explanation once per run (`orchestrator.explain_run`), stores it with its check, adds its tokens, cost and duration to the run, and returns the same partial with the keys `run_id`, `explanation`, `explanation_blocks`, `explanation_check`, `explanation_issue` (from `context.explain_context`). A re-render of a run (`GET /?run_id=`) shows whatever is stored.

States: text present prints the explanation; `pending` or `running` prints the waiting line (`running` polls again after 3 s, while another request holds the call); `failed` or `unavailable` with an issue prints the warn card with a "Retry the explanation" button (`POST /explain/{run_id}/retry`); anything else prints nothing.

Billing: one model call per pending state. A claim is never taken over; one older than `CLAIM_STALE_S` (480 s) ends as `unavailable` without a call. Only the user's Retry starts another call, and only from `failed` or `unavailable`.

### Transfer Agent column: `partials/followup_column.html`, `followup.html`, `revision.html` (backend/api/chat.py, revision.py)

`followup_column.html` is included twice, chosen with `fu_slot`:
- `"aside"` (ask.html's `{% block aside %}`, base.html's `<aside id="aside" aria-label="Transfer Agent">`): the column shell on every Ask page, `#agCol` with its header ("Transfer Agent", "Changes this pick when you ask.", close X), the resizer `#agRsz` (`role="separator"`), an empty `#agBody` and the phone pill `#agPill`. It starts closed and opens from "Change this pick" (`partials/agent_entry.html` in the pick card, `data-ag-open`, href `#followup`).
- `"result"` (under the Ask answer, when the answer has a run and a solved Spec): the conversation section, `partials/followup.html` without its follow-ups. The box loads them lazily (`data-src="/runs/{card}/followup"`, into `#fu-list`), so it works without JavaScript; js/chat.js moves the section into `#agBody` and loads the conversation there.

The grid is in sidebar.css (see `.shell.has-aside` there); chat.css draws the column; js/chat.js opens, closes, resizes and slides it. At 760px and below the column is a full-screen sheet (`role="dialog"`, `aria-modal`, the page behind inert). Esc goes through `TDA.on("escape")` and closes the column only when no help popover or `.cite-btn` popover is open and the club drawer is closed.

The form posts `POST /runs/{root}/followup` (`question`, at most 600 characters) with `hx-target="#followup"`, outerHTML, `hx-sync="this:drop"` and `hx-disabled-elt`. GET and POST `/runs/{id}/followup` render `partials/followup.html` with:

| Key | Type | Meaning |
|---|---|---|
| `run_id` | int | The conversation's root run (`followup.chat_root`: a run is in its parent's conversation only when a parent's follow-up re-solved it, so a rules-panel re-solve is its own conversation). A POST answers on the run that was posted. |
| `card_run_id` | int | The run on the card. |
| `followups` | list[dict] | Every follow-up in the conversation, oldest first (`followup.history_view`, shape below). |
| `followup_question` | str | The refused question, shown again in the field. |
| `followup_issue` | str or None | Why the question was refused (empty, too long, no solved answer). Nothing was stored. |
| `followup_max_chars` | int | `followup.MAX_QUESTION_CHARS` (600). |
| `followup_offline` | bool | The offline reader answers (no Claude client and the offline parser in use). |
| `followup_offline_reason` | str or None | Set with `followup_offline` (`offline_parse.reason()`): `"no_key"`, `"forced"` (`TDA_PARSER=offline` with a key set) or `"cap"` (today's spend reached `TDA_DAILY_CAP_USD`, `backend/agent/spend_cap.py`). `"cap"` words the header and the note under the form for the cap: "Today's AI budget is used up, so answers use the built-in reader until midnight UTC." None when `followup_offline` is False. Never `"busy"`: a follow-up whose first Claude request is refused (cap or busy) is answered by the offline router and stored with reader `"offline"`; an unhandled question then ends "Ask again after midnight UTC" (cap) or "Ask again in a minute" (busy). Inside the Ask answer (no `followup_*` keys) the partial reads `explain_offline_reason` instead. |
| `chat` | dict | `revision.chat_view`: `root`, `card_run`, `items`, `suggestions` `[{label, question, tool}]` (`followup.followup_suggestions`, without the questions already asked), `offline`, `about` `{run_id, pick, as_of, as_of_label, proposal_id}` ("About R-0004: Adrien Truffert, decided as of 1 Jul 2022"; `proposal_id` from `context.ask_proposal_id`), `clock_note` (a line when the decision date differs from the run's as_of, else None). |

`backend/agent/followup.py` answers: Claude picks tools (`resolve_with`, `compare_players`, `why_not`, `player_history`, `budget_curve`, `backtest_evidence`), reads their JSON results and writes a short answer; every figure in it is checked against those results. Without a key the offline reader runs one tool chosen from the wording. Each follow-up is its own run (trigger `user`, no Spec) with its tool calls and cost, linked to the parent run in the `followups` table. The parent run never changes; `resolve_with` stores a new linked re-solve.

Each follow-up (`followup.followup_view`, plus `revision` from `chat_view`):

```
{id, run_id (the follow-up's own run), question, status: "ok"|"refused"|"step_limit"|"error"|"running",
 answer_paras: [str] (empty unless ok), lead: str or None (the first sentence, split by
 followup.lead_and_details without cutting inside a figure), details: [str] (the rest),
 issue: str or None (the plain reason when not ok), offline: bool, offline_note: str,
 reader: "offline"|"claude", model: str or None, duration: str ("812 ms", "2.4 s"),
 cost_usd: float (the follow-up run's), data_note: str or None,
 steps: [{name, label, input_text, summary, duration, ok: bool, run_id (resolve_with: the new run)}],
 resolve_run_id: int or None (followup.last_resolve_run: the run its last successful resolve_with stored),
 revision: revision_view(con, root, resolve_run_id) or None}
```

`revision` (`revision.revision_view`, the Before/After, read from two stored runs with no tool call): `before_run`, `after_run`, `change` (`context.resolve_change`), `status`, `budget_before`, `budget_after`, `before` and `after` (`{players, names}`), `same`, `prov_before`, `prov_after`, `after_proposal_id`, `before_proposal_id`, `kind` (`"one"`: six tiles, price, value in 2 years, chance to beat the pool, plays regularly, age, club; `"many"`: total price and total value; `"none"`: the re-solve picked nobody), `tiles` `[{key, label, before, after, changed}]` (`changed` compares the shown text). js/chat.js copies the Before/After and the Undo bar to the top of the pick card (`.hanger, .pick-card, article`, in that order).

An answer bubble shows the lead, the details, the data note and the offline note. Its trace (the tool calls in call order, the reader or model, the duration and the cost) is not shown in the bubble; it stays on the follow-up's run in Activity (`/runs/<run_id>`). The view model still carries `steps`, `cost_usd`, `duration`, `reader` and `model`.

The answer prints only when status is `ok`; it is stored without markdown markers, as the figure check read it. A name several players share comes back as candidates (each with `in_this_pool`), so the answer asks which one is meant. A player id must be known before the decision date, as a name must. A follow-up makes at most 6 model requests, 8 tool calls and 3 re-solves. An ungrounded answer is stored with status `error` and its issue names the unsupported figures; its text is not shown.

"Use this pick" and Undo are `hx-get="/?run_id=N" hx-select="#result" hx-target="#result" hx-swap="outerHTML" hx-push-url="true"`: they never store a run and never post `/resolve`. On the new run's card the Undo bar says "Undo brings the card back; a draft already sent for approval stays in Approvals." "Send for approval" posts `/runs/{new}/queue` with HX-Request (see the routes table). js/chat.js keeps the open conversation when `#result` swaps to a run that belongs to it (`data-chat-run`, `data-card-run` or a turn's `data-after-run`).

localStorage: `tda-chat-w` (the column width: at least 320px, the answer column at least 480px, at most 60% of the space; arrow keys move it 16px, Home and End go to the limits, a double-click resets it) and `tda-chat-sb` (`"user"` once the user toggles the sidebar while the column is open; until then the sidebar collapses while the column is open on desktop and comes back when it closes).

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

Model citations use these table names.

**Derivation fallback.** When nothing matches, the mark shows a derivation instead:
- model output with `model_bundle`, as-of and `data_version`;
- solver output with `solution.solver`;
- or the price proxy.

Objective figures always show the solver derivation.

## Approvals: `queue.html` (`GET /queue`), with `partials/proposal_row.html` as the HTMX partial

`desk.queue` (and `_queue_page` for a refused profile save): base keys, plus `runs_view.approvals_view(con)` and `{watches, club, checks}`:

| Key | Type | Meaning |
|---|---|---|
| `proposals` | list[dict] | One `runs_view.proposal_card` per proposal, in the order of `proactive.proposal_views`: the proposal dict below plus `noticed`, `lead` and the card keys after it. |
| `counts` | dict | `runs_view.counts`: `{waiting, approved, rejected, stale, total}`; approved counts approved and sent. The three counter panels (Waiting with its "N stale" note, Approved, Rejected), each cited to App state. |
| `watches` | list[dict] | One dict per watch (shape below). |
| `club` | dict | `context.club_view` plus `club_list` (see the club profile paragraph below and the club drawer). |
| `checks` | dict | Optional. `proactive.watch_checks`: per watch id, its latest re-solve as replay stored it, `{as_of, trigger, changed, events_total, interval}`; only watches that were re-solved have one. |

Pending cards show Edit details, Approve and Reject; a stale card shows Reject; an approved card shows Send. Sent and rejected proposals are compact history rows in one `.panel.q-hist` (`role="list"`), newest first, with the facts, the picks table and the source line under a "Details" disclosure. Every card and history row links "Review" to `/runs/{run_id}`, its aria-label naming the run and the picks. js/queue.js plays the motion: a scale pop on Approve, a settle on Reject, the avatars flying out and back on Send, and the card avatars rising in on load.

The base proposal dict:

```
{id: int, run_id: int, kind: str, payload: dict (parsed payload_json), data_version: str,
 status: "pending"|"approved"|"sent"|"rejected"|"stale", created_at, decided_at,
 reason: str (optional, the last decision's reason),
 excluded: [{name, active}] (rejected only: the exclusions that rejection put in memory)}
```

`payload` keys the row reads, all optional:
- `title`, `reason`, `player_name`, `previous_pick`, `price_eur`, `p_beat_pool`, `note`, `as_of`, `total_price_eur`;
- `picks`: list of `{name, sub_position, price_eur, p_beat_pool, citations}` (from `backend/approvals/payload.py`). With more than one pick the row shows a per-pick table (price and P(beat pool), each with a source mark) and a Total; with one pick its `citations` back the Price and Beats pool marks.

`proposal_card` adds the avatar card's keys:
- `avatars`: per pick (up to `AVATARS_MAX`) `{src, src_small, initials, shown, source, author, licence, commons_url, name, pos}`; `avatars_before`: a watch-filed proposal's earlier picks (the noticed card greys them, `.nt-old`, beside the new ones), else [].
- `names_line` ("A + B" or None), `pos_phrase` ("Two centre-backs" or None), `total_eur` (cited as a proxy sum, or to player_valuations for one pick), `budget_eur` (the answered Spec's budget or None, cited to the request), `request` (its question, first line), `photo_as_of`. The money line reads "Two centre-backs · EUR 19.0M of EUR 20.0M".

`partials/avatars.html`: `av(a, cls)` and `credits(avs, cls)`. Credits branch on `source` ("api_football": "Photo(s): API-Football"; "wikimedia": name, author linked when there is a `commons_url`, licence and "Wikimedia Commons") and never print a missing field.

`partials/qtitle.html`: `qt_part` "title" (the h1 `#qTitle`, "Approvals", whose accessible name carries the waiting count), "counts" (the counters `#qCounts`) or anything else (both, the out-of-band copy). It reads `pending_count`, `counts` (optional) and `oob_badge`.

Kinds `shortlist_to_club` and `send_shortlist` are written to the outbox when approved (`backend/approvals`, `OUTBOX_KINDS`), so for them the confirm reads "Approve and send to the club" and the row goes straight to `sent`. Other kinds go `approved`, then wait for Send. There is no undo route.

`POST /proposals/{id}/{action}` also passes `outbox_error` (str or None): set when an approve was recorded but its outbox file could not be written (`Decision.outbox_error`), or when Send's write failed (an `OSError`, `ValueError` such as an encoding error, `TypeError` or `sqlite3.Error` from `approvals.send`, the failures `approvals._finish_send` counts). The row then stays `approved`, says in plain words that nothing was sent, names the reason, and keeps its "Send to the club" button, which retries the write.

`POST /proposals/{id}/{action}` passes `p` (a `proposal_card`), `counts`, `data_version`, `acted` (the action that just landed: js/queue.js plays its motion) and `oob_badge: True`, which renders the sidebar's Approvals badge, the h1 `#qTitle` and the counters `#qCounts` out of band.

Approvals also reads `club` (`club_view(con, as_of=decision date)`: `{line, league_id, leagues, club_id, club_name, club_groups, club_season, club_listed, own_club_name, budget_eur, budget_m, positions, position_options, non_eu, squad_places, errors, draft, preferences}`) for the club profile and preferences forms. `club_groups` is `[{league_id, label, name, season, season_label, clubs: [(club_id, name)]}]`, one per league with player minutes, sorted by name, for the season of the decision date, or the league's latest season when its games stop earlier, and then the optgroup label adds that season (`backend/api/clubs.py`); `club_season` reads like "2023/24"; `club_listed` is false when the saved club is not in that season's list, and the template then keeps it as the selected first option. The "Your club" form posts `kind=club, value=<club_id>`; the route saves the league the club was listed under. The league form (`kind=club_league`) drops the club.

`club.club_list` (`backend/api/clubs.py` `club_list`): `{league_id: {used_season: "2021/22" | None, clubs: {club_id: {used: int | None, crest: url | None}}}}`. `used` counts distinct players with minutes in that league's games dated before the decision date, for the last season with games before it (on 1 July 2022, 2021/22, labelled so); `crest` comes from the pinned API-Football id map (`api_football_ids.crest_for`).

The editable profile (`backend/agent/memory.py` has the rules): `own_club_name` is a club the user typed (display text, escaped on output, no club_id, so the squad rule stays off for it); its form posts `kind=own_club, name, league`, and a real club after it, or it after a real club, replaces the profile. The defaults for every question each post to `/preferences` and an empty value clears them: `kind=profile_budget, value=<EUR millions, up to 2 decimals, 0.1 to 500>` (`budget_eur` is the saved euros, `budget_m` the millions the field shows, "" when unset), `kind=profile_positions` with one `positions` field per ticked sub-position (`positions` the saved list, `position_options` all 13), `kind=profile_non_eu, value=<0 to 10>` and `kind=profile_squad_places, value=<0 to 25>` (`non_eu`, `squad_places`: int or None). The squad places form shows only with a real club (`club_id`), and saving a typed club or a league alone clears that default. A refused save stores nothing and returns this page with status 400: `errors` maps the form's kind to the plain-words reason shown under its field, and `draft` maps it to the refused input, shown again in the field (for `own_club` a `{name, league}` dict, for positions a list). With `HX-Request` the refusal is a bare 400 instead. Each applied default appears in a Spec's `applied_from_memory` as "Budget EUR 3.00M from your club profile.", "Position(s) ... from your club profile.", "Non-EU places N from your club profile." or "Free squad places N from your club profile.", and `POST /preferences/remove` with that line clears the default only while the default still has that value (an older answer's line for a since-changed default gets 404). A default fills only a field the question left empty and never answers for something the question named: a budget, a free transfer or a position word keeps it out. When the parse asked a question about something else (which league, which position), the question stays and ends with the default as a suggestion, e.g. "Your club profile's default budget is EUR 3.00M." Re-solving an answer (`POST /runs/{id}/resolve`) starts from the Spec that answer solved, so the profile values it used stay in it; only the re-solve's own overrides change them, and a profile line the override replaced is dropped.

The outbox markdown (`outbox_markdown` in `backend/approvals/approvals.py`) lists each pick of a squad with its proxied price and P(beat pool), then one line naming both sources.

Watch dict:

```
{id, spec_id, active: bool, created_at, position (optional), budget_eur (optional),
 query (optional), current_pick (optional), last_solved_at (optional)}
```

## Club drawer: `partials/club_panel.html` (`GET /club/panel`, and the profile POSTs with `drawer=1`)

Keys: `club` (as on `/club`, with `club_list`), `drawer_card` (`context.club_card`, always passed: the drawer head draws the current club, its crest with its credit as the title, else its initials), `club_card` (only when it changed) and `queue_club`. The drawer's ids are prefixed `dr-`.
- Club list: a search box (`#dr-club-q`, `data-club-filter`) and one radio per club in `#dr-club-id` (`role="radiogroup"`), grouped by league under sticky headings. Each club shows its crest (lazy) and "League · N players used in 2021/22" from `club_list`; "No club matches" shows when the filter matches nothing. One source note under the list covers the counts and the crests.
- Non-EU places and Free squad places: −/+ steppers, an input bound to its own small form by `form=`, and a "No limit" / "Rule off" checkbox that empties or restores the value.
- Every field saves on its own; `#cpErr`, `#cpStatus` and the per-field error ids are unchanged. js/shell.js opens and closes the drawer and fills `#cpStatus`; js/proactive.js runs the club filter and the steppers. The Approvals page's own copy of the form is unchanged.

## Activity: `runs.html` (`GET /runs`)

`desk.runs`: base keys, plus `runs_view.activity_view(con, 200)` and `{selected, trace}`.

- `runs`: one `runs_view.run_row` each, newest first: the run dict below plus `pick_names` (list, [] without a stored answer) and `explanation_check` ("passed" | "failed" | "skipped" | None).
- `totals`: `{requests, asked, cost_usd, avg_s (None when no run has a latency), checked, passed}`; `checked` counts only answers whose explanation was checked against the solver output. The four tiles read them: Requests ("N asked by a person, $x each on average"), Total AI cost, Average time ("%.1f s") and Answers checked (`passed/checked`, red when a check failed), each with an `m.cite`.
- A row shows the id link and its date, the quoted question, "Answer: names" with an "answer checked" badge, a status chip only when the run is not ok, time and cost chips, and a chevron. On phones the rows are two lines.

The run dict (`context.run_view`):

```
{id, trigger: "user"|"schedule"|"event", status, model (None when no model call), input_tokens,
 output_tokens, cache_read_tokens, cost_usd, latency_ms, data_version, error, created_at, spec_id,
 question (str or None: the Spec's source text, a clarification answer after "(answered: ...)"),
 source_run_id (int or None: set on a re-solve, and on a follow-up run, the run it asked about)}

A follow-up run (no Spec) has question "Follow-up on R-0007: <the question>". `/?run_id=` on one says it is a follow-up and names the run whose answer lists it.
```

Also `selected` (the run in `?run_id=`, else the newest; None when there are none) and `trace` (`trace_view` of its tool calls, or None):

```
trace: {bars: [{tool, label, ms, start (percent), width (percent), llm: bool, rows, summary}],
        total_ms: int, cost: {parse: float, explain: float, followup: float, other: float}}

`followup_model` bars are model calls (`llm`), and their cost is `cost.followup`, shown as "Follow-up" when it is not zero. A follow-up tool's row is logged once, with its own time net of the registry calls it made (logged under their own names), so "Time in tools" counts each piece of work once.
```

`label` comes from `TOOL_LABEL` in `backend/api/context.py` (`resolve_run` reads "Re-solve"). Model calls (`parse_request`, `explain`) set `llm`.

Row clicks swap only the trace: each run link is `hx-get="/runs?run_id=N" hx-select="#runDetail" hx-target="#runDetail" hx-swap="outerHTML" hx-push-url="true" hx-indicator="#runDetail" hx-sync="closest tbody:replace"`. The clicked row shows a spinner and `aria-selected` at once, `#runDetail` is `aria-busy` while it loads, and focus moves to the trace heading (`#tr-h`) when it lands. A click on the row already loading or already shown sends nothing. Cmd, Ctrl, Shift or middle click opens the run in a new tab like any link. Without JS the link is a plain `/runs?run_id=N` page load. js/runs.js handles the row state and the focus; the table and tbody are display:block grid rows, and the hx attributes and `aria-selected` are unchanged.

## Run detail: `run_detail.html` (`GET /runs/{id}`)

`desk.run_detail`: base keys, plus:
- `run: dict`, the run dict above;
- `tool_calls: list[dict]`, in call order;
- `trace`: the same `trace_view` shape as on Activity;
- `runs_view.run_detail_view(con, run_id, cfg.backtest_path)`, which adds:
  - `approval`: `[{id, kind, status, created_at, decided_at, decisions: [{action, reason, created_at}]}]`, oldest first; [] when the run filed none. The page shows the status chip, the P-number, a sentence with the reviewer's note ("Your note" or "Your reason") and "Review in Approvals" or "Open in Approvals", linking to `/queue#prop-N`.
  - `answer` (None when it cannot be built): `spec`, `question`, `clarified`, `read_as` (chips), `assumptions` and `applied_from_memory` (under "How we read your request"), `solution`, `picks` (each with `photo`, an avatar; four cited tiles: Estimated fee, Worth in 2 years with its 8-in-10 range, Chance he outgrows peers, Chance he plays), `alternatives` (runner-up first, then the top alternatives minus the picks, each with `photo`), `verdict`, `sens` (held N of total weightings), `deciding` ("What decided it"), `pool_by_position`, `pool_n` (cited), `explanation_check`, `data_version`, `model_bundle`, `error`, `prov` (the `m.cite` source keys).

`partials/trace.html` reads the optional `trace_hide_q` (hide the question line) and `trace_check` (show the "Answer checked" pill inside the trace card). In the tool-call table an argument longer than 300 characters folds into `<details class="arg-long">`.

Each tool call:

```
{id, tool, args (dict, optional), args_json, citation (Citation, optional), citation_json,
 row_count, result_hash, duration_ms, result_summary (optional)}
```

Model calls are tool calls too: `parse_request` and `explain` rows carry `args` `{model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd}` (plus `explanation_check` and `error` on `explain`; plus `reader` and `reader_reason` on `parse_request`, and `explained_by` and `explained_by_reason` on `explain`, when the offline reader ran, with model `offline-rules`, zero tokens and cost 0), no citation, and their own `duration_ms`, so parse and explain latency read separately. A deferred `explain` row is logged when `POST /explain/{run_id}` runs, after the data tools.

## Track record: `backtest.html` (`GET /backtest`)

`review.backtest` calls `backtest_view.track_record(cfg.backtest_path, data_version)` (or `backtest_view.empty`), which wraps `context.backtest_context`. Base keys, plus the keys in this table and the Track record extras below:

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
| `strategies` | dict or None | Headline growth share per strategy (`agent`, `youngest`, `actual`, `random`, `most_minutes`, `max_mv`). `agent` is the one big figure. |
| `headline_n` | float or None | Real signings in the headline years. |
| `versus` | `{actual, youngest}` | Each `{verdict, difference, lo, hi}` or None: the notes under the bars. |
| `minutes` | `{agent, youngest}` | Minutes share, for the honest-read note. |
| `resamples`, `seed` | int or None | Bootstrap settings, for "Why these numbers". |
| `sweep` | dict or None | `reports/sweep.json` (`sweep_read`), coerced to the shape below. None shows "Sweep next" rows and hatched "not run yet" cells. |
| `sweep_unreadable` | bool | The sweep file exists but is unreadable, malformed or partial (no weights grid, a weight setting that is not `{lam, kappa}`, a malformed block). `sweep` is then None, plus a short note. |
| `report_unreadable` | bool | `reports/backtest.json` exists but could not be read or has the wrong shape: the empty state says so instead of "No backtest report yet". The route also falls back to this state if rendering a report value fails. |
| `constants` | `{min_minutes: {value, source}, horizon_months: {value, source}, weights: {lam, kappa, source}}` | The method constants with no sweep behind them, read from the code and cited by file and name. |

`sweep`:

```
{generated, data_version, tune_years: [int], holdout_years: [int],
 weights: {default: {lam, kappa}, chosen: {lam, kappa}, rule: str (quoted verbatim), kappas: [float],
           rows: [{lam, cells: [{lam, kappa, tune_beat, tune_n, holdout_beat, holdout_n,
                                 tune_left, holdout_left, shade (0 to 1), chosen: bool, default: bool}]}]},
 min_minutes: {grid: [{value, tune_beat, tune_n, pool_size_mean}], rule, role, chosen?, default?} or None,
 horizon_months: {grid: [{value, agent_beat, actual_beat, n}], rule, role, chosen?, default?} or None}
```

The verdicts table prints one `<tbody id="vt-{tile.id}" data-verdict="{hero verdict}">` per tile.

### Track record extras (`backend/api/backtest_view.py`)

Every figure is read from `reports/backtest.json`, `reports/sweep.json` or `reports/backtest_cases.parquet`, and each carries `m.cite` and an `m.q` with `expert`. Bands are `{value, lo, hi}`. Every extra is built so it never raises: a broken block becomes None and the page drops that part.

| Key | Shape | Feeds |
|---|---|---|
| `value_per_budget` | `{agent, actual, youngest (bands), vs_actual, vs_youngest, source}` or None | The "Value per €1 of budget" tile (`headline.fair.value_per_budget`). |
| `growth` | `{agent, actual, diff (bands), vs_actual, source}` or None | The median growth tile (`headline.intervals.sign_one.valued`, growth). |
| `goals` | list of `{key: growth \| value_per_budget \| minutes_share, label, measure, unit, leader, leader_label, leader_value, agent_value, runner_up, runner_label, runner_value, verdict, diff, vs_youngest, youngest_diff, youngest_value, source}` | "What is your club's goal?" (three tabs, `role="tab"`, arrow keys and Home/End in js/backtest.js). `runner_up` is set only when the agent leads; a measure the report lacks is left out. |
| `bar_extra` | list of `{key: age_curve, label, value}`, or [] | Extra strategy bars (`headline.sign_one.age_curve.beat_rate`). |
| `weak_spot` | `{position, label, agent, actual, questions, behind, agent_valued, actual_valued, min_questions, n_positions, source}` or None | "Honest weak spot": the worst gap among positions with at least 100 questions (`headline.sign_one.by_position`). |
| `head_to_head` | `{all (band), verdict, in_pool (band), in_pool_n, outside: {value, n, pairs, all_check, source} or None, source, in_pool_source}` or None | Head to head. `outside` is recomputed from `reports/backtest_cases.parquet` and shown only when that file reproduces the report's all-questions figure exactly. |
| `report_date`, `report_label` | str | The source line: "YYYY-MM-DD" and "26 Nov 2026" (`report.generated`). |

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

## Player profile: `player.html` (`GET /players/{player_id}`)

`backend/api/profile.py` (`profile_context`) builds every key below as of the panel clock (`as_of`, from `routes.decision_date`), reading only rows dated strictly before it. Values are plain Python (no pandas types), so StrictUndefined never meets NA. Citations are `Citation` lists for `m.cite`; `prov` is `{as_of, data_version, model_bundle: None, solver: None}`.

| Key | Type | Meaning |
|---|---|---|
| `as_of`, `as_of_label` | date, str | The clock and its "1 Jul 2022" label. |
| `player` | dict | `player_id, name, surname, sub_position, foot, age` (completed years on `as_of`), `height_cm, club_name, league_id, league_name, league_flag` (club and league from `asof.player_history`; `league_name` is `memory.league_name`, "Major League Soccer", never the vocab slug). |
| `citizenship` | dict | `items` (`[{name, flag, source}]`, present-day values) and `citations`. Read it as `citizenship["items"]`: `.items` is the dict method. |
| `value` | dict | `latest` (`{mv_eur, date, label}` or None), `n`, `rows` (latest first: `{date, label, mv_eur, club}`), `first_label`, and `wide` / `narrow`: geometry from `profile.value_chart` for a 680 and a 340 wide drawing (`w, h, l, r, t, base, line, area, points, yticks, xticks, labels, dots`), or None with no valuation. |
| `minutes` | dict | `total` (minutes in the 365 days before `as_of`) and `strip` (the result card's `minutes_view`, drawn with `m.minutes_strip`; None hides it). |
| `seasons` | list[dict] | Per `games.season`, latest first: `season, label, clubs, apps, minutes, goals, assists, yellow, red, first_date, last_date, so_far`. |
| `club_path` | list[dict] | Spells, latest first: `club, start, start_label, last_label, apps, by_transfer, from_club, fee_eur`. |
| `injuries` | dict or None | `tracked, days_365, days_730, muscle_730, cruciate, injured, has_rows, cohort_year, coverage, coverage_min, citations` (`backend/data/injuries.py`). Untracked values are None. None in public mode (`public.is_public`, no injury query runs), and the page then has no injuries section. |
| `ea` | dict | `matched` and `file_ends` ("26 Sep 2022", only at a clock after EA's last edition, else None, so no later date is printed). Unmatched: `why` (`ambiguous` or `none`). Matched: `edition, edition_label, stale_note` (set when `as_of` is after the last EA edition, 2022-09-26), `old_note, overall, potential, positions, goalkeeper, values` (six `{label, value}`; read as `ea["values"]`), `radar` (`w, h, cx, cy, r, rings, axes, verts, poly`; a missing value has no vertex and `poly` is then None), `citations`. |
| `similar` | dict | `rows` (`{player_id, name, similarity, club, sub_position, edition_label}`, five at most) and `reason` (`no_ea`, `no_group`, `no_vector` or None); with rows also `group, pool_n, citations`. |
| `api_football` | dict | `backend/data/api_football.player_record`: `status` (`not_connected`, `ok`, `no_match`, `error`), `message, api_id, api_name, transfers, sidelined, citations`. Display only. |
| `cites` | dict | Citation lists by figure: `players, club, valuations, latest_value, seasons, transfers, minutes`. |
| `came_from` | dict or None | Set by the route from `?run_id=` (`profile.came_from`): `href` (`/?run_id=N`), `run_id`, `as_of_label` (the run's decision date), `differs` (True when that date is not this page's clock, which the as-of line then says). None: the page links "Ask a question" to `/`. |
| `photo` | dict | The player's photo (`photo_view` in backend/api/context.py): the API-Football headshot when the pinned id map holds the player, else the Wikimedia Commons photo (`backend/data/photos`), else the kit shirt with his initials (`macros.kit`). Display only: it never feeds the model, so its date never hides it. Always: `initials, name, alt` ("Photo of <name>"), `as_of_label`, `shown`, `source` (`"api_football"`, `"wikimedia"`, or None when none is shown). Shown: `credit` (the plain credit line). An API-Football headshot sets `src` and `src_small` (the same URL) and leaves every Wikimedia key below None, so the head credits it "Photo: API-Football."; `player.html` branches on `source` before reading them and prints "No photo: <reason>" when none is shown. A Wikimedia photo: `src` (250px), `src_small` (120px), `author` (cut at 80 characters), `author_full`, `licence`, `licence_url` (the licence page, or the Commons page for a public-domain file), `commons_url`, `file`, `when` (`before`, `on`, `around`, `after` or `unknown` against `as_of`), `uploaded_only` (True when the date is the file's upload time, not the date taken) and `when_text` / `when_text_lc` ("Taken Nov 2017, 4 years before 1 Jul 2022", "Taken May 2025, after this date", "Date unknown"; a year-only date says "at least N years before"; an upload time reads "Uploaded Nov 2017, 4 years before 1 Jul 2022 (date taken not recorded)"). Not shown: `reason` (`none`, `licence`, `unusable`) and `reason_text`. |
| `forecast` | dict or None | `profile.forecast_view(con, run_id, player_id, as_of)`, the value forecast fan. None without `run_id` or for an unknown run. Else `{shown, reason, reason_text, run_id, run_as_of, run_as_of_label, horizon_months, data_version}` and, when shown, `{role: pick \| runner-up \| alternative, now, q10, q50, q90, price_eur, model_bundle, svg}`: q10, q50 and q90 are `value_lo`, `ev_eur` and `value_hi` of the run's stored solution view (`repo.latest_solution_for_spec` and `context.solution_view`, across the picks, the runner-up and the top alternatives) at +24 months. Not shown, `reason` says why: `not_in_run`, `after_clock`, `no_solution` or `no_forecast`. |

The page sets `page = "player"`, so no tab is highlighted. Flags: the profile head prints the league flag and one flag per citizenship, beside the names, as the result card's tagline does. The head is one card with the photo on its left and the facts as tiles; the shirt is hidden when a photo shows. Every player.css rule for it is scoped under `.pf`.

## Replay: `replay.html` (`GET /replay`)

The story keys come from `backend/api/replay.py` and are not listed in this file yet. It also passes `photos`: `{club, agent}`, each `context.photo_view` at the story's `as_of` (`agent` None with no pick), or None. The two players are a card pair (`.rp-pair`, two `section.rp-card`, ids `rpClubH` and `rpAgentH` kept), each with its photo or the kit shirt and a credits line naming each photo's source. "Jump 2 years" and "Back" are unchanged (js/replay.js).

## Routes the templates call

Every run id, in a path, a query (`?run_id=`) or a form field (`/watches`), must be 1 to 2^63 - 1 (SQLite's signed 64-bit range); outside it the route answers 422, never a 500.

| Method | Path | Form fields | Returns |
|---|---|---|---|
| GET | `/` | none | `ask.html` |
| POST | `/ask` | `query`, `clarification` (optional) | With `HX-Request`: `partials/progress.html` at once, header `X-Job-Id` (see Progress). A plain form post blocks and returns the page. |
| GET | `/ask/job/{job}` | none | While the job runs: `partials/progress.html`. Once finished: `partials/result.html` (Ask keys minus the page chrome, plus `sim_clock`, `today`, `data_version`) with `HX-Push-Url: /?run_id={id}`, so the address bar names the run and Back returns to the previous answer at rest. 404 for an unknown or expired job (kept 10 minutes). |
| POST | `/explain/{run_id}` | none | `partials/explain.html` (see Why this pick). Always 200 for a stored run, a timeout or a server error included; 404 for an unknown run. |
| POST | `/explain/{run_id}/retry` | none | `partials/explain.html`. Moves a failed or unavailable explanation back to pending (the returned partial then posts `/explain/{run_id}`); the ask is not re-run. A passed or running explanation is returned as it stands. 404 for an unknown run. |
| POST | `/reveal/{run_id}` | none | `partials/result.html` with `reveal` filled. 400 when the clock is today (see Errors). |
| POST | `/runs/{id}/queue` | none | Files the run's shortlist in Approvals as a pending `shortlist_to_club` draft (`queue_shortlist`, source "ask"). One draft per run: a repeat files nothing. A plain post then 303s to `/queue`. With `HX-Request` (the chat's "Send for approval"): 200 with `partials/queued.html` (`queued` `{proposal_id, run_id, new, text}`, `pending_count`, `oob_badge`: "Sent for approval as P-xxxx" or "Already in Approvals as P-xxxx", the badge out of band) and the header `HX-Trigger: {"tda:queued": queued}` for the toast. 404 for an unknown run, 400 when the run has no solved answer with picks. Same-origin checked. |
| POST | `/runs/{id}/resolve` | `max_non_eu`: "" or "none" for no cap, else 0 to 10; `squad_places_free`: "off" or 0 to 25; `max_over_29`, `age_min`, `age_max`: a number or "none"; `foot`: left, right, both or "none"; `budget_eur`: "" or whole euros from `MIN_RESOLVE_BUDGET_EUR` (10,000) to `MAX_RESOLVE_BUDGET_EUR`. An empty field leaves that rule as it is (except the cap-only post) | `partials/result.html` for the new, linked run, with `HX-Push-Url: /?run_id={new}`. No model call. 400 for a bad cap or budget ("Not re-solved ... Nothing changed."), 404 for an unknown run. |
| GET | `/runs/{id}/followup` | none | `partials/followup.html` with the conversation that run belongs to (`followup.chat_root`; see Transfer Agent column). 404 for an unknown run. |
| POST | `/runs/{id}/followup` | `question` | `partials/followup.html`, answered on the posted run, the new follow-up last. Blocks while Claude picks tools (up to 240 s). Always 200 for a known run: a refused question comes back as `followup_issue` with nothing stored, a failed follow-up as its `issue`. 404 for an unknown run. |
| POST | `/watches` | `run_id` | A short HTML note linking to Approvals ("See it in Approvals", HTMX), else a redirect to `/queue`. |
| POST | `/preferences` | `kind`, `value` | `HX-Refresh: true`. 400 when the value is refused. From the club drawer (HTMX with `HX-Target: cpBody`) always a 200 `partials/club_panel.html`: a refused save with the reason under its field; a saved one with "Saved." and `#sbClub` out of band. |
| POST | `/preferences/{id}/remove` | none | An empty 200 body. From the club drawer: `partials/club_panel.html`, with "Removed." and the card (and the Approvals page's section) out of band when the id was active; a stale id gets the plain form back. |
| GET | `/club` | none | `club.html`: the club profile form as a page (key `club`), where the sidebar's Edit and Switch club links go without JavaScript; a refused plain save to `/preferences` returns it with status 400 and the reason under its field. |
| GET | `/club/panel` | none | `partials/club_panel.html`: the club profile form for the drawer (see Club drawer; ids prefixed `dr-`). |
| GET | `/club/card` | none | `partials/club_card.html` alone (key `club_card`), for js/shell.js to redraw `#sbClub` after Back restores an older snapshot. |
| GET | `/queue` | none | `queue.html` (Approvals) |
| POST | `/proposals/{id}/approve` | `note` (optional) | `partials/proposal_row.html` with `p`, `counts` and `data_version` (see Approvals) |
| POST | `/proposals/{id}/edit` | `note` | `partials/proposal_row.html` |
| POST | `/proposals/{id}/reject` | `reason` | `partials/proposal_row.html` |
| POST | `/proposals/{id}/send` | none | `partials/proposal_row.html`. 400 or 409 when stale. |
| POST | `/clock` | `date` with `action=set`, or `advance_days` | Either the header `HX-Refresh: true` with an empty body, or the full current page. The form swaps `body`. One clock change at a time: 409 while another runs. `advance_days`: 400 when the clock is not set, when it is already at the data end, or outside 1 to 366; 500 with a sentence naming where the clock now is when the replay fails part-way. Public mode (`TDA_PUBLIC`): every post is 403 "The clock is fixed on this public demo. Run it locally to replay other dates." and nothing changes. |
| POST | `/preferences/remove` | `note`: the exact `applied_from_memory` string | An empty 200 body, or, when the line was part of the club profile, `#sbClub` out of band and nothing else. HTMX replaces the note's chip with the empty main content. |
| GET | `/runs` | none | `runs.html` (Activity) |
| GET | `/runs/{id}` | none | `run_detail.html` |
| GET | `/backtest` | none | `backtest.html` (Track record). It reads `reports/backtest.json`. When the file is missing, `available=False`. |
| GET | `/replay` | query `story`, `club`, `player`, `window`, `position`, `part` (all optional) | `replay.html` (Replay). Its other keys are set in `backend/api/replay.py` and are not listed here yet. |
| GET | `/players/{player_id}` | query `run_id` (optional) | `player.html` (see Player profile), as of `routes.decision_date`. 404 when no player has that id, or when he has no valuation and no appearance dated before that date. The result card links each pick's name here with `?run_id=` of the answer it shows, so the page can link back to it. |
| GET | `/favicon.ico` | none | `frontend/static/favicon.svg` as `image/svg+xml` (base.html also links it). |

### Errors

HTMX does not swap 4xx or 5xx responses. js/shell.js listens for `htmx:responseError` and shows the reason in the `#flash` alert under the band:
- from FastAPI's `{"detail": "..."}` JSON;
- or from a plain-text or HTML body.

A request from the club drawer (target `#cpBody`, or a form inside `#clubDrawer`) shows its reason in the drawer's `#cpErr` line instead, since the flash sits under the drawer's scrim.

Return a short, human `detail`. Example: `"Reveal needs the clock in the past; it is 2026-11-24."`.
