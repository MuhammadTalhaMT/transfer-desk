"""GET /replay: replay one real signing from the backtest beside the agent's pick (frontend/templates/replay.html).

Context keys (besides routes.base_ctx): available (the cases file was read), cases_path, headline
(stories.headline or None), featured, story (stories.story or None), story_json (stories.chart_data or None),
not_found (an unknown story link), story_error (the snapshot could not be read for the story), results, total,
filters ({club, player, window, position}), windows, positions, part ("results" renders only what the search
needs; the template still renders the full page), photos ({club, agent}: context.photo_view for each player of the
story, display only, or None; agent None when there is no pick).

The cases file is reports/backtest_cases.parquet next to the app's backtest report, so a test can point the
app at another folder. The DuckDB snapshot is opened read-only for the story's value paths.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import duckdb

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from backend.api.context import league_short, photo_view, pitch_view
from backend.api.routes import _render, base_ctx, get_db
from backend.backtest import stories as st

log = logging.getLogger(__name__)
router = APIRouter()


def _report(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def _photos(s: dict) -> dict | None:
    """Both players' pictures for the card pair (context.photo_view, display only: never a feature). The dates are
    stated against the story's as_of, the day the decision was made."""
    try:
        as_of = date.fromisoformat(str(s["as_of"])[:10])
        side = {k: s.get(k) for k in ("club", "agent")}
        return {k: (photo_view(p["player_id"], p.get("name") or "", as_of) if p else None) for k, p in side.items()}
    except Exception:  # a display extra: initials only, never a failed page
        log.warning("replay: photos unavailable", exc_info=True)
        return None


@router.get("/replay", response_class=HTMLResponse)
def replay(
    request: Request,
    story: str | None = None,
    club: str = "",
    player: str = "",
    window: str = "",
    position: str = "",
    part: str = "",
    con=Depends(get_db),
):
    cfg = request.app.state.cfg
    cases_path = Path(cfg.backtest_path).parent / st.CASES_NAME
    w = window.strip()
    # A window is a year in ASCII digits: str.isdigit() also accepts "²", which int() rejects (a 500), and int()
    # reads "٣" as 3. Anything else is no filter.
    win = int(w) if w.isascii() and w.isdigit() and len(w) <= 4 else None
    filters = {"club": club.strip(), "player": player.strip(), "window": win, "position": position.strip()}
    ctx: dict = {
        "available": False, "cases_path": str(cases_path), "headline": st.headline(_report(cfg.backtest_path)),
        "featured": [], "story": None, "story_json": None, "not_found": False, "results": [], "total": 0,
        "filters": filters, "windows": [], "positions": [], "part": part, "league_name": None, "pitch": None,
        "search_limit": st.SEARCH_LIMIT, "n_answered": 0, "story_error": False, "photos": None,
    }  # fmt: skip
    status = 200
    try:
        cases = st.load_cases(cases_path)
    except (OSError, ValueError, KeyError):
        log.warning("replay: cannot read %s", cases_path)
        return _render(request, "replay.html", base_ctx(con, "replay") | ctx)

    rows, total = st.search(cases, filters["club"], filters["player"], win, filters["position"] or None)
    ctx |= {
        "available": True, "featured": st.featured(cases), "results": rows, "total": total,
        "windows": st.windows(cases), "positions": st.positions(cases),
        "n_answered": int((cases["status"] == "optimal").sum()),
    }  # fmt: skip
    if part != "results":
        key = story or (ctx["featured"][0]["key"] if ctx["featured"] else None)
        if key:
            from backend.data.duck import open_duck

            try:
                duck = open_duck()
            except (OSError, KeyError, ValueError, duckdb.Error):  # no snapshot on disk, or a bad manifest
                log.warning("replay: cannot open the DuckDB snapshot", exc_info=True)
                duck = None
                ctx["story_error"] = True
            if duck is not None:
                try:
                    s = st.story(duck, cases, key)
                    ctx |= {"story": s, "story_json": st.chart_data(s), "league_name": league_short(s["buyer_league"]),
                            "pitch": pitch_view(s["sub_position"], s["club"]["name"])}  # fmt: skip
                    ctx["photos"] = _photos(s)
                except (KeyError, ValueError):
                    ctx["not_found"], status = True, 404
                except (OSError, duckdb.Error):
                    log.warning("replay: cannot read value paths for %s", key, exc_info=True)
                    ctx["story_error"] = True
                finally:
                    duck.close()
    return _render(request, "replay.html", base_ctx(con, "replay") | ctx, status_code=status)
