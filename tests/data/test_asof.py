"""As-of discipline for the candidate pool, history, adaptation and price proxies.

Every test runs on the pinned snapshot. Dates are chosen so the answers can be
checked by hand against the raw rows.
"""

from __future__ import annotations

import json
import shutil
from datetime import date

import duckdb
import pandas as pd
import pytest

from backend.config import settings
from backend.data.adaptation import PRIOR_STRENGTH, adaptation_movers, adaptation_rate
from backend.data.asof import candidate_pool, cite, player_history
from backend.data.citation import Citation
from backend.data.duck import TABLES, data_version_of, pinned_version, snapshot_db_path
from backend.data.fetch import fetch_snapshot
from backend.data.price import fee_sample, fee_value_ratio, price_eur
from backend.data.schema import CANDIDATE_COLUMNS

AS_OF = date(2022, 7, 1)


@pytest.fixture(scope="module")
def pool(con):
    return candidate_pool(con, AS_OF, ["Left-Back"], "ES1", 900)


def test_pool_columns(pool):
    assert list(pool.columns) == CANDIDATE_COLUMNS
    assert len(pool) > 100
    assert pool["player_id"].is_unique
    assert set(pool["sub_position"]) == {"Left-Back"}
    assert (pool["prev_minutes"] >= 900).all()
    in_target = pool["league_id"] == "ES1"
    assert in_target.any() and pool.loc[in_target, "adaptation_rate"].isna().all()
    assert (pool.loc[in_target, "adaptation_n"] == 0).all()
    assert pool.loc[~in_target, "adaptation_rate"].between(0, 1).all()


def test_pool_without_league_hint(con):
    p = candidate_pool(con, AS_OF, ["Left-Back", "Right-Back"], None, 0)
    assert list(p.columns) == CANDIDATE_COLUMNS
    assert set(p["sub_position"]) == {"Left-Back", "Right-Back"}
    assert p["adaptation_rate"].isna().all() and (p["adaptation_n"] == 0).all()


def test_pool_no_future_valuation(con, pool):
    expected = con.execute(
        """
        select player_id, arg_max(market_value_in_eur, date) as mv, max(date) as d
        from player_valuations where date < ? group by player_id
        """,
        [AS_OF],
    ).df()
    merged = pool.merge(expected, on="player_id", how="left", validate="one_to_one")
    assert merged["mv"].notna().all()
    assert (merged["mv_eur"] == merged["mv"]).all()
    days = (pd.Timestamp(AS_OF) - pd.to_datetime(merged["d"])).dt.days
    assert (merged["days_since_valuation"] == days).all()
    assert (merged["days_since_valuation"] > 0).all()


def test_pool_age_at_as_of(con, pool):
    dob = con.execute("select player_id, date_of_birth from players").df()
    merged = pool.merge(dob, on="player_id")
    age = (pd.Timestamp(AS_OF) - pd.to_datetime(merged["date_of_birth"])).dt.days / 365.25
    assert ((merged["age"] - age).abs() < 1e-6).all()


def test_pool_price_is_proxy(con, pool):
    ratio = fee_value_ratio(con, AS_OF)
    assert ((pool["price_eur"] - pool["mv_eur"] * ratio).abs() < 1e-6).all()
    assert price_eur(1_000_000, ratio) == pytest.approx(1_000_000 * ratio)


def test_asof_club_historical(con):
    # Joselu (81999) was on loan from Hoffenheim at Eintracht Frankfurt in 2013-14: the
    # 2013-11-05 valuation row, the 2013-07-02 transfer and every 2013-14 appearance carry
    # Frankfurt (club 24). The brief expected Hoffenheim at 2014-01-01; no leak-free source
    # supports that, so the check covers both dates the raw rows do support.
    before_loan = player_history(con, 81999, date(2013, 7, 1))
    assert before_loan["club_name"] == "TSG 1899 Hoffenheim"
    assert before_loan["club_id"] == 533
    assert before_loan["league_id"] == "L1"
    on_loan = player_history(con, 81999, date(2014, 1, 1))
    assert on_loan["club_name"] == "Eintracht Frankfurt"
    assert on_loan["club_id"] == 24
    assert {a["club_id"] for a in on_loan["appearances"] if a["date"] >= date(2013, 7, 1)} == {24}


def test_player_history_strictly_before(con):
    as_of = date(2014, 1, 1)
    h = player_history(con, 81999, as_of)
    assert h["valuations"] and h["appearances"]
    assert max(v["date"] for v in h["valuations"]) < as_of
    assert max(a["date"] for a in h["appearances"]) < as_of
    assert all(t["date"] < as_of for t in h["transfers"])
    assert h["citations"] and all(isinstance(c, Citation) for c in h["citations"])
    assert {c.data_version for c in h["citations"]} == {data_version_of(con)}
    assert {c.as_of for c in h["citations"]} == {as_of}


def test_cite():
    c = cite("player_valuations", "player_id=81999;date=2013-11-05", date(2014, 1, 1), "v1")
    assert isinstance(c, Citation)
    assert (c.table, c.key, c.as_of, c.data_version) == ("player_valuations", "player_id=81999;date=2013-11-05", date(2014, 1, 1), "v1")


def _poisoned(con, as_of: date) -> duckdb.DuckDBPyConnection:
    """Same snapshot, but every transfer and valuation dated on or after `as_of` is rewritten
    to be wildly different: fees x1000, destinations moved into LaLiga clubs, values x1000."""
    path = snapshot_db_path(data_version_of(con))
    p = duckdb.connect()
    p.execute(f"attach '{path}' as snap (read_only)")
    for t in TABLES + ["meta"]:
        if t not in ("transfers", "player_valuations"):
            p.execute(f"create view {t} as select * from snap.{t}")
    d = as_of.isoformat()
    p.execute(
        f"""
        create view transfers as
        select * from snap.transfers where transfer_date < date '{d}'
        union all
        select * replace (transfer_fee * 1000 + 1e9 as transfer_fee, 418 as to_club_id)
        from snap.transfers where transfer_date >= date '{d}'
        """
    )
    p.execute(
        f"""
        create view player_valuations as
        select * from snap.player_valuations where date < date '{d}'
        union all
        select * replace (market_value_in_eur * 1000 + 1 as market_value_in_eur, 'ES1' as player_club_domestic_competition_id)
        from snap.player_valuations where date >= date '{d}'
        """
    )
    return p


@pytest.mark.parametrize("as_of", [date(2019, 7, 1), date(2022, 7, 1)])
def test_transfers_filtered(con, as_of):
    sample = fee_sample(con, as_of)
    assert len(sample) > 1000
    assert sample["transfer_date"].max() < pd.Timestamp(as_of)
    movers = adaptation_movers(con, "ES1", as_of)
    assert len(movers) > 100
    assert movers["transfer_date"].max() < pd.Timestamp(as_of)
    # every counted season finished before as_of
    season_end = pd.to_datetime((movers["season"] + 1).astype(str) + "-07-01")
    assert (season_end <= pd.Timestamp(as_of)).all()

    poisoned = _poisoned(con, as_of)
    try:
        assert fee_value_ratio(poisoned, as_of) == fee_value_ratio(con, as_of)
        for src in ("GB1", "IT1", "NONE"):
            assert adaptation_rate(poisoned, src, "ES1", as_of) == adaptation_rate(con, src, "ES1", as_of)
        a = candidate_pool(poisoned, as_of, ["Left-Back"], "ES1", 900)
        b = candidate_pool(con, as_of, ["Left-Back"], "ES1", 900)
        pd.testing.assert_frame_equal(a, b)
    finally:
        poisoned.close()


def test_adaptation_reference(con):
    m = adaptation_movers(con, "ES1", date(2024, 7, 1))
    m = m[m["season"].between(2015, 2023)]
    gb = m[m["source_league"] == "GB1"]
    assert abs(len(gb) - 173) <= 10
    assert abs(gb["reached_900"].mean() - 0.58) <= 0.05


def test_adaptation_shrinkage(con):
    as_of = date(2022, 7, 1)
    m = adaptation_movers(con, "ES1", as_of)
    pooled = m["reached_900"].mean()
    gb = m[m["source_league"] == "GB1"]
    rate, n = adaptation_rate(con, "GB1", "ES1", as_of)
    assert n == len(gb)
    assert rate == pytest.approx((gb["reached_900"].sum() + PRIOR_STRENGTH * pooled) / (n + PRIOR_STRENGTH))
    # an unseen source falls back to the pooled rate with n = 0
    rate0, n0 = adaptation_rate(con, "XX9", "ES1", as_of)
    assert n0 == 0 and rate0 == pytest.approx(pooled)


def test_pool_early_as_of(con):
    # Task 5 trains on cohorts years before the test date, so the pool must work from the data start.
    p = candidate_pool(con, date(2013, 7, 1), ["Centre-Back"], "ES1", 900)
    assert len(p) > 100 and p["price_eur"].notna().all()


def test_fee_value_ratio_range(con):
    for year in range(2018, 2024):
        r = fee_value_ratio(con, date(year, 7, 1))
        assert 0.5 < r < 2.0


def test_fetch_skips_when_pinned_files_match(monkeypatch):
    import backend.data.fetch as fetch

    def boom(*args, **kwargs):
        raise AssertionError("network used although local files match the manifest")

    monkeypatch.setattr(fetch, "_download", boom)
    assert fetch_snapshot(settings.raw_dir) == pinned_version()


def test_fetch_downloads_missing_and_verifies(tmp_path, monkeypatch):
    import backend.data.fetch as fetch

    manifest = json.loads((settings.data_dir / "manifest.json").read_text())
    v = manifest["pinned"]
    entry = manifest["versions"][v]
    entry["files"] = {"competitions.csv.gz": entry["files"]["competitions.csv.gz"]}
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    calls = []

    def fake_download(url, out):
        calls.append(url)
        shutil.copyfile(settings.raw_dir / "competitions.csv.gz", out)
        return {"etag": '"x"', "last_modified": "Mon, 01 Jan 2026 00:00:00 GMT"}

    monkeypatch.setattr(fetch, "_download", fake_download)
    dest = tmp_path / "raw"
    assert fetch_snapshot(dest, manifest_path=mpath) == v
    assert calls == [settings.upstream_base + "competitions.csv.gz"]
    assert (dest / "competitions.csv.gz").exists()

    # a corrupted local file is re-downloaded; a corrupted download is rejected
    (dest / "competitions.csv.gz").write_bytes(b"corrupt")

    def bad_download(url, out):
        out.write_bytes(b"still corrupt")
        return {}

    monkeypatch.setattr(fetch, "_download", bad_download)
    with pytest.raises(fetch.SnapshotMismatch):
        fetch_snapshot(dest, manifest_path=mpath)


def test_fetch_latest_same_content_returns_pinned(tmp_path, monkeypatch):
    import backend.data.fetch as fetch

    manifest = json.loads((settings.data_dir / "manifest.json").read_text())
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))

    def fake_download(url, out):
        shutil.copyfile(settings.raw_dir / url.rsplit("/", 1)[1], out)
        return {"etag": '"x"', "last_modified": None}

    monkeypatch.setattr(fetch, "_download", fake_download)
    before = sorted(p.name for p in settings.data_dir.iterdir())
    assert fetch_snapshot(tmp_path / "raw", "latest", manifest_path=mpath) == manifest["pinned"]
    assert sorted(p.name for p in settings.data_dir.iterdir()) == before
    assert json.loads(mpath.read_text()) == manifest
    assert not any(tmp_path.glob(".staging-*"))
