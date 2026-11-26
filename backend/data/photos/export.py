"""Build `data/pinned/wikidata_photos.csv.gz`: each snapshot player's Wikidata image (P18) with its Commons credit.

Opt-in only (`tda fetch --refresh-photos`, `refresh_photos`). Steps:

1. One SPARQL query to query.wikidata.org: every item with a Transfermarkt player ID (P2446) and an image
   (P18, best rank). An item with several images keeps one row per image.
2. Keep the ids that are players in the pinned snapshot (`players.player_id`).
3. Read each file's Commons metadata through the en.wikipedia.org API (`prop=imageinfo`, `iiprop=url|extmetadata`):
   commons.wikimedia.org refused TLS connections from the build machine on 26 Nov 2026, and the Wikipedia API
   serves the same shared-repository record. 50 titles per request, a short pause between requests. A file that
   en.wikipedia holds locally under the same name shadows the Commons file (`imagerepository` "local", thumbnail
   under /wikipedia/en/): its record describes a different image, so it is dropped.
4. Write the CSV (sorted, so the same answers give the same bytes) and gzip it with a zero mtime.

The file is not pinned in `data/manifest.json` and is not read through DuckDB: an `external` pin would change
`pins_digest`, which every backtest, sweep and model cache key includes. This package also sits in a
subdirectory of backend/data, outside the `backend/data/*.py` glob that `backtest.run._source_hash` reads, so
neither the data nor this code moves any cache key. tests/data/test_photos.py checks both.

Thumbnails: upload.wikimedia.org serves only its standard widths (120 and 250 here; 240 and 96 answer HTTP 400,
checked 26 Nov 2026), so the portrait uses 250 and the rail 120.
"""

from __future__ import annotations

import csv
import gzip
import html
import io
import json
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import httpx

from backend.config import settings

PINNED = "data/pinned/wikidata_photos.csv.gz"  # relative to the repo root
COLUMNS = [
    "player_id",
    "qid",
    "file",
    "thumb_url_250",
    "thumb_url_120",
    "author_text",
    "licence",
    "licence_url",
    "taken_date",
    "taken_from",
    "commons_page_url",
    "fetched_at",
]
P18_QUERY = "SELECT ?item ?tm ?img WHERE { ?item wdt:P2446 ?tm ; wdt:P18 ?img . }"
WIKI_API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "transfer-decision-agent-data-fetch/0.1 (football transfer backtest; python-httpx)"
BATCH = 50
PAUSE_S = 0.5
THUMB_W = 250
SMALL_W = 120
_FILEPATH = "Special:FilePath/"
_ENTITY = "http://www.wikidata.org/entity/"


_AUTHOR_NOISE = re.compile(r"\s*\(\s*talk\s*\)|\s+Permission\s*=", re.IGNORECASE)


def clean_author(v: str | None) -> str:
    """The author as plain text, cut at signature noise: "Steindy ( talk ) 20:41, 21 September 2015 (UTC)" ->
    "Steindy", "X Permission= ..." -> "X". A credit that is only noise is kept whole."""
    text = plain_text(v)
    cut = _AUTHOR_NOISE.split(text, maxsplit=1)[0].strip(" -,;:/")
    return cut or text


def plain_text(v: str | None) -> str:
    """Commons extmetadata is HTML: drop tags, unescape entities, collapse whitespace."""
    if not v:
        return ""
    s = re.sub(r"<[^>]*>", " ", v)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


_DATE = re.compile(r"(\d{4})(?:[-/.:](\d{1,2})(?:[-/.:](\d{1,2}))?)?")
_MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_NAMED = re.compile(
    r"(?:(\d{1,2})\s+)?(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})",
    re.IGNORECASE,
)


# Words and shapes that make a date a range or a guess ("between 2001 and 2008", "after 2015", "circa 2010", "2010s",
# "2015-2019", "before 20 August 2021"). Such a value gives no safe upper bound, so the upload time is used instead.
_QUALIFIED = re.compile(
    r"\b(?:between|after|since|from|circa|ca|c|about|around|approx\w*|or|until|till|before|unknown|probably|possibly)\b"
    r"|\d{4}s\b|\d{4}\s*[-\u2013\u2014/]\s*\d{4}\b|\?",
    re.IGNORECASE,
)


# A football season ("2015/16", "2015-16", "2015\u201316", "Saison 2015/16") spans two years, so its first year is
# not an upper bound. A bare "YYYY-MM" whose MM is the next year's last two digits ("2009-10") reads as a season too.
_SEASON = re.compile(r"(\d{4})\s*([-/\u2013\u2014])\s*(\d{2})(?![\d/.:-])")


def _season(s: str) -> bool:
    for m in _SEASON.finditer(s):
        y, sep, yy = int(m.group(1)), m.group(2), int(m.group(3))
        if sep in "\u2013\u2014" or yy > 12 or yy == (y + 1) % 100:
            return True
    return False


def _candidates(s: str) -> list[str]:
    """Every date in `s` as `YYYY`, `YYYY-MM` or `YYYY-MM-DD`, to the precision written."""
    out, spans = [], []
    for m in _NAMED.finditer(s):  # "3 September 2014", "September 2014"
        spans.append(m.span())
        y, mo = int(m.group(3)), _MONTH_NAMES.index(m.group(2)[:3].lower()) + 1
        if 1800 <= y <= 2100:
            d = m.group(1)
            out.append(f"{y}-{mo:02d}-{int(d):02d}" if d and 1 <= int(d) <= 31 else f"{y}-{mo:02d}")
    for m in _DATE.finditer(s):
        y, mo, d = m.group(1), m.group(2), m.group(3)
        if any(a <= m.start() < b for a, b in spans) or not 1800 <= int(y) <= 2100:  # the year of a named date
            continue
        if mo and 1 <= int(mo) <= 12:
            out.append(f"{y}-{int(mo):02d}-{int(d):02d}" if d and 1 <= int(d) <= 31 else f"{y}-{int(mo):02d}")
        else:
            out.append(y)
    return out


def date_text(v: str | None) -> str:
    """The date a metadata value allows as `YYYY`, `YYYY-MM` or `YYYY-MM-DD` (its known precision), or '' when it
    gives no safe upper bound. When the value names several dates (an Exif date and an upload date, say), the latest
    is kept; a range or a guess (`_QUALIFIED`) gives ''. It never invents a day."""
    from backend.data.photos import taken_on

    text = plain_text(v)
    if not text or _QUALIFIED.search(text) or _season(text):
        return ""
    attr = re.findall(r'datetime="([^"]+)"', v or "")  # Commons renders {{Taken on}} as <time datetime="...">
    found = [c for c in _candidates(" ".join(attr) + " " + text) if taken_on(c)]
    return max(found, key=lambda c: (taken_on(c), len(c))) if found else ""


def plausible(taken: str, born: date | None) -> bool:
    """False for a camera's default clock (1970-01-01, 1899-11-30, 2007-01-01 on a 12-year-old) or any date before the
    player turned 15 or before 1980: such a date is not trusted and the upload time is used instead."""
    from backend.data.photos import taken_on

    d = taken_on(taken)
    if d is None or d.year < 1980:
        return False
    return born is None or d >= date(born.year + 15, born.month, min(born.day, 28))


def file_from_p18(uri: str) -> str:
    """'http://commons.wikimedia.org/wiki/Special:FilePath/Russia-Spain%202017%20(11).jpg' -> 'Russia-Spain 2017 (11).jpg'."""
    return unquote(uri.split(_FILEPATH, 1)[1]) if _FILEPATH in uri else unquote(uri.rsplit("/", 1)[-1])


def commons_page_url(file: str) -> str:
    return "https://commons.wikimedia.org/wiki/File:" + quote(file.replace(" ", "_"), safe="()_-.,!'")


def upload_url(url: str | None) -> str:
    """An API thumbnail or original URL on upload.wikimedia.org, without the API's tracking query. The API answers
    with thumb.wikimedia.org, which serves the same path as upload.wikimedia.org."""
    if not url:
        return ""
    p = urlsplit(url if not url.startswith("//") else "https:" + url)
    if p.netloc not in ("upload.wikimedia.org", "thumb.wikimedia.org"):
        return ""
    return urlunsplit(("https", "upload.wikimedia.org", p.path, "", ""))


def small_thumb(thumb: str, original: str) -> str:
    """The 120px thumbnail: the 250px one with its width changed; a file too small to have a thumb path is
    served as its original."""
    if f"/{THUMB_W}px-" in thumb and "/thumb/" in thumb:
        return thumb.replace(f"/{THUMB_W}px-", f"/{SMALL_W}px-")
    return original or thumb


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=httpx.Timeout(90.0))


def sparql_p18(client: httpx.Client) -> list[tuple[str, str, str]]:
    """(qid, tm_player_id, file name) for every item with both P2446 and P18. Runs through the citizenship export's
    query helper (`fetch._sparql`: POST, CSV, retries on 429 and 5xx, refuses a result cut short by a timeout)."""
    from backend.data.fetch import _sparql

    out = []
    for b in _sparql(client, P18_QUERY, attempts=4):
        tm = (b.get("tm") or "").strip()
        if tm.isdigit():
            out.append((b["item"].removeprefix(_ENTITY), tm, file_from_p18(b["img"])))
    return out


def snapshot_players() -> dict[str, date | None]:
    """Snapshot player id -> date of birth (for the plausibility check on dates taken)."""
    from backend.data.duck import open_duck

    con = open_duck()
    try:
        rows = con.execute("select player_id, date_of_birth from players").fetchall()
    finally:
        con.close()
    out: dict[str, date | None] = {}
    for pid, dob in rows:
        if dob is not None and not isinstance(dob, date):
            dob = getattr(dob, "date", lambda: None)()
        out[str(pid)] = dob
    return out


def imageinfo(client: httpx.Client, files: list[str]) -> dict[str, dict]:
    """File name -> {'thumb', 'original', 'meta'} for up to 50 files, following title normalisation and redirects."""
    titles = ["File:" + f for f in files]
    params = {
        "action": "query", "format": "json", "formatversion": "2", "prop": "imageinfo", "redirects": "1",
        "iiprop": "url|extmetadata", "iiurlwidth": str(THUMB_W),
        "iiextmetadatafilter": "Artist|LicenseShortName|LicenseUrl|DateTimeOriginal|DateTime",
        "titles": "|".join(titles),
    }  # fmt: skip
    for attempt in range(4):
        r = client.post(WIKI_API, data=params)  # POST: 50 encoded non-Latin titles overflow a GET URL (HTTP 414)
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(5.0 * (attempt + 1))
            continue
        r.raise_for_status()
        break
    else:
        r.raise_for_status()  # four throttled or failed answers: stop rather than cache an empty batch
    q = r.json().get("query") or {}
    if not isinstance(q.get("pages"), list):
        raise RuntimeError(f"imageinfo answer without pages for {files[0]!r} and {len(files) - 1} more")
    alias = {t: t for t in titles}
    for n in q.get("normalized", []):
        alias[n["from"]] = n["to"]
    redir = {d["from"]: d["to"] for d in q.get("redirects", [])}
    pages = {p["title"]: p for p in q.get("pages", [])}
    out = {}
    for f, t in zip(files, titles):
        t2 = alias.get(t, t)
        page = pages.get(redir.get(t2, t2))
        info = (page or {}).get("imageinfo") or []
        if not info:
            continue
        ii = info[0]
        out[f] = {"thumb": ii.get("thumburl"), "original": ii.get("url"), "meta": ii.get("extmetadata") or {},
                  "repo": page.get("imagerepository") or ""}  # fmt: skip
    return out


def from_commons(info: dict) -> bool:
    """True for a Commons (shared) file; False for an en.wikipedia local file that shadows the Commons one. Answers
    cached before the repository was recorded are judged by their thumbnail path."""
    repo = info.get("repo")
    if repo:
        return repo == "shared"
    return "/wikipedia/commons/" in (info.get("thumb") or info.get("original") or "")


def row_for(qid: str, tm: str, file: str, info: dict, fetched_at: str, born: date | None = None) -> list[str]:
    """One CSV row. taken_date: `DateTimeOriginal` when it is one clean, plausible date, else the file's `DateTime`
    (its upload time: a photo uploaded on a date was taken on or before it)."""
    meta = info["meta"]

    def val(k: str) -> str:
        return str((meta.get(k) or {}).get("value") or "")

    taken, src = date_text(val("DateTimeOriginal")), "DateTimeOriginal"
    if not taken or not plausible(taken, born):
        taken, src = date_text(val("DateTime")), "DateTime"
        if taken and not plausible(taken, born):
            taken = ""
    original = upload_url(info.get("original"))
    thumb = upload_url(info.get("thumb")) or original
    return [
        tm, qid, file, thumb, small_thumb(thumb, original), clean_author(val("Artist")), plain_text(val("LicenseShortName")),
        val("LicenseUrl").strip(), taken, src if taken else "", commons_page_url(file), fetched_at,
    ]  # fmt: skip


def export(out: Path, *, cache_dir: Path | None = None, log=print, pause: float = PAUSE_S) -> dict:
    """Run the export and write the gzipped CSV to `out`. `cache_dir` keeps each batch's API answer so a stopped
    run resumes without repeating requests. Returns counts."""
    fetched_at = datetime.now(timezone.utc).date().isoformat()
    with _client() as client:
        saved = cache_dir / "items.json" if cache_dir else None
        if saved and saved.exists():
            items = [tuple(r) for r in json.loads(saved.read_text())]
        else:
            items = sparql_p18(client)
            if saved:
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_text(json.dumps(items))
        keep = snapshot_players()
        items = sorted({(q, tm, f) for q, tm, f in items if tm in keep}, key=lambda r: (int(r[1]), r[0], r[2]))
        files = sorted({f for _, _, f in items})
        log(f"photos: {len(items)} P18 rows for {len({tm for _, tm, _ in items})} snapshot players, {len(files)} files")
        infos: dict[str, dict] = {}
        for i in range(0, len(files), BATCH):
            batch = files[i : i + BATCH]
            cached = cache_dir / f"batch-{i // BATCH:05d}.json" if cache_dir else None
            got = _cached(cached, batch)
            if got is None:
                got = imageinfo(client, batch)
                if cached:
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    cached.write_text(json.dumps({"asked": batch, "info": got}))
                time.sleep(pause)
            infos.update(got)
            if (i // BATCH) % 20 == 0:
                log(f"photos: metadata {min(i + BATCH, len(files))}/{len(files)}")
    local = {f for f, i in infos.items() if not from_commons(i)}
    rows = [row_for(q, tm, f, infos[f], fetched_at, keep.get(tm)) for q, tm, f in items if f in infos and f not in local]
    write_gzip_csv(rows, out)
    return {"rows": len(rows), "players": len({r[0] for r in rows}), "local_shadowed": len(local),
            "missing_metadata": len([1 for _, _, f in items if f not in infos])}  # fmt: skip


def _cached(path: Path | None, batch: list[str]) -> dict[str, dict] | None:
    """A batch's saved answer when it is the answer to this exact list of files, else None (fetch again). The
    current form records the files asked, so "no imageinfo" is told apart from "never fetched"; the older form
    (file -> info, written before 27 Nov 2026) is accepted when it is non-empty and within the batch."""
    if path is None or not path.exists():
        return None
    got = json.loads(path.read_text())
    if "asked" in got and "info" in got:
        return got["info"] if got["asked"] == batch else None
    return got if got and set(got) <= set(batch) else None


def write_gzip_csv(rows: list[list[str]], out: Path) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    w.writerows(rows)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        gz.write(buf.getvalue().encode("utf-8"))


def refresh_photos(*, log=print) -> Path:
    """Opt-in: export into `data/raw-ext/wikidata/wikidata_photos.refreshed-<date>.csv.gz`. The shipped file is left
    as it is; adopting the refresh is copying it over data/pinned/wikidata_photos.csv.gz on purpose."""
    out = settings.root / "data" / "raw-ext" / "wikidata" / f"wikidata_photos.refreshed-{datetime.now().date().isoformat()}.csv.gz"
    counts = export(out, cache_dir=out.with_name(out.name + ".cache"), log=log)
    log(f"photos refresh: {out} ({counts['rows']} rows, {counts['players']} players); the shipped file is unchanged")
    return out
