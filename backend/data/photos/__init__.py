"""Player photos: each player's Wikidata image (P18), a Wikimedia Commons file, with its author and licence.

Read-only from `data/pinned/wikidata_photos.csv.gz` (built by `export.py`; see its docstring for the source and for
why neither this file nor this package touches a cache key). A photo is display only: it never feeds a model, a
price or a ranking, so its date does not gate it. `photo_for(player_id, as_of)` returns a photo when:

- its licence is CC0, public domain, CC BY or CC BY-SA (any version or port); anything else counts as no photo;
- its thumbnails are Commons files on upload.wikimedia.org, its Commons page link is built from the file name, and
  its licence link, when it has one, is a creativecommons.org licence or public-domain page;
- it names an author to credit ("<none>", "unknown" and "anonymous" do not count).

The date is stated, not filtered: `when(as_of)` says whether the photo was taken before the as-of date, on or after
it, or on an unknown date, and the credit says so. Of several usable photos, the most recent one taken before
`as_of` is chosen, else the earliest dated one after it, else an undated one.
"""

from __future__ import annotations

import calendar
import csv
import gzip
import io
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from backend.config import settings

PINNED = "data/pinned/wikidata_photos.csv.gz"

# Commons `LicenseShortName` values for the open licences shown: "CC0", "CC0 1.0", "Public domain", "CC BY 2.0",
# "CC BY-SA 3.0", "CC BY-SA 3.0 de", "CC BY-SA 3.0 igo". Anchored and case-sensitive, and a port is lower-case letters
# other than "nc" or "nd", so "CC BY-NC", "CC BY-ND" or "CC BY 2.0 nc" never pass.
_OPEN = re.compile(r"^(?:CC0(?: 1\.0)?|Public domain|CC BY(?:-SA)?(?: \d\.\d(?: (?!n[cd]$)[a-z]{2,4})?)?)$")
_LICENCE_URL = re.compile(r"^https://creativecommons\.org/(?:licenses/by(?:-sa)?/|publicdomain/)")
_UPLOAD = "https://upload.wikimedia.org/wikipedia/commons/"  # a local en.wiki file sits under /wikipedia/en/
_NO_AUTHOR = {"", "<none>", "none", "unknown", "anonymous", "unknown author", "author unknown", "anonymous author"}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_COMMONS = "https://commons.wikimedia.org/wiki/File:"


@dataclass(frozen=True)
class Photo:
    player_id: int
    qid: str
    file: str
    thumb_url: str  # 250px, the portrait
    thumb_url_small: str  # 120px, the rail
    author: str  # plain text
    licence: str
    licence_url: str | None
    taken_text: str  # YYYY, YYYY-MM or YYYY-MM-DD as recorded
    taken: date | None  # the latest day `taken_text` allows
    commons_page_url: str
    fetched_at: str
    taken_from: str = "DateTimeOriginal"  # or "DateTime": the upload time, recorded when the date taken is not

    @property
    def uploaded_only(self) -> bool:
        """True when the date is the file's upload time, not the date the photo was taken."""
        return self.taken is not None and self.taken_from == "DateTime"

    @property
    def precise(self) -> bool:
        return len(self.taken_text) == 10

    def when(self, as_of: date) -> str:
        """'before', 'on' (the as-of day), 'after', 'around' (a year or month that contains `as_of`) or 'unknown'."""
        span = period(self.taken_text)
        if span is None:
            return "unknown"
        first, last = span
        if last < as_of:
            return "before"
        if first > as_of:
            return "after"
        return "on" if first == last else "around"

    @property
    def taken_label(self) -> str:
        """'Nov 2017', or '2017' when only the year is recorded."""
        if self.taken and len(self.taken_text) >= 7:
            return f"{_MONTHS[self.taken.month - 1]} {self.taken.year}"
        return self.taken_text[:4]

    @property
    def year(self) -> str:
        return self.taken_text[:4]

    def years_before(self, as_of: date) -> int:
        """Whole years from the latest possible date taken to `as_of`: the least the photo's age can be. For a
        year-only or month-only date the photo may be older than this, never younger."""
        if self.taken is None:
            return 0
        n = as_of.year - self.taken.year
        if (as_of.month, as_of.day) < (self.taken.month, self.taken.day):
            n -= 1
        return max(n, 0)


def licence_ok(name: str | None) -> bool:
    return bool(name) and bool(_OPEN.match(name.strip()))


def author_ok(author: str | None) -> bool:
    return (author or "").strip().lower() not in _NO_AUTHOR


def period(text: str | None) -> tuple[date, date] | None:
    """The first and last day a `YYYY`, `YYYY-MM` or `YYYY-MM-DD` value allows; None for anything else."""
    if not text:
        return None
    m = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", text.strip())
    if not m:
        return None
    y = int(m.group(1))
    try:
        if m.group(3):
            d = date(y, int(m.group(2)), int(m.group(3)))
            return d, d
        if m.group(2):
            mo = int(m.group(2))
            return date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])
        return date(y, 1, 1), date(y, 12, 31)
    except ValueError:
        return None


def taken_on(text: str | None) -> date | None:
    """The last day a `YYYY`, `YYYY-MM` or `YYYY-MM-DD` value allows; None for anything else."""
    span = period(text)
    return span[1] if span else None


def _photo(r: dict) -> Photo | None:
    try:
        pid = int(r["player_id"])
    except (KeyError, ValueError):
        return None
    lic_url = (r.get("licence_url") or "").strip()
    if lic_url.startswith("http://"):
        lic_url = "https://" + lic_url[len("http://"):]
    lic_url = lic_url.replace("https://www.creativecommons.org/", "https://creativecommons.org/")
    taken_text = (r.get("taken_date") or "").strip()
    return Photo(
        player_id=pid,
        qid=r.get("qid") or "",
        file=r.get("file") or "",
        thumb_url=(r.get("thumb_url_250") or "").strip(),
        thumb_url_small=(r.get("thumb_url_120") or "").strip(),
        author=(r.get("author_text") or "").strip(),
        licence=(r.get("licence") or "").strip(),
        licence_url=lic_url if _LICENCE_URL.match(lic_url) else None,
        taken_text=taken_text,
        taken=taken_on(taken_text),
        commons_page_url=(r.get("commons_page_url") or "").strip(),
        fetched_at=r.get("fetched_at") or "",
        taken_from=(r.get("taken_from") or "").strip(),
    )


def read(path: Path) -> dict[int, list[Photo]]:
    """Every row of a photos file, by player id. A missing file gives no photos."""
    if not path.exists():
        return {}
    with gzip.open(path, "rb") as f:
        text = f.read().decode("utf-8")
    out: dict[int, list[Photo]] = {}
    for r in csv.DictReader(io.StringIO(text)):
        p = _photo(r)
        if p:
            out.setdefault(p.player_id, []).append(p)
    return out


@lru_cache(maxsize=1)
def _pinned() -> dict[int, list[Photo]]:
    return read(settings.root / PINNED)


def _shown(p: Photo) -> bool:
    return (
        licence_ok(p.licence)
        and p.thumb_url.startswith(_UPLOAD)
        and p.thumb_url_small.startswith(_UPLOAD)
        and p.commons_page_url.startswith(_COMMONS)
        and author_ok(p.author)
    )


def rows_for(player_id: int) -> list[Photo]:
    """Every row on file for the player, whatever its licence (for saying why none is shown)."""
    return list(_pinned().get(int(player_id), []))


def photo_for(player_id: int, as_of: date, *, photos: dict[int, list[Photo]] | None = None) -> Photo | None:
    """The player's usable photo nearest before `as_of`: the most recent one taken before it, else the earliest dated
    one on or after it, else an undated one. None when no photo passes the licence, link and author rules."""
    rows = (photos if photos is not None else _pinned()).get(int(player_id), [])
    ok = [p for p in rows if _shown(p)]
    if not ok:
        return None
    before = [p for p in ok if p.when(as_of) == "before"]
    if before:
        return max(before, key=lambda p: (p.taken, p.file))
    dated = [p for p in ok if p.taken is not None]
    if dated:
        return min(dated, key=lambda p: (period(p.taken_text)[0], p.file))
    return min(ok, key=lambda p: p.file)


def why_none(player_id: int, as_of: date | None = None, *, photos: dict[int, list[Photo]] | None = None) -> str:
    """Why `photo_for` gave None: 'none' (no Wikidata image on file), 'licence' (no open licence) or 'unusable'
    (open, but no author to credit or no Commons file link). `as_of` is unused: the date never hides a photo."""
    rows = (photos if photos is not None else _pinned()).get(int(player_id), [])
    if any(licence_ok(p.licence) for p in rows):
        return "unusable"
    return "licence" if rows else "none"
