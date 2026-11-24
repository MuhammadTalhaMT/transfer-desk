"""The control panel app: `create_app(...)` and the module-level `app` that `tda serve` runs.

Lifespan:
- `repo.sweep_running` marks runs left "running" by a stopped process as errors.
- The upstream scheduler starts unless `TDA_NO_SCHEDULER=1` (tests set it) or `scheduler=False`.
- The model bundle for the date an ask would use is warmed in a daemon thread unless `TDA_NO_WARM=1`
  or `warm=False`; an ask that arrives for a month still training gets a plain 503.

The app never loads a .env file: ANTHROPIC_API_KEY comes from the process environment only. Without
it every page renders and POST /ask returns the orchestrator's error card. `TDA_STATE_DB` points the
panel at another SQLite file (default `state/app.db`).
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from backend.agent.orchestrator import ExplainFn, ParseFn
from backend.api.warm import Warmer
from backend.config import settings

log = logging.getLogger(__name__)

FRONTEND = settings.root / "frontend"


@dataclass
class Config:
    db_path: Path
    parse: ParseFn | None = None  # None: the live LLM parse (tests inject a fake)
    explain: ExplainFn | None = None  # None: the live LLM explain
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
    from backend.api import routes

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
    app.mount("/static", StaticFiles(directory=FRONTEND / "static"), name="static")
    app.include_router(routes.router)
    return app


app = create_app()
