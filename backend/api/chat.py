"""Routes for the follow-up box under an Ask answer and for filing a run's shortlist in the Queue (moved out of
backend/api/routes.py unchanged). Each passes the context frontend/CONTEXT.md documents and holds no business logic;
the plumbing (get_db, _render, base_ctx) lives in routes.py.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from backend.api import context as cx
from backend.api.routes import RUN_ID_PATH, _render, get_db
from backend.store import repo

router = APIRouter()


# ---------------------------------------------------------------- follow-up and filing a run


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
