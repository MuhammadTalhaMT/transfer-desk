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
from backend.data.duck import EXTERNAL_TABLES, TABLES, data_version_of, pinned_version, snapshot_db_path
from backend.data.fetch import fetch_snapshot
from backend.data.price import fee_sample, fee_value_ratio, price_eur, proxy_price
from backend.data.schema import CANDIDATE_COLUMNS
from tests.poison import POISON_OPEN, poisoned_view_sql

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
    """The pool prices a player as proxy_price does (same PRICE_MODEL, no buyer)."""
    sample = pool.head(40)
    pp = proxy_price(con, sample["player_id"].astype(int).tolist(), AS_OF).set_index("player_id")["price_eur"]
    assert sample["price_eur"].tolist() == pytest.approx(pp.loc[sample["player_id"]].tolist(), rel=1e-9)
    ratio = fee_value_ratio(con, AS_OF)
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


def _latest_event_clubs(con, as_of: date) -> pd.DataFrame:
    """Independent recount: clubs at each player's latest dated transfer or appearance before as_of."""
    return con.execute(
        """
        with ev as (
            select player_id, transfer_date as d, to_club_id as c from transfers where transfer_date < $a
            union all
            select player_id, date, player_club_id from appearances where date < $a
        )
        select player_id, list(c) as clubs from ev
        where (player_id, d) in (select player_id, max(d) from ev group by 1)
        group by 1
        """,
        {"a": as_of},
    ).df()


@pytest.mark.parametrize("as_of", [date(2015, 7, 1), date(2022, 7, 1)])
def test_pool_club_is_asof_club(con, as_of):
    pool = candidate_pool(con, as_of, [], None, 900)
    j = pool.merge(_latest_event_clubs(con, as_of), on="player_id", how="left", validate="one_to_one")
    disagree = [r.player_id for r in j.itertuples() if r.club_id not in list(r.clubs)]
    assert disagree == []
    # league is the club's domestic league at as_of: a covered league for almost every pooled player
    assert pool["league_id"].notna().mean() > 0.95


@pytest.mark.parametrize(
    "player_id,as_of,club_id,club_name,league_id",
    [
        (50202, date(2015, 7, 1), 631, "Chelsea FC", "GB1"),  # Eden Hazard, before the 2019 move to Real Madrid
        (69751, date(2022, 7, 1), 131, "FC Barcelona", "ES1"),  # Jordi Alba, before Inter Miami
        (131789, date(2015, 7, 1), 533, "TSG 1899 Hoffenheim", "L1"),  # Firmino, Liverpool move dated 2015-07-01
    ],
)
def test_asof_club_not_present_day(con, player_id, as_of, club_id, club_name, league_id):
    h = player_history(con, player_id, as_of)
    assert (h["club_id"], h["club_name"], h["league_id"]) == (club_id, club_name, league_id)
    row = candidate_pool(con, as_of, [], None, 0).set_index("player_id").loc[player_id]
    assert (row["club_id"], row["club_name"], row["league_id"]) == (club_id, club_name, league_id)
    assert h["valuations"][-1]["club_id"] == club_id


def test_same_day_transfer_chain_ends_at_the_last_club(con):
    # Player 436833 has two transfers dated 2016-05-01: 16083 to 55974, then 55974 to 21829 (signed
    # and loaned out the same day). The as-of club is the end of the chain, 21829, not the
    # pass-through club 55974 (which has the higher club id). No appearances in 2016.
    as_of = date(2016, 7, 1)
    h = player_history(con, 436833, as_of)
    assert h["club_id"] == 21829
    assert [v["club_id"] for v in h["valuations"] if v["date"] == date(2016, 5, 27)] == [21829]
    row = candidate_pool(con, as_of, [], None, 0).set_index("player_id")
    if 436833 in row.index:
        assert row.loc[436833, "club_id"] == 21829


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


POISON = {
    # table: (date column, replacement applied to rows dated on or after as_of)
    "transfers": ("transfer_date", "transfer_fee * 1000 + 1e9 as transfer_fee, 418 as to_club_id"),
    "player_valuations": ("date", "market_value_in_eur * 1000 + 1 as market_value_in_eur"),
    "appearances": ("date", "418 as player_club_id, minutes_played + 5000 as minutes_played"),
    "games": ("date", "'ES1' as competition_id, 'domestic_league' as competition_type"),
    "game_events": ("date", "null as player_in_id"),
    # external tables (wikidata_citizenship is undated and passed through)
    "ea_players": ("fifa_update_date", "overall * 0 + 99 as overall, value_eur * 1000 + 1 as value_eur, 418 as club_team_id"),
    "injuries": ("from_date", "days_missed + 1000 as days_missed, games_missed + 100 as games_missed"),
    "odds": ("date", "home_goals + 9 as home_goals, ps_close_home * 0 + 1.01 as ps_close_home"),
}


POISONED_SUFFIX = "-poisoned"


def _unpoisoned(obj, con):
    """`obj` (JSON-able) with the poisoned data_version written back as the clean one."""
    clean = data_version_of(con)
    return json.loads(json.dumps(obj, default=str).replace(clean + POISONED_SUFFIX, clean))


def _poisoned(con, as_of: date) -> duckdb.DuckDBPyConnection:
    """Same snapshot, but every transfer, valuation, appearance, game and event dated on or after
    `as_of` is rewritten to be wildly different (fees x1000 and moves into Real Madrid, values
    x1000, appearances for Real Madrid with +5000 minutes, every game a LaLiga game), and so is every
    EA edition, injury and odds row dated on or after it (rating 99 at Real Madrid, +1000 days out,
    +9 home goals), and every injury still open on `as_of` (end and days out rewritten, so a reader
    must clip at `as_of`). External tables absent from the snapshot (odds left out of a build) are skipped.

    Its meta table reports data_version + POISONED_SUFFIX, so any cache keyed by data version (the
    fee model's, `fee_model._model_cache`) never serves a clean entry to it, nor it to a clean one.
    """
    path = snapshot_db_path(data_version_of(con))
    p = duckdb.connect()
    p.execute(f"attach '{path}' as snap (read_only)")
    d = as_of.isoformat()
    present = {r[0] for r in p.execute("select table_name from duckdb_tables() where database_name = 'snap'").fetchall()}
    for t in TABLES + [t for t in EXTERNAL_TABLES if t in present]:
        p.execute(poisoned_view_sql(t, d, POISON, POISON_OPEN))
    p.execute(
        f"""
        create view meta as
        select * replace (case when key = 'data_version' then value || '{POISONED_SUFFIX}' else value end as value)
        from snap.meta
        """
    )
    return p


# table -> an as-of read over the poisoned columns, filtered the way data-leakage.md says
EXTERNAL_ASOF_READS = {
    "ea_players": "select sofifa_id, arg_max(overall, fifa_update_date), arg_max(value_eur, fifa_update_date), "
    "arg_max(club_team_id, fifa_update_date) from ea_players where fifa_update_date < date '{d}' group by all order by 1",
    "injuries": "select player_id, count(*), sum(least(coalesce(end_date, date '{d}'), date '{d}') - from_date), "
    "sum(days_missed) filter (where end_date < date '{d}') from injuries where from_date < date '{d}' "
    "group by all order by 1",
    "odds": "select competition_id, sum(home_goals), sum(ps_close_home) from odds where date < date '{d}' "
    "group by all order by 1",
}


def test_poison_rewrites_open_injuries_including_null_end():
    """Rows that started before the cutoff and end on or after it, or have no end, are rewritten; closed rows
    are kept; rows starting on or after the cutoff get the future poison."""
    p = duckdb.connect()
    p.execute("attach ':memory:' as snap")
    p.execute("create table snap.injuries(player_id int, from_date date, end_date date, days_missed int, games_missed int)")
    p.execute(
        """insert into snap.injuries values
        (1, '2019-01-01', '2019-02-01', 31, 4),   -- closed before the cutoff
        (2, '2019-06-01', '2019-08-01', 61, 9),   -- open on the cutoff
        (3, '2019-06-15', null, 400, 50),         -- no end date: open
        (4, '2019-09-01', '2019-10-01', 30, 3)    -- starts after the cutoff"""
    )
    p.execute(poisoned_view_sql("injuries", "2019-07-01", POISON, POISON_OPEN))
    rows = p.execute("select player_id, end_date, days_missed, games_missed from injuries order by 1").fetchall()
    p.close()
    assert rows == [
        (1, date(2019, 2, 1), 31, 4),
        (2, date(2020, 9, 4), 1061, 109),
        (3, None, 1400, 150),
        (4, date(2019, 10, 1), 1030, 103),
    ]


# table -> a read that skips part of the rule; the poison must change its result
EXTERNAL_LEAKY_READS = {
    "injuries": "select sum(days_missed), max(end_date) from injuries where from_date < date '{d}'",  # no clip
}


@pytest.mark.parametrize("table", sorted(EXTERNAL_ASOF_READS))
def test_poisoned_future_does_not_reach_external_asof_reads(con, table):
    """The poisoned view covers the external tables: an as-of read is unchanged, an unfiltered one is not.
    The second half proves the poison actually reaches rows the as-of filter drops."""
    as_of = date(2019, 7, 1)
    q = EXTERNAL_ASOF_READS[table].format(d=as_of.isoformat())
    unfiltered = EXTERNAL_ASOF_READS[table].format(d="2100-01-01")
    poisoned = _poisoned(con, as_of)
    try:
        assert poisoned.execute(q).fetchall() == con.execute(q).fetchall()
        assert poisoned.execute(unfiltered).fetchall() != con.execute(unfiltered).fetchall()
        if table in EXTERNAL_LEAKY_READS:
            leaky = EXTERNAL_LEAKY_READS[table].format(d=as_of.isoformat())
            assert poisoned.execute(leaky).fetchall() != con.execute(leaky).fetchall()
    finally:
        poisoned.close()


@pytest.mark.parametrize("as_of", [date(2019, 7, 1), date(2022, 7, 1)])
def test_transfers_filtered(con, as_of):
    sample = fee_sample(con, as_of)
    assert len(sample) > 1000
    assert sample["transfer_date"].max() < pd.Timestamp(as_of)
    movers = adaptation_movers(con, "ES1", as_of)
    assert len(movers) > 100
    assert movers["first_app_date"].max() < pd.Timestamp(as_of)
    # every counted season finished before as_of
    season_end = pd.to_datetime((movers["season"] + 1).astype(str) + "-07-01")
    assert (season_end <= pd.Timestamp(as_of)).all()

    poisoned = _poisoned(con, as_of)
    try:
        assert data_version_of(poisoned) == data_version_of(con) + POISONED_SUFFIX
        assert fee_value_ratio(poisoned, as_of) == fee_value_ratio(con, as_of)
        for src in ("GB1", "IT1", "NONE"):
            assert adaptation_rate(poisoned, src, "ES1", as_of) == adaptation_rate(con, src, "ES1", as_of)
        for pid in (50202, 69751, 81999):
            clean = json.loads(json.dumps(player_history(con, pid, as_of), default=str))
            assert _unpoisoned(player_history(poisoned, pid, as_of), con) == clean
        a = candidate_pool(poisoned, as_of, ["Left-Back"], "ES1", 900)
        b = candidate_pool(con, as_of, ["Left-Back"], "ES1", 900)
        pd.testing.assert_frame_equal(a, b)
    finally:
        poisoned.close()


def test_adaptation_reference(con):
    m = adaptation_movers(con, "ES1", date(2024, 7, 1))
    m = m[m["season"].between(2015, 2023)]
    gb = m[m["source_league"] == "GB1"]
    # Controller ruling (fix round 1): the original 173 / 0.58 used a static club-league map.
    # Per-season leagues with transfer-row movers gave 141 / 0.66. The data upgrade (task 2) takes
    # movers from backend/data/movers.py (appearance-detected plus transfer-row arrivals, covered
    # origin only): 99 / 0.737.
    assert abs(len(gb) - 99) <= 7
    assert abs(gb["reached_900"].mean() - 0.737) <= 0.05
    # every mover's to-club played target-league games that season
    assert m["minutes"].ge(0).all()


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

    manifest = json.loads((settings.data_dir / "manifest.json").read_text(encoding="utf-8"))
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

    manifest = json.loads((settings.data_dir / "manifest.json").read_text(encoding="utf-8"))
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))

    def fake_download(url, out):
        shutil.copyfile(settings.raw_dir / url.rsplit("/", 1)[1], out)
        return {"etag": '"x"', "last_modified": None}

    monkeypatch.setattr(fetch, "_download", fake_download)
    before = sorted(p.name for p in settings.data_dir.iterdir())
    assert fetch_snapshot(tmp_path / "raw", "latest", manifest_path=mpath) == manifest["pinned"]
    assert sorted(p.name for p in settings.data_dir.iterdir()) == before
    assert json.loads(mpath.read_text(encoding="utf-8")) == manifest
    assert not any(tmp_path.glob(".staging-*"))
