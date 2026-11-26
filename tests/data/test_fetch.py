"""External file pins: manifest coverage, offline verification, the Wikidata and football-data transforms.

Every test here runs offline: the network is replaced by a function that fails the test if called.
"""

from __future__ import annotations

import csv
import dataclasses
import json
import re
from datetime import date

import pytest

import backend.data.fetch as fetch
from backend.config import settings
from backend.data.citation import DATASET_URL, EXTERNAL_SOURCES, source_url
from backend.data.duck import EXTERNAL_TABLES, parse_football_data


def _manifest() -> dict:
    return json.loads((settings.data_dir / "manifest.json").read_text(encoding="utf-8"))


def test_manifest_pins_every_external_file():
    files = _manifest()["external"]["files"]
    specs = fetch.external_specs()
    assert set(files) == set(specs)
    # EA, injuries, Wikidata, 11 main leagues x 14 seasons, Russia and Denmark
    assert len(specs) == 3 + 11 * 14 + 2
    for name, spec in specs.items():
        pin = files[name]
        assert re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]), name
        assert pin["bytes"] > 0, name
        assert {k: pin[k] for k in spec} == spec, name
    assert {p["table"] for p in files.values()} == set(EXTERNAL_TABLES)


def test_pinned_urls_are_immutable():
    """EA and injuries are pinned to a commit, not to a branch that can move."""
    assert re.search(r"/resolve/[0-9a-f]{40}/", fetch.EA_URL)
    assert re.search(r"/football-datasets/[0-9a-f]{40}/", fetch.INJURIES_URL)


def test_football_data_covers_13_leagues_and_14_seasons():
    comps = set(fetch.FOOTBALL_DATA_LEAGUES.values()) | set(fetch.FOOTBALL_DATA_EXTRA.values())
    assert comps == {"GB1", "ES1", "IT1", "L1", "FR1", "NL1", "BE1", "PO1", "GR1", "SC1", "TR1", "RU1", "DK1"}
    assert "UKR1" not in comps  # football-data.co.uk has no Ukrainian file
    assert fetch.FOOTBALL_DATA_SEASONS[0] == 2012 and fetch.FOOTBALL_DATA_SEASONS[-1] == 2025
    assert fetch.season_code(2018) == "1819" and fetch.season_code(2099) == "9900"


def test_citation_dump_omits_an_empty_licence():
    """Snapshot citations serialise exactly as before the licence field (stored rows and golden fixtures)."""
    from backend.data.citation import Citation

    c = Citation(table="players", key="k", as_of=date(2022, 7, 1), data_version="v")
    assert c.model_dump_json() == (
        '{"table":"players","key":"k","as_of":"2022-07-01","data_version":"v",'
        '"url":"https://github.com/dcaribou/transfermarkt-datasets"}'
    )
    odds = Citation(table="odds", key="k", as_of=date(2022, 7, 1), data_version="v")
    assert odds.url == source_url("odds") and odds.licence == EXTERNAL_SOURCES["odds"].licence
    assert Citation.model_validate_json(odds.model_dump_json()) == odds
    assert Citation(**c.model_dump(mode="json")) == c


def test_citation_licence_follows_the_url():
    """An explicit url never pairs with another source's licence note."""
    from backend.data.citation import Citation

    kw = {"key": "k", "as_of": date(2022, 7, 1), "data_version": "v"}
    assert Citation(table="odds", url=DATASET_URL, **kw).licence is None
    wd = EXTERNAL_SOURCES["wikidata_citizenship"]
    assert Citation(table="players", url=wd.url, **kw).licence == wd.licence


def test_every_external_table_has_a_source():
    for table in EXTERNAL_TABLES:
        src = EXTERNAL_SOURCES[table]
        assert src.url.startswith("https://") and src.origin and src.licence
        assert source_url(table) == src.url
    assert source_url("players") == DATASET_URL


@pytest.fixture
def offline(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(fetch, "_get_bytes", no_network)
    monkeypatch.setattr(fetch, "_sparql", no_network)


def test_fetch_external_keeps_matching_files_offline(offline):
    assert fetch.fetch_external() == {"kept": len(fetch.external_specs()), "fetched": 0}


def _tiny_manifest(tmp_path, name: str, spec: dict, content: bytes) -> tuple:
    m = _manifest()
    m["external"] = {
        "raw_dir": str(tmp_path / "ext"),
        "files": {name: {**spec, "sha256": fetch.hashlib.sha256(content).hexdigest(), "bytes": len(content)}},
    }
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(m))
    return mpath, tmp_path / "ext"


def test_fetch_external_downloads_missing_and_rejects_changed(tmp_path, monkeypatch):
    name = "football-data/E0_1819.csv"
    mpath, ext = _tiny_manifest(tmp_path, name, fetch.external_specs()[name], b"pinned")
    served = {"body": b"pinned"}
    calls = []

    def fake_get(client, url, out):
        calls.append(url)
        out.write_bytes(served["body"])

    monkeypatch.setattr(fetch, "_get_bytes", fake_get)
    assert fetch.fetch_external(manifest_path=mpath) == {"kept": 0, "fetched": 1}
    assert (ext / name).read_bytes() == b"pinned"
    assert calls == ["https://football-data.co.uk/mmz4281/1819/E0.csv"]

    # upstream changed: the new bytes are kept aside, never loaded, and the error says so
    (ext / name).unlink()
    served["body"] = b"changed"
    with pytest.raises(fetch.ExternalFetchFailed, match="does not match the pinned") as err:
        fetch.fetch_external(manifest_path=mpath)
    assert err.value.odds_only and list(err.value.failed) == [name]
    assert not (ext / name).exists()
    assert list((ext / "football-data").glob("E0_1819.csv.rejected-*"))


def _no_network(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(fetch, "_get_bytes", fail)
    monkeypatch.setattr(fetch, "_sparql", fail)
    monkeypatch.setattr(fetch, "wikidata_export", fail)
    monkeypatch.setattr(fetch.httpx.Client, "send", fail)  # every httpx request, the SPARQL POST included


def test_clean_clone_gets_wikidata_without_the_network(tmp_path, monkeypatch):
    """The default fetch decompresses the shipped export; it never calls the SPARQL endpoint."""
    name = fetch.WIKIDATA_FILE
    m = _manifest()
    m["external"]["files"] = {name: m["external"]["files"][name]}
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(m))
    _no_network(monkeypatch)
    dest = tmp_path / "ext"
    assert fetch.fetch_external(dest, manifest_path=mpath) == {"kept": 0, "fetched": 1}
    assert fetch.sha256_file(dest / name) == m["external"]["files"][name]["sha256"]
    assert (settings.root / fetch.WIKIDATA_PINNED).exists()


def test_shipped_wikidata_mismatch_fails_loudly(tmp_path, monkeypatch):
    name = fetch.WIKIDATA_FILE
    spec = {**fetch.external_specs()[name], "source": "pinned/w.csv.gz"}
    mpath, ext = _tiny_manifest(tmp_path, name, spec, b"tm_player_id\n1\n")
    (tmp_path / "pinned").mkdir()
    fetch.write_pinned_gzip(_write(tmp_path / "w.csv", b"tm_player_id\n2\n"), tmp_path / "pinned" / "w.csv.gz")
    monkeypatch.setattr(fetch, "settings", dataclasses.replace(fetch.settings, root=tmp_path))
    _no_network(monkeypatch)
    with pytest.raises(fetch.ExternalFetchFailed, match="restore it from git") as err:
        fetch.fetch_external(manifest_path=mpath)
    assert not err.value.odds_only  # a core file: `tda fetch` exits 1
    assert not (ext / name).exists()


def test_refresh_wikidata_writes_a_new_file_and_keeps_the_pin(tmp_path, monkeypatch):
    before = (settings.data_dir / "manifest.json").read_bytes()
    monkeypatch.setattr(fetch, "wikidata_export", lambda client, out: out.write_bytes(b"tm_player_id\n9\n"))
    lines = []
    out, digest = fetch.refresh_wikidata(tmp_path, log=lines.append)
    assert out.parent == tmp_path / "wikidata" and out.name.startswith("wikidata_citizenship.refreshed-")
    assert digest == fetch.sha256_file(out) and digest in lines[0] and "differs from the pinned" in lines[0]
    assert (settings.data_dir / "manifest.json").read_bytes() == before


def test_pinned_gzip_is_reproducible(tmp_path):
    src = _write(tmp_path / "a.csv", b"x\n1\n")
    fetch.write_pinned_gzip(src, tmp_path / "1.gz")
    fetch.write_pinned_gzip(src, tmp_path / "2.gz")
    assert (tmp_path / "1.gz").read_bytes() == (tmp_path / "2.gz").read_bytes()


def _write(path, data: bytes):
    path.write_bytes(data)
    return path


def test_wikidata_rows_are_canonical():
    e = "http://www.wikidata.org/entity/"
    items = [{"item": e + "Q2", "tm": "20"}, {"item": e + "Q1", "tm": "3"}, {"item": e + "Q3", "tm": "100"}]
    cits = [
        {"item": e + "Q2", "country": e + "Q183"},
        {"item": e + "Q2", "country": e + "Q38"},
        {"item": e + "Q2", "country": e + "Q183"},  # the same value stated twice
    ]
    countries = [
        {"country": e + "Q183", "iso": "DE", "label": "Germany"},
        {"country": e + "Q38", "iso": "IT", "label": "Italy"},
    ]
    rows = fetch.wikidata_rows(items, cits, countries)
    assert rows == [
        ("3", "Q1", "", "", ""),
        ("20", "Q2", "Q183", "Germany", "DE"),
        ("20", "Q2", "Q38", "Italy", "IT"),
        ("100", "Q3", "", "", ""),
    ]
    # order of the query results does not change the output
    assert fetch.wikidata_rows(items[::-1], cits[::-1], countries[::-1]) == rows


def test_pinned_wikidata_file_is_canonical():
    path = fetch.external_dir() / fetch.WIKIDATA_FILE
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0] == fetch.WIKIDATA_COLUMNS
    body = [tuple(r) for r in rows[1:]]
    assert body == sorted(set(body), key=lambda t: (int(t[0]) if t[0].isdigit() else 10**18, t))


RUS_HEADER = "﻿Country,League,Season,Date,Time,Home,Away,HG,AG,Res,PSCH,PSCD,PSCA,AvgCH,AvgCD,AvgCA\r\n"
RUS_ROWS = [
    "Russia,Premier League,2012/2013,20/07/2012,17:00,Zenit,Spartak,2,1,H,1.9,3.4,4.2,1.85,3.3,4.1\r\n",
    "Russia,Premier League,2025/2026,20/07/2025,17:00,CSKA,Lokomotiv,0,0,D,2.5,3.1,2.9,2.4,3.0,2.8\r\n",
]
RUS_SPEC = {"pin": "canonical_rows", "fd_div": "RUS", "competition_id": "RU1", "through_season": "2025/2026"}


def _rus_digest(tmp_path, text: str) -> str:
    return fetch.digest(_write(tmp_path / "RUS.csv", text.encode()), RUS_SPEC)


def test_parse_drops_seasons_after_through_season():
    data = (RUS_HEADER + "".join(RUS_ROWS) + RUS_ROWS[1].replace("2025/2026", "2026/2027")).encode()
    rows = parse_football_data(data, "RUS", "RU1", None, "2025/2026")
    assert [r["season"] for r in rows] == [2012, 2025]


def test_canonical_pin_ignores_layout_and_new_seasons(tmp_path):
    """RUS.csv and DNK.csv grow every week and change layout; their pin holds unless a kept value changes."""
    pinned = _rus_digest(tmp_path, RUS_HEADER + "".join(RUS_ROWS))
    later_season = RUS_ROWS[1].replace("2025/2026", "2026/2027").replace("CSKA", "Rostov")
    assert _rus_digest(tmp_path, RUS_HEADER + "".join(RUS_ROWS) + later_season) == pinned
    # an unrelated column added, rows reordered, LF line endings, no BOM
    extra = RUS_HEADER.lstrip("﻿").replace("Res,", "Res,Referee,").replace("\r\n", "\n")
    moved = [r.replace(",H,", ",H,X,").replace(",D,", ",D,Y,").replace("\r\n", "\n") for r in RUS_ROWS[::-1]]
    assert _rus_digest(tmp_path, extra + "".join(moved)) == pinned
    # a kept value changes: the pin breaks
    assert _rus_digest(tmp_path, RUS_HEADER + RUS_ROWS[0].replace(",2,1,H,", ",3,1,H,") + RUS_ROWS[1]) != pinned
    assert _rus_digest(tmp_path, RUS_HEADER + RUS_ROWS[0].replace(",1.9,", ",1.95,") + RUS_ROWS[1]) != pinned
    assert _rus_digest(tmp_path, RUS_HEADER + RUS_ROWS[0]) != pinned  # a kept row dropped
    assert _rus_digest(tmp_path, "Country,League\nRussia,Premier League\n").startswith("unparseable")


def test_extra_league_files_are_pinned_by_canonical_rows():
    files = _manifest()["external"]["files"]
    for code, comp in fetch.FOOTBALL_DATA_EXTRA.items():
        pin = files[fetch.football_data_file(code)]
        assert (pin["pin"], pin["fd_div"], pin["competition_id"]) == ("canonical_rows", code, comp)
        assert pin["through_season"] == fetch.FOOTBALL_DATA_THROUGH == "2025/2026"
    assert all("pin" not in p for n, p in files.items() if p["kind"] != "football_data_extra")


@pytest.mark.parametrize("body", [b"", b"\xef\xbb\xbf"], ids=["empty", "bom-only"])
def test_empty_extra_league_file_is_refetched(tmp_path, monkeypatch, body):
    """An empty or BOM-only RUS.csv is unparseable, so `_ensure_external` downloads it again."""
    good = (RUS_HEADER + "".join(RUS_ROWS)).encode()
    name = fetch.football_data_file("RUS")
    spec = {**fetch.external_specs()[name], "sha256": fetch.digest(_write(tmp_path / "good.csv", good), RUS_SPEC)}
    dest = tmp_path / "ext"
    (dest / "football-data").mkdir(parents=True)
    (dest / name).write_bytes(body)
    assert fetch.digest(dest / name, spec).startswith("unparseable (empty file)")
    calls = []
    monkeypatch.setattr(fetch, "_get_bytes", lambda client, url, out: calls.append(url) or out.write_bytes(good))
    assert fetch._ensure_external(dest, name, spec, client=None) is True
    assert calls == [spec["url"]] and (dest / name).read_bytes() == good


class _Served:
    """httpx transport answering from a list of replies: a status code, or an exception to raise."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0

    def client(self):
        def handle(request):
            self.calls += 1
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return fetch.httpx.Response(reply, content=b"body-%d" % self.calls)

        return fetch.httpx.Client(transport=fetch.httpx.MockTransport(handle))


def test_download_retries_transient_errors(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(fetch.time, "sleep", waits.append)
    served = _Served([503, fetch.httpx.ConnectError("reset"), 200])
    out = tmp_path / "f.csv"
    fetch._get_bytes(served.client(), "https://example.invalid/f.csv", out)
    assert out.read_bytes() == b"body-3" and served.calls == 3 and len(waits) == 2


def test_download_gives_up_with_a_network_error(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    served = _Served([502, 502, 502])
    with pytest.raises(fetch.NetworkError, match="HTTP 502 after 3 tries"):
        fetch._get_bytes(served.client(), "https://example.invalid/f.csv", tmp_path / "f.csv")
    served = _Served([404])
    with pytest.raises(fetch.NetworkError, match="HTTP 404"):
        fetch._get_bytes(served.client(), "https://example.invalid/f.csv", tmp_path / "f.csv")
    assert served.calls == 1  # a 4xx is not retried
    assert not issubclass(fetch.NetworkError, fetch.SnapshotMismatch)


def test_network_failure_is_reported_as_network_not_content(tmp_path, monkeypatch):
    name = "ea/male_players_legacy.csv"
    mpath, ext = _tiny_manifest(tmp_path, name, fetch.external_specs()[name], b"pinned")

    def down(client, url, out):
        raise fetch.NetworkError(f"GET {url}: ConnectError after 3 tries")

    monkeypatch.setattr(fetch, "_get_bytes", down)
    with pytest.raises(fetch.ExternalFetchFailed, match="ConnectError after 3 tries") as err:
        fetch.fetch_external(manifest_path=mpath)
    assert not err.value.odds_only and "does not match" not in str(err.value)


def test_parse_football_data_formats():
    main = (
        "﻿Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HS,AS,HST,AST,BbAvH,BbAvD,BbAvA,PSCH,PSCD,PSCA,,\r\n"
        "E0,18/08/12,Arsenal,Sunderland,0,0,D,14,3,4,1,1.3,5.2,10.5,1.31,5.5,11.4,,\r\n"
        ",,,,,,,,,,,,,,,,,,\r\n"
    ).encode()
    (r,) = parse_football_data(main, "E0", "GB1", 2012)
    assert r["date"] == date(2012, 8, 18) and r["season"] == 2012
    assert (r["home_team"], r["home_goals"], r["home_shots"], r["result"]) == ("Arsenal", 0, 14, "D")
    assert r["ps_close_home"] == 1.31 and r["avg_home"] == 1.3 and r["avg_close_home"] is None

    extra = (
        "Country,League,Season,Date,Time,Home,Away,HG,AG,Res,PSCH,PSCD,PSCA,AvgCH,AvgCD,AvgCA\r\n"
        "Denmark,Superliga ,2019/2020,12/07/2019,18:00,K\xf8benhavn,Aarhus,2,1,H,1.5,4.2,6.1,1.48,4.1,5.9\r\n"
    ).encode("latin-1")
    (r,) = parse_football_data(extra, "DNK", "DK1", None)
    assert r["season"] == 2019 and r["date"] == date(2019, 7, 12)
    assert r["home_team"] == "K\xf8benhavn" and r["away_goals"] == 1 and r["home_shots"] is None
    assert r["avg_close_away"] == 5.9


def test_pin_local_keeps_the_external_section(tmp_path):
    import gzip

    raw = tmp_path / "raw"
    raw.mkdir()
    for name in fetch.TABLE_FILES:
        body = "player_id,date\n1,2026-06-12\n" if name == "player_valuations.csv.gz" else "x\n1\n"
        with gzip.open(raw / name, "wt") as f:
            f.write(body)
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps({"external": {"raw_dir": "data/raw-ext", "files": {"a": {"sha256": "0" * 64}}}}))
    fetch.pin_local(raw, with_headers=False, manifest_path=mpath)
    m = json.loads(mpath.read_text(encoding="utf-8"))
    assert m["external"]["files"] == {"a": {"sha256": "0" * 64}}
    assert m["pinned"].startswith("2026-06-12-")


def test_odds_codes_map_to_snapshot_leagues(con):
    """Each football-data.co.uk league lines up with the snapshot's league games. Top-five seasons match one
    for one; elsewhere football-data also holds the play-off and split rounds that Transfermarkt files apart,
    so it can only have more."""
    rows = con.execute(
        """
        with g as (select competition_id, season, count(*) n from games
                   where competition_type = 'domestic_league' group by all),
             o as (select competition_id, season, count(*) n from odds group by all)
        select o.competition_id, o.season, o.n, coalesce(g.n, 0) from o left join g using (competition_id, season)
        """
    ).fetchall()
    assert len(rows) == 13 * 14
    for comp, season, n_odds, n_games in rows:
        assert n_odds >= n_games > 0, (comp, season)
        if comp in {"GB1", "ES1", "IT1", "L1", "FR1"}:
            assert n_odds == n_games, (comp, season)


def test_truncated_sparql_result_is_rejected(monkeypatch):
    """A server-side timeout mid-stream returns 200 with a cut-short CSV; it must not become an export."""

    class Resp:
        status_code = 200
        headers: dict = {}
        text = "item,country\nhttp://www.wikidata.org/entity/Q1,http://www.wikidata.org/entity/Q183\nQ2\n"

        def raise_for_status(self):
            pass

    class Client:
        def post(self, *args, **kwargs):
            return Resp()

    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="malformed result"):
        fetch._sparql(Client(), "SELECT")


def test_short_429_waits_for_retry_after(monkeypatch):
    """A 429 within the retry cap is retried only after the server's Retry-After, never sooner."""
    waits = []
    monkeypatch.setattr(fetch.time, "sleep", waits.append)
    replies = iter([(429, {"retry-after": "90"}, ""), (200, {}, "item,tm\nQ1,1\n")])

    class Client:
        def post(self, *args, **kwargs):
            code, headers, text = next(replies)
            r = type("R", (), {"status_code": code, "headers": headers, "text": text})()
            r.raise_for_status = lambda: None
            return r

    assert fetch._sparql(Client(), "SELECT") == [{"item": "Q1", "tm": "1"}]
    assert waits == [90.0]
