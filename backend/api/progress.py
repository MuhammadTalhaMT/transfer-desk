"""Live progress for an ask: POST /ask (HTMX) starts the pipeline as a job and returns at once; the page polls
GET /ask/job/{job} every 500 ms for the stages until the run is stored, then gets the result.

A job runs `run_request` with its own SQLite connection (the request's connection closes when POST returns),
then files the shortlist proposal once, as the blocking path does. The orchestrator's progress events
(`orchestrator.ProgressFn`) are kept on the job; `stages(job)` turns them into the list the progress partial
shows. Every count in a stage's detail comes from that call's own result; `source` names the tool_calls row.

Jobs live in memory on `app.state.ask_jobs` (`jobs_for(app)`) and expire `JOB_TTL_S` after they finish. A job
still running `RUN_TIMEOUT_S` after it started is dropped from the registry (its thread cannot be killed; it ends
on its own, and its run row is swept as usual). At most `MAX_RUNNING` jobs run at once (`JobsFull` past that,
a 429 in the route), and the same question on the same decision date while one is running returns that job
instead of a second paid parse, run and Queue proposal.
`Jobs.mode` is "thread" (default: one daemon thread per job) or "inline" (the job runs inside POST /ask
before it returns, so a TestClient sees a finished job on its first poll). `Jobs.clock` is injectable.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

log = logging.getLogger(__name__)

JOB_TTL_S = 600
RUN_TIMEOUT_S = 900  # five times the explain deadline and far above the slowest measured ask (7 to 14 s)
MAX_RUNNING = 3


class JobsFull(RuntimeError):
    """MAX_RUNNING asks are already running."""

# (tool, label) in pipeline order. style_similarity runs only with a style reference, squad_as_of only with the
# squad rule; explain is deferred to its own call.
STAGES = [
    ("parse_request", "Reading your question"),
    ("query_players", "Building the pool"),
    ("estimate_value", "Scoring value, fit and risk"),
    ("style_similarity", "Comparing styles"),
    ("squad_as_of", "Reading your squad"),
    ("solve_spec", "Solving"),
    ("budget_curve", "Pricing other budgets"),
    ("player_history", "Reading the picks' records"),
    ("backtest_spec", "Checking the record"),
]


@dataclass
class Job:
    id: str
    query: str
    created: float
    key: Any = None  # (question text, decision date): a running job with the same key is reused
    run_id: int | None = None
    events: list[dict] = field(default_factory=list)
    done: threading.Event = field(default_factory=threading.Event)
    finished_at: float | None = None
    result: Any = None  # the RunResult
    error: str | None = None  # set when the worker itself failed (run_request never raises an Exception)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, event: dict) -> None:
        with self.lock:
            self.events.append(dict(event))
            if event.get("event") == "run":
                self.run_id = event.get("run_id")

    def snapshot(self) -> list[dict]:
        with self.lock:
            return list(self.events)


class Jobs:
    def __init__(self, mode: str = "thread", clock: Callable[[], float] = time.monotonic):
        self.mode, self.clock = mode, clock
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def _expired(self, j: Job, now: float) -> bool:
        if j.finished_at is not None:
            return now - j.finished_at > JOB_TTL_S
        return now - j.created > RUN_TIMEOUT_S

    def _purge(self) -> None:
        now = self.clock()
        for k in [k for k, j in self.jobs.items() if self._expired(j, now)]:
            log.warning("ask job %s dropped: %s", k, "finished" if self.jobs[k].finished_at else "still running")
            del self.jobs[k]

    def running(self) -> list[Job]:
        with self._lock:
            self._purge()
            return [j for j in self.jobs.values() if j.finished_at is None]

    def start(self, query: str, work: Callable[[Job], Any], key: Any = None) -> Job:
        """Register a job and run `work(job)`; its return value is `job.result`. A running job with the same `key`
        is returned instead of starting another; `JobsFull` when MAX_RUNNING jobs are running."""
        job = Job(id=uuid.uuid4().hex[:12], query=query, created=self.clock(), key=key)
        with self._lock:
            self._purge()
            live = [j for j in self.jobs.values() if j.finished_at is None]
            same = next((j for j in live if key is not None and j.key == key), None)
            if same is not None:
                return same
            if len(live) >= MAX_RUNNING:
                raise JobsFull(f"{len(live)} questions are already running")
            self.jobs[job.id] = job

        def body() -> None:
            try:
                job.result = work(job)
            except BaseException as exc:  # noqa: BLE001 (recorded for the poll; a thread has no caller to raise to)
                log.exception("ask job %s failed", job.id)
                job.error = f"The ask stopped on the server ({type(exc).__name__}: {exc}). Ask again."
            finally:
                job.finished_at = self.clock()
                job.done.set()

        if self.mode == "inline":
            body()
        else:
            threading.Thread(target=body, name=f"ask-job-{job.id}", daemon=True).start()
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            self._purge()
            return self.jobs.get(job_id)


_init_lock = threading.Lock()


def jobs_for(app) -> Jobs:
    """The app's job registry, created on first use."""
    with _init_lock:
        jobs = getattr(app.state, "ask_jobs", None)
        if jobs is None:
            jobs = Jobs()
            app.state.ask_jobs = jobs
        return jobs


def run_ask(job: Job, cfg, text: str, as_of: date):
    """The worker: one run on its own connection, then the shortlist proposal (once), as POST /ask does inline."""
    from backend.agent.orchestrator import defer_explain, run_request
    from backend.api import context as cx
    from backend.store.db import connect

    con = connect(cfg.db_path)
    try:
        res = run_request(text, as_of, "user", parse=cfg.parse, explain=cfg.explain, db=con,
                          explain_when=defer_explain, progress=job.record)  # fmt: skip
        if res.run_id is not None and res.status == "ok" and res.spec is not None and res.solution is not None:
            try:
                cx.queue_shortlist(con, res.run_id, text)
            except Exception:
                log.exception("run %s: queueing the shortlist proposal failed", res.run_id)
        return res
    finally:
        con.close()


def stages(job: Job) -> list[dict]:
    """The stages for the progress partial, in pipeline order:
    {"key", "label", "state": "done" | "running" | "waiting" | "skipped", "ms": int | None, "detail": str | None,
    "source": "tool_calls row N" (or "tool_calls rows N to M") | None}.

    A stage is done once its tool_calls row is written (a failed call is done with detail "Failed: ..."). While the
    job runs, the first stage with no row is running and the rest wait. squad_as_of is skipped once the Spec shows
    no squad rule, style_similarity once it shows no style reference; when the Spec asks a question or is out of scope, or the job has finished, every stage without
    a row is skipped. player_history is one stage over its calls (one per pick and runner-up)."""
    events = job.snapshot()
    calls: dict[str, list[dict]] = {}
    for e in events:
        if e.get("event") == "call":
            calls.setdefault(e.get("tool"), []).append(e)
    spec = next((e for e in reversed(events) if e.get("event") == "spec"), None)
    finished = job.done.is_set()
    stopped = finished or (spec is not None and spec.get("status") != "ok")
    out, running_given = [], False
    for key, label in STAGES:
        rows = calls.get(key) or []
        st = {"key": key, "label": label, "state": "waiting", "ms": None, "detail": None, "source": None}
        if rows:
            ids = [r["row_id"] for r in rows if r.get("row_id") is not None]
            st["state"] = "done"
            st["ms"] = int(sum(int(r.get("ms") or 0) for r in rows))
            err = next((r["error"] for r in rows if r.get("error")), None)
            if err:
                st["detail"] = f"Failed: {err}"
            elif key == "player_history":
                st["detail"] = f"{len(rows)} {'player' if len(rows) == 1 else 'players'}"
            else:
                st["detail"] = rows[-1].get("detail")
            if len(ids) == 1:
                st["source"] = f"tool_calls row {ids[0]}"
            elif ids:
                st["source"] = f"tool_calls rows {min(ids)} to {max(ids)}"
        elif key == "squad_as_of" and spec is not None and not spec.get("squad_rule"):
            st["state"] = "skipped"
        elif key == "style_similarity" and spec is not None and not spec.get("style"):
            st["state"] = "skipped"
        elif stopped:
            st["state"] = "skipped"
        elif not running_given:
            st["state"] = "running"
            running_given = True
        out.append(st)
    return out


def progress_context(job: Job) -> dict:
    """Context for partials/progress.html: {"job", "query", "stages", "done"}."""
    return {"job": job.id, "query": job.query, "stages": stages(job), "done": False}
