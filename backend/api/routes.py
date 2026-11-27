"""Routes for the control panel. Each passes the context frontend/CONTEXT.md documents and holds no business logic.

Routes are plain `def`, so FastAPI runs them in its thread pool: a solve or a replay that takes
seconds (or a first-of-month model training) never blocks the other pages. Each request opens its own
SQLite connection.

Errors are short human sentences in FastAPI's `{"detail": ...}`; `base.html` shows them in the flash
alert because HTMX does not swap 4xx and 5xx responses.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import date
from typing import Any, Iterator

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi import Path as FPath
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from backend.api import context as cx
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
    """Base keys for every page: page, today, sim_clock, decision_date, simulated, data_version, data_end,
    pending_count, club_card (the sidebar's club card, from the stored preferences only), static_url, preview_note."""
    from backend.scheduler import clock

    today = date.today()
    return {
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


# Ids are signed 64-bit in SQLite and DuckDB: a larger one is a 422 here, never an OverflowError (review M9). Every
# run_id path, query and form parameter takes one of these bounds (agentfix review I-6).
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
                                 "ago, or the server restarted). Open it from Runs, or ask again.")  # fmt: skip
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
            con=Depends(get_db)):  # fmt: skip
    """Re-solve a stored run with other club rules: the non-EU cap, the free squad places, at most N over 29, the
    age range or the foot. No model call: the stored Spec is re-solved with the change, the new run is stored and
    linked to this one, and its explanation waits for the user's "Write the explanation". Renders the Ask result
    for the new run.

    Form contract (an empty field and a missing field read the same, and leave that rule as it is):
    - squad_places_free: "off" switches the squad rule off; 0 to 25 sets the free places.
    - max_over_29: "off" removes the limit; 0 to 25 sets it.
    - age_min, age_max: "none" removes that bound; 15 to 45 sets it. The Ask page sends both for a preset.
    - foot: "any" removes the requirement; "left", "right" or "both" (two-footed only) sets it.
    - max_non_eu: 0 to MAX_NON_EU (10) sets the cap; "none" removes it; "" removes it too when every other field is "", which
      is the cap-only post the Ask page sends, and leaves the cap as it is when another field is given."""
    overrides: dict = {}
    overrides |= _rule_fields(max_over_29, age_min, age_max, foot)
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


def _followup_page(request: Request, con, run_id: int, *, question: str = "", issue: str | None = None,
                   data_note: str | None = None) -> HTMLResponse:  # fmt: skip
    from backend.agent import followup as fu

    items = fu.history_view(con, run_id)
    if data_note and items:
        items[-1]["data_note"] = data_note
    from backend.agent import offline_parse

    ctx = {"run_id": run_id, "followups": items, "followup_question": question, "followup_issue": issue,
           "followup_max_chars": fu.MAX_QUESTION_CHARS,
           "followup_offline": fu.make_client is None and offline_parse.use_offline()}  # fmt: skip
    return _render(request, "partials/followup.html", ctx)


@router.get("/runs/{run_id}/followup", response_class=HTMLResponse)
def followup_box(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    """The follow-up box with the follow-ups already asked on this run (partials/followup.html). 404 for an
    unknown run."""
    if repo.get_run(con, run_id) is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    return _followup_page(request, con, run_id)


@router.post("/runs/{run_id}/followup", response_class=HTMLResponse)
def followup(request: Request, run_id: int = RUN_ID_PATH, question: str = Form(""),
             con=Depends(get_db)):  # fmt: skip
    """Answer a follow-up question on a stored answer (backend/agent/followup.py): Claude picks tools, the
    solver and the data answer, and every figure is checked. Blocks until the answer is in (up to
    FOLLOWUP_TIMEOUT_S). Returns the follow-up box with every follow-up on this run, the new one last.

    404 for an unknown run. A refused question (empty, too long, no solved answer to follow up on) is a 200
    box with the reason under the field and nothing stored: HTMX does not swap 4xx responses. A failed
    follow-up is stored and shown with its reason; the run above never changes."""
    from backend.agent import followup as fu

    if repo.get_run(con, run_id) is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    try:
        res = fu.answer_followup(run_id, question, db=con)
    except KeyError:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.") from None
    except fu.FollowupError as exc:
        return _followup_page(request, con, run_id, question=question[:fu.MAX_QUESTION_CHARS * 2], issue=str(exc))
    return _followup_page(request, con, run_id, data_note=res.data_note)


@router.post("/runs/{run_id}/queue")
def queue_run(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    """File this run's shortlist in the Queue as a pending draft, then go to the Queue. A re-solve files nothing
    on its own, so its "Review in Queue" button posts here. One draft per run: a second post files nothing new.
    Same-origin checked like every POST (backend/api/app.py)."""
    run = repo.get_run(con, run_id)
    if run is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    spec = repo.get_spec(con, run.spec_id) if run.spec_id else None
    pid = cx.queue_shortlist(con, run_id, spec.source_text if spec else "") if spec else None
    if pid is None:
        raise HTTPException(400, f"Run R-{run_id:04d} has no shortlist to file: it has no solved answer with picks. Nothing was queued.")
    return RedirectResponse("/queue", status_code=303)


# ---------------------------------------------------------------- watches and memory


@router.post("/watches")
def add_watch(request: Request, run_id: int = Form(..., ge=1, le=_ID_MAX), con=Depends(get_db)):
    from backend.scheduler import replay

    try:
        wid = replay.watch_run(run_id, db=con)
    except KeyError:
        raise HTTPException(404, f"Run R-{run_id:04d} has no problem to watch.") from None
    if _is_htmx(request):
        return HTMLResponse(
            f'<p class="watch-note">Watching as W-{wid:04d}. It re-solves when the clock advances over new '
            'dated rows and proposes only when the answer changes. <a href="/queue">See it in Queue</a>.</p>'
        )
    return RedirectResponse("/queue", status_code=303)


@router.post("/preferences")
def add_preference(
    request: Request,
    kind: str = Form(...),
    value: str = Form(""),
    name: str = Form(""),
    league: str = Form(""),
    positions: list[str] = Form([]),
    con=Depends(get_db),
):
    """Save one preference. For kind "club", `value` is the club id; its league is the one the panel listed it
    under for the decision date's season (backend/api/clubs.py), else the club's latest league game.
    Kind "own_club" takes `name` (the typed club) and `league`; "profile_positions" takes the `positions`
    checkboxes; the other profile defaults take `value`, and an empty one clears that default.
    A refused save stores nothing: HTMX (or a kind with no field in the club block) gets a 400 with the reason, a
    plain form post gets the Queue page back (status 400) with the reason next to the field and the refused input
    kept in the field.
    From the sidebar's club drawer (HTMX with HX-Target cpBody) every outcome is a 200 drawer body
    (partials/club_panel.html): a refused save with the reason next to the field, a saved one with the sidebar
    card out of band (and, on Queue, the page's own club profile section)."""
    from backend.agent import memory
    from backend.api import clubs

    try:
        if kind == memory.CLUB:
            memory.add_preference(kind, clubs.club_preference(value, _decision_date_or_none(con)), db=con)
        elif kind == memory.OWN_CLUB:
            memory.add_preference(kind, {"name": name, "league_id": league}, db=con)
        elif kind == repo.PROFILE_POSITIONS:
            memory.add_preference(kind, positions, db=con)
        else:
            memory.add_preference(kind, value, db=con)
    except (ValueError, KeyError, TypeError) as exc:
        msg = f"Not saved: {exc}."
        field_kinds = (memory.CLUB, memory.OWN_CLUB, memory.CLUB_LEAGUE, *repo.PROFILE_DEFAULTS)
        draft = {"name": name, "league": league} if kind == memory.OWN_CLUB else positions if kind == repo.PROFILE_POSITIONS else value
        if _from_drawer(request) and kind in field_kinds:
            return _club_panel(request, con, errors={kind: msg}, draft={kind: draft})
        if _is_htmx(request) or kind not in field_kinds:  # no field on Queue to show it next to
            raise HTTPException(400, msg) from None
        return _queue_page(request, con, errors={kind: msg}, draft={kind: draft}, status_code=400)
    if _from_drawer(request):
        return _club_panel(request, con, saved=True)
    if _is_htmx(request):
        return Response(status_code=200, headers={"HX-Refresh": "true"})
    return RedirectResponse(request.headers.get("referer") or "/queue", status_code=303)


def _club(con, errors: dict | None = None, draft: dict | None = None) -> dict:
    """The `club` key of Queue and of the club drawer: one builder, so both show the same form."""
    return cx.club_view(con, as_of=_decision_date_or_none(con), errors=errors, draft=draft)


def _from_drawer(request: Request) -> bool:
    """An HTMX request from the sidebar's club drawer, whose forms target its body (#cpBody)."""
    return _is_htmx(request) and request.headers.get("HX-Target", "") == "cpBody"


def _club_panel(request: Request, con, errors: dict | None = None, draft: dict | None = None,
                saved: bool = False, removed: bool = False) -> HTMLResponse:  # fmt: skip
    """The club drawer's body (partials/club_panel.html). After a save or a removal it also carries the sidebar card
    out of band, and on Queue the page's own club profile section, so neither shows the old profile. The page is the
    one app.js names in the X-Page header (body[data-page]); without it, the path of HX-Current-URL decides."""
    from urllib.parse import urlsplit

    page = request.headers.get("X-Page")
    if page is None:
        page = "queue" if urlsplit(request.headers.get("HX-Current-URL", "")).path == "/queue" else ""
    on_queue = page == "queue"
    changed = saved or removed
    return _render(request, "partials/club_panel.html", {
        "club": _club(con, errors=errors, draft=draft), "saved": saved, "removed": removed, "static_url": "/static",
        "club_card": cx.club_card(con) if changed else None, "queue_club": _club(con) if changed and on_queue else None,
    })  # fmt: skip


@router.get("/club/card", response_class=HTMLResponse)
def club_card_partial(request: Request, con=Depends(get_db)):
    """The sidebar's club card alone (partials/club_card.html), for app.js to redraw it after Back restores an older
    copy of the page from htmx's history."""
    return _render(request, "partials/club_card.html", {"club_card": cx.club_card(con)})


@router.get("/club/panel", response_class=HTMLResponse)
def club_panel(request: Request, con=Depends(get_db)):
    """The club profile form for the sidebar's drawer, loaded when the drawer opens (partials/club_panel.html,
    context `club` as on Queue). The same partial Queue includes, with ids prefixed "dr-"."""
    return _club_panel(request, con)


def _queue_page(request: Request, con, errors: dict, draft: dict, status_code: int) -> HTMLResponse:
    """The Queue page with a refused club profile save shown next to its field (same context as `queue`)."""
    from backend.api import proactive

    return _render(request, "queue.html", base_ctx(con, "queue") | {
        "proposals": proactive.proposal_views(con), "watches": cx.watch_views(con),
        "club": _club(con, errors=errors, draft=draft),
        "checks": proactive.watch_checks(con),
    }, status_code=status_code)  # fmt: skip


@router.post("/preferences/remove")
def remove_preference_by_note(request: Request, note: str = Form(...), con=Depends(get_db)):
    """The "from memory" chip under an answer (partials/result.html). Its own swap removes the chip; when the line
    was part of the club profile, the sidebar card comes back out of band so it stops showing the removed value."""
    from backend.agent import memory

    ids = cx.match_memory_note(con, note)
    if not ids:
        raise HTTPException(404, "That preference is no longer active.")
    before = cx.club_card(con)
    for pid in ids:
        memory.remove_preference(pid, db=con)
    after = cx.club_card(con)
    if after != before:
        return _render(request, "partials/club_card.html", {"club_card": after, "card_oob": True})
    return HTMLResponse("")


@router.post("/preferences/{pref_id}/remove")
def remove_preference(request: Request, pref_id: int = FPath(ge=1, le=_ID_MAX), con=Depends(get_db)):
    from backend.agent import memory

    was_active = any(p.id == pref_id for p in repo.list_preferences(con))
    memory.remove_preference(pref_id, db=con)
    if _from_drawer(request):  # the drawer's "Remembered" list: its body again, with the card out of band
        return _club_panel(request, con, removed=was_active)
    if _is_htmx(request):
        return HTMLResponse("")
    return RedirectResponse(request.headers.get("referer") or "/queue", status_code=303)


# ---------------------------------------------------------------- Queue


@router.get("/queue", response_class=HTMLResponse)
def queue(request: Request, con=Depends(get_db)):
    from backend.api import proactive

    proposals = proactive.proposal_views(con)
    return _render(request, "queue.html", base_ctx(con, "queue") | {
        "proposals": proposals, "watches": cx.watch_views(con), "club": _club(con),
        "checks": proactive.watch_checks(con),
    })  # fmt: skip


# A Send whose outbox write fails, as approvals._finish_send counts a failure (KeyError left out: UnknownProposal is
# one, and is a 404): the proposal stays approved and the card says why, never a 500 (followup review Minor 8).
_OUTBOX_ERRORS = (OSError, ValueError, TypeError, sqlite3.Error)


@router.post("/proposals/{proposal_id}/{action}", response_class=HTMLResponse)
def proposal_action(
    request: Request,
    proposal_id: int = FPath(ge=1, le=_ID_MAX),
    action: str = FPath(),
    note: str = Form(""),
    reason: str = Form(""),
    con=Depends(get_db),
):
    from backend.api import proactive
    from backend.approvals import approvals

    cfg = request.app.state.cfg
    if action not in ("approve", "edit", "reject", "send"):
        raise HTTPException(404, f"Unknown action {action!r}.")
    before = repo.get_proposal(con, proposal_id)
    if before is None:
        raise HTTPException(404, f"There is no proposal P-{proposal_id:04d}.")
    message = None
    outbox_error = None  # approved and recorded, but the outbox file was not written; Send retries it
    try:
        if action == "send":
            try:
                approvals.send(proposal_id, db=con, outbox_dir=cfg.outbox_dir)
            except _OUTBOX_ERRORS as exc:  # disk full, permissions, encoding: the proposal stays approved, Send retries
                log.error("P-%s: the outbox file could not be written: %s", proposal_id, exc)
                outbox_error = f"{type(exc).__name__}: {exc}"
        elif action == "edit":
            approvals.decide(proposal_id, "edit", edit={"note": note}, db=con, outbox_dir=cfg.outbox_dir)
        elif action == "reject":
            approvals.decide(proposal_id, "reject", reason=reason.strip() or None, db=con, outbox_dir=cfg.outbox_dir)
        else:
            dec = approvals.decide(proposal_id, "approve", reason=note.strip() or reason.strip() or None, db=con,
                                   outbox_dir=cfg.outbox_dir)  # fmt: skip
            outbox_error = getattr(dec, "outbox_error", None)
    except approvals.UnknownProposal:
        raise HTTPException(404, f"There is no proposal P-{proposal_id:04d}.") from None
    except (approvals.StaleProposal, approvals.ProposalClosed) as exc:
        message = str(exc)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    after = repo.get_proposal(con, proposal_id)
    if message and after.status == before.status:
        # Nothing changed on the row, so re-rendering it would hide the reason; the flash shows it.
        raise HTTPException(409, message)
    # The header badge travels with the row as an out-of-band swap, so it counts down as decisions land.
    return _render(request, "partials/proposal_row.html", {
        "p": proactive.with_noticed(con, after, cx.proposal_view(con, after)), "data_version": _current_dv(con),
        "pending_count": len(repo.list_proposals(con, "pending")), "oob_badge": True,
        "acted": action, "outbox_error": outbox_error if after.status == "approved" else None,
    })  # fmt: skip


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
                                 "Check Runs for the watch that failed.") from None  # fmt: skip
    if clock.get(db=con) == start:
        raise HTTPException(400, f"The clock did not move: the data ends on {start.isoformat()}, so there is nothing "
                                 "after it to replay. Set an earlier date to replay again. Nothing changed.")  # fmt: skip
    if not ids:
        return None
    return {"count": len(ids), "proposal_ids": [int(i) for i in ids], "from": start.isoformat(),
            "to": clock.get(db=con).isoformat()}  # fmt: skip


# ---------------------------------------------------------------- Runs


@router.get("/runs", response_class=HTMLResponse)
def runs(request: Request, run_id: int | None = Query(None, ge=1, le=_ID_MAX), con=Depends(get_db)):
    """The run log with one run's trace under it: `run_id` when given, else the latest run."""
    rows = [cx.run_view(r, con) for r in repo.list_runs(con, 200)]
    sel = next((r for r in rows if r["id"] == run_id), None) if run_id is not None else (rows[0] if rows else None)
    if run_id is not None and sel is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    trace = cx.trace_view([cx.tool_call_view(t) for t in repo.list_tool_calls(con, sel["id"])]) if sel else None
    return _render(request, "runs.html", base_ctx(con, "runs") | {"runs": rows, "selected": sel, "trace": trace})


@router.get("/runs/{run_id}", response_class=HTMLResponse)
def run_detail(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    run = repo.get_run(con, run_id)
    if run is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    calls = [cx.tool_call_view(t) for t in repo.list_tool_calls(con, run_id)]
    return _render(request, "run_detail.html", base_ctx(con, "run") | {
        "run": cx.run_view(run, con), "tool_calls": calls, "trace": cx.trace_view(calls),
    })  # fmt: skip


# ---------------------------------------------------------------- Player profile


@router.get("/players/{player_id}", response_class=HTMLResponse)
def player_profile(request: Request, player_id: int = FPath(ge=1, le=_ID_MAX),
                   run_id: int | None = Query(None, ge=1, le=_ID_MAX), con=Depends(get_db)):
    """One player as of the date asks are decided as of (backend/api/profile.py). 404 for an unknown id and for a
    player with nothing dated before that date, so the page never names someone who only appears later. `run_id`
    (set by the result card's link) names the answer to go back to."""
    from backend.api import profile
    from backend.tools import registry

    as_of = decision_date(con)
    cur = registry.duck()
    try:
        ctx = profile.profile_context(cur, player_id, as_of)
    except profile.UnknownPlayer:
        raise HTTPException(404, f"There is no player {player_id} with a valuation or an appearance dated before "
                                 f"{as_of.isoformat()}.") from None  # fmt: skip
    finally:
        cur.close()
    ctx["came_from"] = profile.came_from(con, run_id, as_of)
    return _render(request, "player.html", base_ctx(con, "player") | ctx)


# ---------------------------------------------------------------- Backtest


@router.get("/backtest", response_class=HTMLResponse)
def backtest(request: Request, con=Depends(get_db)):
    base = base_ctx(con, "backtest")
    ctx = cx.backtest_context(request.app.state.cfg.backtest_path, base["data_version"])
    try:
        return _render(request, "backtest.html", base | ctx)
    except Exception:  # a report value of an unexpected type: show the "could not be read" state, never a 500
        log.exception("rendering %s failed", request.app.state.cfg.backtest_path)
        return _render(request, "backtest.html", base | cx.backtest_empty(unreadable=True))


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
