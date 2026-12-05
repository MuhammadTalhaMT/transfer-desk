"""Routes for the desk: Approvals (`/queue`: proposals and their decisions), watches, the club profile
(preferences, the sidebar's club card and drawer), and Activity (`/runs`) with run detail. Each passes the context
frontend/CONTEXT.md documents and holds no business logic: the page views are in backend/api/runs_view.py and
context.py, the plumbing in routes.py.
"""

from __future__ import annotations

import logging
import sqlite3

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi import Path as FPath
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from backend.api import context as cx
from backend.api import runs_view as rv
from backend.api.public import CLUB_FIXED, is_public
from backend.api.routes import (
    RUN_ID_PATH,
    _current_dv,
    _decision_date_or_none,
    _ID_MAX,
    _is_htmx,
    _render,
    base_ctx,
    get_db,
)
from backend.store import repo

log = logging.getLogger(__name__)
router = APIRouter()


# ---------------------------------------------------------------- watches and memory


def _refuse_if_public() -> None:
    """The shared demo's club memory is the same for every visitor: no anonymous request changes it (403)."""
    if is_public():
        raise HTTPException(403, CLUB_FIXED)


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
            'dated rows and proposes only when the answer changes. <a href="/queue">See it in Approvals</a>.</p>'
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
    plain form post gets the /club page back (status 400) with the reason next to the field and the refused input
    kept in the field.
    From the sidebar's club drawer (HTMX with HX-Target cpBody) every outcome is a 200 drawer body
    (partials/club_panel.html): a refused save with the reason next to the field, a saved one with the sidebar
    card out of band. In public mode (backend/api/public.py) nothing is saved: 403 with `CLUB_FIXED`."""
    from backend.agent import memory
    from backend.api import clubs

    _refuse_if_public()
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
        if _is_htmx(request) or kind not in field_kinds:  # no field on /club to show it next to
            raise HTTPException(400, msg) from None
        return _club_page(request, con, errors={kind: msg}, draft={kind: draft}, status_code=400)
    if _from_drawer(request):
        return _club_panel(request, con, saved=True)
    if _is_htmx(request):
        return Response(status_code=200, headers={"HX-Refresh": "true"})
    return RedirectResponse(request.headers.get("referer") or "/club", status_code=303)


def _club(con, errors: dict | None = None, draft: dict | None = None) -> dict:
    """The `club` key of Approvals and of the club drawer: one builder, so both show the same form. `club_view`
    plus `club_list` (backend/api/clubs.py: per league the players used and each club's crest, for the drawer's
    list)."""
    from backend.api import clubs

    as_of = _decision_date_or_none(con)
    club = cx.club_view(con, as_of=as_of, errors=errors, draft=draft)
    return club | {"club_list": clubs.club_list(club.get("club_groups") or [], as_of)}


def _from_drawer(request: Request) -> bool:
    """An HTMX request from the sidebar's club drawer, whose forms target its body (#cpBody)."""
    return _is_htmx(request) and request.headers.get("HX-Target", "") == "cpBody"


def _club_panel(request: Request, con, errors: dict | None = None, draft: dict | None = None,
                saved: bool = False, removed: bool = False) -> HTMLResponse:  # fmt: skip
    """The club drawer's body (partials/club_panel.html). After a save or a removal it also carries the sidebar card
    out of band, so the card does not show the old profile."""
    changed = saved or removed
    card = cx.club_card(con)
    return _render(request, "partials/club_panel.html", {
        "club": _club(con, errors=errors, draft=draft), "saved": saved, "removed": removed, "static_url": "/static",
        "club_card": card if changed else None, "drawer_card": card,
    })  # fmt: skip


@router.get("/club/card", response_class=HTMLResponse)
def club_card_partial(request: Request, con=Depends(get_db)):
    """The sidebar's club card alone (partials/club_card.html), for js/shell.js to redraw it after Back restores an older
    copy of the page from htmx's history."""
    return _render(request, "partials/club_card.html", {"club_card": cx.club_card(con)})


@router.get("/club/panel", response_class=HTMLResponse)
def club_panel(request: Request, con=Depends(get_db)):
    """The club profile form for the sidebar's drawer, loaded when the drawer opens (partials/club_panel.html,
    context `club` as on /club). The same partial the /club page includes, with ids prefixed "dr-"."""
    return _club_panel(request, con)


@router.get("/club", response_class=HTMLResponse)
def club_page(request: Request, con=Depends(get_db)):
    """The club profile form as a page (club.html): where the sidebar's Edit and Switch club links go without
    JavaScript. With it they open the drawer instead."""
    return _club_page(request, con)


def _club_page(request: Request, con, errors: dict | None = None, draft: dict | None = None,
               status_code: int = 200) -> HTMLResponse:  # fmt: skip
    """The /club page, with a refused plain save shown next to its field when `errors` is given."""
    return _render(request, "club.html", base_ctx(con, "club") | {"club": _club(con, errors=errors, draft=draft)},
                   status_code=status_code)  # fmt: skip


@router.post("/preferences/remove")
def remove_preference_by_note(request: Request, note: str = Form(...), con=Depends(get_db)):
    """The "from memory" chip under an answer (partials/result.html). Its own swap removes the chip; when the line
    was part of the club profile, the sidebar card comes back out of band so it stops showing the removed value.
    In public mode nothing is removed: 403 with `CLUB_FIXED`."""
    from backend.agent import memory

    _refuse_if_public()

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
    """Forget one preference (the "Remembered" list on /club and in the drawer). In public mode nothing is removed:
    403 with `CLUB_FIXED`."""
    from backend.agent import memory

    _refuse_if_public()

    was_active = any(p.id == pref_id for p in repo.list_preferences(con))
    memory.remove_preference(pref_id, db=con)
    if _from_drawer(request):  # the drawer's "Remembered" list: its body again, with the card out of band
        return _club_panel(request, con, removed=was_active)
    if _is_htmx(request):
        return HTMLResponse("")
    return RedirectResponse(request.headers.get("referer") or "/club", status_code=303)


# ---------------------------------------------------------------- Queue


@router.get("/queue", response_class=HTMLResponse)
def queue(request: Request, con=Depends(get_db)):
    from backend.api import proactive

    return _render(request, "queue.html", base_ctx(con, "queue") | rv.approvals_view(con) | {
        "watches": cx.watch_views(con), "checks": proactive.watch_checks(con),
    })  # fmt: skip


# A Send whose outbox write fails, as approvals._finish_send counts a failure (KeyError left out: UnknownProposal is
# one, and is a 404): the proposal stays approved and the card says why, never a 500.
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
            # In public mode the proposal is rejected for everyone, but its players are not excluded from later
            # answers: the shared memory stays fixed (backend/api/public.py).
            approvals.decide(proposal_id, "reject", reason=reason.strip() or None, db=con, outbox_dir=cfg.outbox_dir,
                             remember=not is_public())  # fmt: skip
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
    # The header badge, the heading and the counters travel with the row out of band, so they count as decisions land.
    return _render(request, "partials/proposal_row.html", {
        "p": rv.proposal_card(con, proactive.with_noticed(con, after, cx.proposal_view(con, after)), after),
        "data_version": _current_dv(con), "counts": rv.counts(con),
        "pending_count": len(repo.list_proposals(con, "pending")), "oob_badge": True,
        "acted": action, "outbox_error": outbox_error if after.status == "approved" else None,
    })  # fmt: skip


# ---------------------------------------------------------------- Activity


@router.get("/runs", response_class=HTMLResponse)
def runs(request: Request, run_id: int | None = Query(None, ge=1, le=_ID_MAX), con=Depends(get_db)):
    """Activity: the run log (runs_view.activity_view) with one run's trace under it: `run_id` when given, else the
    latest run."""
    act = rv.activity_view(con, 200)
    rows = act["runs"]
    sel = next((r for r in rows if r["id"] == run_id), None) if run_id is not None else (rows[0] if rows else None)
    if run_id is not None and sel is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    trace = cx.trace_view([cx.tool_call_view(t) for t in repo.list_tool_calls(con, sel["id"])]) if sel else None
    return _render(request, "runs.html", base_ctx(con, "runs") | act | {"selected": sel, "trace": trace})


@router.get("/runs/{run_id}", response_class=HTMLResponse)
def run_detail(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    run = repo.get_run(con, run_id)
    if run is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    calls = [cx.tool_call_view(t) for t in repo.list_tool_calls(con, run_id)]
    return _render(request, "run_detail.html", base_ctx(con, "run") | {
        "run": cx.run_view(run, con), "tool_calls": calls, "trace": cx.trace_view(calls),
    } | rv.run_detail_view(con, run_id, request.app.state.cfg.backtest_path))  # fmt: skip
