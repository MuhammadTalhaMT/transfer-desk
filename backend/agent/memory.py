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
  A club the user types: {"league_id": "ES1", "league_name": "LaLiga", "own_club_name": "Atletico Barrio"},
  written by `add_preference("own_club", {"name": ..., "league_id": ...})`. The name is display text (1 to 60
  characters once trimmed, control characters and runs of whitespace collapsed to one space); it has no
  club_id, so the squad rule stays off. It also replaces the active profile, and so does a real club after it.
- Profile defaults, one active row per kind, each cleared by saving an empty value:
  `profile_budget` (int euros; input is millions, up to 2 decimals, 0.1 to 500), `profile_positions` (list of
  SubPosition names), `profile_non_eu` (int 0 to 10, read as Constraints.max_non_eu) and `profile_squad_places`
  (int 0 to 25, read as Constraints.squad_places_free; only with a real club, and cleared when the profile
  moves to a typed club or a league alone).

`apply(spec)` adds the active preferences to the Spec's constraints and appends one line per applied
preference to `applied_from_memory`, so the UI can show and remove them. A constraint the ask itself
states wins over memory: memory tightens an age cap, never loosens it, and fills a target league only
when the ask names none. The club profile's club_id is the only source of `Constraints.club_id` (the parse
never sets it); it is filled when the Spec has none and its target league is the profile's (an ask for
another league is not about this club). The profile defaults follow the same rule: each fills its field only
when the question left it empty and the ask is for the profile's league (or the profile names no league):
- budget when `budget_eur <= 0` and the question states no budget: no money figure in any currency and no
  free transfer / no fee wording (`names_budget`; a budget in pounds is left for the parse's own question);
- positions when the Spec has no slots, the question names no position in any words (`names_position`: "a
  sweeper-keeper" the parse could not map is still asked), and their number fits the problem: one position for
  a single signing, two or more for a squad fill (otherwise the question of which position is still asked);
- non-EU places when `max_non_eu` is None and the question does not say the cap is off ("nationality does not
  matter", "no non-EU limit": `waives_non_eu_cap`; review M1), and free squad places when `squad_places_free` is
  None, the club_id is set (a typed club never turns the squad rule on) and the question does not say squad
  places are no constraint (`waives_squad_places`). A waived default adds a line saying it was not applied.
A re-solve's own switch for the non-EU cap or the squad places (its "... set to" note in the assumptions,
backend/agent/orchestrator.py `resolve_run`, which uses the prefixes defined here) beats the profile, so "no
cap" stays off, and the source run's stale profile line for it goes even when the default was removed since.
A profile cap that fills a field also removes the parse check's "... was dropped" note for it. Each applied
default adds one line ("Budget EUR 3.00M from your club profile."). `apply` is idempotent.

`run_request` applies memory between parse and validate, so every caller gets it. `parser(base)` is
kept for callers written before that; applying twice is harmless because `apply` is idempotent.

Rejections (`record_rejection`) exclude only the players the user names. With no names, a proposal
that names one player excludes that player, and a multi-pick proposal excludes none; the reason is
kept in `decisions` either way.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterator, get_args

from backend.agent.cost import Usage
from backend.agent.spec import PositionSlot, Spec, SubPosition
from backend.store import repo
from backend.store.db import connect

EXCLUDE_PLAYER = "exclude_player"
AGE_MAX = "age_max"
CLUB_LEAGUE = "club_league"  # input kind; stored as repo.CLUB_PROFILE
CLUB = "club"  # input kind: the club itself (club_id, name, league); stored as repo.CLUB_PROFILE
OWN_CLUB = "own_club"  # input kind: a club the user types (name, league), no club_id; stored as repo.CLUB_PROFILE
KINDS = (EXCLUDE_PLAYER, AGE_MAX, CLUB_LEAGUE, CLUB, OWN_CLUB, *repo.PROFILE_DEFAULTS)
OWN_CLUB_MAX = 60
BUDGET_MIN_M, BUDGET_MAX_M = Decimal("0.1"), Decimal("500")
NON_EU_MAX = repo.MAX_NON_EU
SQUAD_PLACES_MAX = 25
PROFILE_NOTE_TAIL = " from your club profile."
# Re-solve notes (backend/agent/orchestrator.py, resolve_run): the user switched the constraint on that run.
RESOLVE_NON_EU_NOTE = "Non-EU cap set to "
RESOLVE_SQUAD_NOTE = "Squad places set to "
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
    old = [p for p in repo.list_preferences(con, repo.CLUB_PROFILE)]
    if any(not isinstance(p.value, dict) or p.value.get("club_id") != cid for p in old):
        repo.clear_preferences(con, repo.PROFILE_SQUAD_PLACES)  # free places belong to the old club (review M7)
    for p in old:
        repo.deactivate_preference(con, p.id)
    return repo.add_preference(con, repo.CLUB_PROFILE, {
        "league_id": league_id, "league_name": lname, "club_id": cid, "club_name": name,
    })  # fmt: skip


def _clean_name(value: Any) -> str:
    """A typed club name as display text: control characters become spaces, whitespace runs collapse, trimmed."""
    text = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in str(value or ""))
    return " ".join(text.split())


def _set_own_club(con: sqlite3.Connection, value: Any) -> int:
    v = value if isinstance(value, dict) else {}
    name = _clean_name(v.get("name"))
    if not name:
        raise ValueError("type your club's name")
    if len(name) > OWN_CLUB_MAX:
        raise ValueError(f"the club name is {len(name)} characters; keep it to {OWN_CLUB_MAX}")
    league_id = str(v.get("league_id") or "").strip().upper()
    lname = league_name(league_id) if league_id else None
    if lname is None:
        raise ValueError("choose the league your club plays in")
    repo.clear_preferences(con, repo.PROFILE_SQUAD_PLACES)  # offered only with a real club
    return repo.set_own_club(con, name, league_id, lname)


def _budget_eur(value: Any) -> int:
    text = str(value).strip()
    try:
        m = Decimal(text)
    except InvalidOperation:
        raise ValueError("enter the budget in millions of euros as a number, for example 3 or 2.5") from None
    if not m.is_finite() or "e" in text.lower():
        raise ValueError("enter the budget in millions of euros as a number, for example 3 or 2.5")
    if m.as_tuple().exponent < -2:
        raise ValueError("give the budget in millions with at most 2 decimals, for example 2.25")
    if not BUDGET_MIN_M <= m <= BUDGET_MAX_M:
        raise ValueError(f"a budget of {text}M is outside 0.1M to 500M")
    return int(m * 1_000_000)


def _count(value: Any, top: int, what: str) -> int:
    text = str(value).strip()
    if not text.isdigit() or not text.isascii():
        raise ValueError(f"{what} must be a whole number from 0 to {top}")
    n = int(text)
    if n > top:
        raise ValueError(f"{what} must be a whole number from 0 to {top}, not {n}")
    return n


def _positions(value: Any) -> list[str]:
    items = [value] if isinstance(value, str) else list(value or [])
    names = [str(p).strip() for p in items if str(p).strip()]
    known = get_args(SubPosition)
    unknown = [p for p in names if p not in known]
    if unknown:
        raise ValueError(f"{', '.join(unknown)} is not a position in the list")
    return [p for p in known if p in names]  # the list's own order, each once


def _empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return isinstance(value, (list, tuple)) and not [v for v in value if str(v).strip()]


def _set_default(con: sqlite3.Connection, kind: str, value: Any) -> int | None:
    """Save one profile default, or clear it when `value` is empty (returns None then)."""
    if _empty(value):
        repo.clear_preferences(con, kind)
        return None
    if kind == repo.PROFILE_BUDGET:
        stored: Any = _budget_eur(value)
    elif kind == repo.PROFILE_POSITIONS:
        stored = _positions(value)
    elif kind == repo.PROFILE_NON_EU:
        stored = _count(value, NON_EU_MAX, "Non-EU places left")
    else:
        stored = _count(value, SQUAD_PLACES_MAX, "Free squad places")
        prof = repo.list_preferences(con, repo.CLUB_PROFILE)
        if not (prof and isinstance(prof[-1].value, dict) and prof[-1].value.get("club_id") is not None):
            raise ValueError("free squad places need a club from the list, so the agent can read its squad")
    return repo.replace_preference(con, kind, stored)


def profile_defaults(*, db: sqlite3.Connection | None = None) -> dict[str, Any]:
    """The active profile defaults by kind (repo.PROFILE_DEFAULTS); a kind that is not set is left out."""
    with _conn(db) as con:
        prefs = repo.list_preferences(con)
    return {p.kind: p.value for p in prefs if p.kind in repo.PROFILE_DEFAULTS}


def use_demo_club(*, db: sqlite3.Connection | None = None) -> int:
    """Set the club profile to the demo club, Real Betis (club 150, LaLiga)."""
    return add_preference(CLUB, {"club_id": DEMO_CLUB_ID, "league_id": DEMO_CLUB_LEAGUE}, db=db)


def club_profile(*, db: sqlite3.Connection | None = None) -> dict | None:
    """The active club profile value (league_id, league_name and, when set, club_id and club_name), or None."""
    with _conn(db) as con:
        prefs = repo.list_preferences(con, repo.CLUB_PROFILE)
    return prefs[-1].value if prefs and isinstance(prefs[-1].value, dict) else None


# ---------------------------------------------------------------- writing preferences


def add_preference(kind: str, value: Any, *, db: sqlite3.Connection | None = None) -> int | None:
    """Store one active preference and return its id. Raises ValueError for an unknown kind or value, and then
    saves nothing. A profile default saved with an empty value is cleared instead (returns None)."""
    with _conn(db) as con:
        if kind == CLUB:
            return _set_club(con, value)
        if kind == OWN_CLUB:
            return _set_own_club(con, value)
        if kind in repo.PROFILE_DEFAULTS:
            return _set_default(con, kind, value)
        if kind == CLUB_LEAGUE:
            league_id = str(value).strip().upper()
            name = league_name(league_id)
            if name is None:
                raise ValueError(f"unknown league id {league_id!r} (not in the competitions table)")
            repo.clear_preferences(con, repo.PROFILE_SQUAD_PLACES)  # offered only with a real club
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
    """Deactivate one preference. Removing the club leaves no club_id, so the free squad places default (offered
    only with a club from the list) goes with it rather than reviving under a later club."""
    with _conn(db) as con:
        repo.deactivate_preference(con, preference_id)
        prof = repo.list_preferences(con, repo.CLUB_PROFILE)
        if not (prof and isinstance(prof[-1].value, dict) and prof[-1].value.get("club_id") is not None):
            repo.clear_preferences(con, repo.PROFILE_SQUAD_PLACES)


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
    _apply_defaults(out, prefs, profiles, lines, note)
    out.applied_from_memory = lines
    return out


def _names_money(text: str) -> bool:
    """True when the question states a figure that reads as money (any currency), so it named a budget.

    Reads `llm._values_in_text`, the parse check's grounding helper (llm.py is not this module's to change): it
    over-approximates on purpose, so a bare count of 10,000 or more also reads as money and the default stays
    out, the safe direction. tests/agent/test_club_profile_defaults.py pins the cases that matter here."""
    from backend.agent import llm  # late import: llm pulls in the API client

    return any(v >= 10_000 for v in llm._values_in_text(text or ""))


# A budget stated without a figure: a free transfer, free agents, no fee, nothing to spend.
_NO_FEE = re.compile(r"\b(free transfers?|on a free|free agents?|no fee|without a fee|nothing to spend|zero budget|no budget)\b",
                     re.I)  # fmt: skip

# Words that name a position, mapped or not ("a sweeper-keeper", "a number 9", "a full-back"): the question named
# one, so the profile positions stay out even when the parse could not map it to a SubPosition.
_NAMES_POSITION = re.compile(
    r"\b(goal ?keepers?|keepers?|goalies?|gk|sweepers?|liberos?|defenders?|defen[cs]e|defensive|backs?|full-?backs?|"
    r"wing-?backs?|centre-?halfs?|center-?halfs?|halves|half-?backs?|cb|lb|rb|dm|cf|midfield\w*|winger?s?|"
    r"forwards?|strikers?|attackers?|playmakers?|pivots?|anchor|no\.? ?(?:6|8|9|10)|number (?:6|8|9|10|six|eight|nine|ten)|"
    r"(?:a|an|our|new) (?:6|8|9|10))\b",
    re.I,
)


def names_position(text: str) -> bool:
    """True when the question names a position in any words, so the profile positions must not replace it."""
    if _NAMES_POSITION.search(text or ""):
        return True
    low = (text or "").lower()
    return any(p.lower() in low for p in get_args(SubPosition))


def names_budget(text: str) -> bool:
    """True when the question states a budget: a money figure in any currency, or a free transfer / no fee."""
    return _names_money(text) or bool(_NO_FEE.search(text or ""))


# The question says the non-EU cap does not apply: "nationality does not matter", "no non-EU limit", "any
# nationality", "non-EU is fine", "no restriction on non-EU players". "No non-EU places" is a cap of 0, not this.
_NO_NON_EU_CAP = re.compile(
    r"\b(?:nationality|nationalities|passports?|citizenship)\s+(?:does\s*n[o']t|do\s*n[o']t|doesn't|don't|is\s+not|isn't)\s+"
    r"(?:matter|count|apply|an\s+issue|a\s+problem)\b"
    r"|\b(?:any|whatever)\s+(?:nationality|passport)\b"
    r"|\bno\s+(?:non[\s-]?eu|foreign(?:er)?s?)\s+(?:cap|limit|restrictions?|quota)\b"
    r"|\bno\s+(?:cap|limit|restrictions?|quota)\s+on\s+(?:non[\s-]?eu|foreign)"
    r"|\bnon[\s-]?eu\s+(?:is|are)\s+(?:fine|ok|okay|not\s+an?\s+(?:issue|problem))\b"
    r"|\bnon[\s-]?eu\s+(?:status\s+)?(?:does\s*n[o']t|doesn't)\s+matter\b",
    re.IGNORECASE,
)
_NO_SQUAD_LIMIT = re.compile(
    r"\bno\s+squad\s+(?:limit|cap|restrictions?)\b|\bsquad\s+(?:places?|size|space|room)\s+(?:does\s*n[o']t|doesn't|do\s*n[o']t|don't|is\s+not|isn't)\s+"
    r"(?:matter|an\s+issue|a\s+problem)\b|\bplenty\s+of\s+(?:room|space)\s+in\s+the\s+squad\b",
    re.IGNORECASE,
)
NON_EU_WAIVED_NOTE = "Non-EU places {n} from your club profile were not applied: the question says nationality does not matter."
SQUAD_WAIVED_NOTE = "Free squad places {n} from your club profile were not applied: the question says squad places are no constraint."


def waives_non_eu_cap(text: str) -> bool:
    """True when the question says the non-EU cap does not apply (review M1), so a profile cap stays out."""
    return bool(_NO_NON_EU_CAP.search(text or ""))


def waives_squad_places(text: str) -> bool:
    """True when the question says squad places are no constraint, so a profile figure stays out."""
    return bool(_NO_SQUAD_LIMIT.search(text or ""))


def _apply_defaults(out: Spec, prefs: list, profiles: list, lines: list[str], note: Callable[[str], None]) -> None:
    """Fill the profile defaults into `out` in place (module docstring); question values always win."""
    c = out.constraints
    said = out.assumptions

    def switched(prefix: str, line_head: str) -> bool:
        """A re-solve's own switch beats the profile: its "... from your club profile." line goes, whether or not
        the default is still set (the source run's line is stale either way)."""
        if not any(a.startswith(prefix) for a in said):
            return False
        lines[:] = [ln for ln in lines if not (ln.startswith(line_head) and ln.endswith(PROFILE_NOTE_TAIL))]
        return True

    non_eu_switched = switched(RESOLVE_NON_EU_NOTE, "Non-EU places ")
    squad_switched = switched(RESOLVE_SQUAD_NOTE, "Free squad places ")
    vals = {p.kind: p.value for p in prefs if p.kind in repo.PROFILE_DEFAULTS}
    prof = profiles[-1].value if profiles and isinstance(profiles[-1].value, dict) else {}
    if prof.get("league_id") and c.target_league != prof["league_id"]:
        return  # an ask for another league is not about this club

    budget = vals.get(repo.PROFILE_BUDGET)
    if isinstance(budget, int) and budget > 0 and c.budget_eur <= 0 and not names_budget(out.source_text):
        c.budget_eur = budget
        note(f"Budget EUR {budget / 1e6:.2f}M{PROFILE_NOTE_TAIL}")
    pos = vals.get(repo.PROFILE_POSITIONS)
    if isinstance(pos, list) and pos and not c.slots and not names_position(out.source_text):
        fits = len(pos) == 1 if out.problem_type == "sign_one" else len(pos) >= 2
        if fits:
            c.slots = [PositionSlot(position=p) for p in pos]
            note(f"{'Position' if len(pos) == 1 else 'Positions'} {', '.join(pos)}{PROFILE_NOTE_TAIL}")

    from backend.agent import llm  # late import: llm pulls in the API client

    non_eu = vals.get(repo.PROFILE_NON_EU)
    if isinstance(non_eu, int) and not non_eu_switched and c.max_non_eu is None and waives_non_eu_cap(out.source_text):
        if (msg := NON_EU_WAIVED_NOTE.format(n=non_eu)) not in out.assumptions:
            out.assumptions = [*out.assumptions, msg]
    elif isinstance(non_eu, int) and not non_eu_switched and c.max_non_eu is None:
        c.max_non_eu = non_eu
        note(f"Non-EU places {non_eu}{PROFILE_NOTE_TAIL}")
        out.assumptions = [a for a in out.assumptions if a != llm.NON_EU_DROPPED_NOTE]  # the profile cap applies
    places = vals.get(repo.PROFILE_SQUAD_PLACES)
    if (isinstance(places, int) and not squad_switched and c.squad_places_free is None and c.club_id is not None
            and waives_squad_places(out.source_text)):
        if (msg := SQUAD_WAIVED_NOTE.format(n=places)) not in out.assumptions:
            out.assumptions = [*out.assumptions, msg]
    elif isinstance(places, int) and not squad_switched and c.squad_places_free is None and c.club_id is not None:
        c.squad_places_free = places
        note(f"Free squad places {places}{PROFILE_NOTE_TAIL}")
        out.assumptions = [a for a in out.assumptions if a != llm.SQUAD_DROPPED_NOTE]  # the profile rule applies


def parser(base: ParseFn | None = None, *, db: sqlite3.Connection | None = None) -> ParseFn:
    """A parse function for `run_request` that applies memory to whatever `base` parses.

    `base` defaults to the live `llm.parse_request`, or to the offline reader when no ANTHROPIC_API_KEY is set or
    TDA_PARSER=offline (`offline_parse.default_parse`, chosen at each call). With `db=None` each call opens the
    default store.
    """

    def parse(text: str, as_of: date, mem: list[str]) -> tuple[Spec, Usage | None]:
        fn = base
        if fn is None:
            from backend.agent import offline_parse

            fn = offline_parse.default_parse()
        spec, usage = fn(text, as_of, mem)
        return apply(spec, db=db), usage

    return parse
