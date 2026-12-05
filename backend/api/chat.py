"""Routes for the Transfer Agent chat column (the follow-up box beside the Ask answer) and
for filing a run's shortlist in Approvals. Each passes the context frontend/CONTEXT.md documents and holds no
business logic: the column's data comes from backend/api/revision.py (chat_view, revision_view) and
backend/agent/followup.py; the plumbing (get_db, _render, base_ctx) lives in routes.py.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from backend.api import context as cx
from backend.api import revision as rv
from backend.api.routes import RUN_ID_PATH, _decision_date_or_none, _is_htmx, _render, get_db
from backend.store import repo

router = APIRouter()


# ---------------------------------------------------------------- follow-up and filing a run


def _followup_page(request: Request, con, run_id: int, *, question: str = "", issue: str | None = None,
                   data_note: str | None = None, posted: bool = False) -> HTMLResponse:  # fmt: skip
    from backend.agent import followup as fu
    from backend.agent import offline_parse

    offline = fu.make_client is None and offline_parse.use_offline()
    chat = rv.chat_view(con, run_id, offline=offline, decision_date=_decision_date_or_none(con),
                        root=run_id if posted else None)  # fmt: skip
    items = chat["items"]
    if data_note and items:
        items[-1]["data_note"] = data_note
    ctx = {"run_id": chat["root"], "card_run_id": run_id, "followups": items, "followup_question": question,
           "followup_issue": issue, "followup_max_chars": fu.MAX_QUESTION_CHARS, "followup_offline": offline,
           "followup_offline_reason": offline_parse.reason() if offline else None, "chat": chat}  # fmt: skip
    return _render(request, "partials/followup.html", ctx)


@router.get("/runs/{run_id}/followup", response_class=HTMLResponse)
def followup_box(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    """The chat column's conversation for this run (partials/followup.html): every follow-up asked, oldest first,
    the suggestions and the question form. A re-solve that a follow-up made belongs to the conversation of the run
    it re-solved (followup.chat_root), so asking for it returns that run's conversation. 404 for an unknown run."""
    if repo.get_run(con, run_id) is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    return _followup_page(request, con, run_id)


@router.post("/runs/{run_id}/followup", response_class=HTMLResponse)
def followup(request: Request, run_id: int = RUN_ID_PATH, question: str = Form(""),
             con=Depends(get_db)):  # fmt: skip
    """Answer a follow-up question on a stored answer (backend/agent/followup.py): Claude picks tools, the
    solver and the data answer, and every figure is checked. Blocks until the answer is in (up to
    FOLLOWUP_TIMEOUT_S). Returns the conversation with every follow-up on this run, the new one last.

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
        return _followup_page(request, con, run_id, question=question[:fu.MAX_QUESTION_CHARS * 2], issue=str(exc),
                              posted=True)  # fmt: skip
    return _followup_page(request, con, run_id, data_note=res.data_note, posted=True)


@router.post("/runs/{run_id}/queue")
def queue_run(request: Request, run_id: int = RUN_ID_PATH, con=Depends(get_db)):
    """File this run's shortlist in Approvals as a pending draft. A re-solve files nothing on its own, so its
    "File in Queue and review" button and the chat's "Send for approval" post here. One draft per run: a second
    post files nothing new. A plain form post then goes to the Queue (303). An HTMX post stays on the page: 200
    with partials/queued.html (where the draft is, plus the Approvals badge out of band) and HX-Trigger
    {"tda:queued": {proposal_id, run_id, new, text}} for the toast. Same-origin checked like every POST
    (backend/api/app.py)."""
    run = repo.get_run(con, run_id)
    if run is None:
        raise HTTPException(404, f"There is no run R-{run_id:04d}.")
    spec = repo.get_spec(con, run.spec_id) if run.spec_id else None
    before = cx.ask_proposal_id(con, run_id)
    pid = cx.queue_shortlist(con, run_id, spec.source_text if spec else "") if spec else None
    if pid is None:
        raise HTTPException(400, f"Run R-{run_id:04d} has no shortlist to file: it has no solved answer with picks. Nothing was queued.")
    if not _is_htmx(request):
        return RedirectResponse("/queue", status_code=303)
    # The chat's "Send for approval": answered in place. The body replaces the button with where the draft is and
    # sends the Approvals badge again out of band; HX-Trigger carries the toast's words.
    new = before is None
    srow = repo.latest_solution_for_spec(con, run.spec_id) if run.spec_id else None
    names = cx._and([p.name for p in srow.solution.picks]) if srow is not None else f"R-{run_id:04d}"
    text = (f"{names} sent for approval as P-{pid:04d}." if new
            else f"{names} was already in Approvals as P-{pid:04d}. Nothing new was filed.")  # fmt: skip
    ctx = {"queued": {"proposal_id": pid, "run_id": run_id, "new": new, "text": text},
           "pending_count": len(repo.list_proposals(con, "pending")), "oob_badge": True}  # fmt: skip
    response = _render(request, "partials/queued.html", ctx)
    response.headers["HX-Trigger"] = json.dumps({"tda:queued": ctx["queued"]})
    return response
