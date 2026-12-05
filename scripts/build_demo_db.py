"""Build a fresh demo state database by driving the real panel in-process, the way a user would.

Run (from the repo root, with the key exported in the shell; the script itself never loads .env):
    env -u API_FOOTBALL_KEY uv run python scripts/build_demo_db.py --out state/demo-new.db
It refuses to start (`env_problems`) when API_FOOTBALL_KEY, TDA_DAILY_CAP_USD, TDA_PARSER=offline or TDA_PUBLIC is
set in the environment it sees, including values a `uv run --env-file` put back after `env -u`.

What it does, each step through the app's own routes (FastAPI TestClient, Host and Origin localhost):
1. POST /clock: the panel clock to 2022-07-01.
2. POST /preferences: club profile Brighton & Hove Albion (club 1237, Premier League, listed for season 2022) and
   a default budget of EUR 20.00M. No non-EU places are set: that is a LaLiga rule, not a Premier League one.
3. POST /ask (HTMX job, then GET /ask/job/{id}) for three questions: a left-back (if the agent asks for the
   league, the answer is Premier League), a squad_fill for two centre-backs, and a right winger who plays like
   Bukayo Saka with no budget, so the profile budget applies. Each answered run then gets POST /explain/{id},
   the deferred explanation the Ask page requests on load, and the script waits until it is stored.
4. POST /proposals/{id}/approve, then /send, on one shortlist (the outbox file only, under --outbox), and
   /reject with a reason on a single-pick shortlist, so memory records the excluded player.
5. POST /watches for a solved run.
6. The watch replay: ask "we need a striker under 10M EUR who fits Serie A" (explained like the others), watch
   it, then POST /clock with advance_days=30. That striker pick changes at +30 days from 2022-07-01 (measured on
   macOS and Linux), so the replay files a proposal for that watch; the script stops if it does not. Every
   re-solve whose answer changed is explained, so no visitor's page load pays for it. Then POST /clock sets
   the clock back to 2022-07-01, the date the public demo keeps.
7. GET Queue, Backtest, Replay, Runs and each run's Ask and Activity page (the re-solves included), so a page
   that fails to render stops the build.
8. Prints runs by status and trigger, proposals by status, watches, the total cost_usd of the runs table and the
   cost of each asked run (trigger user).
9. Writes the tracked seed `demo/demo_state.db` (--seed; --no-seed skips it): a compact copy (VACUUM INTO, rollback
   journal, no -wal or -shm), checked by `seed_issues` before it replaces the old seed: under SEED_MAX_BYTES, no
   local file paths, no e-mail addresses and nothing shaped like an API key. `tda serve --demo` serves a scratch
   copy of it; tests/api/test_demo_seed.py runs the same check on the tracked file.

State goes to --out only: TDA_STATE_DB is set before any backend import (backend/store/db.py and
backend/tools/registry.py read it at call time; create_app gets the same path), and TDA_OUTBOX_DIR points
approvals at a scratch folder under state/. The script refuses to write to state/app.db. The objective
weights are the code defaults (backend/agent/spec.py Weights: lam 0.5, kappa 0.0); the parse cannot set them,
and the script checks every stored Spec before it finishes.

ANTHROPIC_API_KEY is read from the environment only, as the app does; the script never prints it. The asks and
explanations are billed to that key (the summary prints the total). The scheduler and the model warm-up thread
are off, so the first ask trains the 2022-07 model bundle inline when it is not cached (40 to 100 s).
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
APP_DB = ROOT / "state" / "app.db"
DEFAULT_OUT = ROOT / "state" / "demo-new.db"
DEFAULT_OUTBOX = ROOT / "state" / "demo-outbox"
DEFAULT_SEED = ROOT / "demo" / "demo_state.db"
SEED_MAX_BYTES = 2_000_000  # the seed is about 1 MB; a much larger one means something unexpected went in
# What a shared seed must not hold. A 32-hex run is the shape of an API-Football key; 64-hex result hashes are
# longer and do not match.
SEED_PATTERNS = {
    "a local file path": re.compile(r"/Users/|/home/[A-Za-z]|/private/(?:tmp|var)/|/var/folders/|[A-Za-z]:\\(?:Users|Documents)\\"),
    "an e-mail address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    "an Anthropic key": re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    "a 32-hex key": re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])"),
}

AS_OF = date(2022, 7, 1)
# Brighton & Hove Albion, Premier League (GB1): the public demo's club, set in the stored profile only. The code
# default (backend/agent/memory.py DEMO_CLUB_ID) stays as it is, so eval and test expectations do not move.
CLUB_ID = 1237
CLUB_LEAGUE = "GB1"
PROFILE_BUDGET_M = "20"  # the Queue form takes millions of euros; a realistic summer 2022 figure for the club
PROFILE_NON_EU: str | None = None  # not set: a non-EU cap is a LaLiga rule
LEAGUE_ANSWER = "Premier League"

LEFT_BACK = "We need a left-back aged 23 or younger for next season. Budget is 15 million euros. Who should we sign?"
SQUAD_FILL = "Two centre-backs, 20 million euros total, both under 26"
SAKA = "a right winger who plays like Bukayo Saka"
# The watched question whose pick changes at +REPLAY_DAYS from AS_OF (the Serie A striker of the challenge video).
STRIKER = "we need a striker under 10M EUR who fits Serie A"
REPLAY_DAYS = 30
REJECT_REASON = "We already have a right winger of this profile; look elsewhere."
APPROVE_NOTE = "Send to the sporting director for the July meeting."

ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
JOB_DEADLINE_S = 900  # backend/api/progress.py RUN_TIMEOUT_S
MAX_CLARIFY_ROUNDS = 2
TERMINAL_EXPLAIN = ("passed", "failed", "unavailable", "skipped")


class BuildError(RuntimeError):
    """A step did not do what the demo needs; the message says which and why."""


# ---------------------------------------------------------------- pure helpers (unit-tested)


def same_file(a: Path, b: Path) -> bool:
    return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()


def check_out_path(out: Path, *, force: bool, app_db: Path = APP_DB) -> list[Path]:
    """Refuse the live state database; refuse an existing --out unless force. Returns the files to delete first
    (the database and its -wal and -shm siblings that exist)."""
    out = Path(out).expanduser().resolve()
    for p in (app_db, Path(f"{app_db}-wal"), Path(f"{app_db}-shm")):
        if same_file(out, p):
            raise BuildError(f"--out {out} is the panel's live state database; choose another path, for example "
                             f"{DEFAULT_OUT.relative_to(ROOT)}.")  # fmt: skip
    if out.suffix != ".db":
        raise BuildError(f"--out {out} should be a .db file.")
    existing = [p for p in (out, Path(f"{out}-wal"), Path(f"{out}-shm")) if p.exists()]
    if existing and not force:
        raise BuildError(f"{out} already exists. Pass --force to replace it, or choose another --out.")
    return existing


def check_outbox(outbox: Path, *, state_dir: Path = ROOT / "state") -> Path:
    """The outbox must be a folder under state/ (a scratch folder, never the real outbox/)."""
    outbox = Path(outbox).expanduser().resolve()
    state_dir = state_dir.resolve()
    if outbox == state_dir or state_dir not in outbox.parents:
        raise BuildError(f"--outbox {outbox} must be a folder under {state_dir}.")
    return outbox


def seed_issues(path: Path, *, max_bytes: int = SEED_MAX_BYTES) -> list[str]:
    """What is wrong with a seed file for sharing, as plain lines; empty when it is fine. Reads the raw bytes (free
    pages included, so deleted rows count) and never opens the file for writing (`mode=ro&immutable=1`, no -wal
    or -shm is created)."""
    path = Path(path)
    out: list[str] = []
    if not path.is_file():
        return [f"{path} does not exist"]
    size = path.stat().st_size
    if size > max_bytes:
        out.append(f"{path.name} is {size:,} bytes, over {max_bytes:,}")
    for side in (Path(f"{path}-wal"), Path(f"{path}-shm"), Path(f"{path}-journal")):
        if side.exists():
            out.append(f"{side.name} exists beside the seed")
    # Two passes: the raw bytes (free pages and deleted rows included) and every text value read back through SQLite
    # (a long value lives on overflow pages, and a pattern split across a page boundary is not in the raw bytes).
    texts = [path.read_bytes().decode("utf-8", errors="ignore")]
    con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        (mode,) = con.execute("pragma journal_mode").fetchone()
        tables = [r[0] for r in con.execute("select name from sqlite_master where type = 'table'")]
        for t in tables:
            cols = [r[1] for r in con.execute(f'pragma table_info("{t}")')]
            for c in cols:
                texts += [v for (v,) in con.execute(f'select "{c}" from "{t}" where typeof("{c}") = \'text\'')]
    finally:
        con.close()
    for what, rx in SEED_PATTERNS.items():
        hits = sorted({m.group(0) for text in texts for m in rx.finditer(text)})
        if hits:
            out.append(f"{len(hits)} match(es) for {what}, first {hits[0][:12]!r}...")
    if str(mode).lower() == "wal":
        out.append("the seed is in WAL mode; it should use a rollback journal so one file is the whole database")
    return out


def export_seed(src: Path, seed: Path) -> int:
    """Write `src` as the compact seed `seed` (VACUUM INTO a temporary file, rollback journal), check it with
    `seed_issues`, then move it into place. Returns its size in bytes; raises BuildError (and leaves the old seed)
    when the check fails."""
    seed = Path(seed)
    seed.parent.mkdir(parents=True, exist_ok=True)
    tmp = seed.with_name(seed.name + ".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(src)
    try:
        con.execute("vacuum into ?", (str(tmp),))
    finally:
        con.close()
    con = sqlite3.connect(tmp)
    try:
        con.execute("pragma journal_mode=delete")
    finally:
        con.close()
    issues = seed_issues(tmp)
    if issues:
        tmp.unlink(missing_ok=True)
        raise BuildError(f"the seed was not written: {'; '.join(issues)}")
    tmp.replace(seed)
    return seed.stat().st_size


def env_problems(env) -> list[str]:
    """Settings in `env` that would change what the build records, as plain lines; empty when it may run.
    API_FOOTBALL_KEY must be unset (the seed holds no API-Football data); TDA_DAILY_CAP_USD and TDA_PARSER=offline
    would switch asks to the offline reader part-way without an error; TDA_PUBLIC refuses POST /clock."""
    out = []
    if (env.get("API_FOOTBALL_KEY") or "").strip():
        out.append("API_FOOTBALL_KEY is set (an --env-file can load it back after `env -u`); remove it from the "
                   "environment the script sees")  # fmt: skip
    if (env.get("TDA_DAILY_CAP_USD") or "").strip():
        out.append("TDA_DAILY_CAP_USD is set, so a reached cap would answer with the offline reader")
    if (env.get("TDA_PARSER") or "").strip().lower() == "offline":
        out.append("TDA_PARSER=offline forces the offline reader")
    if (env.get("TDA_PUBLIC") or "").strip().lower() in ("1", "true", "yes"):  # backend/api/public.py is_public
        out.append("TDA_PUBLIC is set, and public mode refuses the clock changes the build makes")
    return out


def run_id_from_push(url: str | None) -> int | None:
    """The run id in an HX-Push-Url such as "/?run_id=12"."""
    m = re.search(r"[?&]run_id=(\d+)", url or "")
    return int(m.group(1)) if m else None


def clarify_answer(clarify: dict | None, answers: dict[str, str]) -> str | None:
    """The answer to a stored clarification (`repo.get_clarify`) when its slot is one we answer, else None.
    A quick-answer button whose label equals the answer is used as the page would send it ("Premier League
    (GB1)"); otherwise the answer is typed as given."""
    if not isinstance(clarify, dict):
        return None
    answer = answers.get(str(clarify.get("slot") or ""))
    if answer is None:
        return None
    for o in clarify.get("options") or []:
        if isinstance(o, dict) and o.get("value") and str(o.get("label") or "").strip().lower() == answer.lower():
            return str(o["value"])
    return answer


def pick_decisions(candidates: list[dict]) -> tuple[dict | None, dict | None]:
    """(to_reject, to_approve) from the asks' proposals in preference order. Each candidate is
    {"label", "proposal_id", "n_players"}. The rejection must name exactly one player, because the Queue's
    reject sends no player choice and memory then excludes only a single-pick proposal's player."""
    have = [c for c in candidates if c.get("proposal_id") is not None]
    reject = next((c for c in have if c["label"] == "saka" and c["n_players"] == 1), None)
    reject = reject or next((c for c in have if c["n_players"] == 1), None)
    approve = next((c for c in have if c is not reject and c["label"] == "left_back"), None)
    approve = approve or next((c for c in have if c is not reject), None)
    return reject, approve


def summary(con: sqlite3.Connection) -> dict:
    """Counts for the closing print, from the state database with plain SQL."""
    runs = con.execute("select count(*) from runs").fetchone()[0]
    by_run = dict(con.execute("select status, count(*) from runs group by status order by status").fetchall())
    by_trigger = dict(con.execute("select trigger, count(*) from runs group by trigger order by trigger").fetchall())
    by_prop = dict(con.execute("select status, count(*) from proposals group by status order by status").fetchall())
    watches = con.execute("select count(*) from watches where active = 1").fetchone()[0]
    cost = con.execute("select coalesce(sum(cost_usd), 0) from runs").fetchone()[0]
    # The asked runs (trigger user) with a Spec: the questions typed on Ask. A watch re-solve reuses its stored Spec
    # (no parse call), so it is left out of the per-ask cost.
    asked = [float(c) for (c,) in con.execute(
        "select coalesce(cost_usd, 0) from runs where trigger = 'user' and spec_id is not null order by id")]
    return {"runs": int(runs), "runs_by_status": by_run, "runs_by_trigger": by_trigger, "proposals_by_status": by_prop,
            "watches": int(watches), "cost_usd": float(cost), "asked_cost_usd": asked}  # fmt: skip


def format_summary(s: dict) -> str:
    def kv(d: dict) -> str:
        return ", ".join(f"{k} {v}" for k, v in d.items()) or "none"

    asked = s.get("asked_cost_usd") or []
    span = f"{min(asked):.4f} to {max(asked):.4f}" if asked else "none"
    return "\n".join([
        f"Runs: {s['runs']} ({kv(s['runs_by_status'])}; by trigger: {kv(s.get('runs_by_trigger') or {})})",
        f"Proposals by status: {kv(s['proposals_by_status'])}",
        f"Watches: {s['watches']}",
        f"Total cost_usd (runs table): {s['cost_usd']:.4f}",
        f"Asked runs (trigger user): {len(asked)}, cost_usd each {span}, sum {sum(asked):.4f}",
    ])  # fmt: skip


# ---------------------------------------------------------------- driving the app


def log(msg: str) -> None:
    print(msg, flush=True)


def _ok(r, what: str, codes: tuple[int, ...] = (200,)):
    if r.status_code not in codes:
        try:
            detail = r.json().get("detail")
        except Exception:
            detail = r.text[:400]
        raise BuildError(f"{what}: HTTP {r.status_code}: {detail}")
    return r


class Demo:
    """One build: a TestClient over create_app pointed at `out`."""

    def __init__(self, client, db_path: Path):
        self.client = client
        self.db_path = db_path

    def con(self) -> sqlite3.Connection:
        from backend.store.db import connect

        return connect(self.db_path)

    def post(self, url: str, data: dict | None = None, what: str = "", hx: bool = True):
        return _ok(self.client.post(url, data=data or {}, headers=HX if hx else {}), what or f"POST {url}")

    # --- setup

    def set_clock(self, d: date) -> None:
        from backend.scheduler import clock

        self.post("/clock", {"date": d.isoformat(), "action": "set"}, "Setting the panel clock")
        con = self.con()
        try:
            if clock.get(db=con) != d or not clock.is_simulated(db=con):
                raise BuildError(f"the panel clock did not move to {d.isoformat()}")
        finally:
            con.close()
        log(f"Clock set to {d.isoformat()}.")

    def set_profile(self, club_id: int, league: str, budget_m: str, non_eu: str | None, as_of: date) -> None:
        """Save the club and its default budget; save non-EU places only when `non_eu` is given (None leaves the
        default unset, and the check below then requires it to be absent)."""
        from backend.agent import memory
        from backend.api import clubs
        from backend.store import repo

        listed = clubs.clubs_by_league(as_of)["leagues"].get(league, {}).get("clubs", [])
        name = next((n for cid, n in listed if cid == club_id), None)
        if name is None:
            raise BuildError(f"club {club_id} is not in the {league} list for season {clubs.season_of(as_of)}")
        self.post("/preferences", {"kind": memory.CLUB, "value": str(club_id)}, "Saving the club")
        self.post("/preferences", {"kind": repo.PROFILE_BUDGET, "value": budget_m}, "Saving the default budget")
        if non_eu is not None:
            self.post("/preferences", {"kind": repo.PROFILE_NON_EU, "value": non_eu}, "Saving the non-EU places")
        con = self.con()
        try:
            prof = memory.club_profile(db=con) or {}
            defaults = memory.profile_defaults(db=con)
        finally:
            con.close()
        if prof.get("club_id") != club_id or prof.get("league_id") != league:
            raise BuildError(f"the club profile was not saved as club {club_id} in {league}: {prof}")
        want_non_eu = None if non_eu is None else int(non_eu)
        if defaults.get(repo.PROFILE_BUDGET) != int(float(budget_m) * 1_000_000) or defaults.get(repo.PROFILE_NON_EU) != want_non_eu:
            raise BuildError(f"the profile defaults were not saved as asked: {defaults}")
        places = "no non-EU places set" if non_eu is None else f"{non_eu} non-EU places left"
        log(f"Club profile: {name} ({league}), default budget EUR {float(budget_m):.2f}M, {places}.")

    # --- asks

    def _ask_once(self, query: str, clarification: str = "") -> int:
        data = {"query": query}
        if clarification:
            data["clarification"] = clarification
        r = self.post("/ask", data, f"Asking {query[:60]!r}")
        job = r.headers.get("X-Job-Id")
        if not job:
            raise BuildError("POST /ask returned no job id (X-Job-Id)")
        deadline = time.monotonic() + JOB_DEADLINE_S
        while True:
            r = _ok(self.client.get(f"/ask/job/{job}", headers=HX), f"Polling ask job {job}")
            run_id = run_id_from_push(r.headers.get("HX-Push-Url"))
            if run_id is not None:
                return run_id
            if f"/ask/job/{job}" not in r.text:  # finished without a stored run
                raise BuildError(f"the ask finished without a stored run: {r.text[:400]}")
            if time.monotonic() > deadline:
                raise BuildError(f"the ask job {job} did not finish in {JOB_DEADLINE_S} s")
            time.sleep(1.0)

    def ask(self, query: str, answers: dict[str, str] | None = None) -> int:
        """Ask like the Ask page; answer a clarification whose slot is in `answers`. Returns the answered run."""
        from backend.store import repo

        answers = answers or {}
        log(f"Asking: {query}")
        run_id = self._ask_once(query)
        for _ in range(MAX_CLARIFY_ROUNDS + 1):
            con = self.con()
            try:
                run = repo.get_run(con, run_id)
                spec = repo.get_spec(con, run.spec_id) if run and run.spec_id else None
                clar = repo.get_clarify(con, run_id)
            finally:
                con.close()
            if run is None:
                raise BuildError(f"run R-{run_id:04d} is missing")
            if run.status == "ok":
                log(f"  Answered as run R-{run_id:04d}.")
                return run_id
            if run.status != "needs_clarification" or spec is None:
                why = ("no selection meets every rule; the demo needs a pick, so change the question"
                       if run.status == "infeasible" else run.error or getattr(spec, "unsupported_reason", None))
                raise BuildError(f"run R-{run_id:04d} ended {run.status}: {why}")
            answer = clarify_answer(clar, answers)
            if answer is None:
                q = (clar or {}).get("question") or spec.clarification_question
                raise BuildError(f"run R-{run_id:04d} asked a question this script does not answer "
                                 f"(slot {(clar or {}).get('slot')!r}): {q}")  # fmt: skip
            log(f"  R-{run_id:04d} asked {(clar or {}).get('question')!r}; answering {answer!r}.")
            run_id = self._ask_once(spec.source_text, answer)
        raise BuildError(f"the question was still not answered after {MAX_CLARIFY_ROUNDS} clarifications")

    def explanation_state(self, run_id: int) -> tuple[str | None, str | None]:
        from backend.store import repo

        con = self.con()
        try:
            run = repo.get_run(con, run_id)
            srow = repo.latest_solution_for_spec(con, run.spec_id) if run and run.spec_id else None
        finally:
            con.close()
        if srow is None:  # no stored solution (a re-solve that did not solve): nothing to explain
            return None, None
        return srow.payload.get("explanation_check"), srow.payload.get("explanation_issue")

    def explain(self, run_id: int) -> str:
        """POST /explain/{id} as the Ask page does on load, wait until the stored check is terminal, and retry once
        through /explain/{id}/retry when it failed or was unavailable. Returns the final check."""
        from backend.agent.orchestrator import CLAIM_STALE_S

        def wait() -> str | None:
            deadline = time.monotonic() + CLAIM_STALE_S + 30
            while True:
                check, _ = self.explanation_state(run_id)
                if check in TERMINAL_EXPLAIN or time.monotonic() > deadline:
                    return check
                if check == "pending":
                    self.post(f"/explain/{run_id}", what=f"Explaining R-{run_id:04d}")
                time.sleep(2.0)

        self.post(f"/explain/{run_id}", what=f"Explaining R-{run_id:04d}")
        check = wait()
        if check in ("failed", "unavailable"):
            log(f"  Explanation for R-{run_id:04d} {check}; retrying once.")
            self.post(f"/explain/{run_id}/retry", what=f"Retrying the explanation of R-{run_id:04d}")
            self.post(f"/explain/{run_id}", what=f"Explaining R-{run_id:04d}")
            check = wait()
        _, issue = self.explanation_state(run_id)
        log(f"  Explanation for R-{run_id:04d}: {check}" + (f" ({issue})" if issue and check != "passed" else "") + ".")
        if check not in TERMINAL_EXPLAIN:
            raise BuildError(f"the explanation of R-{run_id:04d} did not finish (state {check!r})")
        return check

    # --- Queue

    def proposal_for(self, run_id: int) -> tuple[int | None, int]:
        from backend.agent import memory
        from backend.api import context as cx
        from backend.store import repo

        con = self.con()
        try:
            pid = cx.ask_proposal_id(con, run_id)
            p = repo.get_proposal(con, pid) if pid is not None else None
        finally:
            con.close()
        return pid, len(memory._payload_players(p.payload)) if p else 0

    def approve_and_send(self, pid: int, outbox: Path) -> Path:
        from backend.store import repo

        self.post(f"/proposals/{pid}/approve", {"note": APPROVE_NOTE}, f"Approving P-{pid:04d}")
        self.post(f"/proposals/{pid}/send", {}, f"Sending P-{pid:04d}")
        con = self.con()
        try:
            status = repo.get_proposal(con, pid).status
        finally:
            con.close()
        path = outbox / f"{pid}.md"
        if status != "sent" or not path.exists():
            raise BuildError(f"P-{pid:04d} is {status} and {path} {'exists' if path.exists() else 'is missing'}")
        log(f"Approved and sent P-{pid:04d}: {path}")
        return path

    def reject(self, pid: int, reason: str) -> list[str]:
        from backend.store import repo

        self.post(f"/proposals/{pid}/reject", {"reason": reason}, f"Rejecting P-{pid:04d}")
        con = self.con()
        try:
            status = repo.get_proposal(con, pid).status
            made = [r.value.get("name") for r in repo.list_preferences(con, "exclude_player")
                    if isinstance(r.value, dict) and r.value.get("proposal_id") == pid]  # fmt: skip
        finally:
            con.close()
        if status != "rejected":
            raise BuildError(f"P-{pid:04d} is {status} after the rejection")
        if not made:
            raise BuildError(f"P-{pid:04d} was rejected but memory recorded no excluded player")
        log(f"Rejected P-{pid:04d} ({reason!r}); memory now excludes {', '.join(str(n) for n in made)}.")
        return made

    def watch(self, run_id: int) -> int:
        from backend.store import repo

        con = self.con()
        try:
            before = {w.id for w in repo.list_watches(con)}
        finally:
            con.close()
        self.post("/watches", {"run_id": str(run_id)}, f"Watching R-{run_id:04d}")
        con = self.con()
        try:
            new = [w.id for w in repo.list_watches(con) if w.id not in before]
        finally:
            con.close()
        if not new:
            raise BuildError(f"no watch was created for R-{run_id:04d}")
        log(f"Watching R-{run_id:04d} as W-{new[0]:04d}.")
        return new[0]

    # --- the watch replay

    def advance(self, days: int, watch_id: int) -> tuple[list[int], list[int]]:
        """POST /clock with advance_days as the "+30 d" control does, and require a proposal for `watch_id`.
        Returns (the proposal ids the replay filed, the re-solve runs it made)."""
        import json

        from backend.store import repo

        con = self.con()
        try:
            last_run = max((r.id for r in repo.list_runs(con)), default=0)
        finally:
            con.close()
        resp = self.post("/clock", {"advance_days": str(days)}, f"Advancing the clock {days} days")
        try:  # the replay's own result, as proactive.js reads it: {"tda:noticed": {count, proposal_ids, from, to}}
            noticed = json.loads(resp.headers.get("HX-Trigger") or "{}").get("tda:noticed") or {}
        except ValueError:
            noticed = {}
        pids = [int(p) for p in noticed.get("proposal_ids") or []]
        con = self.con()
        try:
            props = [repo.get_proposal(con, pid) for pid in pids]
            mine = [p.id for p in props if p is not None and isinstance(p.payload, dict) and p.payload.get("watch_id") == watch_id]
            runs = sorted(r.id for r in repo.list_runs(con) if r.id > last_run)
        finally:
            con.close()
        if not mine:
            raise BuildError(f"the +{days} d replay filed no proposal for W-{watch_id:04d} (it filed {pids or 'none'}); "
                             "the demo needs the watched pick to change")  # fmt: skip
        log(f"Advanced {days} days: the replay filed {', '.join(f'P-{p:04d}' for p in pids)} "
            f"(W-{watch_id:04d}: {', '.join(f'P-{p:04d}' for p in mine)}), re-solve runs "
            f"{', '.join(f'R-{x:04d}' for x in runs) or 'none'}.")  # fmt: skip
        return pids, runs


def check_weights(con: sqlite3.Connection) -> int:
    """Every stored Spec must carry the current default weights. Returns the number checked."""
    from backend.agent.spec import Weights
    from backend.store import repo

    want = Weights()
    n = 0
    for (sid,) in con.execute("select id from specs order by id").fetchall():
        spec = repo.get_spec(con, sid)
        if spec is None:
            continue
        n += 1
        if (spec.weights.lam, spec.weights.kappa) != (want.lam, want.kappa):
            raise BuildError(f"spec {sid} has lam {spec.weights.lam}, kappa {spec.weights.kappa}; "
                             f"expected lam {want.lam}, kappa {want.kappa}")  # fmt: skip
    return n


def build(out: Path, outbox: Path, *, parse: Callable | None = None, explain: Callable | None = None) -> dict:
    """Drive the app against `out` and return the summary. TDA_STATE_DB and TDA_OUTBOX_DIR must already be set
    (main does it before any backend import). `parse`/`explain` default to the live LLM calls."""
    from fastapi.testclient import TestClient

    from backend.api import progress
    from backend.api.app import create_app
    from backend.config import settings
    from backend.store import db as store_db
    from backend.store import repo
    from backend.tools import registry

    # Every path the app opens without an explicit db must be --out, never state/app.db.
    for where, p in (("backend.store.db", store_db.state_db_path()), ("backend.tools.registry", registry.state_db_path())):
        if not same_file(p, out):
            raise BuildError(f"{where} would open {p}, not {out}; TDA_STATE_DB was not applied")
    if same_file(out, settings.state_db):
        raise BuildError(f"refusing to write to {settings.state_db}")
    if not same_file(settings.outbox_dir, outbox):
        raise BuildError(f"settings.outbox_dir is {settings.outbox_dir}, not {outbox}; TDA_OUTBOX_DIR was not applied")

    app = create_app(out, parse=parse, explain=explain, outbox_dir=outbox, warm=False, scheduler=False)
    progress.jobs_for(app).mode = "inline"  # the job runs inside POST /ask; the first poll gets the result
    # A server error comes back as HTTP 500 (as a browser would see it), and _ok stops with its step's name.
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}, raise_server_exceptions=False) as client:
        demo = Demo(client, out)
        demo.set_clock(AS_OF)
        demo.set_profile(CLUB_ID, CLUB_LEAGUE, PROFILE_BUDGET_M, PROFILE_NON_EU, AS_OF)

        runs = {
            "left_back": demo.ask(LEFT_BACK, {"league": LEAGUE_ANSWER}),
            "squad_fill": demo.ask(SQUAD_FILL),
            "saka": demo.ask(SAKA),
        }
        con = demo.con()
        try:
            saka_spec = repo.get_spec(con, repo.get_run(con, runs["saka"]).spec_id)
            squad_spec = repo.get_spec(con, repo.get_run(con, runs["squad_fill"]).spec_id)
        finally:
            con.close()
        if squad_spec.problem_type != "squad_fill":
            log(f"  Warning: the squad question parsed as {squad_spec.problem_type}, not squad_fill.")
        budget_line = [a for a in saka_spec.applied_from_memory if a.startswith("Budget")]
        if saka_spec.constraints.budget_eur != int(float(PROFILE_BUDGET_M) * 1_000_000) or not budget_line:
            log(f"  Warning: the Saka ask did not take the profile budget (budget_eur {saka_spec.constraints.budget_eur}, "
                f"memory lines {saka_spec.applied_from_memory}).")  # fmt: skip
        else:
            log(f"  Saka ask: {budget_line[0]}")

        checks = {label: demo.explain(rid) for label, rid in runs.items()}

        cands = []
        for label, rid in runs.items():
            pid, n = demo.proposal_for(rid)
            cands.append({"label": label, "run_id": rid, "proposal_id": pid, "n_players": n})
            log(f"  {label}: run R-{rid:04d}, proposal {'P-%04d' % pid if pid else 'none'} naming {n} player(s).")
        to_reject, to_approve = pick_decisions(cands)
        if to_approve is None or to_reject is None:
            raise BuildError(f"the asks filed too few shortlists to approve one and reject a single-pick one: {cands}")
        demo.approve_and_send(to_approve["proposal_id"], outbox)
        demo.reject(to_reject["proposal_id"], REJECT_REASON)
        kept = [c for c in cands if c is not to_reject]
        watched = next((c for c in kept if c["label"] == "left_back"), kept[0])
        demo.watch(watched["run_id"])

        # The watch replay: the striker's pick changes at +REPLAY_DAYS, so Approvals holds a replayed proposal.
        runs["striker"] = demo.ask(STRIKER)
        checks["striker"] = demo.explain(runs["striker"])
        striker_watch = demo.watch(runs["striker"])
        _, resolved = demo.advance(REPLAY_DAYS, striker_watch)
        for rid in resolved:  # a changed re-solve stores its explanation as pending; write it now, not on a visit
            check, _ = demo.explanation_state(rid)
            if check == "pending":
                checks[f"resolve R-{rid:04d}"] = demo.explain(rid)
        demo.set_clock(AS_OF)

        # The pages the video records must render from this database, at the clock the demo keeps.
        shown = [*runs.values(), *resolved]
        pages = ["/queue", "/backtest", "/replay", "/runs", *(f"/?run_id={rid}" for rid in shown),
                 *(f"/runs?run_id={rid}" for rid in shown)]  # fmt: skip
        for url in pages:
            _ok(client.get(url), f"Rendering {url}")
        log(f"Rendered {len(pages)} pages: {', '.join(pages)}.")

    from backend.store.db import connect

    con = connect(out)
    try:
        n_specs = check_weights(con)
        con.execute("pragma wal_checkpoint(truncate)")
    finally:
        con.close()
    con = sqlite3.connect(out)
    try:
        s = summary(con)
    finally:
        con.close()
    s["explanations"] = checks
    s["specs_checked"] = n_specs
    return s


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Build a fresh demo state database through the real panel routes.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"state database to create (default {DEFAULT_OUT.relative_to(ROOT)})")
    ap.add_argument("--outbox", type=Path, default=DEFAULT_OUTBOX,
                    help=f"scratch outbox folder under state/ (default {DEFAULT_OUTBOX.relative_to(ROOT)})")  # fmt: skip
    ap.add_argument("--force", action="store_true", help="replace --out (and its -wal, -shm) and clear the outbox's .md files")
    ap.add_argument("--seed", type=Path, default=DEFAULT_SEED,
                    help=f"tracked seed to write after the build (default {DEFAULT_SEED.relative_to(ROOT)}), served by tda serve --demo")  # fmt: skip
    ap.add_argument("--no-seed", action="store_true", help="build --out only; leave the tracked seed as it is")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        print("ANTHROPIC_API_KEY is not set. Export it in this shell first (the script reads the environment only and "
              "never loads .env), then run again. Nothing was written.", file=sys.stderr)  # fmt: skip
        return 2
    if problems := env_problems(os.environ):
        print("Not built: " + "; ".join(problems) + ". Nothing was written.", file=sys.stderr)
        return 2
    out = args.out if args.out.is_absolute() else ROOT / args.out
    outbox = args.outbox if args.outbox.is_absolute() else ROOT / args.outbox
    try:
        stale = check_out_path(out, force=args.force)
        outbox = check_outbox(outbox)
    except BuildError as exc:
        print(f"Not built: {exc}", file=sys.stderr)
        return 2
    out = out.resolve()
    old_md = sorted(outbox.glob("*.md")) if outbox.exists() else []
    if old_md and not args.force:
        print(f"Not built: {outbox} already holds {len(old_md)} outbox file(s) from an earlier build. Pass --force to "
              "clear them, or choose another --outbox.", file=sys.stderr)  # fmt: skip
        return 2
    for p in stale + old_md:
        p.unlink()
    outbox.mkdir(parents=True, exist_ok=True)

    # Before any backend import: backend.config reads TDA_OUTBOX_DIR once at import, the store reads TDA_STATE_DB.
    os.environ["TDA_STATE_DB"] = str(out)
    os.environ["TDA_OUTBOX_DIR"] = str(outbox)
    os.environ["TDA_NO_SCHEDULER"] = "1"
    os.environ["TDA_NO_WARM"] = "1"
    if "backend.config" in sys.modules:
        print("Not built: backend was imported before the state path was set.", file=sys.stderr)
        return 2

    log(f"Building {out} (outbox {outbox}).")
    t0 = time.monotonic()
    try:
        s = build(out, outbox)
    except BuildError as exc:
        print(f"Stopped: {exc}\nThe partial database is at {out}; rerun with --force to start again.", file=sys.stderr)
        return 1
    log("")
    log(format_summary(s))
    log(f"Explanations: {', '.join(f'{k} {v}' for k, v in s['explanations'].items())}")
    log(f"Weights checked on {s['specs_checked']} stored Specs: lam 0.5, kappa 0.0.")
    if not args.no_seed:
        seed = args.seed if args.seed.is_absolute() else ROOT / args.seed
        try:
            size = export_seed(out, seed)
        except BuildError as exc:
            print(f"Stopped: {exc}", file=sys.stderr)
            return 1
        log(f"Seed {seed.relative_to(ROOT) if ROOT in seed.parents else seed}: {size:,} bytes, checked.")
    log(f"Done in {time.monotonic() - t0:.0f} s. Serve it with: TDA_STATE_DB={out} uv run tda serve, "
        "or the seed with: uv run tda serve --demo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
