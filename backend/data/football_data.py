"""football-data.co.uk files: parse one file into odds rows, and the canonical digest of those rows.

Shared by `fetch` (the canonical pin of the cumulative per-country files) and `duck` (the `odds` table),
so the pin and the table are always made by the same parse and the same season filter.
"""

from __future__ import annotations

import csv
import hashlib
import io
from datetime import date, datetime

ODDS_COLUMNS: list[str] = [
    "competition_id", "fd_div", "season", "date", "home_team", "away_team", "home_goals", "away_goals",
    "result", "home_shots", "away_shots", "home_shots_on_target", "away_shots_on_target",
    "ps_close_home", "ps_close_draw", "ps_close_away", "avg_close_home", "avg_close_draw", "avg_close_away",
    "avg_home", "avg_draw", "avg_away",
]  # fmt: skip

# odds column -> header names in football-data.co.uk files, first present wins. Main files name the
# match columns HomeTeam/FTHG, the extra-league files Home/HG. Pre-closing market averages are BbAv* up
# to 2018/19 and Avg* after; closing market averages (AvgC*) start in 2019/20 in the main files.
FD_FIELDS: dict[str, tuple[str, ...]] = {
    "home_team": ("HomeTeam", "Home"),
    "away_team": ("AwayTeam", "Away"),
    "home_goals": ("FTHG", "HG"),
    "away_goals": ("FTAG", "AG"),
    "result": ("FTR", "Res"),
    "home_shots": ("HS",),
    "away_shots": ("AS",),
    "home_shots_on_target": ("HST",),
    "away_shots_on_target": ("AST",),
    "ps_close_home": ("PSCH",),
    "ps_close_draw": ("PSCD",),
    "ps_close_away": ("PSCA",),
    "avg_close_home": ("AvgCH",),
    "avg_close_draw": ("AvgCD",),
    "avg_close_away": ("AvgCA",),
    "avg_home": ("AvgH", "BbAvH"),
    "avg_draw": ("AvgD", "BbAvD"),
    "avg_away": ("AvgA", "BbAvA"),
}
FD_INT = {"home_goals", "away_goals", "home_shots", "away_shots", "home_shots_on_target", "away_shots_on_target"}
FD_TEXT = {"home_team", "away_team", "result"}


def _fd_date(s: str) -> date:
    """football-data.co.uk dates are dd/mm/yy in older files and dd/mm/yyyy in newer ones."""
    return datetime.strptime(s, "%d/%m/%Y" if len(s) == 10 else "%d/%m/%y").date()


def _fd_num(s: str, as_int: bool):
    s = s.strip()
    if not s:
        return None
    try:
        return int(float(s)) if as_int else float(s)
    except ValueError:
        return None


def parse_football_data(
    data: bytes, fd_div: str, competition_id: str, season: int | None, through_season: str | None = None
) -> list[dict]:
    """Rows of one football-data.co.uk file. `season=None` reads it from the file's `Season` column
    ('2012/2013' gives 2012), as in the extra-league files; `through_season` ('2025/2026') then drops
    every later season. Utf-8 with or without BOM; latin-1 otherwise."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    reader = csv.reader(io.StringIO(text))
    first = next(reader, None)
    if first is None:  # zero bytes, or a BOM alone
        raise ValueError("empty file")
    header = [h.strip() for h in first]
    idx: dict[str, int] = {}
    for col, names in FD_FIELDS.items():
        for n in names:
            if n in header:
                idx[col] = header.index(n)
                break
    di = header.index("Date")
    si = header.index("Season") if season is None else None
    last = int(through_season[:4]) if through_season else None
    out = []
    for row in reader:
        if len(row) <= di or not row[di].strip():
            continue
        year = int(row[si].strip()[:4]) if si is not None else season
        if last is not None and year > last:
            continue
        rec = {"competition_id": competition_id, "fd_div": fd_div, "date": _fd_date(row[di].strip()), "season": year}
        for col in FD_FIELDS:
            v = row[idx[col]] if col in idx and idx[col] < len(row) else ""
            rec[col] = (v.strip() or None) if col in FD_TEXT else _fd_num(v, col in FD_INT)
        out.append(rec)
    return out


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, date):
        return v.isoformat()
    return repr(v)


def canonical_rows_sha256(rows: list[dict]) -> str:
    """sha256 of the parsed rows over `ODDS_COLUMNS`, one tab-joined line per row, lines sorted.

    Independent of the file's byte layout: column order, unrelated columns, quoting, line endings and
    row order do not change it; a changed value in a kept row does.
    """
    lines = sorted("\t".join(_cell(r[c]) for c in ODDS_COLUMNS) for r in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()
