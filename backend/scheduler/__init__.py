"""Background jobs: the upstream check every 6 hours. The replay runs only on demand from the UI.

The web app's lifespan calls `start_scheduler()` on startup and `stop_scheduler(s)` on shutdown. The
first check runs one interval after startup, not at startup. Each run opens its own SQLite connection
and logs (never raises) a failed check, for example when the network is down.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler

log = logging.getLogger(__name__)

UPSTREAM_JOB = "upstream_check"
UPSTREAM_EVERY = timedelta(hours=6)


def upstream_job() -> bool | None:
    from backend.scheduler import upstream
    from backend.store.db import connect

    con = connect()
    try:
        return upstream.check(db=con)
    except Exception:
        log.exception("upstream check failed")
        return None
    finally:
        con.close()


def start_scheduler() -> BackgroundScheduler:
    sched = BackgroundScheduler(timezone=timezone.utc)
    sched.add_job(
        upstream_job, "interval", seconds=int(UPSTREAM_EVERY.total_seconds()), id=UPSTREAM_JOB,
        next_run_time=datetime.now(timezone.utc) + UPSTREAM_EVERY, coalesce=True, max_instances=1,
        replace_existing=True,
    )  # fmt: skip
    sched.start()
    return sched


def stop_scheduler(scheduler: BackgroundScheduler) -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
