"""Read the API-Football `/players` cache written by `fetch_api.py` (read-only here; nothing is fetched).

Layout: data/raw-ext/api-football/players/<api league id>/<season>/page-<n>.json, the raw responses.

Completeness (`scan`). A league-season is used only when it is complete on disk: page 1 parses, it states
`paging.total` = T, and pages 1 to T all exist and parse. A league-season with some pages missing (the
download is still running, or a page was being written) is "partial" and is not read at all, because a
partial set would bias team pass rates, standardisation and league templates. Status per league-season is
returned with page counts, so coverage reports can say what was on disk.

Entries (`entries`): one row per (API player, league, season, team) from the `statistics` blocks whose league
and season are the page's own. Counting stats keep API nulls as NaN (null is "not recorded", not zero).

Season numbering: API-Football season Y is the season starting in calendar year Y (2018 = 2018/19); for a
calendar-year league it is calendar year Y. `games.league_seasons` gives each Transfermarkt league-season the
same number (`season_year`, the calendar year of its first game), which is how the two are joined.

The derived tables are cached under `state/tactics/<data_version>/<code hash>/` with a digest of the complete page set
in the name (`page_digest`), so a page set that grows gets new tables.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import pandas as pd

from backend.data.tactics.cache import cache_dir, cached
from backend.data.tactics.fetch_api import CACHE, LEAGUES

STAT_FIELDS = {
    "minutes": ("games", "minutes"),
    "appearances": ("games", "appearences"),
    "lineups": ("games", "lineups"),
    "position": ("games", "position"),
    "rating": ("games", "rating"),
    "passes": ("passes", "total"),
    "key_passes": ("passes", "key"),
    "pass_accuracy": ("passes", "accuracy"),
    "tackles": ("tackles", "total"),
    "interceptions": ("tackles", "interceptions"),
    "duels": ("duels", "total"),
    "duels_won": ("duels", "won"),
    "dribbles": ("dribbles", "attempts"),
    "dribbles_won": ("dribbles", "success"),
}
ENTRY_COLUMNS = ["api_player_id", "name", "firstname", "lastname", "birth_date", "api_league_id", "api_season",
                 "team_id", "team_name", *STAT_FIELDS]  # fmt: skip
NUMERIC = [c for c in STAT_FIELDS if c != "position"]


def league_map(path: Path = LEAGUES) -> pd.DataFrame:
    """competition_id (Transfermarkt), api_league_id, api_name, stats_seasons (list)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = [dict(competition_id=k, api_league_id=int(v["id"]), api_name=v.get("name"),
                 stats_seasons=list(v.get("player_stats_seasons") or []))
            for k, v in raw.items() if v]  # fmt: skip
    return pd.DataFrame(rows)


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def scan(cache: Path = CACHE) -> pd.DataFrame:
    """api_league_id, api_season, pages_on_disk, pages_total, complete, files (sorted page paths)."""
    rows = []
    if not cache.exists():
        return pd.DataFrame(columns=["api_league_id", "api_season", "pages_on_disk", "pages_total", "complete", "files"])
    for ldir in sorted(p for p in cache.iterdir() if p.is_dir() and p.name.isdigit()):
        for sdir in sorted(p for p in ldir.iterdir() if p.is_dir() and p.name.isdigit()):
            files = sorted(sdir.glob("page-*.json"), key=lambda p: int(p.stem.split("-")[1]))
            first = _read(sdir / "page-1.json")
            total = int((first or {}).get("paging", {}).get("total") or 0) if first else None
            want = {f"page-{i}.json" for i in range(1, (total or 0) + 1)}
            complete = bool(total) and want <= {f.name for f in files}
            rows.append(dict(api_league_id=int(ldir.name), api_season=int(sdir.name), pages_on_disk=len(files),
                             pages_total=total, complete=complete,
                             files=[str(f) for f in files if f.name in want] if complete else []))  # fmt: skip
    return pd.DataFrame(rows)


def season_signature(files: list[str]) -> str:
    """Names and sizes of one league-season's page files, as one string."""
    out = []
    for f in files:
        p = Path(f)
        out.append(f"{p.parent.parent.name}/{p.parent.name}/{p.name}:{p.stat().st_size}")
    return "|".join(out)


def digest_of(signatures) -> str:
    """Digest of a set of league-season signatures (order free), 12 hex characters."""
    h = hashlib.sha256()
    for sig in sorted(signatures):
        h.update(sig.encode())
        h.update(b"\n")
    return h.hexdigest()[:12]


def page_digest(status: pd.DataFrame) -> str:
    """Digest of the complete league-seasons' page files (names and sizes)."""
    return digest_of(season_signature(f) for f in status.loc[status["complete"], "files"])


def entries_from_pages(pages: list[dict], league_id: int, season: int) -> list[dict]:
    """Entry rows of one league-season from its parsed pages."""
    out = []
    for body in pages:
        for item in body.get("response") or []:
            pl = item.get("player") or {}
            for st in item.get("statistics") or []:
                lg = st.get("league") or {}
                if lg.get("id") != league_id or lg.get("season") != season:
                    continue
                team = st.get("team") or {}
                row = dict(api_player_id=pl.get("id"), name=pl.get("name"), firstname=pl.get("firstname"),
                           lastname=pl.get("lastname"), birth_date=(pl.get("birth") or {}).get("date"),
                           api_league_id=league_id, api_season=season, team_id=team.get("id"),
                           team_name=team.get("name"))  # fmt: skip
                for col, (block, key) in STAT_FIELDS.items():
                    row[col] = (st.get(block) or {}).get(key)
                out.append(row)
    return out


def _frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=ENTRY_COLUMNS)
    for c in NUMERIC:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    df = df[df["api_player_id"].notna() & df["team_id"].notna()].copy()
    for c in ["api_player_id", "api_league_id", "api_season", "team_id"]:
        df[c] = df[c].astype("int64")
    df["birth_date"] = pd.to_datetime(df["birth_date"], errors="coerce")
    return df.drop_duplicates(["api_player_id", "api_league_id", "api_season", "team_id"]).reset_index(drop=True)


def load(con: duckdb.DuckDBPyConnection, cache: Path = CACHE) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """(entries, status, digest) for the complete league-seasons on disk (cached by digest). A page that
    fails to parse on load marks its league-season incomplete. status carries each complete league-season's
    page `signature`, so a subset (the league-seasons usable at one as_of) has its own digest (`digest_of`)."""
    status = scan(cache)
    digest = page_digest(status) if len(status) else "empty"
    base = cache_dir(con)

    def build() -> pd.DataFrame:
        rows: list[dict] = []
        for r in status[status["complete"]].itertuples():
            pages = [_read(Path(f)) for f in r.files]
            if any(p is None for p in pages):
                continue
            rows += entries_from_pages(pages, r.api_league_id, r.api_season)
        return _frame(rows)

    ent = cached(base / f"api_entries_{digest}.parquet", build)
    status["signature"] = [season_signature(f) if c else "" for f, c in zip(status["files"], status["complete"])]
    status = status.drop(columns=["files"])
    counts = ent.groupby(["api_league_id", "api_season"]).size()
    status["entries"] = [int(counts.get((a, b), 0)) for a, b in zip(status["api_league_id"], status["api_season"])]
    # a page that failed to parse leaves its league-season out of the entries: count it as not complete
    status["complete"] = status["complete"] & (status["entries"] > 0)
    return ent, status, digest


def empty_entries() -> pd.DataFrame:
    return _frame([])

