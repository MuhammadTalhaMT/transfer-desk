"""Memory: rejected players and stated preferences become default constraints in later Specs.

Preferences live in the `preferences` table (`backend/store/repo.py`). Kinds and `value_json` shapes:
- `exclude_player`: {"player_id": int, "name": str, "reason": str | None, "proposal_id": int | None}.
  Written by `record_rejection` (a rejected proposal) or `add_preference("exclude_player", id)`.
- `age_max`: int. A stated cap such as "no one over 28".
- `club_profile`: {"league_id": "ES1", "league_name": "LaLiga"}, written through
  `repo.set_club_profile`. `add_preference("club_league", "ES1")` is the public way in: it checks the
  id against the snapshot's `competitions` table and stores the display name (`LEAGUE_NAMES`, else
  the table's slug in title case). The orchestrator reads it with `repo.club_profile_line` and passes
  the line to the parser.
  With the club itself: {"league_id": "ES1", "league_name": "LaLiga", "club_id": 150, "club_name": "Real Betis
  Balompié"}, written by `add_preference("club", 150)` (or {"club_id": 150, "league_id": "ES1"}): the id is
  checked against the `clubs` table, and the league, when not given, is the competition of the club's latest
  domestic league game in the snapshot. One profile at a time: either kind replaces the active one, and
  "club_league" alone drops the club. `DEMO_CLUB_ID` (Real Betis, ES1) is the demo club; `use_demo_club`
  sets it.

`apply(spec)` adds the active preferences to the Spec's constraints and appends one line per applied
preference to `applied_from_memory`, so the UI can show and remove them. A constraint the ask itself
states wins over memory: memory tightens an age cap, never loosens it, and fills a target league only
when the ask names none. The club profile's club_id is the only source of `Constraints.club_id` (the parse
never sets it); it is filled when the Spec has none and its target league is the profile's (an ask for
another league is not about this club). `apply` is idempotent.

`run_request` applies memory between parse and validate, so every caller gets it. `parser(base)` is
kept for callers written before that; applying twice is harmless because `apply` is idempotent.

Rejections (`record_rejection`) exclude only the players the user names. With no names, a proposal
that names one player excludes that player, and a multi-pick proposal excludes none; the reason is
kept in `decisions` either way.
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
CLUB = "club"  # input kind: the club itself (club_id, name, league); stored as repo.CLUB_PROFILE
KINDS = (EXCLUDE_PLAYER, AGE_MAX, CLUB_LEAGUE, CLUB)
DEMO_CLUB_ID = 150  # Real Betis Balompié, LaLiga (ES1): the club the demo and README use, summer 2022
DEMO_CLUB_LEAGUE = "ES1"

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


# Display names for leagues whose `competitions.name` slug does not read well.
LEAGUE_NAMES = {
    "ES1": "LaLiga",
    "GB1": "Premier League",
    "L1": "Bundesliga",
    "IT1": "Serie A",
    "FR1": "Ligue 1",
    "NL1": "Eredivisie",
    "PO1": "Liga Portugal",
    "BE1": "Jupiler Pro League",
    "TR1": "Süper Lig",
    "SC1": "Scottish Premiership",
    "RU1": "Russian Premier Liga",
    "UKR1": "Ukrainian Premier Liga",
    "GR1": "Super League Greece",
    "DK1": "Superliga",
}


def league_name(league_id: str) -> str | None:
    """Display name of a league id in the snapshot, or None when the id is not in `competitions`."""
    row = _duck_one("select name from competitions where competition_id = ?", [league_id])
    if row is None:
        return None
    return LEAGUE_NAMES.get(league_id) or str(row[0]).replace("-", " ").title()


def club_name(club_id: int) -> str | None:
    row = _duck_one("select name from clubs where club_id = ?", [int(club_id)])
    return None if row is None else str(row[0])


def club_latest_league(club_id: int) -> str | None:
    """Competition of the club's latest domestic league game in the snapshot (a present-day profile setting,
    never read as a historical feature)."""
    row = _duck_one(
        "select competition_id from games where competition_type = 'domestic_league' "
        "and (home_club_id = ? or away_club_id = ?) order by date desc limit 1",
        [int(club_id), int(club_id)],
    )
    return None if row is None else str(row[0])


def _set_club(con: sqlite3.Connection, value: Any) -> int:
    v = value if isinstance(value, dict) else {"club_id": value}
    try:
        cid = int(v["club_id"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"a club profile needs a numeric club_id, not {value!r}") from None
    name = club_name(cid)
    if name is None:
        raise ValueError(f"unknown club id {cid} (not in the clubs table)")
    league_id = str(v.get("league_id") or club_latest_league(cid) or "").strip().upper()
    lname = league_name(league_id) if league_id else None
    if lname is None:
        raise ValueError(f"no league for club {cid}: give league_id (a competitions id such as ES1)")
    for p in repo.list_preferences(con, repo.CLUB_PROFILE):
        repo.deactivate_preference(con, p.id)
    return repo.add_preference(con, repo.CLUB_PROFILE, {
        "league_id": league_id, "league_name": lname, "club_id": cid, "club_name": name,
    })  # fmt: skip


def use_demo_club(*, db: sqlite3.Connection | None = None) -> int:
    """Set the club profile to the demo club, Real Betis (club 150, LaLiga)."""
    return add_preference(CLUB, {"club_id": DEMO_CLUB_ID, "league_id": DEMO_CLUB_LEAGUE}, db=db)


def club_profile(*, db: sqlite3.Connection | None = None) -> dict | None:
    """The active club profile value (league_id, league_name and, when set, club_id and club_name), or None."""
    with _conn(db) as con:
        prefs = repo.list_preferences(con, repo.CLUB_PROFILE)
    return prefs[-1].value if prefs and isinstance(prefs[-1].value, dict) else None


# ---------------------------------------------------------------- writing preferences


def add_preference(kind: str, value: Any, *, db: sqlite3.Connection | None = None) -> int:
    """Store one active preference and return its id. Raises ValueError for an unknown kind or value."""
    with _conn(db) as con:
        if kind == CLUB:
            return _set_club(con, value)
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


def players_to_exclude(payload: Any, player_ids: list[int] | None) -> list[tuple[int, str | None]]:
    """The (id, name) pairs a rejection excludes. Raises ValueError for an id the payload does not name."""
    named = _payload_players(payload)
    if player_ids is None:
        return named if len(named) == 1 else []
    by_id = dict(named)
    unknown = sorted({int(i) for i in player_ids} - set(by_id))
    if unknown:
        raise ValueError(f"the proposal does not name player(s) {unknown}")
    return [(int(i), by_id[int(i)]) for i in dict.fromkeys(int(i) for i in player_ids)]


def record_rejection(
    proposal_id: int,
    reason: str | None,
    *,
    player_ids: list[int] | None = None,
    db: sqlite3.Connection | None = None,
) -> list[int]:
    """Remember players of a rejected proposal as exclusions. Returns the preference ids.

    `player_ids` are the players the user chose to exclude; each must be named by the proposal. With
    None, a proposal naming exactly one player excludes that player and any other proposal excludes
    none. The reason itself is kept in `decisions` by the caller.
    """
    with _conn(db) as con:
        p = repo.get_proposal(con, proposal_id)
        if p is None:
            raise KeyError(f"no proposal {proposal_id}")
        chosen = players_to_exclude(p.payload, player_ids)
        ids = []
        for pid, name in chosen:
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
    if profiles and c.club_id is None:
        v = profiles[-1].value
        cid = v.get("club_id") if isinstance(v, dict) else None
        if isinstance(cid, int) and not isinstance(cid, bool) and c.target_league == v.get("league_id"):
            c.club_id = cid
            note(f"Club {v.get('club_name') or cid} (club {cid}) from the club profile.")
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
