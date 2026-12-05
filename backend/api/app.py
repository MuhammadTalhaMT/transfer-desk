"""The control panel app: `create_app(...)` and the module-level `app` that `tda serve` runs.

Lifespan:
- `repo.sweep_running` marks runs left "running" by a stopped process as errors.
- The upstream scheduler starts unless `TDA_NO_SCHEDULER=1` (tests set it) or `scheduler=False`.
- The model bundle for the date an ask would use is warmed in a daemon thread unless `TDA_NO_WARM=1`
  or `warm=False`; an ask that arrives for a month still training gets a plain 503.

Request guard (the panel can approve, send, ask with a billed key and move the clock, so another web
page must not be able to drive it):
- `TrustedHostMiddleware` serves only Host localhost, 127.0.0.1 and [::1], plus the comma-separated
  `TDA_ALLOWED_HOSTS`; any other Host header (DNS rebinding) gets 400. An entry containing `*` is dropped
  with a warning: a wildcard would turn this check off, and under rebinding Origin equals Host.
- Every response says `X-Frame-Options: DENY` and `Content-Security-Policy: frame-ancestors 'none'`, so
  no other page can frame the panel and steer a click onto Approve, an ask or the clock.
- Every request other than GET, HEAD and OPTIONS must carry an `Origin` (or, without one, a `Referer`)
  whose host and port equal the request's own Host, and must not say `Sec-Fetch-Site: cross-site` or
  `same-site`; otherwise 403 with a sentence. HTMX and form posts from the panel send Origin.

The app never loads a .env file: ANTHROPIC_API_KEY comes from the process environment only. Without
it every page renders and POST /ask is answered by the offline reader (`backend/agent/offline_parse.py`, pattern
matching and a figure-only summary, labelled on the page); `TDA_PARSER=offline` forces it with a key set. A key
the API rejects still returns the orchestrator's error card. `TDA_STATE_DB` points the
panel at another SQLite file (default `state/app.db`).
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from backend.agent.orchestrator import ExplainFn, ParseFn
from backend.api.warm import Warmer
from backend.config import settings

log = logging.getLogger(__name__)

FRONTEND = settings.root / "frontend"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


NO_FRAMING = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"}


def allowed_hosts() -> list[str]:
    extra = [h.strip() for h in os.environ.get("TDA_ALLOWED_HOSTS", "").split(",") if h.strip()]
    wild = [h for h in extra if "*" in h]
    if wild:
        log.warning("TDA_ALLOWED_HOSTS: ignoring %s; a wildcard would switch the Host check off", ", ".join(wild))
    return [*LOCAL_HOSTS, *(h for h in extra if "*" not in h)]


def same_origin(request: Request) -> bool:
    """True when the request names this panel as its origin: Origin (else Referer) host:port equals Host."""
    if request.headers.get("sec-fetch-site", "").lower() in ("cross-site", "same-site"):
        return False
    host = request.headers.get("host", "").lower()
    src = request.headers.get("origin")
    if not src or src == "null":
        src = request.headers.get("referer")
    if not src or not host:
        return False
    try:
        netloc = urlsplit(src).netloc.lower()
    except ValueError:
        return False
    return netloc == host


@dataclass
class Config:
    db_path: Path
    parse: ParseFn | None = None  # None: the live LLM parse, or the offline reader with no key (tests inject a fake)
    explain: ExplainFn | None = None  # None: the live LLM explain, or the figure-only summary with no key
    outbox_dir: Path | None = None
    backtest_path: Path = settings.reports_dir / "backtest.json"


def _env_on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")


def create_app(
    db_path: Path | None = None,
    *,
    parse: ParseFn | None = None,
    explain: ExplainFn | None = None,
    outbox_dir: Path | None = None,
    backtest_path: Path | None = None,
    warm: bool | None = None,
    scheduler: bool | None = None,
) -> FastAPI:
    from backend.api import chat, desk, replay, review, routes

    cfg = Config(
        db_path=Path(db_path or os.environ.get("TDA_STATE_DB") or settings.state_db),
        parse=parse,
        explain=explain,
        outbox_dir=outbox_dir,
        backtest_path=Path(backtest_path or settings.reports_dir / "backtest.json"),
    )
    use_scheduler = (not _env_on("TDA_NO_SCHEDULER")) if scheduler is None else scheduler
    use_warm = (not _env_on("TDA_NO_WARM")) if warm is None else warm

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from backend.store import repo
        from backend.store.db import connect

        con = connect(cfg.db_path)
        try:
            n = repo.sweep_running(con)
            if n:
                log.warning("marked %d run(s) left running by a stopped process as errors", n)
            try:
                app.state.warmer.start(routes.decision_date(con))
            except Exception:
                log.exception("could not start the model warm-up")
        finally:
            con.close()
        sched = None
        if use_scheduler:
            from backend.scheduler import start_scheduler

            sched = start_scheduler()
        app.state.scheduler = sched
        try:
            yield
        finally:
            if sched is not None:
                from backend.scheduler import stop_scheduler

                stop_scheduler(sched)

    app = FastAPI(title="Transfer Decision Agent", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.cfg = cfg
    app.state.warmer = Warmer(enabled=use_warm)
    app.state.templates = Environment(
        loader=FileSystemLoader(FRONTEND / "templates"), autoescape=True, undefined=StrictUndefined
    )
    from backend.api.context import EXAMPLE_QUESTIONS, memory_items

    app.state.templates.globals["memory_items"] = memory_items  # partials/result.html, the "Remembered" list
    app.state.templates.globals["example_questions"] = EXAMPLE_QUESTIONS  # partials/result.html, the "Try one" chips
    from backend.api.public import is_public

    # Public mode for partials rendered without base_ctx (the club card and drawer, an answer, a proposal row), read
    # at render time: templates call is_public().
    app.state.templates.globals["is_public"] = is_public

    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):
        if request.method not in SAFE_METHODS and not same_origin(request):
            response = JSONResponse(
                {"detail": "Refused: this change did not come from the panel's own page (Origin or Referer "
                           "missing or from another site). Nothing changed."},
                status_code=403,
            )  # fmt: skip
        else:
            response = await call_next(request)
        response.headers.update(NO_FRAMING)
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())  # outermost: runs first
    app.mount("/static", StaticFiles(directory=FRONTEND / "static"), name="static")
    app.include_router(routes.router)
    app.include_router(chat.router)
    app.include_router(desk.router)
    app.include_router(review.router)
    app.include_router(replay.router)
    return app


app = create_app()
