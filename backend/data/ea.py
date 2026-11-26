"""EA FC ratings, contract and wage as of a date, joined to Transfermarkt players.

`ea_as_of(con, player_ids, as_of)` returns one row per distinct requested player, columns exactly
`EA_COLUMNS`. `ea_citations(frame, as_of, data_version)` cites each matched EA row.

As-of rule. For every EA player (`sofifa_id`) the join reads only his latest `ea_players` row with
`fifa_update_date < as_of`, strictly before. Birth date and names are taken from that row too (EA
corrects birth dates between editions for about 1,400 ids). A player missing from the latest edition
before as_of keeps his last earlier row, so `ea_update_date` can be one or more editions old; it is
returned so a caller can see how stale the row is. FIFA 15 is dated 2014-09-18, so nothing matches before
2014-09-19.

Candidates. A Transfermarkt player and an EA row are candidates when the birth dates are equal and the two
share at least one name token (`name_tokens`: lower case, accents folded, split on anything that is not a
letter, tokens of 3+ letters, name particles such as "van" and "dos" dropped). Transfermarkt names are
`name`, `first_name`, `last_name`; EA names are `long_name` and `short_name`. A pair's overlap is the
number of tokens it shares.

Match (mutual best overlap). A candidate pair (p, s) is accepted only when its overlap is strictly the
highest on both sides: higher than p's overlap with every other candidate EA id, and higher than the overlap
of every other Transfermarkt player with s. A tie at the top on either side is refused, so p is `ambiguous`
and gets NaN; a player with candidates but no accepted pair is `ambiguous` too. This resolves twins (same
birth date and surname, different first names) and an unrelated namesake who shares only a first name,
often from an older edition, while a real tie (two candidates with the same name evidence) stays NaN.

The EA side is decided against a fixed reference set, not against the ids requested, so a player's row does
not depend on who else is asked about: Transfermarkt players known on as_of (a valuation or an appearance
dated before it). A requested player outside that set is matched only to an EA id that no known player is a
candidate for, so he never takes a row from a known player. (Two such outsiders requested together could
both get the same EA id; outsiders are rare, as every pool player is known.)

Known limit: a single shared token can still give a wrong match when the right EA row has a wrong birth date.
At 2021-07-01 Germán Sánchez (Transfermarkt 95963, born 1986-12-12) matches Pedro Antonio Sánchez Moñino
(sofifa 190542) on "sanchez": EA dated Germán Sánchez Barahona 1986-10-31 until FIFA 22 and corrected it only
in FIFA 23. Single-token matches on current-edition rows have not been audited.

Cache. The reference set's matches, the EA rows and their tokens are computed once per (database file, data
pins, as_of) (`cache_key`) and kept for the last `CACHE_SIZE` dates; a call then only slices them. A
connection with no database file (an in-memory database, as the leak tests build) is never cached.

Columns:
- sofifa_id: EA's id of the matched row (not a Transfermarkt id); `ea_match`: matched, ambiguous or none.
- ea_update_date: `fifa_update_date` of the row read.
- ea_overall, ea_potential, ea_headroom (potential minus overall).
- contract_years_left: `club_contract_valid_until_year` minus the year of as_of. EA records the year only,
  as it stood on the update date: a renewal between the update and as_of is not seen, and for a loanee it
  can be the loan's end. It can be zero or negative on a stale row.
- release_clause_eur, wage_eur: as EA recorded them on the update date. Release clauses exist from FIFA 18
  on (none in FIFA 15 to 17, so NaN before 2017-09-19).
- ea_positions: EA's position list, best first, e.g. "ST, LW".
- attr_<name>: the 35 attribute ratings of `duck.EA_ATTRIBUTES`.

Source and licence: `citation.EXTERNAL_SOURCES["ea_players"]` (MIT declared on the compilation only; the
ratings are EA's and were scraped from sofifa.com). Ratings are editors' judgements, not measurements.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date

import duckdb
import numpy as np
import pandas as pd

from backend.data.citation import Citation
from backend.data.duck import EA_ATTRIBUTES
from backend.data.fetch import pins_digest

MATCHED, AMBIGUOUS, NO_MATCH = "matched", "ambiguous", "none"
ATTR_COLUMNS: list[str] = [f"attr_{a}" for a in EA_ATTRIBUTES]
EA_COLUMNS: list[str] = [
    "player_id", "sofifa_id", "ea_match", "ea_update_date", "ea_overall", "ea_potential", "ea_headroom",
    "contract_years_left", "release_clause_eur", "wage_eur", "ea_positions", *ATTR_COLUMNS,
]  # fmt: skip
MIN_TOKEN = 3
PARTICLES = frozenset({"van", "von", "der", "den", "del", "della", "dos", "das", "les", "bin", "ben", "ibn", "abu"})
_FOLD = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})


def name_tokens(*names) -> frozenset[str]:
    """Normalised tokens of the given names (None and NaN skipped)."""
    out: set[str] = set()
    for n in names:
        if not isinstance(n, str):
            continue
        s = unicodedata.normalize("NFKD", n.lower().translate(_FOLD))
        s = "".join(ch for ch in s if not unicodedata.combining(ch))
        out.update(t for t in re.split(r"[^a-z]+", s) if len(t) >= MIN_TOKEN and t not in PARTICLES)
    return frozenset(out)


_EA_SQL = """
select sofifa_id, fifa_update_date, dob, long_name, short_name, overall, potential, wage_eur,
       release_clause_eur, club_contract_valid_until_year, player_positions, {attrs}
from ea_players
where fifa_update_date < $as_of and dob is not null
qualify row_number() over (partition by sofifa_id order by fifa_update_date desc) = 1
"""

_KNOWN_SQL = """
select player_id from player_valuations where date < $as_of
union
select player_id from appearances where date < $as_of
"""

_TM_SQL = "select player_id, name, first_name, last_name, date_of_birth from players where date_of_birth is not null"

CACHE_SIZE = 16
_cache: OrderedDict[tuple[str, str, date], _Reference] = OrderedDict()
_lock = threading.Lock()


def cache_key(con: duckdb.DuckDBPyConnection, as_of: date) -> tuple[str, str, date] | None:
    """(database file, data pins digest, as_of) for a connection on a database file; None for any other."""
    row = con.execute("select path from duckdb_databases() where database_name = current_database()").fetchone()
    if not row or not row[0]:
        return None
    return (row[0], pins_digest(), as_of)


@dataclass(frozen=True)
class _Reference:
    """Everything about one as_of that does not depend on the requested ids."""

    ea: pd.DataFrame  # latest row per sofifa_id dated before as_of, indexed by sofifa_id
    ea_by_dob: dict  # dob -> list of (sofifa_id, tokens)
    known: frozenset[int]  # Transfermarkt players known on as_of
    known_status: dict[int, int | None]  # known player with candidates -> accepted sofifa_id, or None (ambiguous)
    ea_top: dict[int, int]  # sofifa_id -> highest overlap any known player has with it


def _latest_ea(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """Each EA player's latest row dated strictly before as_of."""
    df = con.execute(_EA_SQL.format(attrs=", ".join(EA_ATTRIBUTES)), {"as_of": as_of}).df()
    df["sofifa_id"] = df["sofifa_id"].astype("int64")
    df["dob"] = pd.to_datetime(df["dob"])
    return df


def _tm_tokens(tm: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame({"player_id": tm["player_id"].astype("int64"), "dob": pd.to_datetime(tm["date_of_birth"])})
    out["tokens"] = [name_tokens(a, b, c) for a, b, c in zip(tm["name"], tm["first_name"], tm["last_name"])]
    return out


def _candidates(tm: pd.DataFrame, ea_by_dob: dict) -> pd.DataFrame:
    """player_id, sofifa_id, overlap for every pair with equal birth dates and at least one shared token."""
    rows = [
        (pid, sid, len(toks & etoks))
        for pid, dob, toks in zip(tm["player_id"], tm["dob"], tm["tokens"])
        for sid, etoks in ea_by_dob.get(dob, ())
        if toks & etoks
    ]
    return pd.DataFrame(rows, columns=["player_id", "sofifa_id", "overlap"]).astype("int64")


def _strict_best(pairs: pd.DataFrame, side: str, other: str) -> pd.Series:
    """For each `side` id: the `other` id with strictly the highest overlap, or NA when the top is tied."""
    if pairs.empty:
        return pd.Series(dtype="Int64")
    top = pairs.groupby(side)["overlap"].transform("max")
    best = pairs[pairs["overlap"] == top]
    n = best.groupby(side)[other].transform("count")
    out = best[n == 1].set_index(side)[other]
    return out.reindex(pairs[side].unique()).astype("Int64")


def _reference(con: duckdb.DuckDBPyConnection, as_of: date) -> _Reference:
    ea = _latest_ea(con, as_of)
    ea_by_dob: dict = {}
    for sid, dob, ln, sn in zip(ea["sofifa_id"], ea["dob"], ea["long_name"], ea["short_name"]):
        ea_by_dob.setdefault(dob, []).append((int(sid), name_tokens(ln, sn)))
    known = frozenset(int(i) for (i,) in con.execute(_KNOWN_SQL, {"as_of": as_of}).fetchall())
    tm = con.execute(_TM_SQL).df()
    tm = _tm_tokens(tm[tm["player_id"].astype("int64").isin(known)])
    pairs = _candidates(tm, ea_by_dob)
    tm_best = _strict_best(pairs, "player_id", "sofifa_id")
    ea_best = _strict_best(pairs, "sofifa_id", "player_id")
    status: dict[int, int | None] = {}
    for pid, sid in tm_best.items():
        ok = pd.notna(sid) and pd.notna(ea_best.get(int(sid))) and int(ea_best[int(sid)]) == pid
        status[int(pid)] = int(sid) if ok else None
    ea_top = pairs.groupby("sofifa_id")["overlap"].max().astype(int).to_dict() if len(pairs) else {}
    values = ea.drop(columns=["dob", "long_name", "short_name"]).set_index("sofifa_id")
    return _Reference(values, ea_by_dob, known, status, ea_top)


def _reference_cached(con: duckdb.DuckDBPyConnection, as_of: date) -> _Reference:
    key = cache_key(con, as_of)
    if key is None:
        return _reference(con, as_of)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    ref = _reference(con, as_of)
    with _lock:
        _cache[key] = ref
        _cache.move_to_end(key)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return ref


def _matches(con: duckdb.DuckDBPyConnection, ids: list[int], ref: _Reference) -> pd.DataFrame:
    """player_id, sofifa_id (the accepted match, else NA), ea_match for each requested id."""
    status = {p: ref.known_status[p] for p in ids if p in ref.known_status}
    unknown = [p for p in ids if p not in ref.known]
    if unknown:
        tm = con.execute(_TM_SQL + " and list_contains($ids, player_id)", {"ids": unknown}).df()
        pairs = _candidates(_tm_tokens(tm), ref.ea_by_dob)
        for pid, sid in _strict_best(pairs, "player_id", "sofifa_id").items():
            # a player not known on as_of never takes an EA id that any known player is a candidate for
            ok = pd.notna(sid) and int(sid) not in ref.ea_top
            status[int(pid)] = int(sid) if ok else None
    out = pd.DataFrame({"player_id": pd.Series(ids, dtype="int64")})
    out["sofifa_id"] = pd.array([status.get(p) for p in ids], dtype="Int64")
    has = out["player_id"].isin(list(status))
    out["ea_match"] = np.where(out["sofifa_id"].notna(), MATCHED, np.where(has, AMBIGUOUS, NO_MATCH))
    return out


def ea_as_of(con: duckdb.DuckDBPyConnection, player_ids: list[int], as_of: date) -> pd.DataFrame:
    """One row per distinct requested player, columns `EA_COLUMNS`. See the module docstring."""
    ids = list(dict.fromkeys(int(i) for i in player_ids))
    ref = _reference_cached(con, as_of)
    m = _matches(con, ids, ref)
    df = m.merge(ref.ea, left_on="sofifa_id", right_index=True, how="left")
    out = pd.DataFrame({"player_id": df["player_id"], "sofifa_id": df["sofifa_id"], "ea_match": df["ea_match"]})
    out["ea_update_date"] = pd.to_datetime(df["fifa_update_date"])
    out["ea_overall"] = df["overall"].astype(float)
    out["ea_potential"] = df["potential"].astype(float)
    out["ea_headroom"] = out["ea_potential"] - out["ea_overall"]
    out["contract_years_left"] = df["club_contract_valid_until_year"].astype(float) - as_of.year
    out["release_clause_eur"] = df["release_clause_eur"].astype(float)
    out["wage_eur"] = df["wage_eur"].astype(float)
    out["ea_positions"] = df["player_positions"].astype(object).where(df["player_positions"].notna(), None)
    for a in EA_ATTRIBUTES:
        out[f"attr_{a}"] = df[a].astype(float)
    return out[EA_COLUMNS].reset_index(drop=True)


def ea_citations(frame: pd.DataFrame, as_of: date, data_version: str) -> list[Citation]:
    """One Citation per matched row of an `ea_as_of` frame: the EA row read (id and update date)."""
    m = frame[frame["ea_match"] == MATCHED]
    return [
        Citation(table="ea_players", key=f"sofifa_id={int(s)};fifa_update_date={pd.Timestamp(d).date().isoformat()}",
                 as_of=as_of, data_version=data_version)
        for s, d in zip(m["sofifa_id"], m["ea_update_date"])
    ]  # fmt: skip
