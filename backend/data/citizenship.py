"""Every recorded citizenship of a player, for the non-EU registration cap.

`citizenships(con, player_ids, extra=None)` returns one row per requested player, in the order given, with
columns `player_id`, `citizenships` (a list of names, possibly empty) and `sources` (a list of the same length
naming where each came from: "Transfermarkt", "Wikidata" or "extra"):
1. Transfermarkt's `players.country_of_citizenship` (one value per player), first when present;
2. every Wikidata P27 (country of citizenship) value of the item carrying the player's Transfermarkt id
   (`wikidata_citizenship`, P2446 to P27, CC0), mapped to Transfermarkt's spelling by `P27_MAP`, in name order;
3. `extra`: an optional frame (`player_id`, `nationality`) of further nationalities, e.g. EA FC's
   `nationality_name`. Nothing passes it yet: the measured gain is small (reports/registration.md, "Next step").
   The caller must map the names to Transfermarkt's spelling first (EA writes "Korea Republic", Transfermarkt "Korea, South"); an unmapped name
   reads as non-EU.
Duplicates are dropped (Turkey and Türkiye, New Caledonia and Neukaledonien are one citizenship each).

P27 mapping (`backend/data/wikidata_p27.csv`, keyed by Wikidata QID because labels collide: Georgia the country
and the US state, two Palestine items). Each QID is one of:
- `country`: `name` is Transfermarkt's spelling ("Ivory Coast" is "Cote d'Ivoire", "Kingdom of the Netherlands"
  is "Netherlands", "Kingdom of Denmark" is "Denmark"). A real country Transfermarkt never uses keeps Wikidata's
  English label and its note says "not a Transfermarkt spelling"; "United Kingdom" is one (Transfermarkt splits
  it into home nations; `eu.py` gives it the home nations' dates).
- `historical`: a former state (Soviet Union, Yugoslavia, East Germany, Kingdom of Italy). Dropped, never mapped
  to a successor: `eu.py` has no successor rule, and a player of the data range who held one also has his
  present citizenship recorded.
- `other`: not a citizenship (a city, a club, a stateless status, an unrecognised state). Dropped.
A QID missing from the file is dropped too; `tests/data/test_citizenship.py` checks that none of a pool player's
values is missing.

Realms: Wikidata records the United Kingdom, the Danish realm, the Dutch realm or France where Transfermarkt
records the part (Scotland, Faroe Islands, Curacao, Guadeloupe). The realm entry is dropped when its part is
already recorded: it adds nothing for a Scot, and for a Faroese it would read as EU, which `eu.py` rules out.

Limits: both sources are present-day snapshots (Transfermarkt's scrape, Wikidata's export date), with no
as-of filter. A passport acquired after the decision date is read as held before it. Registration-cap
passthrough only: never a model feature, never set on a backtest Spec (`.claude/rules/data-leakage.md`).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from backend.data.citation import Citation
from backend.data.fetch import default_manifest_path, load_manifest

P27_MAP_PATH = Path(__file__).with_name("wikidata_p27.csv")
P27_MAP: pd.DataFrame = pd.read_csv(P27_MAP_PATH, dtype=str, keep_default_na=False)
_P27_NAME: dict[str, str] = dict(
    zip(P27_MAP.loc[P27_MAP["kind"] == "country", "qid"], P27_MAP.loc[P27_MAP["kind"] == "country", "name"])
)

# Spellings of one citizenship, for dedupe only (each is kept as first written).
_SAME = {"Türkiye": "Turkey", "Neukaledonien": "New Caledonia"}

# realm -> parts Transfermarkt records on their own
REALM_PARTS: dict[str, frozenset[str]] = {
    "United Kingdom": frozenset({"England", "Scotland", "Wales", "Northern Ireland", "Gibraltar", "Bermuda",
                                 "Montserrat"}),
    "Denmark": frozenset({"Faroe Islands"}),
    "Netherlands": frozenset({"Aruba", "Curacao", "Bonaire", "Sint Maarten"}),
    "France": frozenset({"Guadeloupe", "Martinique", "French Guiana", "Réunion", "Saint-Martin", "New Caledonia",
                         "Neukaledonien", "Tahiti"}),
}  # fmt: skip


def _name(v) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def combine(primary: str | None, others: Iterable[str | None]) -> list[str]:
    """Transfermarkt's `primary` first, then `others` in the order given (sorted by the caller), without duplicates
    and without a realm whose part is already recorded. Transfermarkt's own value is never dropped."""
    first = _name(primary)
    out: list[str] = []
    seen: set[str] = set()
    for c in (first, *others):
        c = _name(c)
        if c is not None and _SAME.get(c, c) not in seen:
            out.append(c)
            seen.add(_SAME.get(c, c))
    present = set(out)
    return [c for i, c in enumerate(out) if (i == 0 and first) or not (REALM_PARTS.get(c, frozenset()) & present)]


_SQL = """
select r.player_id, p.country_of_citizenship as tm, w.citizenship_qid as qid
from _cz_ids r
left join players p using (player_id)
left join wikidata_citizenship w using (player_id)
"""


def citizenships(
    con: duckdb.DuckDBPyConnection, player_ids: Sequence[int], extra: pd.DataFrame | None = None
) -> pd.DataFrame:
    """`player_id`, `citizenships` (list[str]) and `sources` (list[str], one per citizenship) for each id in
    `player_ids`, in that order. See the module docstring."""
    ids = [int(p) for p in player_ids]
    if extra is not None and not {"player_id", "nationality"} <= set(extra.columns):
        raise ValueError("extra needs the columns player_id and nationality")
    if not ids:
        return pd.DataFrame({"player_id": pd.Series(dtype="int64"), "citizenships": pd.Series(dtype=object),
                             "sources": pd.Series(dtype=object)})  # fmt: skip
    frame = pd.DataFrame({"player_id": pd.Series(sorted(set(ids)), dtype="int64")})
    cur = con.cursor()  # own cursor: the registered view never shows on the caller's connection
    try:
        cur.register("_cz_ids", frame)
        rows = cur.execute(_SQL).df()
    finally:
        cur.close()
    tm: dict[int, str | None] = {}
    wd: dict[int, set[str]] = {}
    for pid, t, q in rows.itertuples(index=False):
        pid = int(pid)
        tm.setdefault(pid, _name(t))
        name = _P27_NAME.get(q) if isinstance(q, str) else None
        if name:
            wd.setdefault(pid, set()).add(name)
    ex: dict[int, list[str]] = {}
    if extra is not None:
        for pid, nat in zip(extra["player_id"], extra["nationality"]):
            if _name(nat):
                ex.setdefault(int(pid), []).append(_name(nat))
    lists, sources = [], []
    for p in ids:
        got = combine(tm.get(p), [*sorted(wd.get(p, ())), *ex.get(p, [])])
        lists.append(got)
        # combine keeps Transfermarkt's value first; a Wikidata value equal to it is credited to Transfermarkt
        sources.append(["Transfermarkt" if i == 0 and tm.get(p) else "Wikidata" if c in wd.get(p, ()) else "extra"
                        for i, c in enumerate(got)])  # fmt: skip
    return pd.DataFrame({"player_id": pd.Series(ids, dtype="int64"), "citizenships": pd.Series(lists, dtype=object),
                         "sources": pd.Series(sources, dtype=object)})  # fmt: skip


def wikidata_pin() -> tuple[str | None, str | None]:
    """(export date, first 8 hex of the sha256) of the pinned Wikidata file, from data/manifest.json."""
    try:
        ext = load_manifest(default_manifest_path()).get("external", {})
    except (OSError, ValueError):
        return None, None
    f = next((v for v in ext.get("files", {}).values() if v.get("table") == "wikidata_citizenship"), {})
    sha = f.get("sha256")
    return ext.get("pinned_on"), sha[:8] if sha else None


def cite(as_of: date, data_version: str, player_id: int | None = None) -> Citation:
    """The Wikidata source behind the pool's citizenship and is_eu (Transfermarkt's is cited with `players`).
    The key names the export date and file hash of the pinned Wikidata file and its licence (CC0)."""
    on, sha = wikidata_pin()
    pin = f"Wikidata export of {on or 'unknown date'}" + (f", sha256 {sha}" if sha else "")
    who = f"player_id={int(player_id)}; " if player_id is not None else ""
    return Citation(
        table="wikidata_citizenship",
        key=f"{who}P27 of the item with the player's Transfermarkt id (P2446); {pin}; CC0; non-EU cap only",
        as_of=as_of,
        data_version=data_version,
    )
