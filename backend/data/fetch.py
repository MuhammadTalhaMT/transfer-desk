"""Pinned snapshot of the Transfermarkt dataset (dcaribou/transfermarkt-datasets).

`data/manifest.json` pins every table file by sha256. Layout:

    {
      "pinned": "<data_version used by the backtest and by default>",
      "upstream_base": "<URL the files were fetched from>",
      "versions": {
        "<data_version>": {
          "raw_dir": "data/raw",            # relative to the repo root
          "max_valuation_date": "YYYY-MM-DD",
          "files": {"<table>.csv.gz": {"sha256", "bytes", "etag", "last_modified"}}
        }
      }
    }

data_version format: `<max(player_valuations.date)>-<h8>`, for example `2026-06-12-1a2b3c4d`.
The date says how far the snapshot reaches; `h8` is the first 8 hex digits of the sha256 of the
sorted `name:sha256` lines of the table files, so the id is a pure function of file content
(never of the clock) and two different downloads can never share an id.

`game_lineups` is not fetched: nothing in the data layer reads it (starts come from
substitution events), and it is the largest file by far.

External files (EA FC ratings, injuries, Wikidata citizenships, football-data.co.uk results and odds)
are pinned in a separate `external` section of the manifest, so they never change the data_version:

    "external": {
      "raw_dir": "data/raw-ext",
      "files": {"<relative path>": {"url", "sha256", "bytes", "kind", ...}}
    }

`kind` says how a file is made:
- `download`: the bytes at `url` (EA and injuries URLs name an immutable commit).
- `football_data_extra`: football-data.co.uk's cumulative per-country file (Russia, Denmark), which
  gains rows every week and is re-exported with whatever columns the site carries that week. It is
  pinned by `pin: canonical_rows`: `sha256` is of the parsed include-listed odds columns of the rows of
  seasons up to `through_season` (`football_data.canonical_rows_sha256`), not of the bytes, so the pin
  holds while the live file grows or changes layout, and breaks only when a kept value changes.
- `repo_gzip`: a file shipped in the repo at `source` (gzipped), decompressed into the raw-ext
  directory. `sha256` and `bytes` are of the decompressed file. The Wikidata export (CC0) is shipped
  this way because Wikidata is edited every day: a fresh query differs from the pin within minutes, so
  a clean clone could never reproduce it. The default fetch makes no Wikidata network call.

Refreshing Wikidata is opt-in (`tda fetch --refresh-wikidata`, `refresh_wikidata`): it runs the SPARQL
export (`wikidata_export`) into a new file beside the pinned one and prints its sha256. It never
replaces the pinned file; adopting it is a deliberate re-pin (gzip it into `data/pinned/`, run
`pin_external`; the next open of the DuckDB rebuilds it from the new pins).
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

import httpx

from backend.config import settings
from backend.data.football_data import canonical_rows_sha256, parse_football_data

TABLE_FILES: list[str] = [
    "appearances.csv.gz",
    "club_games.csv.gz",
    "clubs.csv.gz",
    "competitions.csv.gz",
    "game_events.csv.gz",
    "games.csv.gz",
    "player_valuations.csv.gz",
    "players.csv.gz",
    "transfers.csv.gz",
]

LATEST = "latest"


class SnapshotMismatch(RuntimeError):
    """A file's sha256 does not match the manifest (upstream changed, or a corrupt download)."""


class NetworkError(RuntimeError):
    """A download failed (connection error, timeout or HTTP error) after its retries. Says nothing about content."""


class ExternalFetchFailed(RuntimeError):
    """One or more external files could not be made to match their pins.

    `failed` maps each file to its error message; `tables` maps it to the table it feeds. `odds_only` is
    True when every failed file feeds `odds`: the DuckDB then builds without the `odds` table.
    """

    def __init__(self, failed: dict[str, str], tables: dict[str, str]):
        self.failed = failed
        self.tables = tables
        super().__init__(f"{len(failed)} external file(s) failed:\n" + "\n".join(failed.values()))

    @property
    def odds_only(self) -> bool:
        return all(self.tables.get(n) == "odds" for n in self.failed)


def default_manifest_path() -> Path:
    return settings.data_dir / "manifest.json"


def load_manifest(path: Path | None = None) -> dict:
    return json.loads(Path(path or default_manifest_path()).read_text())


def save_manifest(manifest: dict, path: Path | None = None) -> None:
    path = Path(path or default_manifest_path())
    tmp = path.with_suffix(f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def content_hash(files: dict[str, dict]) -> str:
    lines = "\n".join(f"{name}:{files[name]['sha256']}" for name in sorted(files))
    return hashlib.sha256(lines.encode()).hexdigest()[:8]


def max_valuation_date(raw_dir: Path) -> str:
    """Max `date` in player_valuations.csv.gz, read with the stdlib so fetch has no DuckDB dependency."""
    with gzip.open(raw_dir / "player_valuations.csv.gz", "rt", encoding="utf-8", newline="") as f:
        rows = csv.reader(f)
        i = next(rows).index("date")
        best = max(row[i] for row in rows)
    return best[:10]


def make_version(raw_dir: Path, files: dict[str, dict]) -> str:
    return f"{max_valuation_date(raw_dir)}-{content_hash(files)}"


def _download(url: str, out: Path) -> dict:
    """Stream `url` to `out` (via a .part file). Returns the upstream ETag and Last-Modified."""
    part = out.with_name(out.name + ".part")
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60.0, read=600.0)) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
        headers = {"etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified")}
    os.replace(part, out)
    return headers


def head_upstream(base_url: str | None = None, names: list[str] | None = None) -> dict[str, dict]:
    """ETag and Last-Modified per file, from HEAD requests. Used to pin and to detect upstream changes."""
    base = base_url or settings.upstream_base
    out = {}
    with httpx.Client(follow_redirects=True, timeout=60.0) as c:
        for name in names or TABLE_FILES:
            r = c.head(base + name)
            r.raise_for_status()
            out[name] = {"etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified")}
    return out


def _ensure_file(dest: Path, name: str, spec: dict, base: str) -> dict | None:
    """Make dest/name match spec['sha256'], downloading only when absent or different.

    Returns the upstream headers when a download happened, else None.
    """
    path = dest / name
    if path.exists() and sha256_file(path) == spec["sha256"]:
        return None
    headers = _download(base + name, path)
    got = sha256_file(path)
    if got != spec["sha256"]:
        path.unlink(missing_ok=True)
        raise SnapshotMismatch(
            f"{name}: downloaded sha256 {got[:12]} does not match the manifest {spec['sha256'][:12]}. "
            "Upstream has changed; fetch with version='latest' to create a new data_version."
        )
    return headers


def fetch_snapshot(
    dest: Path,
    version: str | None = None,
    *,
    manifest_path: Path | None = None,
    base_url: str | None = None,
) -> str:
    """Make `dest` hold the table files of `version` and return its data_version.

    - `version=None`: the pinned version. Files already in `dest` whose sha256 matches are kept,
      so a complete local copy costs no network traffic. Missing or different files are
      downloaded and must match the manifest, else `SnapshotMismatch`.
    - a known version id: same, for that version.
    - `version="latest"`: download every table from upstream into a staging directory, pin it
      as a new version (recording ETag and Last-Modified) unless its content equals a known
      version, and return its id. New versions live in `data/raw-<data_version>/`; `dest` is
      used as the parent of the staging directory. The pinned version is never changed here.
    """
    mpath = Path(manifest_path) if manifest_path else default_manifest_path()
    manifest = load_manifest(mpath)
    base = base_url or manifest.get("upstream_base") or settings.upstream_base
    dest = Path(dest)

    if version == LATEST:
        return _fetch_latest(dest, manifest, mpath, base)

    version = version or manifest["pinned"]
    if version not in manifest["versions"]:
        raise KeyError(f"unknown data_version {version!r}; known: {sorted(manifest['versions'])}")
    entry = manifest["versions"][version]
    dest.mkdir(parents=True, exist_ok=True)
    changed = False
    for name, spec in entry["files"].items():
        headers = _ensure_file(dest, name, spec, base)
        if headers:
            spec.update({k: v for k, v in headers.items() if v})
            changed = True
    if changed:
        save_manifest(manifest, mpath)
    return version


def _fetch_latest(dest: Path, manifest: dict, mpath: Path, base: str) -> str:
    staging = dest.parent / f".staging-{os.getpid()}"
    staging.mkdir(parents=True, exist_ok=True)
    try:
        files = {}
        for name in TABLE_FILES:
            headers = _download(base + name, staging / name)
            p = staging / name
            files[name] = {"sha256": sha256_file(p), "bytes": p.stat().st_size, **headers}
        version = make_version(staging, files)
        if version in manifest["versions"]:
            return version
        raw_dir = settings.data_dir / f"raw-{version}"
        os.replace(staging, raw_dir)
        manifest["versions"][version] = {
            "raw_dir": _rel(raw_dir),
            "max_valuation_date": version[:10],
            "files": files,
        }
        save_manifest(manifest, mpath)
        return version
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(settings.root))
    except ValueError:
        return str(p)


def pin_local(raw_dir: Path | None = None, *, with_headers: bool = True, manifest_path: Path | None = None) -> str:
    """Pin the files already in `raw_dir` as the pinned version (one-off, run when the snapshot is chosen).

    The manifest's `external` section, if any, is kept as it is.
    """
    raw_dir = Path(raw_dir or settings.raw_dir)
    files = {}
    for name in TABLE_FILES:
        p = raw_dir / name
        files[name] = {"sha256": sha256_file(p), "bytes": p.stat().st_size, "etag": None, "last_modified": None}
    if with_headers:
        for name, h in head_upstream().items():
            files[name].update(h)
    version = make_version(raw_dir, files)
    manifest = {
        "pinned": version,
        "pinned_on": date.today().isoformat(),
        "upstream_base": settings.upstream_base,
        "versions": {version: {"raw_dir": _rel(raw_dir), "max_valuation_date": version[:10], "files": files}},
    }
    mpath = Path(manifest_path or default_manifest_path())
    if mpath.exists() and "external" in (old := load_manifest(mpath)):
        manifest["external"] = old["external"]
    save_manifest(manifest, manifest_path)
    return version


# ---------------------------------------------------------------------------------------------------
# External files (pinned in the manifest's `external` section; they never change the data_version)
# ---------------------------------------------------------------------------------------------------

USER_AGENT = "transfer-decision-agent-data-fetch/0.1 (football transfer backtest; python-httpx)"
EXTERNAL_RAW_DIR = "data/raw-ext"

EA_FILE = "ea/male_players_legacy.csv"
EA_URL = (
    "https://huggingface.co/datasets/jsulz/FIFA23/resolve/0b74dbfc434808cf5573f0f11f4c977185bd0e0c/"
    "male_players%20(legacy).csv"
)
INJURIES_FILE = "injuries/player_injuries_updated_20260929.csv"
INJURIES_URL = (
    "https://raw.githubusercontent.com/salimt/football-datasets/da9227e1f42baf74561324290dbf1ad2e3c00edd/"
    "datalake/transfermarkt/player_injuries/player_injuries_updated_20260929.csv"
)
WIKIDATA_FILE = "wikidata/wikidata_citizenship.csv"
WIKIDATA_PINNED = "data/pinned/wikidata_citizenship.csv.gz"  # in git, relative to the repo root
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
CANONICAL_ROWS = "canonical_rows"  # `pin` value of a file pinned by its parsed rows, not its bytes

# football-data.co.uk division code -> competition_id in the snapshot. 13 of the 14 covered leagues:
# Ukraine (UKR1) has no football-data.co.uk file.
FOOTBALL_DATA_LEAGUES: dict[str, str] = {
    "E0": "GB1",
    "SP1": "ES1",
    "I1": "IT1",
    "D1": "L1",
    "F1": "FR1",
    "N1": "NL1",
    "B1": "BE1",
    "P1": "PO1",
    "G1": "GR1",
    "SC0": "SC1",
    "T1": "TR1",
}
# Cumulative per-country files ("extra leagues"), closing odds only, no shots.
FOOTBALL_DATA_EXTRA: dict[str, str] = {"RUS": "RU1", "DNK": "DK1"}
FOOTBALL_DATA_SEASONS: list[int] = list(range(2012, 2026))  # start years: 2012/13 to 2025/26
FOOTBALL_DATA_BASE = "https://football-data.co.uk"
# Last season kept from the cumulative per-country files: the newest season pinned for the main leagues.
FOOTBALL_DATA_THROUGH = f"{FOOTBALL_DATA_SEASONS[-1]}/{FOOTBALL_DATA_SEASONS[-1] + 1}"


def season_code(start_year: int) -> str:
    """2018 -> '1819', football-data.co.uk's folder name for the 2018/19 season."""
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def football_data_file(code: str, start_year: int | None = None) -> str:
    return f"football-data/{code}.csv" if start_year is None else f"football-data/{code}_{season_code(start_year)}.csv"


def external_specs() -> dict[str, dict]:
    """Every external file `tda fetch` provides: relative path -> {url, kind, table, ...}. Hashes live in the manifest."""
    specs: dict[str, dict] = {
        EA_FILE: {"url": EA_URL, "kind": "download", "table": "ea_players"},
        INJURIES_FILE: {"url": INJURIES_URL, "kind": "download", "table": "injuries"},
        WIKIDATA_FILE: {
            "url": WIKIDATA_SPARQL,  # origin; the default fetch reads `source`, never the endpoint
            "kind": "repo_gzip",
            "source": WIKIDATA_PINNED,
            "table": "wikidata_citizenship",
        },
    }
    for year in FOOTBALL_DATA_SEASONS:
        for code in FOOTBALL_DATA_LEAGUES:
            specs[football_data_file(code, year)] = {
                "url": f"{FOOTBALL_DATA_BASE}/mmz4281/{season_code(year)}/{code}.csv",
                "kind": "download",
                "table": "odds",
            }
    for code in FOOTBALL_DATA_EXTRA:
        specs[football_data_file(code)] = {
            "url": f"{FOOTBALL_DATA_BASE}/new/{code}.csv",
            "kind": "football_data_extra",
            "table": "odds",
            "through_season": FOOTBALL_DATA_THROUGH,
            "pin": CANONICAL_ROWS,
            "fd_div": code,
            "competition_id": FOOTBALL_DATA_EXTRA[code],
        }
    return specs


def external_dir(manifest: dict | None = None) -> Path:
    raw = (manifest or load_manifest()).get("external", {}).get("raw_dir", EXTERNAL_RAW_DIR)
    p = Path(raw)
    return p if p.is_absolute() else settings.root / p


def _client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=httpx.Timeout(60.0, read=600.0),
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
    )


DOWNLOAD_ATTEMPTS = 3  # one try and two retries, for a dropped connection, a timeout or a 5xx
DOWNLOAD_RETRY_WAIT_S = 3.0


def _get_bytes(client: httpx.Client, url: str, out: Path) -> None:
    """Download `url` to `out`, retrying transport errors and 5xx. Raises `NetworkError` when it gives up."""
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with client.stream("GET", url) as r:
                if r.status_code < 500:
                    r.raise_for_status()
                    with open(out, "wb") as f:  # reopened on every try, so no partial bytes carry over
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                    return
                reason = f"HTTP {r.status_code}"
        except httpx.HTTPStatusError as exc:  # 4xx: retrying will not help
            raise NetworkError(f"GET {url}: HTTP {exc.response.status_code}") from exc
        except httpx.TransportError as exc:
            reason = f"{type(exc).__name__}: {exc}"
        if attempt < DOWNLOAD_ATTEMPTS:
            time.sleep(DOWNLOAD_RETRY_WAIT_S * attempt)
    raise NetworkError(f"GET {url}: {reason} after {DOWNLOAD_ATTEMPTS} tries")


def short_digest(d: str) -> str:
    """A digest for an error message: the first 12 hex digits of a sha256, else the whole text (an
    'unparseable (<reason>)' digest is never cut short)."""
    return d[:12] if len(d) == 64 and all(c in "0123456789abcdef" for c in d) else d


def digest(path: Path, spec: dict) -> str:
    """The value a pinned external file's `sha256` is compared with: the canonical rows digest for a file
    pinned `canonical_rows`, else the sha256 of its bytes. A file that no longer parses gives 'unparseable'."""
    if spec.get("pin") != CANONICAL_ROWS:
        return sha256_file(path)
    try:
        rows = parse_football_data(
            Path(path).read_bytes(), spec["fd_div"], spec["competition_id"], None, spec["through_season"]
        )
    except (ValueError, IndexError, csv.Error) as exc:
        return f"unparseable ({exc})"
    return canonical_rows_sha256(rows)


# --- Wikidata: Transfermarkt player id (P2446) -> every non-deprecated citizenship (P27) -------------

WIKIDATA_ITEMS_QUERY = "SELECT ?item ?tm WHERE { ?item wdt:P2446 ?tm . }"
# All P27 statements, not only the best-ranked ones (`wdt:P27` hides normal-rank values when one is
# preferred), for a batch of items. One query over all 221k items ran 37 to 70 s against the service's
# 60 s limit and was cut short twice in a row on 26 Nov 2026, so items are looked up in batches.
WIKIDATA_CITIZENSHIP_QUERY = """SELECT ?item ?country WHERE {
  VALUES ?item { %s }
  ?item p:P27 ?st .
  ?st ps:P27 ?country ; wikibase:rank ?rank .
  FILTER(?rank != wikibase:DeprecatedRank)
}"""
WIKIDATA_BATCH = 20_000
WIKIDATA_COUNTRY_QUERY = """SELECT ?country ?iso ?label WHERE {
  VALUES ?country { %s }
  OPTIONAL { ?country wdt:P297 ?iso . }
  OPTIONAL { ?country rdfs:label ?label . FILTER(lang(?label) = "en") }
}"""
WIKIDATA_COLUMNS = ["tm_player_id", "wikidata_qid", "citizenship_qid", "citizenship_label", "citizenship_iso2"]
_ENTITY = "http://www.wikidata.org/entity/"
# The query service allows about 60 s of query time per minute per client and answers 429 with a
# Retry-After beyond that (1000 s seen on 26 Nov 2026), so queries are spaced out.
WIKIDATA_PAUSE_S = 5.0
WIKIDATA_MAX_RETRY_WAIT_S = 120.0
WIKIDATA_RETRY_WAIT_S = 20.0


class _Transient(Exception):
    """A query failure worth one more try: a cut-short result, a dropped connection, a 5xx or a short 429.
    `wait` is the server's Retry-After, when it sent one."""

    def __init__(self, reason: str, wait: float = 0.0):
        super().__init__(reason)
        self.wait = wait


def _sparql_once(client: httpx.Client, query: str) -> list[dict[str, str]]:
    try:
        r = client.post(
            WIKIDATA_SPARQL, data={"query": query}, headers={"Accept": "text/csv"}, timeout=httpx.Timeout(30.0, read=180.0)
        )
    except httpx.TransportError as exc:
        raise _Transient(f"connection failed: {exc}") from exc
    if r.status_code == 429 or r.status_code >= 500:
        wait = float(r.headers.get("retry-after") or WIKIDATA_RETRY_WAIT_S)
        if wait > WIKIDATA_MAX_RETRY_WAIT_S:
            raise NetworkError(
                f"Wikidata query service rate limit: HTTP {r.status_code}, Retry-After {wait:.0f} s. "
                "Run `tda fetch` again after that time."
            )
        raise _Transient(f"HTTP {r.status_code}", wait)
    r.raise_for_status()
    rows = list(csv.DictReader(r.text.splitlines()))
    # A query that times out after streaming has begun still returns 200, with the CSV cut short and
    # the error text appended. Such a result must never be written as an export.
    bad = next((i for i, row in enumerate(rows) if None in row or None in row.values()), None)
    if bad is not None:
        raise _Transient(
            f"malformed result: row {bad + 2} of {len(rows) + 1} is incomplete ({str(rows[bad])[:120]}), "
            "the query most likely timed out on the server"
        )
    return rows


def _sparql(client: httpx.Client, query: str, attempts: int = 3) -> list[dict[str, str]]:
    """Run `query`, retrying transient failures. Raises `NetworkError` with the last reason otherwise."""
    for attempt in range(attempts):
        try:
            return _sparql_once(client, query)
        except _Transient as exc:
            reason = str(exc)
            if attempt < attempts - 1:
                time.sleep(max(exc.wait, WIKIDATA_RETRY_WAIT_S))
    raise NetworkError(
        f"Wikidata returned a malformed result or no result after {attempts} tries ({reason}). "
        f"Query starts {query[:40]!r}. The query service is overloaded; run `tda fetch` again later."
    )


def _qid(uri: str) -> str:
    return uri.removeprefix(_ENTITY)


def wikidata_rows(items: list[dict], citizenships: list[dict], countries: list[dict]) -> list[list[str]]:
    """Canonical rows from the three query results: entity prefixes stripped, duplicates dropped, sorted.

    An item with no citizenship keeps one row with empty citizenship fields, so coverage can be measured.
    A country with several ISO codes keeps them joined by '|'.
    """
    by_item: dict[str, set[str]] = {}
    for r in citizenships:
        by_item.setdefault(_qid(r["item"]), set()).add(_qid(r["country"]))
    labels: dict[str, set[str]] = {}
    isos: dict[str, set[str]] = {}
    for r in countries:
        c = _qid(r["country"])
        if r.get("label"):
            labels.setdefault(c, set()).add(r["label"])
        if r.get("iso"):
            isos.setdefault(c, set()).add(r["iso"])
    rows = set()
    for r in items:
        item, tm = _qid(r["item"]), r["tm"].strip()
        for c in sorted(by_item.get(item, set())) or [""]:
            rows.add((tm, item, c, "|".join(sorted(labels.get(c, ()))), "|".join(sorted(isos.get(c, ())))))
    return sorted(rows, key=lambda t: (int(t[0]) if t[0].isdigit() else 10**18, t))


def write_wikidata_csv(rows: list[list[str]], out: Path) -> None:
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(WIKIDATA_COLUMNS)
        w.writerows(rows)


def wikidata_export(client: httpx.Client, out: Path, pause: float = WIKIDATA_PAUSE_S) -> None:
    """Run the queries (items, their citizenships in batches, country labels) and write the canonical CSV."""
    items = _sparql(client, WIKIDATA_ITEMS_QUERY)
    item_ids = sorted({_qid(r["item"]) for r in items})
    cits: list[dict] = []
    for i in range(0, len(item_ids), WIKIDATA_BATCH):
        time.sleep(pause)
        batch = " ".join(f"wd:{q}" for q in item_ids[i : i + WIKIDATA_BATCH])
        cits += _sparql(client, WIKIDATA_CITIZENSHIP_QUERY % batch)
    time.sleep(pause)
    qids = sorted({_qid(r["country"]) for r in cits})
    countries = _sparql(client, WIKIDATA_COUNTRY_QUERY % " ".join(f"wd:{q}" for q in qids)) if qids else []
    write_wikidata_csv(wikidata_rows(items, cits, countries), out)


def _produce(client: httpx.Client, spec: dict, out: Path) -> None:
    kind = spec["kind"]
    if kind == "download":
        _get_bytes(client, spec["url"], out)
    elif kind == "football_data_extra":
        _get_bytes(client, spec["url"], out)  # kept whole; the season filter is applied when parsing
    elif kind == "repo_gzip":
        with gzip.open(settings.root / spec["source"], "rb") as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
    else:
        raise ValueError(f"unknown external file kind {kind!r}")


def _ensure_external(dest: Path, name: str, spec: dict, client: httpx.Client) -> bool:
    """Make dest/name match spec['sha256'] (see `digest`). Returns True when it had to be (re)made.

    A made file whose digest differs from the pin is kept beside it as `<name>.rejected-<sha8 of its
    bytes>` for inspection and `SnapshotMismatch` is raised: new upstream content is never loaded silently.
    A download failure raises `NetworkError`.
    """
    path = dest / name
    if path.exists() and digest(path, spec) == spec["sha256"]:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        _produce(client, spec, part)
        got = digest(part, spec)
        if got != spec["sha256"]:
            rejected = path.with_name(f"{path.name}.rejected-{sha256_file(part)[:8]}")
            os.replace(part, rejected)
            hint = (
                f"The shipped {spec['source']} does not match the manifest; restore it from git."
                if spec["kind"] == "repo_gzip"
                else "Upstream has changed since the pin; re-pin on purpose with backend.data.fetch.pin_external()."
            )
            raise SnapshotMismatch(
                f"{name}: digest {short_digest(got)} does not match the pinned {spec['sha256'][:12]} "
                f"(new content kept at {rejected.name}). {hint}"
            )
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
    return True


def fetch_external(dest: Path | None = None, *, manifest_path: Path | None = None, log=None) -> dict[str, int]:
    """Make the raw-ext directory hold every pinned external file. Files whose sha256 already matches cost no
    network. Work runs on 8 threads over one keep-alive client. Wikidata comes from the repo, not the network.

    Returns counts {"kept", "fetched"}. Raises `ExternalFetchFailed` (every failed file with its
    `SnapshotMismatch` or `NetworkError` message, and whether only `odds` files failed) when any file could
    not be made to match its pin, and `KeyError` when the manifest has no external pins.
    """
    manifest = load_manifest(manifest_path)
    if "external" not in manifest:
        raise KeyError("data/manifest.json has no `external` section; pin the external files with pin_external()")
    files = manifest["external"]["files"]
    dest = Path(dest) if dest else external_dir(manifest)
    t0 = time.perf_counter()
    errors: dict[str, str] = {}
    made = 0
    with _client() as client:

        def one(name: str) -> bool:
            return _ensure_external(dest, name, files[name], client)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {n: pool.submit(one, n) for n in sorted(files)}
        for n, fut in futures.items():
            try:
                made += fut.result()
            except Exception as exc:  # noqa: BLE001 - every failure is reported together below
                errors[n] = str(exc) if str(exc).startswith(n) else f"{n}: {exc}"
    if log:
        log(
            f"external files: {len(files) - made - len(errors)} kept, {made} fetched, {len(errors)} failed "
            f"in {time.perf_counter() - t0:.0f}s"
        )
    if errors:
        raise ExternalFetchFailed(errors, {n: files[n].get("table", "") for n in errors})
    return {"kept": len(files) - made, "fetched": made}


def refresh_wikidata(dest: Path | None = None, *, log=print) -> tuple[Path, str]:
    """Opt-in: run the live SPARQL export into `<raw-ext>/wikidata/wikidata_citizenship.refreshed-<date>.csv`.

    Returns the new file and its sha256. The pinned file and the manifest are left as they are; adopting the
    refresh is a deliberate re-pin (gzip it to data/pinned/, then `pin_external()`).
    """
    dest = Path(dest) if dest else external_dir()
    out = dest / "wikidata" / f"wikidata_citizenship.refreshed-{datetime.now().date().isoformat()}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    try:
        with _client() as client:
            wikidata_export(client, part)
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    digest = sha256_file(out)
    pinned = load_manifest()["external"]["files"][WIKIDATA_FILE]["sha256"]
    if log:
        same = "same as the pin" if digest == pinned else f"differs from the pinned {pinned[:12]}"
        log(f"wikidata refresh: {out} sha256 {digest} ({same}); the pin is unchanged")
    return out, digest


def write_pinned_gzip(src: Path, dest: Path) -> None:
    """Gzip `src` to `dest` with a zero mtime and no file name, so the same CSV always gives the same bytes."""
    with open(src, "rb") as f, open(dest, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        shutil.copyfileobj(f, gz, 1 << 20)


def pins_digest(manifest_path: Path | None = None) -> str:
    """sha256 of the manifest's content pins only: the pinned version id, the sha256 of each of its table files,
    and the sha256 of each external file with their `external_hash`, serialised with sorted keys.

    Cache keys (backtest bundles and checkpoints, cohorts, agent bundles) include it, so a re-pin of any file
    invalidates them, while `tda fetch` writing back an ETag or Last-Modified, `pinned_on`, `bytes` or a new
    layout of the JSON does not. A missing manifest gives 'no-manifest'.
    """
    path = Path(manifest_path or default_manifest_path())
    if not path.exists():
        return "no-manifest"
    m = load_manifest(path)
    pinned = m.get("pinned")
    ext = m.get("external", {}).get("files", {})
    pins = {
        "pinned": pinned,
        "files": {n: f["sha256"] for n, f in m.get("versions", {}).get(pinned, {}).get("files", {}).items()},
        "external": {n: f["sha256"] for n, f in ext.items()},
        "external_hash": content_hash(ext) if ext else None,
    }
    return hashlib.sha256(json.dumps(pins, sort_keys=True).encode()).hexdigest()


def external_hash(manifest: dict | None = None) -> str:
    """First 8 hex digits of the sha256 of the sorted `name:sha256` lines of the external pins."""
    return content_hash((manifest or load_manifest())["external"]["files"])


def pin_external(src_dir: Path | None = None, *, manifest_path: Path | None = None) -> dict:
    """Pin the external files already in `src_dir` (one-off, run when the files are chosen).

    Every file of `external_specs()` must be present. Writes the manifest's `external` section and
    returns it. The DuckDB is rebuilt from the new pins on its next open (`duck.stale_reason`).
    """
    mpath = Path(manifest_path or default_manifest_path())
    manifest = load_manifest(mpath)
    src = Path(src_dir) if src_dir else external_dir(manifest)
    files = {}
    for name, spec in external_specs().items():
        p = src / name
        if not p.exists():
            raise FileNotFoundError(p)
        files[name] = {**spec, "sha256": digest(p, spec), "bytes": p.stat().st_size}
    manifest["external"] = {
        "raw_dir": EXTERNAL_RAW_DIR,
        "pinned_on": datetime.now().date().isoformat(),
        "files": files,
    }
    save_manifest(manifest, mpath)
    return manifest["external"]
