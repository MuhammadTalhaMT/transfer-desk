"""Routes for review pages: the player profile and the backtest report (moved out of backend/api/routes.py
unchanged). Each passes the context frontend/CONTEXT.md documents and holds no business logic; the plumbing lives in
routes.py.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import Path as FPath
from fastapi.responses import HTMLResponse

from backend.api import backtest_view
from backend.api.routes import _ID_MAX, _render, base_ctx, decision_date, get_db

log = logging.getLogger(__name__)
router = APIRouter()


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
    ctx["forecast"] = profile.forecast_view(con, run_id, player_id, as_of)
    return _render(request, "player.html", base_ctx(con, "player") | ctx)


# ---------------------------------------------------------------- Backtest


@router.get("/backtest", response_class=HTMLResponse)
def backtest(request: Request, con=Depends(get_db)):
    base = base_ctx(con, "backtest")
    ctx = backtest_view.track_record(request.app.state.cfg.backtest_path, base["data_version"])
    try:
        return _render(request, "backtest.html", base | ctx)
    except Exception:  # a report value of an unexpected type: show the "could not be read" state, never a 500
        log.exception("rendering %s failed", request.app.state.cfg.backtest_path)
        return _render(request, "backtest.html", base | backtest_view.empty(unreadable=True))
