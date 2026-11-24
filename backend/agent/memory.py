"""Memory: rejected players and stated preferences become default constraints in later Specs.

Preferences live in the `preferences` table (`backend/store/repo.py`). Kinds and `value_json` shapes:
- `exclude_player`: {"player_id": int, "name": str, "reason": str | None, "proposal_id": int | None}.
  Written by `record_rejection` (a rejected proposal) or `add_preference("exclude_player", id)`.
- `age_max`: int. A stated cap such as "no one over 28".
- `club_profile`: {"league_id": "ES1", "league_name": "laliga"}, written through
  `repo.set_club_profile`. `add_preference("club_league", "ES1")` is the public way in: it looks the
  league name up in the snapshot's `competitions` table. The orchestrator reads it with
  `repo.club_profile_line` and passes the line to the parser.

`apply(spec)` adds the active preferences to the Spec's constraints and appends one line per applied
preference to `applied_from_memory`, so the UI can show and remove them. A constraint the ask itself
states wins over memory: memory tightens an age cap, never loosens it, and fills a target league only
when the ask names none. `apply` is idempotent.

The orchestrator calls the parser it is given and nothing else, so memory reaches a run through
`parser(base)`: a parse function that applies memory to the parsed Spec. Pass it as
`run_request(..., parse=memory.parser(llm.parse_request, db=con), db=con)`.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date
from typing import Any, Callable, Iterator

from backend.agent.cost import Usage
from backend.agent.spec import Spec
from backend.store import repo
from backend.store.db import connect

EXCLUDE_PLAYER = "exclude_player"
AGE_MAX = "age_max"
CLUB_LEAGUE = "club_league"  # input kind; stored as repo.CLUB_PROFILE
KINDS = (EXCLUDE_PLAYER, AGE_MAX, CLUB_LEAGUE)

ParseFn = Callable[[str, date, list[str]], tuple[Spec, Usage | None]]


@contextmanager
def _conn(db: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
    if db is not None:
        yield db
        return
    con = connect()
    try:
        yield con
    finally:
        con.close()


def _duck_one(sql: str, params: list[Any]) -> tuple | None:
    from backend.tools import registry  # late import: registry pulls in the model stack

    cur = registry.duck()
    try:
        return cur.execute(sql, params).fetchone()
    finally:
        cur.close()


def player_name(player_id: int) -> str | None:
    row = _duck_one("select name from players where player_id = ?", [int(player_id)])
    return None if row is None else str(row[0])


def league_name(league_id: str) -> str | None:
    row = _duck_one("select name from competitions where competition_id = ?", [league_id])
    return None if row is None else str(row[0])


# ---------------------------------------------------------------- writing preferences


def add_preference(kind: str, value: Any, *, db: sqlite3.Connection | None = None) -> int:
    """Store one active preference and return its id. Raises ValueError for an unknown kind or value."""
    with _conn(db) as con:
        if kind == CLUB_LEAGUE:
            league_id = str(value).strip().upper()
            name = league_name(league_id)
            if name is None:
                raise ValueError(f"unknown league id {league_id!r} (not in the competitions table)")
            return repo.set_club_profile(con, league_id, name)
        if kind == AGE_MAX:
            cap = int(value)
            if not 15 <= cap <= 45:
                raise ValueError(f"an age cap of {cap} is outside 15 to 45")
            return repo.add_preference(con, AGE_MAX, cap)
        if kind == EXCLUDE_PLAYER:
            v = value if isinstance(value, dict) else {"player_id": value}
            pid = int(v["player_id"])
            name = v.get("name") or player_name(pid)
            if name is None:
                raise ValueError(f"unknown player id {pid}")
            for p in repo.list_preferences(con, EXCLUDE_PLAYER):
                if p.value["player_id"] == pid:
                    return p.id  # already excluded; keep the first reason
            return repo.add_preference(con, EXCLUDE_PLAYER, {
                "player_id": pid, "name": name, "reason": v.get("reason"), "proposal_id": v.get("proposal_id"),
            })  # fmt: skip
        raise ValueError(f"unknown preference kind {kind!r}; known: {', '.join(KINDS)}")


def _payload_players(payload: Any) -> list[tuple[int, str | None]]:
    """Player ids (with names when given) named by a proposal payload: player_id, player_ids or picks."""
    if not isinstance(payload, dict):
        return []
    out: list[tuple[int, str | None]] = []
    if payload.get("player_id") is not None:
        out.append((int(payload["player_id"]), payload.get("player_name")))
    for pid in payload.get("player_ids") or []:
        out.append((int(pid), None))
    for p in payload.get("picks") or []:
        if isinstance(p, dict) and p.get("player_id") is not None:
            out.append((int(p["player_id"]), p.get("name")))
    seen, uniq = set(), []
    for pid, name in out:
        if pid not in seen:
            seen.add(pid)
            uniq.append((pid, name))
    return uniq


def record_rejection(proposal_id: int, reason: str | None, *, db: sqlite3.Connection | None = None) -> list[int]:
    """Remember the players of a rejected proposal as exclusions. Returns the preference ids.

    A proposal that names no player (for example an infeasibility alert) leaves no preference; the
    reason is still kept in `decisions`.
    """
    with _conn(db) as con:
        p = repo.get_proposal(con, proposal_id)
        if p is None:
            raise KeyError(f"no proposal {proposal_id}")
        ids = []
        for pid, name in _payload_players(p.payload):
            ids.append(add_preference(EXCLUDE_PLAYER, {
                "player_id": pid, "name": name, "reason": reason, "proposal_id": proposal_id,
            }, db=con))  # fmt: skip
        return ids


def remove_preference(preference_id: int, *, db: sqlite3.Connection | None = None) -> None:
    with _conn(db) as con:
        repo.deactivate_preference(con, preference_id)


def list_active(*, db: sqlite3.Connection | None = None) -> list[repo.PreferenceRow]:
    with _conn(db) as con:
        return repo.list_preferences(con)


def club_profile_line(*, db: sqlite3.Connection | None = None) -> str | None:
    """"Our club plays in <league name> (<id>)", the line the orchestrator passes to the parser, or None."""
    with _conn(db) as con:
        return repo.club_profile_line(con)


# ---------------------------------------------------------------- applying memory


def _exclusion_line(v: dict) -> str:
    src = f"rejected in proposal P-{v['proposal_id']}" if v.get("proposal_id") else "excluded by a stated preference"
    why = f": \"{v['reason']}\"" if v.get("reason") else ""
    return f"Excluded {v['name']} (player {v['player_id']}), {src}{why}."


def apply(spec: Spec, *, db: sqlite3.Connection | None = None) -> Spec:
    """Return a copy of `spec` with active preferences added to its constraints. Idempotent."""
    with _conn(db) as con:
        prefs = repo.list_preferences(con)
    out = spec.model_copy(deep=True)
    c = out.constraints
    lines = list(out.applied_from_memory)

    def note(line: str) -> None:
        if line not in lines:
            lines.append(line)

    for p in prefs:
        if p.kind == EXCLUDE_PLAYER:
            pid = int(p.value["player_id"])
            if pid not in c.exclude_player_ids:
                c.exclude_player_ids.append(pid)
                note(_exclusion_line(p.value))
    caps = [int(p.value) for p in prefs if p.kind == AGE_MAX]
    if caps:
        cap = min(caps)
        if c.age_max is None or c.age_max > cap:
            c.age_max = cap
            note(f"Maximum age {cap} from a stated preference.")
    profiles = [p for p in prefs if p.kind == repo.CLUB_PROFILE]
    if profiles and c.target_league is None:
        v = profiles[-1].value
        c.target_league = v["league_id"]
        note(f"Target league {v['league_id']} ({v.get('league_name') or v['league_id']}) from the club profile.")
    out.applied_from_memory = lines
    return out


def parser(base: ParseFn | None = None, *, db: sqlite3.Connection | None = None) -> ParseFn:
    """A parse function for `run_request` that applies memory to whatever `base` parses.

    `base` defaults to the live `llm.parse_request`. With `db=None` each call opens the default store.
    """

    def parse(text: str, as_of: date, mem: list[str]) -> tuple[Spec, Usage | None]:
        nonlocal base
        if base is None:
            from backend.agent import llm

            base = llm.parse_request
        spec, usage = base(text, as_of, mem)
        return apply(spec, db=db), usage

    return parse
