"""Building the DuckDB from the external pins: every file verified, odds never block the core tables, and a
database built from other pins (or without odds that now match) is rebuilt.

The build tests run on a tiny synthetic manifest (one core file, one main-league and one extra-league odds
file) with the snapshot tables left out, so they take milliseconds and never touch the real database.
"""

from __future__ import annotations

import json

import duckdb
import pytest
from typer.testing import CliRunner

import backend.data.duck as duck
import backend.data.fetch as fetch
from backend.cli import app

INJURIES = "player_id,season_name,injury_reason,from_date,end_date,days_missed,games_missed\n7,20/21,Knee,2020-08-01,2020-09-01,31,4\n"
E0 = "Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,PSCH,PSCD,PSCA\nE0,18/08/18,Arsenal,Sunderland,2,0,H,1.3,5.2,10.5\n"
DNK = "Country,League,Season,Date,Home,Away,HG,AG,Res,PSCH,PSCD,PSCA\nDenmark,Superliga,2018/2019,13/07/2018,FCK,AGF,1,1,D,1.5,4.2,6.1\n"


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    """A manifest pinning injuries, E0 2018/19 and DNK, with `duck` pointed at it and at those three files."""
    ext = tmp_path / "ext"
    for name, text in [
        (fetch.INJURIES_FILE, INJURIES),
        (fetch.football_data_file("E0", 2018), E0),
        (fetch.football_data_file("DNK"), DNK),
    ]:
        (ext / name).parent.mkdir(parents=True, exist_ok=True)
        (ext / name).write_text(text)
    specs = fetch.external_specs()
    files = {}
    for name in [fetch.INJURIES_FILE, fetch.football_data_file("E0", 2018), fetch.football_data_file("DNK")]:
        files[name] = {**specs[name], "sha256": fetch.digest(ext / name, specs[name]), "bytes": 1}
    manifest = {"external": {"raw_dir": str(ext), "files": files}}
    monkeypatch.setattr(duck, "load_manifest", lambda path=None: manifest)
    monkeypatch.setattr(duck, "INCLUDE", {})
    monkeypatch.setattr(duck, "EXTERNAL_INCLUDE", {"injuries": duck.EXTERNAL_INCLUDE["injuries"]})
    monkeypatch.setattr(duck, "FOOTBALL_DATA_LEAGUES", {"E0": "GB1"})
    monkeypatch.setattr(duck, "FOOTBALL_DATA_EXTRA", {"DNK": "DK1"})
    monkeypatch.setattr(duck, "FOOTBALL_DATA_SEASONS", [2018])
    return manifest, ext


def _build(tmp_path, name="t.duckdb"):
    con = duckdb.connect(str(tmp_path / name))
    try:
        duck.build_tables(con, "v-test", tmp_path)
        tables = {r[0] for r in con.execute("show tables").fetchall()}
        meta = dict(con.execute("select key, value from meta").fetchall())
    finally:
        con.close()
    return tables, meta


def test_build_with_every_pin_matching(tiny, tmp_path):
    manifest, _ = tiny
    tables, meta = _build(tmp_path)
    assert tables == {"injuries", "odds", "meta"}
    assert meta == {"data_version": "v-test", "external_hash": fetch.external_hash(manifest), "odds_status": "complete"}


def test_changed_odds_file_builds_without_odds(tiny, tmp_path):
    """A kept DNK value changed upstream: the core tables still build, `odds` is left out and meta says why."""
    _, ext = tiny
    (ext / fetch.football_data_file("DNK")).write_text(DNK.replace(",1,1,D,", ",2,1,H,"))
    (ext / fetch.football_data_file("E0", 2018)).unlink()
    tables, meta = _build(tmp_path)
    assert tables == {"injuries", "meta"}
    assert meta["odds_status"] == "missing: football-data/DNK.csv, football-data/E0_1819.csv"


def test_extra_league_layout_change_keeps_odds(tiny, tmp_path):
    """The weekly re-export adds a season and a column: the canonical pin holds and odds still build."""
    _, ext = tiny
    grown = DNK.replace("Res,", "Res,Referee,").replace(",D,", ",D,X,")
    grown += "Denmark,Superliga,2026/2027,17/07/2026,FCK,OB,3,0,H,X,1.2,6.0,9.0\n"
    (ext / fetch.football_data_file("DNK")).write_text(grown)
    tables, meta = _build(tmp_path)
    assert "odds" in tables and meta["odds_status"] == "complete"


def test_changed_core_file_stops_the_build(tiny, tmp_path):
    _, ext = tiny
    (ext / fetch.INJURIES_FILE).write_text(INJURIES.replace(",31,", ",32,"))
    with pytest.raises(fetch.SnapshotMismatch, match=r"(?s)run `tda fetch`.*injuries/player_injuries.*is not the pinned"):
        _build(tmp_path)


@pytest.mark.parametrize("body", [b"", b"\xef\xbb\xbf"], ids=["empty", "bom-only"])
def test_empty_extra_league_file_builds_without_odds(tiny, tmp_path, body):
    """An empty DNK.csv (an interrupted copy of raw-ext, say) is reported as an odds problem, never a crash."""
    manifest, ext = tiny
    (ext / fetch.football_data_file("DNK")).write_bytes(body)
    problems = duck.external_problems(ext, manifest["external"]["files"])
    assert problems == {"football-data/DNK.csv": "digest unparseable (empty file) is not the pinned "
                        + manifest["external"]["files"]["football-data/DNK.csv"]["sha256"][:12]}  # fmt: skip
    tables, meta = _build(tmp_path)
    assert tables == {"injuries", "meta"}
    assert meta["odds_status"] == "missing: football-data/DNK.csv"


# --- materialise: rebuild when the pins differ, or when odds were missing and now match ----------------


@pytest.fixture
def fake_build(tiny, tmp_path, monkeypatch):
    """`materialise` at a tmp path, with a build that records each call and writes the given meta."""
    manifest, ext = tiny
    path = tmp_path / "snap.duckdb"
    builds = []
    next_meta = {"external_hash": fetch.external_hash(manifest), "odds_status": "complete"}

    def build(con, version, raw, ext=None):
        builds.append(version)
        con.execute("create table meta(key varchar, value varchar)")
        con.executemany("insert into meta values (?, ?)", list(next_meta.items()))

    monkeypatch.setattr(duck, "snapshot_db_path", lambda version: path)
    monkeypatch.setattr(duck, "raw_dir_for", lambda version: tmp_path)
    monkeypatch.setattr(duck, "build_tables", build)
    return path, builds, next_meta, ext


def _write_meta(path, **meta):
    path.unlink(missing_ok=True)
    con = duckdb.connect(str(path))
    con.execute("create table meta(key varchar, value varchar)")
    con.executemany("insert into meta values (?, ?)", list(meta.items()))
    con.close()


def test_materialise_reuses_a_current_database(fake_build):
    path, builds, meta, _ = fake_build
    duck.materialise("v")
    assert builds == ["v"]  # absent: built
    duck.materialise("v")
    assert builds == ["v"]  # same pins, odds complete: reused


def test_materialise_rebuilds_when_the_pins_change(fake_build):
    path, builds, meta, _ = fake_build
    _write_meta(path, external_hash="0ld0ld00", odds_status="complete")
    assert "manifest pins" in duck.stale_reason(path)
    duck.materialise("v")
    assert builds == ["v"] and duck.stale_reason(path) is None
    assert not list(path.parent.glob("snap.duckdb.tmp-*"))


def test_materialise_rebuilds_once_missing_odds_match(fake_build):
    path, builds, meta, ext = fake_build
    dnk = ext / fetch.football_data_file("DNK")
    good = dnk.read_text(encoding="utf-8")
    _write_meta(path, external_hash=meta["external_hash"], odds_status="missing: football-data/DNK.csv")
    dnk.write_text(good.replace(",1,1,D,", ",2,1,H,"))  # still wrong: nothing to gain from a rebuild
    assert duck.stale_reason(path) is None
    duck.materialise("v")
    assert builds == []
    dnk.write_text(good)  # a later `tda fetch` got it right
    assert "now match" in duck.stale_reason(path)
    duck.materialise("v")
    assert builds == ["v"]


def test_failed_rebuild_leaves_no_tmp_file(fake_build, monkeypatch):
    path, builds, meta, _ = fake_build
    _write_meta(path, external_hash="0ld0ld00", odds_status="complete")

    def broken(con, version, raw, ext=None):
        con.execute("create table half(x int)")
        raise fetch.SnapshotMismatch("injuries: digest differs")

    monkeypatch.setattr(duck, "build_tables", broken)
    with pytest.raises(fetch.SnapshotMismatch):
        duck.materialise("v")
    assert sorted(p.name for p in path.parent.glob("snap.duckdb*")) == ["snap.duckdb"]
    assert duck.meta_of(path)["external_hash"] == "0ld0ld00"  # the old database is kept, still stale


def test_pinned_database_matches_the_manifest(con):
    """The DuckDB the tests and the app read was built from the manifest's external pins, with every odds file."""
    meta = dict(con.execute("select key, value from meta").fetchall())
    assert meta["external_hash"] == fetch.external_hash(fetch.load_manifest())
    assert meta["odds_status"] == "complete"
    assert duck.stale_reason(duck.snapshot_db_path(meta["data_version"])) is None


# --- `tda fetch` exit codes ----------------------------------------------------------------------------


@pytest.fixture
def cli(monkeypatch, tmp_path):
    from backend.config import settings

    built = []
    meta = {"odds_status": "complete"}
    monkeypatch.setattr(fetch, "fetch_snapshot", lambda dest, version=None: "v-test")
    monkeypatch.setattr(duck, "materialise", lambda v: built.append(v) or settings.root / "data" / "x.duckdb")
    monkeypatch.setattr(duck, "meta_of", lambda path: meta)

    def fail_with(failed: dict[str, str]):
        tables = {n: fetch.external_specs()[n]["table"] for n in failed}
        monkeypatch.setattr(fetch, "fetch_external", lambda log=None: (_ for _ in ()).throw(fetch.ExternalFetchFailed(failed, tables)))

    return built, fail_with, meta


def test_fetch_exits_0_when_only_odds_fail(cli):
    built, fail_with, meta = cli
    fail_with({"football-data/RUS.csv": "football-data/RUS.csv: GET ...: HTTP 503 after 3 tries"})
    meta["odds_status"] = "missing: football-data/RUS.csv"
    r = CliRunner().invoke(app, ["fetch"])
    assert r.exit_code == 0, r.output
    assert built == ["v-test"]
    assert "no odds table (odds_status: missing: football-data/RUS.csv)" in r.output


def test_fetch_reports_what_the_database_holds(cli):
    """An odds file failed, but the current database is an earlier build with every odds file: say that,
    not 'built without the odds table'."""
    built, fail_with, meta = cli
    fail_with({"football-data/RUS.csv": "football-data/RUS.csv: HTTP 503"})
    r = CliRunner().invoke(app, ["fetch"])
    assert r.exit_code == 0, r.output
    assert "no odds table" not in r.output
    assert "football-data/RUS.csv" in r.output and "odds_status: complete" in r.output


def test_fetch_exits_1_when_a_core_file_fails(cli):
    built, fail_with, _ = cli
    fail_with({
        "football-data/RUS.csv": "football-data/RUS.csv: HTTP 503",
        fetch.EA_FILE: f"{fetch.EA_FILE}: sha256 differs",
    })  # fmt: skip
    r = CliRunner().invoke(app, ["fetch"])
    assert r.exit_code == 1 and built == []


def test_refresh_failure_exits_1_without_a_traceback(cli, monkeypatch):
    monkeypatch.setattr(fetch, "fetch_external", lambda log=None: {"kept": 1, "fetched": 0})

    def down(log=None):
        raise fetch.NetworkError("Wikidata query service rate limit: HTTP 429, Retry-After 1000 s")

    monkeypatch.setattr(fetch, "refresh_wikidata", down)
    r = CliRunner().invoke(app, ["fetch", "--refresh-wikidata"])
    assert r.exit_code == 1
    assert "Wikidata refresh failed" in r.output and "Retry-After 1000 s" in r.output
    assert r.exception is None or isinstance(r.exception, SystemExit)


def _pins_manifest(snap_sha="a" * 64, ext_sha="1" * 64, etag="e1", modified="Mon, 01 Jun 2026 00:00:00 GMT"):
    return {
        "pinned": "2026-06-12-c629edba",
        "pinned_on": "2026-06-12",
        "versions": {
            "2026-06-12-c629edba": {
                "raw_dir": "data/raw",
                "files": {"players.csv.gz": {"sha256": snap_sha, "bytes": 9, "etag": etag, "last_modified": modified}},
            }
        },
        "external": {"raw_dir": "data/raw-ext", "files": {"odds/a.csv": {"sha256": ext_sha, "bytes": 3}}},
    }


def test_pins_digest_follows_pins_not_headers(tmp_path):
    """A re-pin (a snapshot or external sha256) changes it; `tda fetch` writing back an ETag or Last-Modified,
    `pinned_on` or the JSON layout does not."""
    path = tmp_path / "manifest.json"

    def digest(m: dict, indent=None) -> str:
        path.write_text(json.dumps(m, indent=indent))
        return fetch.pins_digest(path)

    base = digest(_pins_manifest())
    assert digest(_pins_manifest(etag="e2", modified="Tue, 02 Jun 2026 00:00:00 GMT"), indent=2) == base
    assert digest({**_pins_manifest(), "pinned_on": "2026-11-26"}) == base
    assert digest(_pins_manifest(snap_sha="b" * 64)) != base
    assert digest(_pins_manifest(ext_sha="2" * 64)) != base
    assert fetch.pins_digest(tmp_path / "absent.json") == "no-manifest"


@pytest.mark.parametrize(
    "module, key",
    [
        ("backend.backtest.run", "_source_hash"),  # backtest bundles, window checkpoints, sweep
        ("backend.models.cohorts", "_source_hash"),  # cohort cache
        ("backend.tools.registry", "model_code_hash"),  # agent bundles
    ],
)
def test_cache_keys_follow_pins_not_headers(tmp_path, monkeypatch, module, key):
    """Every cache key that depends on the data includes `fetch.pins_digest`."""
    import dataclasses
    import importlib

    mod = importlib.import_module(module)
    path = tmp_path / "manifest.json"
    monkeypatch.setattr(mod, "settings", dataclasses.replace(mod.settings, data_dir=tmp_path))

    def k(m: dict) -> str:
        path.write_text(json.dumps(m))
        return getattr(mod, key)()

    base = k(_pins_manifest())
    assert k(_pins_manifest(etag="e2")) == base
    assert k(_pins_manifest(ext_sha="2" * 64)) != base


def test_source_hash_reads_the_real_manifest():
    import backend.backtest.run as run

    assert len(run._source_hash()) == 12
