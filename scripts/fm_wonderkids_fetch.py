"""Fetch FMScout's "Football Manager YYYY Wonderkids" lists as they stood before each cohort as_of.

Run (from the repo root):
    env -u ANTHROPIC_API_KEY -u API_FOOTBALL_KEY uv run python scripts/fm_wonderkids_fetch.py

Writes data/pinned/fm_wonderkids.csv.gz (one block of rows per as_of) and prints its sha256.

As-of rule. The live pages are edited after release (the FM20 page says "Updated on Sep 08, 2020"), so the
live site is never read. For each as_of (1 July of AS_OF_YEARS) the list comes from the Wayback Machine:
- the CDX index (http://web.archive.org/cdx/search/cdx) lists every status-200 capture of each edition's
  page, https://www.fmscout.com/a-football-manager-YYYY-wonderkids.html;
- the edition read is the newest one with a capture dated strictly before as_of 00:00 UTC, and the capture
  read is its latest such capture;
- that capture is fetched by its exact timestamp (`/web/<ts>id_/<url>`, raw page, no Wayback banner). The
  Memento-Datetime header must equal the requested timestamp: Wayback answers a timestamp it does not hold
  with a redirect to the nearest capture, which can be after as_of, and such a reply is refused;
- the page must name its edition in <title> and hold at least MIN_ROWS player rows (FM13 lists about 270),
  else the next older capture of the same edition is tried and the skip is logged. With none left, that
  as_of gets no rows.

Politeness: requests are sequential with PAUSE_S seconds between them and a plain User-Agent; CDX replies
and pages are cached under state/fm/ (gitignored), so a rerun fetches nothing it already has.

Parsing (`parse_page`). Each position table (`<table id=...>`) has a header row; columns are found by header
text, since the order and labels differ by edition (FM14: Rating, Name, Nation, Position, Age, Club, Wage,
Value; FM19: R, Name, Age, Position, Club, Wage (K), Value (M), Nat). FM13 has no rating column, so its
`rating` is empty. Text inside <sup> (revision markers such as "19.3") is dropped. Nation is the flag's alt
text. The row's class is FMScout's potential-ability colour class (pab, pah, pag, pax, paf, or none);
`pa_classes_in_edition` says whether the page uses the classes at all, since on a page without them an empty
class means nothing. A player listed in two position tables keeps both rows here; the feature code dedupes.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import sys
import time
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path

import httpx
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "state" / "fm"
OUT = ROOT / "data" / "pinned" / "fm_wonderkids.csv.gz"
EDITIONS = range(2012, 2025)
AS_OF_YEARS = range(2013, 2024)
PAGE = "fmscout.com/a-football-manager-{y}-wonderkids.html"
CDX = "http://web.archive.org/cdx/search/cdx"
RAW = "http://web.archive.org/web/{ts}id_/{url}"
UA = "tda-research/0.1 (one-off research fetch; python-httpx)"
PAUSE_S = 3.0
MIN_ROWS = 150
PA_CLASSES = ("paf", "pab", "pah", "pag", "pax")
COLUMNS = [
    "as_of", "edition", "capture_ts", "capture_url", "table", "row_in_table", "rating", "name", "age", "pos",
    "club", "wage_k", "nat", "pa_class", "pa_classes_in_edition",
]  # fmt: skip

_HEADER = {
    "rating": ("r", "rating"),
    "name": ("name",),
    "age": ("age",),
    "pos": ("position", "pos"),
    "club": ("club",),
    "wage": ("wage", "wage (k)"),
    "nat": ("nat", "nation", "nationality"),
}


class _Tables(HTMLParser):
    """Collects, per <table id>, the header texts and each body row's class and cell texts."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict] = []
        self._t: dict | None = None
        self._row: dict | None = None
        self._cell: dict | None = None
        self._sup = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self._t = {"id": a.get("id") or "", "header": [], "rows": []}
            self.tables.append(self._t)
        elif self._t is None:
            return
        elif tag == "tr":
            self._row = {"cls": (a.get("class") or "").strip(), "cells": [], "is_header": False}
        elif tag in ("td", "th") and self._row is not None:
            self._cell = {"text": [], "alt": None}
            self._row["is_header"] |= tag == "th"
        elif tag == "img" and self._cell is not None and self._cell["alt"] is None:
            self._cell["alt"] = a.get("alt")
        elif tag == "sup":
            self._sup += 1

    def handle_endtag(self, tag):
        if tag == "sup":
            self._sup = max(0, self._sup - 1)
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            text = re.sub(r"\s+", " ", "".join(self._cell["text"])).strip()
            self._row["cells"].append((text, self._cell["alt"]))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._t is not None:
            if self._row["is_header"]:
                self._t["header"] = [c[0].lower() for c in self._row["cells"]]
            elif self._row["cells"]:
                self._t["rows"].append(self._row)
            self._row = None
        elif tag == "table":
            self._t = None

    def handle_data(self, data):
        if self._cell is not None and not self._sup:
            self._cell["text"].append(data)


def _num(s: str) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", s or "")
    return float(m.group()) if m else None


def _wage_k(s: str) -> float | None:
    v = _num(s)
    if v is None:
        return None
    return v * 1000.0 if re.search(r"\bM\b", s) else v


def _col(header: list[str], key: str) -> int | None:
    for i, h in enumerate(header):
        if h in _HEADER[key]:
            return i
    return None


def page_title(html: str) -> str:
    m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def parse_page(html: str) -> pd.DataFrame:
    """One row per player row of every position table: table, row_in_table, rating, name, age, pos, club,
    wage_k, nat, pa_class (the row's class, "" for none), pa_classes_in_edition."""
    p = _Tables()
    p.feed(html)
    out = []
    for t in p.tables:
        h = t["header"]
        idx = {k: _col(h, k) for k in _HEADER}
        if idx["name"] is None or idx["age"] is None:
            continue
        for j, r in enumerate(t["rows"]):
            cells = r["cells"]
            if len(cells) < len(h):
                continue

            def text(k):
                return cells[idx[k]][0] if idx[k] is not None else None

            nat = None
            if idx["nat"] is not None:
                txt, alt = cells[idx["nat"]]
                nat = alt or txt or None
            cls = r["cls"] if r["cls"] in PA_CLASSES else ""
            out.append(dict(table=t["id"], row_in_table=j, rating=_num(text("rating") or ""), name=text("name"),
                            age=_num(text("age")), pos=text("pos"), club=text("club"),
                            wage_k=_wage_k(text("wage") or ""), nat=nat, pa_class=cls))  # fmt: skip
    df = pd.DataFrame(out, columns=["table", "row_in_table", "rating", "name", "age", "pos", "club", "wage_k", "nat", "pa_class"])
    df = df.astype({"rating": float, "age": float, "wage_k": float})
    df = df[(df["name"].fillna("").str.len() > 0) & df["age"].notna()].reset_index(drop=True)
    df["pa_classes_in_edition"] = bool((df["pa_class"] != "").any())
    return df


def ts_datetime(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=UTC)


def before(ts: str, as_of: date) -> bool:
    return ts_datetime(ts) < datetime(as_of.year, as_of.month, as_of.day, tzinfo=UTC)


def select_captures(cdx: dict[int, list[tuple[str, str]]], as_of: date) -> tuple[int | None, list[tuple[str, str]]]:
    """The newest edition with a capture strictly before as_of, and its captures before as_of, newest first.

    cdx maps edition -> [(timestamp, original url)]."""
    for ed in sorted(cdx, reverse=True):
        caps = sorted((c for c in cdx[ed] if before(c[0], as_of)), key=lambda c: c[0], reverse=True)
        if caps:
            return ed, caps
    return None, []


class Fetcher:
    def __init__(self) -> None:
        self.client = httpx.Client(headers={"User-Agent": UA}, timeout=60.0, follow_redirects=False)
        self._last = 0.0

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        wait = PAUSE_S - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(4):
            try:
                r = self.client.get(url, params=params)
            except httpx.HTTPError as e:
                print(f"  {url}: {e!r}, retry", flush=True)
                time.sleep(10 * (attempt + 1))
                continue
            self._last = time.monotonic()
            if r.status_code in (429, 503, 504):
                time.sleep(15 * (attempt + 1))
                continue
            return r
        raise SystemExit(f"giving up on {url}")

    def cdx(self, edition: int) -> list[tuple[str, str]]:
        path = CACHE / "cdx" / f"{edition}.json"
        if not path.exists():
            r = self._get(CDX, {"url": PAGE.format(y=edition), "output": "json", "filter": "statuscode:200",
                                "fl": "timestamp,original"})  # fmt: skip
            r.raise_for_status()
            rows = r.json() if r.text.strip() else []
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rows))
        rows = json.loads(path.read_text())
        return [(ts, orig) for ts, orig in rows[1:]] if rows else []

    def page(self, ts: str, original: str) -> str | None:
        """The raw capture at exactly ts, or None when Wayback does not hold that exact capture."""
        path = CACHE / "pages" / f"{ts}.html"
        if path.exists():
            return path.read_text(encoding="utf-8")
        r = self._get(RAW.format(ts=ts, url=original))
        memento = r.headers.get("memento-datetime")
        exact = memento and datetime.strptime(memento, "%a, %d %b %Y %H:%M:%S GMT").strftime("%Y%m%d%H%M%S") == ts
        if r.status_code != 200 or not exact:
            print(f"  {ts}: status {r.status_code}, memento {memento!r}: not the exact capture, skipped", flush=True)
            return None
        html = r.content.decode(r.encoding or "utf-8", errors="replace")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        return html


def main() -> None:
    f = Fetcher()
    cdx = {}
    for ed in EDITIONS:
        cdx[ed] = f.cdx(ed)
        print(f"edition {ed}: {len(cdx[ed])} captures", flush=True)
    blocks, log = [], []
    for year in AS_OF_YEARS:
        as_of = date(year, 7, 1)
        ed, caps = select_captures(cdx, as_of)
        chosen = None
        for ts, orig in caps:
            html = f.page(ts, orig)
            if html is None:
                continue
            title = page_title(html)
            rows = parse_page(html)
            ok = f"Football Manager {ed} Wonderkids".lower() in title.lower() and len(rows) >= MIN_ROWS
            print(f"{as_of}: FM{ed} capture {ts}: title {title!r}, {len(rows)} rows, {'ok' if ok else 'refused'}", flush=True)
            if ok:
                chosen = (ts, orig, rows)
                break
            log.append(dict(as_of=as_of.isoformat(), capture_ts=ts, refused=title))
        if chosen is None:
            print(f"{as_of}: no usable capture", flush=True)
            continue
        ts, orig, rows = chosen
        rows.insert(0, "as_of", as_of.isoformat())
        rows.insert(1, "edition", ed)
        rows.insert(2, "capture_ts", ts)
        rows.insert(3, "capture_url", RAW.format(ts=ts, url=orig).replace("id_/", "/"))
        blocks.append(rows[COLUMNS])
    df = pd.concat(blocks, ignore_index=True)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, filename="") as gz:
        gz.write(df.to_csv(index=False).encode("utf-8"))
    OUT.write_bytes(buf.getvalue())
    print(f"wrote {OUT} ({len(df)} rows), sha256 {hashlib.sha256(buf.getvalue()).hexdigest()}")
    if log:
        print("refused captures:", log)


if __name__ == "__main__":
    sys.exit(main())
