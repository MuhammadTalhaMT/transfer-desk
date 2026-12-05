"""Routes for the control panel. Each passes the context frontend/CONTEXT.md documents and holds no business logic.

This module holds the plumbing every router shares (get_db, _render, base_ctx, decision_date, the id bounds) and the
Ask, explain, reveal, re-solve, clock, favicon and status routes. The other pages have their own routers, included by
backend/api/app.py after this one: backend/api/chat.py (the follow-up box, filing a run in the Queue),
backend/api/desk.py (Queue, proposals, watches, preferences, the club card and drawer, Runs, run detail),
backend/api/review.py (backtest, player profile) and backend/api/replay.py (Replay).

Routes are plain `def`, so FastAPI runs them in its thread pool: a solve or a replay that takes
seconds (or a first-of-month model training) never blocks the other pages. Each request opens its own
SQLite connection.

Errors are short human sentences in FastAPI's `{"detail": ...}`; `base.html` shows them in the flash
alert because HTMX does not swap 4xx and 5xx responses.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date
from typing import Any, Iterator

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi import Path as FPath
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from backend.api import context as cx
from backend.api.public import CLOCK_FIXED, is_public
from backend.store import repo
from backend.store.db import connect

log = logging.getLogger(__name__)
router = APIRouter()


# ---------------------------------------------------------------- plumbing


def get_db(request: Request) -> Iterator[Any]:
    con = connect(request.app.state.cfg.db_path)
    try:
        yield con
    finally:
        con.close()


def _is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request", "").lower() == "true"


def _render(request: Request, template: str, ctx: dict, status_code: int = 200) -> HTMLResponse:
    html = request.app.state.templates.get_template(template).render(**ctx)
    return HTMLResponse(html, status_code=status_code)


def _current_dv(con) -> str | None:
    try:
        from backend.approvals import approvals

        return approvals.current_data_version(db=con)
    except Exception:
        log.exception("cannot read the current data_version")
        return None


def _decision_date_or_none(con) -> date | None:
    try:
        return decision_date(con)
    except Exception:  # the banner then falls back to sim_clock; a page never 500s on it
        log.exception("cannot work out the decision date")
        return None


def _data_end() -> date | None:
    try:
        from backend.tools import registry

        return registry.vocab().data_end
    except Exception:  # the date picker then leaves every past date open; the server still refuses bad ones
        log.exception("cannot read the data end")
        return None


def base_ctx(con, page: str | None = None) -> dict:
    """Base keys for every page: page, today, sim_clock, decision_date, simulated, data_version, data_start,
    data_end, pending_count, club_card (the sidebar's club card, from the stored preferences only), static_url,
    preview_note, public (backend/api/public.py: the clock controls are hidden and the shared-demo note shows)."""
    from backend.config import settings
    from backend.scheduler import clock

    today = date.today()
    return {
        "public": is_public(),
        "data_start": date.fromisoformat(settings.data_start),  # the first day the clock accepts
        "data_end": _data_end(),
        "page": page or "ask",
        "today": today,
        "sim_clock": clock.get(db=con),
        "decision_date": _decision_date_or_none(con),
        "simulated": clock.is_simulated(db=con),
        "data_version": _current_dv(con) or "unknown",
        "pending_count": len(repo.list_proposals(con, "pending")),
        "club_card": cx.club_card(con),
        "static_url": "/static",
        "preview_note": None,
    }


def decision_date(con) -> date:
    """The as_of an ask uses: the simulated clock when set, else the replay's live date (one definition)."""
    from backend.scheduler import clock
    from backend.scheduler.replay import _live_date

    if clock.is_simulated(db=con):
        return clock.get(db=con)
    return _live_date()


def _ask_page(request: Request, con, ctx: dict) -> HTMLResponse:
    """The Ask partial for HTMX, or the full Ask page for a plain form post."""
    full = base_ctx(con, "ask") | ctx
    return _render(request, "partials/result.html" if _is_htmx(request) else "ask.html", full)


# Ids are signed 64-bit in SQLite and DuckDB: a larger one is a 422 here, never an OverflowError. Every
# run_id path, query and form parameter takes one of these bounds.
_ID_MAX = 2**63 - 1
RUN_ID_PATH = FPath(ge=1, le=_ID_MAX)

EMPTY_ASK = {"spec": None, "solution": None, "explanation": None, "rigor": None, "reveal": None, "error": None}


# ---------------------------------------------------------------- Ask


@router.get("/", response_class=HTMLResponse)
def ask_page(request: Request, run_id: int | None = Query(None, ge=1, le=_ID_MAX), con=Depends(get_db)):
    ctx = dict(EMPTY_ASK)
    if run_id is not None:
        try:
            ctx = cx.ask_context(con, run_id, report_path=request.app.state.cfg.backtest_path)
            ctx.update(cx.explain_offline_keys(request.app.state.cfg.explain))
        except KeyError:
            raise HTTPException(404, f"There is no run R-{run_id:04d}.") from None
    return _render(request, "ask.html", base_ctx(con, "ask") | ctx)


@router.post("/ask", response_class=HTMLResponse)
def ask(request: Request, query: str = Form(""), clarification: str = Form(""), con=Depends(get_db)):
    """Validate, then run the ask. With HX-Request the pipeline runs as a job (backend/api/progress.py) and this
    returns partials/progress.html at once (ctx job, query, stages, done; header X-Job-Id); the page polls
    GET /ask/job/{job}. A plain form post (no JS) blocks and returns the page, as before."""
    from backend.agent.orchestrator import defer_explain, run_request
    from backend.api import progress

    cfg = request.app.state.cfg
    text = query.strip()
    if not text:
        raise HTTPException(400, "Type a recruitment problem first, for example a position and a budget.")
    if clarification.strip():
        text = f"{text}{cx.CLARIFY_MARKER} {clarification.strip()}"
    as_of = decision_date(con)
    warming = request.app.state.warmer.pending(as_of)
    if warming:
        secs = round(time.time() - warming["started"])
        raise HTTPException(
            503,
            f"The value models for decisions dated {warming['month'].isoformat()[:7]} are still training "
            f"(started {secs} s ago; a new month takes 40 to 100 s). Nothing was run. Ask again in a minute.",
            headers={"Retry-After": "30"},
        )
    if _is_htmx(request):
        try:
            job = progress.jobs_for(request.app).start(text, lambda j: progress.run_ask(j, cfg, text, as_of),
                                                       key=(text, as_of.isoformat()))  # fmt: skip
        except progress.JobsFull:
            raise HTTPException(429, f"{progress.MAX_RUNNING} questions are already running. Nothing was run. "
                                     "Ask again when one has finished.", headers={"Retry-After": "10"}) from None  # fmt: skip
        response = _render(request, "partials/progress.html", progress.progress_context(job))
        response.headers["X-Job-Id"] = job.id
        return response
    # The decision renders as soon as the solve finishes; "Why this pick" asks POST /explain/{run_id}.
    res = run_request(text, as_of, "user", parse=cfg.parse, explain=cfg.explain, db=con,
                      explain_when=defer_explain)  # fmt: skip
    if res.run_id is not None and res.status == "ok" and res.spec is not None and res.solution is not None:
        try:
            cx.queue_shortlist(con, res.run_id, text)
        except Exception:
            log.exception("run %s: queueing the shortlist proposal failed", res.run_id)
    return _ask_result(request, con, res)


def _ask_result(request: Request, con, res) -> HTMLResponse:
    """The answer for a finished ask (blocking POST /ask, or the last poll of its job)."""
    if res.run_id is None:
        return _ask_page(request, con, dict(EMPTY_ASK) | {"error": res.error})
    ctx = cx.ask_context(con, res.run_id, report_path=request.app.state.cfg.backtest_path)
    ctx.update(cx.explain_offline_keys(request.app.state.cfg.explain))
    # The fresh result carries what the store keeps as JSON in typed form (citations as objects).
    if res.rigor is not None:
        ctx["rigor"] = cx.rigor_view(res.rigor)
    if res.error:
        ctx["error"] = res.error
    response = _ask_page(request, con, ctx)
    if _is_htmx(request):  # every stored run, answered or not, reopens from its URL (reload, Back, a shared link)
        response.headers["HX-Push-Url"] = f"/?run_id={res.run_id}"
    return response


@router.get("/ask/job/{job_id}", response_class=HTMLResponse)
def ask_job(request: Request, job_id: str, con=Depends(get_db)):
    """One poll of an ask job: partials/progress.html while it runs; once finished, exactly what the blocking
    POST /ask returns for that run (result partial and HX-Push-Url). Unknown or expired: 404."""
    from backend.api import progress

    job = progress.jobs_for(request.app).get(job_id)
    if job is None:
        raise HTTPException(404, "This question's progress is no longer available (it finished more than 10 minutes "
                                 "ago, or the server restarted). Open it from Activity, or ask again.")  # fmt: skip
    if not job.done.is_set():
        return _render(request, "partials/progress.html", progress.progress_context(job))
    if job.result is None:
        response = _ask_page(request, con, dict(EMPTY_ASK) | {"error": job.error or "The ask stopped on the server. Ask again."})
        if job.run_id is not None and _is_htmx(request):  # the run row exists: reload and Back reopen it
            response.headers["HX-Push-Url"] = f"/?run_id={job.run_id}"
        return response
    return _ask_result(request, con, job.result)


@router.post("/explain/{run_id}", response_class=HTMLResponse)
def explain(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    """Fill "Why this pick" for a run whose explanation is pending (partials/explain.html, swapped in place).

    Every outcome, a timeout included, is a 200 fragment: HTMX does not swap 4xx and 5xx responses.
    """
    from backend.agent.orchestrator import explain_run

    try:
        explain_run(run_id, explain=request.app.state.cfg.explain, db=con)
        ctx = cx.explain_context(con, run_id)
        ctx.update(cx.explain_offline_keys(request.app.state.cfg.explain))
    except KeyError:
        raise HTTPException(404, f"There is no run R-{run_id:04d} with a stored solution.") from None
    except Exception as exc:  # a 500 would leave the spinner up (HTMX does not swap errors)
        log.exception("run %s: the explanation request failed", run_id)
        ctx = cx.explain_failed_context(run_id, exc)
        ctx.update(cx.explain_offline_keys(request.app.state.cfg.explain))
    return _render(request, "partials/explain.html", ctx)


@router.post("/explain/{run_id}/retry", response_class=HTMLResponse)
def explain_retry(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    """Retry the explanation only: a failed or unavailable explanation goes back to pending, and the returned
    partial asks POST /explain/{run_id} on load. The ask (parse, solve, figures) is not re-run; a passed or
    running explanation is returned as it stands."""
    from backend.agent.orchestrator import reopen_explanation

    try:
        reopen_explanation(run_id, db=con)
        ctx = cx.explain_context(con, run_id)
        ctx.update(cx.explain_offline_keys(request.app.state.cfg.explain))
    except KeyError:
        raise HTTPException(404, f"There is no run R-{run_id:04d} with a stored solution.") from None
    return _render(request, "partials/explain.html", ctx)


@router.post("/reveal/{run_id}", response_class=HTMLResponse)
def reveal(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    from backend.scheduler import clock

    sim = clock.get(db=con)
    try:
        spec, sol = cx.check_reveal(con, run_id, sim, date.today(), simulated=clock.is_simulated(db=con))
        outcome = cx.reveal_for(con, run_id, spec, sol)
    except cx.RevealRefused as exc:
        raise HTTPException(400, str(exc)) from None
    ctx = cx.ask_context(con, run_id, reveal=outcome, report_path=request.app.state.cfg.backtest_path)
    ctx.update(cx.explain_offline_keys(request.app.state.cfg.explain))
    return _ask_page(request, con, ctx)


MAX_NON_EU = cx.MAX_NON_EU


MAX_SQUAD_PLACES_FREE = 25  # a whole LaLiga or Premier League squad list; the largest value the resolve route accepts
RULE_OFF = "off"
MAX_OVER_29 = cx.MAX_OVER_29  # the largest "at most N over 29" the resolve route accepts (a whole squad list)
AGE_FLOOR, AGE_CEIL = cx.AGE_FLOOR, cx.AGE_CEIL  # the validator's playing range
FEET = {"left": "left", "right": "right", "both": "both", "any": None}


def _bad(msg: str) -> HTTPException:
    return HTTPException(400, f"Not re-solved: {msg}. Nothing changed.")


def _rule_fields(max_over_29: str, age_min: str, age_max: str, foot: str) -> dict:
    """The over-29, age and foot fields of the resolve form as overrides; a bad value is a 400 before any run."""
    out: dict = {}
    raw = max_over_29.strip()
    if raw.lower() == RULE_OFF:
        out["max_over_29"] = None
    elif raw:
        try:
            n = int(raw)
        except ValueError:
            raise _bad(f"{raw!r} is not a number of players over 29") from None
        if not 0 <= n <= MAX_OVER_29:
            raise _bad(f"choose 0 to {MAX_OVER_29} players over 29, or {RULE_OFF!r} for no limit")
        out["max_over_29"] = n
    for key, raw, word in (("age_min", age_min.strip(), "lowest"), ("age_max", age_max.strip(), "highest")):
        if raw.lower() == "none":
            out[key] = None
        elif raw:
            try:
                n = int(raw)
            except ValueError:
                raise _bad(f"{raw!r} is not an age") from None
            if not AGE_FLOOR <= n <= AGE_CEIL:
                raise _bad(f"choose a {word} age from {AGE_FLOOR} to {AGE_CEIL}, or 'none' for no bound")
            out[key] = n
    if out.get("age_min") is not None and out.get("age_max") is not None and out["age_min"] > out["age_max"]:
        raise _bad(f"the age range {out['age_min']} to {out['age_max']} is empty")
    raw = foot.strip().lower()
    if raw:
        if raw not in FEET:
            raise _bad(f"{foot.strip()!r} is not a foot; choose left, right, both or any")
        out["foot"] = FEET[raw]
    return out


@router.post("/runs/{run_id}/resolve", response_class=HTMLResponse)
def resolve(request: Request, run_id: int = RUN_ID_PATH, max_non_eu: str = Form(""), squad_places_free: str = Form(""),
            max_over_29: str = Form(""), age_min: str = Form(""), age_max: str = Form(""), foot: str = Form(""),
            budget_eur: str = Form(""), con=Depends(get_db)):  # fmt: skip
    """Re-solve a stored run with other club rules: the non-EU cap, the free squad places, at most N over 29, the
    age range or the foot. No model call: the stored Spec is re-solved with the change, the new run is stored and
    linked to this one, and its explanation waits for the user's "Write the explanation". Renders the Ask result
    for the new run.

    Form contract (an empty field and a missing field read the same, and leave that rule as it is):
    - squad_places_free: "off" switches the squad rule off; 0 to 25 sets the free places.
    - max_over_29: "off" removes the limit; 0 to 25 sets it.
    - age_min, age_max: "none" removes that bound; 15 to 45 sets it. The Ask page sends both for a preset.
    - foot: "any" removes the requirement; "left", "right" or "both" (two-footed only) sets it.
    - budget_eur: whole euros, MIN_RESOLVE_BUDGET_EUR (10,000) to MAX_RESOLVE_BUDGET_EUR, sets the budget (the
      Edit club rules slider and "Try a budget" send it alone); "" leaves it as it is.
    - max_non_eu: 0 to MAX_NON_EU (10) sets the cap; "none" removes it; "" removes it too when every other field is "", which
      is the cap-only post the Ask page sends, and leaves the cap as it is when another field is given."""
    overrides: dict = {}
    overrides |= _rule_fields(max_over_29, age_min, age_max, foot)
    raw_budget = budget_eur.strip().replace(",", "").replace("_", "")
    if raw_budget:
        from backend.agent.orchestrator import MAX_RESOLVE_BUDGET_EUR, MIN_RESOLVE_BUDGET_EUR

        try:
            amount = float(raw_budget)
        except ValueError:
            raise HTTPException(400, f"Not re-solved: {budget_eur.strip()!r} is not a budget in euros. "
                                     "Nothing changed.") from None  # fmt: skip
        if not amount.is_integer() or not MIN_RESOLVE_BUDGET_EUR <= amount <= MAX_RESOLVE_BUDGET_EUR:
            raise HTTPException(400, f"Not re-solved: choose a budget of whole euros from EUR {MIN_RESOLVE_BUDGET_EUR:,} to "
                                     f"EUR {MAX_RESOLVE_BUDGET_EUR:,}. Nothing changed.")  # fmt: skip
        overrides["budget_eur"] = int(amount)
    raw_places = squad_places_free.strip()
    if raw_places.lower() == RULE_OFF:
        overrides["squad_places_free"] = None
    elif raw_places != "":
        try:
            places = int(raw_places)
        except ValueError:
            raise HTTPException(400, f"Not re-solved: {raw_places!r} is not a number of free squad places. "
                                     "Nothing changed.") from None  # fmt: skip
        if not 0 <= places <= MAX_SQUAD_PLACES_FREE:
            raise HTTPException(400, f"Not re-solved: choose 0 to {MAX_SQUAD_PLACES_FREE} free squad places, or "
                                     f"{RULE_OFF!r} to switch the squad rule off. Nothing changed.")  # fmt: skip
        overrides["squad_places_free"] = places
    raw = max_non_eu.strip()
    if raw.lower() == "none" or (raw == "" and not overrides):
        overrides["max_non_eu"] = None
    elif raw != "":
        try:
            cap = int(raw)
        except ValueError:
            raise HTTPException(400, f"Not re-solved: {raw!r} is not a number of non-EU places. Nothing changed.") from None
        if not 0 <= cap <= MAX_NON_EU:
            raise HTTPException(400, f"Not re-solved: choose 0 to {MAX_NON_EU} non-EU places, or no cap. Nothing changed.")
        overrides["max_non_eu"] = cap
    if repo.get_run(con, run_id) is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    try:
        from backend.agent.orchestrator import resolve_run
    except ImportError:
        raise HTTPException(501, "Re-solving with a non-EU cap needs the orchestrator's resolve_run, which is not "
                                 "installed yet. Nothing changed.") from None  # fmt: skip
    try:
        res = resolve_run(run_id, overrides, db=con)
    except KeyError:
        raise HTTPException(404, f"Run R-{run_id:04d} has no stored problem to re-solve.") from None
    except ValueError as exc:
        raise HTTPException(400, f"Not re-solved: {exc}. Nothing changed.") from None
    new_id = getattr(res, "run_id", None)
    if new_id is None:
        raise HTTPException(500, f"The re-solve of R-{run_id:04d} stored no run ({getattr(res, 'error', None) or 'no reason given'}).")
    ctx = cx.ask_context(con, new_id, report_path=request.app.state.cfg.backtest_path)
    ctx.update(cx.explain_offline_keys(request.app.state.cfg.explain))
    response = _ask_page(request, con, ctx)
    if _is_htmx(request):
        response.headers["HX-Push-Url"] = f"/?run_id={new_id}"
    return response

# ---------------------------------------------------------------- clock


# One clock change at a time: "+30 d" re-solves every touched watch inside the request (a new month trains
# its models first), so a second press or a second tab must not start a second replay from the same date.
ADVANCE_LOCK = threading.Lock()
MAX_ADVANCE_DAYS = 366


@router.post("/clock")
def set_clock(
    request: Request,
    date_: str = Form("", alias="date"),
    action: str = Form(""),
    advance_days: str = Form(""),
    con=Depends(get_db),
):
    from backend.scheduler import clock

    if is_public():  # the shared demo keeps one date for everyone: nothing is set, replayed or warmed
        raise HTTPException(403, CLOCK_FIXED)
    if not ADVANCE_LOCK.acquire(blocking=False):
        raise HTTPException(409, "A replay is already running. Wait for it to finish; the page reloads when it does.")
    noticed = None
    try:
        if advance_days.strip():
            noticed = _advance(request, con, advance_days)
        else:
            try:
                raw = date_.strip()
                d = date.fromisoformat(raw) if raw else date.today()
                if d == date.today():
                    clock.clear(db=con)
                else:
                    clock.set(d, db=con)
            except ValueError as exc:
                raise HTTPException(400, f"The clock did not move: {exc}. Nothing changed.") from None
    finally:
        ADVANCE_LOCK.release()
    try:
        request.app.state.warmer.start(decision_date(con))
    except Exception:
        log.exception("could not start the model warm-up after a clock change")
    if _is_htmx(request):
        headers = {"HX-Refresh": "true"}
        if noticed:
            # The proposals this replay filed, from its own result: proactive.js keeps them across the reload
            # and shows "The agent noticed something" with a link to the Queue. No proposal, no event.
            import json

            headers["HX-Trigger"] = json.dumps({"tda:noticed": noticed})
        return Response(status_code=200, headers=headers)
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


def _advance(request: Request, con, advance_days: str) -> dict | None:
    """The "+30 d" replay. Every refusal is a sentence; a failure part-way says where the clock now is.
    Returns {count, proposal_ids, from, to} when the replay filed proposals, else None."""
    from backend.scheduler import clock, replay

    try:
        days = int(advance_days)
    except ValueError:
        raise HTTPException(400, f"The clock did not move: {advance_days!r} is not a number of days. Nothing changed.") from None
    if not 1 <= days <= MAX_ADVANCE_DAYS:
        raise HTTPException(400, f"The clock did not move: advance 1 to {MAX_ADVANCE_DAYS} days at a time. Nothing changed.")
    if not clock.is_simulated(db=con):
        raise HTTPException(400, f"The clock is not set, so there is nothing to replay: asks are already decided as of "
                                 f"the data end, {decision_date(con).isoformat()}. Set the clock to a past date first, "
                                 "for example 2022-07-01. Nothing changed.")  # fmt: skip
    start = clock.get(db=con)
    try:
        ids = replay.advance(days, db=con, explain=request.app.state.cfg.explain)
    except Exception as exc:
        log.exception("the replay from %s failed", start)
        now = clock.get(db=con)
        where = f"the clock is now {now.isoformat()}" if now != start else "the clock did not move"
        raise HTTPException(500, f"The replay from {start.isoformat()} failed ({type(exc).__name__}: {exc}); {where}. "
                                 "Check Activity for the watch that failed.") from None  # fmt: skip
    if clock.get(db=con) == start:
        raise HTTPException(400, f"The clock did not move: the data ends on {start.isoformat()}, so there is nothing "
                                 "after it to replay. Set an earlier date to replay again. Nothing changed.")  # fmt: skip
    if not ids:
        return None
    return {"count": len(ids), "proposal_ids": [int(i) for i in ids], "from": start.isoformat(),
            "to": clock.get(db=con).isoformat()}  # fmt: skip


# ---------------------------------------------------------------- favicon


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Browsers ask for /favicon.ico before reading the page's <link rel="icon">; serve the same SVG mark."""
    from backend.config import settings

    return FileResponse(settings.root / "frontend" / "static" / "favicon.svg", media_type="image/svg+xml",
                        headers={"Cache-Control": "public, max-age=86400"})  # fmt: skip


# ---------------------------------------------------------------- status


@router.get("/status")
def status(request: Request, con=Depends(get_db)):
    """Warm-up state per model month and the clock, for a quick check that the panel is ready."""
    from backend.scheduler import clock

    return JSONResponse({
        "sim_clock": clock.get(db=con).isoformat(),
        "simulated": clock.is_simulated(db=con),
        "data_version": _current_dv(con),
        "models": request.app.state.warmer.snapshot(),
        "scheduler": request.app.state.scheduler is not None if hasattr(request.app.state, "scheduler") else None,
    })  # fmt: skip
