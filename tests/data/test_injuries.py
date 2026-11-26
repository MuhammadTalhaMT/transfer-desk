"""Injury history as of a date: clipping, exclusions, the coverage rule, leaks and wiring."""

from __future__ import annotations

import re
from datetime import date, timedelta

import duckdb
import pandas as pd
import pytest

from backend.config import settings
from backend.data.duck import EXTERNAL_TABLES, TABLES, data_version_of, snapshot_db_path
from backend.data.injuries import (
    COLUMNS,
    COVERAGE_MIN,
    EXCLUDED_REASONS,
    MIN_REGULARS,
    REGULAR_APPEARANCES,
    coverage_reading,
    injuries_as_of,
    injury_coverage,
    is_cruciate,
    is_muscular,
)
from tests.data.test_asof import POISON
from tests.poison import POISON_OPEN, poisoned_view_sql

AS_OF = date(2021, 7, 1)
FEATURES = ["days_missed_365", "days_missed_730", "muscle_count_730", "acl_ever", "injured_on_as_of"]

# Real players (snapshot 2026-06-12-c629edba, injuries file of 29 Sep 2026), each checked by hand at AS_OF.
OPEN_DATED = 36500  # Knee injury 2021-05-21 to 2022-01-10, his only row since 2013
OPEN_NULL = 9161  # Knee surgery 2021-01-03, no end date; previous row ends 2015-05-24
COVID_ONLY = 3378  # Corona virus 2021-05-08 to 2021-05-17 is his only row since 2008
ACL_LATER = 21306  # Cruciate ligament tear 2021-08-19; Hip injury 2019-12-23 to 2020-01-01 before it
OVERLAP = 16136  # Torn knee ligaments 2020-11-01 to 2021-06-01 overlaps Cruciate ligament tear 2020-11-02 to 2021-05-31
CLOSED = 333668  # Meniscus tear 2020-09-04 to 2021-06-30, days_missed 300, his only row
NO_ROWS_RECENT = 15452  # Raul Albiol: 347 appearances, last in 2021, no injury row
NO_ROWS_2015 = 54470  # Lima: 134 appearances, last in 2015, no injury row


def _one(df: pd.DataFrame, pid: int) -> pd.Series:
    return df.set_index("player_id").loc[pid]


@pytest.fixture(scope="module")
def known(con):
    ids = [OPEN_DATED, OPEN_NULL, COVID_ONLY, ACL_LATER, OVERLAP, CLOSED, NO_ROWS_RECENT, NO_ROWS_2015]
    df, cites = injuries_as_of(con, ids, AS_OF)
    return df, cites


def test_columns_and_one_row_per_requested_player(con):
    ids = [OPEN_DATED, OPEN_DATED, NO_ROWS_RECENT, 999_999_999]
    df, _ = injuries_as_of(con, ids, AS_OF)
    assert list(df.columns) == COLUMNS
    assert df["player_id"].tolist() == [OPEN_DATED, NO_ROWS_RECENT, 999_999_999]
    unknown = _one(df, 999_999_999)  # no appearance before as_of: no cohort, so nothing is known
    assert unknown[FEATURES].isna().all() and not unknown["has_injury_rows"]


def test_empty_request(con):
    df, cites = injuries_as_of(con, [], AS_OF)
    assert list(df.columns) == COLUMNS and df.empty
    assert [c.table for c in cites] == ["injuries", "appearances"]


def test_dtypes(known):
    df, _ = known
    assert str(df["player_id"].dtype) == "int64"
    assert str(df["days_missed_365"].dtype) == "float64"
    assert str(df["days_missed_730"].dtype) == "float64"
    assert str(df["muscle_count_730"].dtype) == "Int64"
    assert str(df["acl_ever"].dtype) == "boolean"
    assert str(df["injured_on_as_of"].dtype) == "boolean"


def test_open_injury_is_clipped_at_as_of(known):
    df, _ = known
    r = _one(df, OPEN_DATED)
    assert r["days_missed_365"] == (AS_OF - date(2021, 5, 21)).days == 41  # not 235
    assert r["days_missed_730"] == 41
    assert r["injured_on_as_of"]


def test_null_end_counts_as_open_and_is_clipped(known):
    df, _ = known
    r = _one(df, OPEN_NULL)
    assert r["days_missed_365"] == (AS_OF - date(2021, 1, 3)).days == 179  # not 2,095
    assert r["injured_on_as_of"]


def test_closed_injury_matches_the_table_days(con, known):
    """Within the window a closed injury counts every day from its start to its end inclusive, which is how
    Transfermarkt counts `days_missed` (checked here only; the module never reads that column)."""
    df, _ = known
    (dm,) = con.execute("select days_missed from injuries where player_id = ?", [CLOSED]).fetchone()
    r = _one(df, CLOSED)
    assert r["days_missed_365"] == r["days_missed_730"] == dm == 300
    assert not r["injured_on_as_of"]


def test_covid_rows_are_excluded(known):
    df, _ = known
    r = _one(df, COVID_ONLY)
    assert r["days_missed_365"] == 0 and r["days_missed_730"] == 0  # the 10 Corona virus days are not counted
    assert r["has_injury_rows"]  # he has injury rows from 2005 to 2008
    assert r["acl_ever"]  # Cruciate ligament tear 2006-03-22
    assert not r["injured_on_as_of"]
    assert EXCLUDED_REASONS == ("Corona virus", "Ill")


def test_open_covid_or_illness_still_marks_injured_on_as_of(con):
    """Excluded rows never count as injury history, but a player out with Corona virus or Ill on as_of is not
    available: `injured_on_as_of` reads every open row."""
    as_of = date(2021, 5, 10)  # inside his Corona virus row, 2021-05-08 to 2021-05-17
    df, _ = injuries_as_of(con, [COVID_ONLY], as_of)
    r = _one(df, COVID_ONLY)
    assert r["injured_on_as_of"]
    assert r["days_missed_365"] == 0 and r["days_missed_730"] == 0
    (pid, start) = con.execute(
        "select player_id, max(from_date) from injuries where player_id in (select player_id from injuries group by 1 "
        "having bool_and(injury_reason = 'Ill')) and end_date - from_date >= 3 group by 1 order by 1 limit 1"
    ).fetchone()
    df, _ = injuries_as_of(con, [pid], start + timedelta(days=1))
    r = _one(df, pid)
    assert not r["has_injury_rows"] and r["injured_on_as_of"]  # only illness rows, yet out on as_of


def test_illness_rows_are_excluded(con):
    """A player whose only rows are 'Ill' has no injury history: he is treated like a player with no rows."""
    (pid,) = con.execute(
        "select player_id from injuries group by 1 having bool_and(injury_reason = 'Ill') order by 1 limit 1"
    ).fetchone()
    (first,) = con.execute("select min(from_date) from injuries where player_id = ?", [pid]).fetchone()
    df, _ = injuries_as_of(con, [pid], first + timedelta(days=30))
    assert not _one(df, pid)["has_injury_rows"]


def test_overlapping_rows_are_counted_once(known):
    df, _ = known
    r = _one(df, OVERLAP)
    assert r["days_missed_365"] == 213  # union of 2020-11-01..2021-06-01 and 2020-11-02..2021-05-31, not 424
    assert r["days_missed_730"] == 213 + 28  # plus Knee problems 2019-09-01..2019-09-28
    assert r["acl_ever"]


def test_acl_starting_after_as_of_is_not_known(con, known):
    df, _ = known
    r = _one(df, ACL_LATER)
    assert not r["acl_ever"]
    assert r["days_missed_365"] == 0 and r["days_missed_730"] == 10  # Hip injury 2019-12-23..2020-01-01
    later, _ = injuries_as_of(con, [ACL_LATER], date(2021, 9, 1))
    assert _one(later, ACL_LATER)["acl_ever"]


def test_windows_bound_the_counts(con):
    ids = [r[0] for r in con.execute(
        "select distinct player_id from injuries where from_date between date '2019-01-01' and date '2021-06-30' "
        "order by 1 limit 3000"
    ).fetchall()]  # fmt: skip
    df, _ = injuries_as_of(con, ids, AS_OF)
    d = df.dropna(subset=["days_missed_365"])
    assert len(d) > 2500
    assert d["days_missed_365"].between(0, 365).all()
    assert d["days_missed_730"].between(0, 730).all()
    assert (d["days_missed_365"] <= d["days_missed_730"]).all()
    assert (d["muscle_count_730"] >= 0).all()
    # an injured_on_as_of player has days in the last 365 days, unless what keeps him out is Corona virus or Ill
    zero = d.loc[d["injured_on_as_of"].astype(bool) & (d["days_missed_365"] == 0), "player_id"].tolist()
    ill = {r[0] for r in con.execute(
        "select player_id from injuries where injury_reason in ('Corona virus', 'Ill') and from_date < date '2021-07-01' "
        "and coalesce(end_date >= date '2021-07-01', true)"
    ).fetchall()}  # fmt: skip
    assert set(zero) <= ill
    assert (d.loc[d["injured_on_as_of"].astype(bool), "days_missed_365"] > 0).mean() > 0.9


def test_no_rows_zero_only_where_cohort_coverage_is_above_the_floor(con, known):
    df, _ = known
    cov = injury_coverage(con, AS_OF).set_index("last_app_year")
    assert cov.loc[2021, "coverage"] > COVERAGE_MIN  # 0.840 at 2021-07-01
    assert cov.loc[2015, "coverage"] <= COVERAGE_MIN  # 0.585 at 2021-07-01
    recent, old = _one(df, NO_ROWS_RECENT), _one(df, NO_ROWS_2015)
    assert not recent["has_injury_rows"] and not old["has_injury_rows"]
    assert recent["injury_last_app_year"] == 2021 and old["injury_last_app_year"] == 2015
    assert recent["days_missed_365"] == 0 and recent["days_missed_730"] == 0
    assert recent["muscle_count_730"] == 0 and not recent["acl_ever"] and not recent["injured_on_as_of"]
    assert old[FEATURES].isna().all()


def _synthetic(cohorts: dict[int, tuple[int, int]]) -> duckdb.DuckDBPyConnection:
    """In-memory snapshot: per last-appearance year, `n` regulars of whom `k` have an injury row, plus one
    non-regular with no row (player id = year * 1000 + 999)."""
    c = duckdb.connect()
    c.execute("create table appearances(player_id bigint, date date)")
    c.execute(
        "create table injuries(player_id bigint, season_name varchar, injury_reason varchar, from_date date, "
        "end_date date, days_missed integer, games_missed integer)"
    )
    c.execute("create table meta(key varchar, value varchar)")
    c.execute("insert into meta values ('data_version', 'synthetic')")
    for year, (n, k) in cohorts.items():
        for i in range(n):
            pid = year * 1000 + i
            c.execute(
                f"insert into appearances select {pid}, date '{year}-03-01' - (g * 7)::int "
                f"from range({REGULAR_APPEARANCES}) t(g)"
            )
            if i < k:
                c.execute(f"insert into injuries values ({pid}, 'x', 'Knock', date '2012-01-10', date '2012-01-20', 11, 1)")
        c.execute(f"insert into appearances values ({year * 1000 + 999}, date '{year}-03-01')")
    return c


def test_coverage_floor_is_strict():
    as_of = date(2021, 7, 1)
    n = MIN_REGULARS
    at_floor = round(COVERAGE_MIN * n)  # exactly 0.6: not above the floor
    c = _synthetic({2019: (n, at_floor), 2020: (n, at_floor + 1), 2018: (n - 1, n - 1)})
    try:
        cov = injury_coverage(c, as_of).set_index("last_app_year")
        assert cov.loc[2019, "coverage"] == pytest.approx(COVERAGE_MIN)
        df, _ = injuries_as_of(c, [2019999, 2020999, 2018999, 2019000, 2019029], as_of)
    finally:
        c.close()
    r = df.set_index("player_id")
    assert r.loc[2019999, FEATURES].isna().all()  # coverage exactly 0.6
    assert r.loc[2020999, "days_missed_730"] == 0 and r.loc[2020999, "muscle_count_730"] == 0  # 0.633, non-regular
    assert r.loc[2018999, FEATURES].isna().all()  # every regular covered, but fewer than MIN_REGULARS
    assert r.loc[2019000, "has_injury_rows"] and r.loc[2019000, "days_missed_730"] == 0  # tracked, nothing in window
    assert r.loc[2019029, FEATURES].isna().all()  # a regular without a row in a 0.6 cohort


# Every distinct reason in the pinned file that the keyword rule calls muscular (31 of the 36 reasons that
# name a muscle or a muscle site; the five left out are a fracture, a bone bleed, a bruise, a tendon and a
# groin operation).
MUSCULAR_REASONS = {
    "Abdominal muscle strain", "Adductor injury", "Adductor pain", "Adductor tear", "Calf injury",
    "Calf muscle tear", "Calf problems", "Calf stiffness", "Calf strain", "Groin injury", "Groin problems",
    "Groin strain", "Hamstring injury", "Hamstring muscle injury", "Hamstring strain", "Injury to abdominal muscles",
    "Muscle fatigue", "Muscle fiber tear", "Muscle injury", "Muscle strain", "Muscle tear", "Partial muscle tear",
    "Sore muscles", "Strain in the thigh and gluteal muscles", "Thigh problems", "Torn muscle bundle",
    "Torn muscle fiber", "Torn muscle fiber in the adductor area", "Torn thigh muscle", "muscle stiffness",
    "muscular problems",
}  # fmt: skip
CRUCIATE_REASONS = {
    "Cruciate ligament tear", "Cruciate ligament injury", "Cruciate ligament surgery", "Cruciate ligament strain",
    "Partial damage to the cruciate ligament",
}  # fmt: skip


def test_muscle_keywords_on_real_reasons(con):
    reasons = [r for (r,) in con.execute("select distinct injury_reason from injuries").fetchall()]
    assert {r for r in reasons if is_muscular(r)} == MUSCULAR_REASONS
    for r in ("Groin surgery", "Muscle contusion", "Hairline fracture in the muscles", "Bone bleeding in the thigh",
              "Inflammation of the biceps tendon in the thigh", "Cruciate ligament tear", "Knock", None):  # fmt: skip
        assert not is_muscular(r), r


def test_cruciate_keywords_on_real_reasons(con):
    reasons = [r for (r,) in con.execute("select distinct injury_reason from injuries").fetchall()]
    assert {r for r in reasons if is_cruciate(r)} == CRUCIATE_REASONS


def test_muscle_count_uses_injury_start_in_window(con):
    """Muscle injuries starting in [as_of - 730, as_of), counted from the rows, checked against plain SQL."""
    ids = [r[0] for r in con.execute(
        "select distinct player_id from injuries where injury_reason in ('Hamstring injury', 'Muscle injury') "
        "and from_date between date '2019-07-02' and date '2021-06-30' order by 1 limit 400"
    ).fetchall()]  # fmt: skip
    df, _ = injuries_as_of(con, ids, AS_OF)
    rows = con.execute(
        "select distinct player_id, injury_reason, from_date, end_date from injuries where from_date >= date '2019-07-02' and from_date < date '2021-07-01' "
        f"and player_id in ({','.join(map(str, ids))})"
    ).df()
    want = rows[rows["injury_reason"].map(is_muscular)].groupby("player_id")["from_date"].nunique()
    got = df.set_index("player_id")["muscle_count_730"]
    assert (got.loc[want.index] == want).all()
    assert (got.drop(want.index, errors="ignore") == 0).all()
    assert want.min() >= 1


def test_same_start_muscular_rows_count_once(con):
    """Two muscular reasons for one player starting on the same day are one episode."""
    (pid, start, n) = con.execute(
        "select player_id, from_date, count(distinct injury_reason) from injuries "
        "where from_date between date '2019-07-02' and date '2021-06-30' "
        "and injury_reason in ('Muscle injury', 'Hamstring injury', 'Torn muscle fiber', 'Thigh problems', "
        "'muscular problems', 'Calf injury', 'Adductor injury') group by 1, 2 having count(distinct injury_reason) > 1 "
        "order by 1 limit 1"
    ).fetchone()
    assert n >= 2
    starts = con.execute(
        "select from_date, injury_reason from injuries where player_id = ? and from_date >= date '2019-07-02' "
        "and from_date < date '2021-07-01'",
        [pid],
    ).df()
    episodes = starts[starts["injury_reason"].map(is_muscular)]["from_date"].nunique()
    df, _ = injuries_as_of(con, [pid], AS_OF)
    assert _one(df, pid)["muscle_count_730"] == episodes


def test_citation_names_source_licence_and_as_of(known):
    _, cites = known
    cite, apps = cites
    assert apps.table == "appearances" and apps.as_of == AS_OF and apps.licence is None  # Transfermarkt snapshot
    assert "date<2021-07-01" in apps.key and apps.data_version == cite.data_version
    assert cite.table == "injuries"
    assert cite.as_of == AS_OF
    assert cite.url == "https://github.com/salimt/football-datasets"
    assert cite.licence and "no licence" in cite.licence
    assert cite.data_version == "2026-06-12-c629edba"


def _poisoned(con, as_of: date, mode: str) -> duckdb.DuckDBPyConnection:
    p = duckdb.connect()
    p.execute(f"attach '{snapshot_db_path(data_version_of(con))}' as snap (read_only)")
    present = {r[0] for r in p.execute("select table_name from duckdb_tables() where database_name = 'snap'").fetchall()}
    for t in TABLES + [t for t in EXTERNAL_TABLES if t in present] + ["meta"]:
        p.execute(poisoned_view_sql(t, as_of.isoformat(), POISON, POISON_OPEN, mode=mode))
    return p


@pytest.mark.parametrize("mode", ["rewrite", "delete"])
def test_no_leak_from_rows_on_or_after_as_of(con, mode):
    """Rewriting (or deleting) every injury and appearance dated on or after as_of, and rewriting every injury
    still open on it, changes nothing. The ids include open injuries (dated and null end), a cruciate tear
    after as_of, and players whose appearances run past as_of."""
    ids = [OPEN_DATED, OPEN_NULL, COVID_ONLY, ACL_LATER, OVERLAP, CLOSED, NO_ROWS_RECENT, NO_ROWS_2015]
    ids += [r[0] for r in con.execute(
        "select distinct player_id from appearances where date between date '2020-07-01' and date '2021-06-30' "
        "order by 1 limit 1500"
    ).fetchall()]  # fmt: skip
    p = _poisoned(con, AS_OF, mode)
    try:
        a, _ = injuries_as_of(p, ids, AS_OF)
        cov_a = injury_coverage(p, AS_OF)
    finally:
        p.close()
    b, _ = injuries_as_of(con, ids, AS_OF)
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_frame_equal(cov_a, injury_coverage(con, AS_OF))


def test_leak_test_has_teeth(con):
    """An unfiltered read of the same players differs between the poisoned and the clean snapshot, so the
    equality above is not vacuous: open injuries and later cruciate rows are present and rewritten or dropped."""
    sql = (
        "select count(*) filter (where injury_reason ilike '%cruciate%'), max(coalesce(end_date, date '2100-01-01')) "
        f"from injuries where player_id in ({OPEN_DATED}, {ACL_LATER})"
    )
    for mode in ("rewrite", "delete"):
        p = _poisoned(con, AS_OF, mode)
        try:
            assert p.execute(sql).fetchone() != con.execute(sql).fetchone(), mode
        finally:
            p.close()


def test_module_never_reads_the_scrape_date_counts():
    """`days_missed` and `games_missed` of an open injury are counted to the scrape date: the module derives
    days from the dates instead and never names those columns."""
    text = (settings.root / "backend/data/injuries.py").read_text(encoding="utf-8")
    assert not re.search(r"\bdays_missed\b", text)
    assert not re.search(r"\bgames_missed\b", text)


INJURY_NAMES = re.compile(r"injur|\b(days_missed_\d+|muscle_count_730|acl_ever)\b", re.IGNORECASE)


def test_guard_names_every_output_column():
    """Every column the module returns, including the no-row flag go/no-go found predicts leaving, is caught by
    the wiring guard below."""
    for c in COLUMNS[1:]:
        assert INJURY_NAMES.search(c), c
    assert INJURY_NAMES.search("from backend.data.injuries import injuries_as_of")


def test_injuries_feed_no_model_solver_or_backtest():
    """Injuries are profile and explanation only (reports/injuries.md): no model, backtest or solver file names
    the module, the table or its columns, and no model feature list carries them."""
    hits = []
    for d in ("backend/models", "backend/backtest", "backend/solver"):
        for path in sorted((settings.root / d).rglob("*.py")):
            if INJURY_NAMES.search(path.read_text(encoding="utf-8")):
                hits.append(str(path.relative_to(settings.root)))
    assert hits == []
    from backend.models import value

    for name in dir(value):
        if name.endswith("FEATURES"):
            assert not any(INJURY_NAMES.search(c) for c in getattr(value, name)), name


def test_report_reading_when_no_cohort_fails():
    """The report's reading line handles a snapshot where every cohort passes (and one where none does)."""
    t = pd.DataFrame(
        {"regulars": [400, 3000], "with_rows": [300, 2600], "coverage": [0.75, 0.867], "passes": [True, True]},
        index=pd.Index([2019, 2020], name="last_app_year"),
    )
    text = coverage_reading({date(2020, 7, 1): t})
    assert "never pass" not in text and "86.7%" in text
    fail = t.assign(passes=[False, False])
    assert "2019, 2020 never pass" in coverage_reading({date(2020, 7, 1): fail})
