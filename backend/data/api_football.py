"""API-Football (api-sports.io, v3) for the player profile: display only, never a model input, never a Spec field.

Connection. The key is read from the process environment (`API_FOOTBALL_KEY`) on each call; the app never loads a
.env file. With no key, `player_record` returns status "not_connected" without touching the network, and the profile
says so. The key travels in the `x-apisports-key` request header only: it is never in a URL, a cache file, a log
line, an error sentence or a page.

Cache. Every answer is written to `CACHE_DIR` (default `state/api_football/`, git-ignored) as JSON named by the
endpoint and a hash of its parameters, with the date it was fetched. A cached answer younger than `CACHE_TTL_DAYS`
is reused. A failed request (HTTP error, timeout, refusal such as a spent quota) is written beside it as
`<name>.error.json` and repeated for `ERROR_TTL_MINUTES` without a new request, so a slow or refusing API costs one
wait and one request per 10 minutes, not one per page view; it never replaces a good answer. Tests point
`cache_dir` at a temporary folder and replace `_http_get`, so no test reaches the network.

`_fetch` returns present-day payloads with no as-of filter, so it is private: `player_record` is the only reader and
filters every item to the clock.

As-of. API-Football serves present-day data. `player_record` keeps only items that carry a parseable date strictly
before `as_of`: transfers by their date, sidelined spells by their start (a spell still open on `as_of`, or ending
on or after it, is shown as open and its end is hidden). Undated fields (present team, age, season totals) are
never shown, at any clock. An item whose date cannot be read is dropped, since it cannot be placed in time.

Matching. API-Football has its own player ids. `player_record` searches profiles by surname (`/players/profiles`,
first page only) and accepts the single profile whose birth date equals the Transfermarkt birth date; none or more
than one is "no_match", said in a sentence. The shapes read are API-Football v3's documented ones:
`response[].player.{id, name, birth.date}`, `response[].transfers[].{date, type, teams.in.name, teams.out.name}`
and `response[].{type, start, end}` for sidelined spells. Any other shape reads as no items, never an exception
on the page.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.config import settings
from backend.data.citation import Citation

log = logging.getLogger(__name__)

ENV_KEY = "API_FOOTBALL_KEY"
BASE_URL = "https://v3.football.api-sports.io"
DOCS_URL = "https://www.api-football.com/documentation-v3"
LICENCE = "API-Football (api-sports.io) under the key holder's subscription terms; shown for display only"
CACHE_DIR: Path = settings.state_dir / "api_football"
CACHE_TTL_DAYS = 7
TIMEOUT_S = 5.0
ERROR_TTL_MINUTES = 10
MAX_ITEMS = 6  # latest transfers and sidelined spells shown

NOT_CONNECTED, OK, NO_MATCH, ERROR = "not_connected", "ok", "no_match", "error"


class ApiFootballError(Exception):
    """A request that did not give a usable answer. The message is a short sentence with no key in it."""


def api_key() -> str | None:
    v = os.environ.get(ENV_KEY, "").strip()
    return v or None


def connected() -> bool:
    return api_key() is not None


def _http_get(url: str, params: dict[str, Any], key: str) -> Any:
    """The one network call. Tests replace it."""
    r = httpx.get(url, params=params, headers={"x-apisports-key": key}, timeout=TIMEOUT_S)
    r.raise_for_status()
    return r.json()


def _cache_path(cache_dir: Path, endpoint: str, params: dict[str, Any]) -> Path:
    digest = hashlib.sha256(json.dumps([endpoint, sorted(params.items())], default=str).encode()).hexdigest()[:16]
    return cache_dir / f"{endpoint.strip('/').replace('/', '_')}-{digest}.json"


def _api_errors(payload: Any) -> str | None:
    """API-Football answers 200 with a non-empty `errors` list or object when it refuses (bad key, quota)."""
    errs = payload.get("errors") if isinstance(payload, dict) else None
    if not errs:
        return None
    first = next(iter(errs.values()), "") if isinstance(errs, dict) else errs[0]
    return str(first)[:160] or "an error with no message"


def _fetch(endpoint: str, params: dict[str, Any], *, cache_dir: Path | None = None, today: date | None = None,
           now: datetime | None = None) -> tuple[Any, date]:  # fmt: skip
    """(payload, fetched_on) for GET `endpoint` with `params`, from the cache when fresh. Raises ApiFootballError,
    also for a failure cached in the last ERROR_TTL_MINUTES. Present-day data: callers filter to their clock."""
    folder = Path(cache_dir or CACHE_DIR)
    stamp = now or datetime.now(timezone.utc)
    path = _cache_path(folder, endpoint, params)
    err_path = path.with_suffix(".error.json")
    if err_path.exists():
        try:
            hit = json.loads(err_path.read_text())
            if stamp - datetime.fromisoformat(hit["failed_at"]) < timedelta(minutes=ERROR_TTL_MINUTES):
                raise ApiFootballError(str(hit["error"]))
        except (ValueError, KeyError, TypeError):
            log.warning("ignoring an unreadable API-Football error file %s", err_path.name)
    day = today or date.today()
    if path.exists():
        try:
            hit = json.loads(path.read_text())
            fetched = date.fromisoformat(hit["fetched_on"])
            if day - fetched < timedelta(days=CACHE_TTL_DAYS):
                return hit["payload"], fetched
        except (ValueError, KeyError, TypeError):
            log.warning("ignoring an unreadable API-Football cache file %s", path.name)
    key = api_key()
    if key is None:
        raise ApiFootballError("not connected: API_FOOTBALL_KEY is not set")
    msg = None
    try:
        payload = _http_get(f"{BASE_URL}{endpoint}", params, key)
    except httpx.HTTPStatusError as exc:
        msg = f"API-Football answered HTTP {exc.response.status_code}"
    except (httpx.HTTPError, ValueError) as exc:
        msg = f"the request to API-Football failed ({type(exc).__name__})"
    else:
        err = _api_errors(payload)
        if err:
            msg = f"API-Football refused the request: {err}"
    folder.mkdir(parents=True, exist_ok=True)
    if msg is not None:  # remembered for ERROR_TTL_MINUTES; the message never holds the key
        err_path.write_text(json.dumps({"endpoint": endpoint, "params": params, "error": msg,
                                        "failed_at": stamp.isoformat(timespec="seconds")}))  # fmt: skip
        raise ApiFootballError(msg)
    err_path.unlink(missing_ok=True)
    path.write_text(json.dumps({"endpoint": endpoint, "params": params, "fetched_on": day.isoformat(),
                                "fetched_at": stamp.isoformat(timespec="seconds"),
                                "payload": payload}))  # fmt: skip
    return payload, day


# ---------------------------------------------------------------- parsing (defensive: any shape, no exception)


def _day(v: Any) -> date | None:
    if not isinstance(v, str) or len(v) < 10:
        return None
    try:
        return date.fromisoformat(v[:10])
    except ValueError:
        return None


def _rows(payload: Any) -> list:
    r = payload.get("response") if isinstance(payload, dict) else None
    return r if isinstance(r, list) else []


def _get(d: Any, *path: str) -> Any:
    for p in path:
        d = d.get(p) if isinstance(d, dict) else None
    return d


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def search_term(name: str) -> str | None:
    """The surname to search on: the last token of 3 or more letters, accents folded. None when there is none."""
    toks = [t for t in re.split(r"[^A-Za-z]+", _fold(name or "")) if len(t) >= 3]
    return toks[-1] if toks else None


def match_profile(payload: Any, birth: date) -> tuple[int | None, str | None, int]:
    """(api id, api name, profiles with that birth date). The id is set only when exactly one profile matches."""
    hits = {}
    for row in _rows(payload):
        pid, born = _get(row, "player", "id"), _day(_get(row, "player", "birth", "date"))
        if isinstance(pid, int) and born == birth:
            hits[pid] = _get(row, "player", "name")
    if len(hits) == 1:
        (pid, nm), = hits.items()
        return pid, nm if isinstance(nm, str) else None, 1
    return None, None, len(hits)


def transfers_before(payload: Any, as_of: date) -> list[dict]:
    """Transfers dated strictly before as_of, latest first: {date, from, to, type}."""
    out = []
    for row in _rows(payload):
        for t in _get(row, "transfers") or []:
            d = _day(_get(t, "date"))
            if d is None or d >= as_of:
                continue
            out.append({"date": d, "from": _get(t, "teams", "out", "name"), "to": _get(t, "teams", "in", "name"),
                        "type": _get(t, "type") if isinstance(_get(t, "type"), str) else None})  # fmt: skip
    out.sort(key=lambda r: r["date"], reverse=True)
    return out[:MAX_ITEMS]


def sidelined_before(payload: Any, as_of: date) -> list[dict]:
    """Sidelined spells starting strictly before as_of, latest first: {type, start, end, open}. A spell with no end,
    or one ending on or after as_of, is open on as_of and its end is not shown."""
    out = []
    for row in _rows(payload):
        start = _day(_get(row, "start"))
        if start is None or start >= as_of:
            continue
        end = _day(_get(row, "end"))
        still = end is None or end >= as_of
        kind = _get(row, "type")
        out.append({"type": kind if isinstance(kind, str) else None, "start": start,
                    "end": None if still else end, "open": still})  # fmt: skip
    out.sort(key=lambda r: r["start"], reverse=True)
    return out[:MAX_ITEMS]


def _cite(endpoint: str, key: str, as_of: date, fetched: date) -> Citation:
    return Citation(table="api_football", key=f"GET {endpoint}?{key}", as_of=as_of,
                    data_version=f"API-Football, fetched {fetched.isoformat()}", url=DOCS_URL, licence=LICENCE)  # fmt: skip


def player_record(name: str | None, birth: date | None, as_of: date, *, cache_dir: Path | None = None) -> dict:
    """The profile's API-Football block. Keys: status (not_connected, ok, no_match, error), message, api_id, api_name,
    transfers, sidelined, citations. Never raises."""
    out: dict = {"status": NOT_CONNECTED, "message": None, "api_id": None, "api_name": None, "transfers": [],
                 "sidelined": [], "citations": []}  # fmt: skip
    if not connected():
        return out
    term = search_term(name or "")
    if term is None or birth is None:
        out.update(status=NO_MATCH, message="There is no surname or birth date to search API-Football with.")
        return out
    try:
        prof, fetched = _fetch("/players/profiles", {"search": term}, cache_dir=cache_dir)
        api_id, api_name, n = match_profile(prof, birth)
        cites = [_cite("/players/profiles", f"search={term}; birth date {birth.isoformat()}", as_of, fetched)]
        if api_id is None:
            why = "no profile has" if n == 0 else f"{n} profiles have"
            out.update(status=NO_MATCH, citations=cites,
                       message=f"Searched API-Football for \"{term}\": {why} the birth date {birth.isoformat()}, so "
                               "nothing is shown.")  # fmt: skip
            return out
        tr, f_tr = _fetch("/transfers", {"player": api_id}, cache_dir=cache_dir)
        sd, f_sd = _fetch("/sidelined", {"player": api_id}, cache_dir=cache_dir)
    except ApiFootballError as exc:
        out.update(status=ERROR, message=f"{exc}. The rest of the page does not use it.")
        return out
    d = as_of.isoformat()
    cites += [_cite("/transfers", f"player={api_id}; date<{d}", as_of, f_tr),
              _cite("/sidelined", f"player={api_id}; start<{d}; open spells clipped at {d}", as_of, f_sd)]  # fmt: skip
    out.update(status=OK, api_id=api_id, api_name=api_name, transfers=transfers_before(tr, as_of),
               sidelined=sidelined_before(sd, as_of), citations=cites)  # fmt: skip
    return out
