"""FMScout wonderkid lists: page parsing, as-of capture selection, the pinned file, and the join's rules.

Offline: the fixtures under tests/fixtures/fm/ are rows cut from real Wayback captures (FM13, FM14, FM19
layouts); nothing here reaches the network or the DuckDB snapshot.
"""

from __future__ import annotations

import gzip
import hashlib
import io
from datetime import date
from pathlib import Path

import httpx
import pandas as pd
import pytest

from scripts import fm_value_variant as fv
from scripts import fm_wonderkids_fetch as ff

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "fm"


def _page(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


# --- parsing ---------------------------------------------------------------------------------------------


def test_fm19_layout_parses_by_header_and_keeps_classes():
    df = ff.parse_page(_page("fm19_20190602203423.html"))
    assert ff.page_title(_page("fm19_20190602203423.html")) == "Football Manager 2019 Wonderkids | FM Scout"
    assert len(df) == 12 and set(df["table"]) == {"gk", "dc"}
    first = df.iloc[0]
    assert (first["rating"], first["name"], first["age"], first["pos"], first["club"]) == (81.0, "Bazunu, Gavin", 16.0, "GK", "Man City")
    assert first["wage_k"] == pytest.approx(0.1) and first["nat"] == "Ireland" and first["pa_class"] == "pab"
    # the revision marker <sup>19.3</sup> is not part of the name
    assert "Bajic, Stefan" in set(df["name"]) and not df["name"].str.contains("19.3").any()
    assert df.set_index("name").loc["Donnarumma, Gianluigi", "pa_class"] == "pag"
    assert df.set_index("name").loc["Mannion, Will", "pa_class"] == "paf"
    assert df.set_index("name").loc["Bajic, Stefan", "pa_class"] == ""
    assert df["pa_classes_in_edition"].all()


def test_fm14_layout_has_other_column_order_and_no_classes():
    df = ff.parse_page(_page("fm14_20140620182533.html"))
    horn = df.iloc[0]
    assert (horn["rating"], horn["name"], horn["age"], horn["club"], horn["nat"]) == (80.0, "Horn, Timo", 20.0, "Koln", "Germany")
    assert horn["wage_k"] == pytest.approx(11.5)
    assert (df["pa_class"] == "").all() and not df["pa_classes_in_edition"].any()


def test_fm13_has_no_rating_column():
    df = ff.parse_page(_page("fm13_20130529110200.html"))
    assert len(df) == 6 and df["rating"].isna().all()
    leno = df.iloc[0]
    assert (leno["name"], leno["age"], leno["club"], leno["wage_k"]) == ("Leno, Bernd", 20.0, "Leverkusen", 39.0)


# --- as-of capture selection -----------------------------------------------------------------------------

CDX = {
    2018: [("20171101000000", "u18"), ("20180630235959", "u18"), ("20180701000000", "u18"), ("20180705120000", "u18")],
    2019: [("20181018090000", "u19"), ("20190602203423", "u19")],
}


def test_latest_capture_strictly_before_as_of():
    ed, caps = ff.select_captures(CDX, date(2018, 7, 1))
    assert ed == 2018
    # 00:00:00 on as_of itself is not before as_of; later captures are never offered
    assert [c[0] for c in caps] == ["20180630235959", "20171101000000"]


def test_newest_edition_wins_once_it_has_a_capture():
    assert ff.select_captures(CDX, date(2018, 10, 18))[0] == 2018
    ed, caps = ff.select_captures(CDX, date(2018, 10, 19))
    assert ed == 2019 and caps == [("20181018090000", "u19")]


def test_no_capture_before_as_of_gives_nothing():
    assert ff.select_captures(CDX, date(2017, 11, 1)) == (None, [])


class _Fake:
    def __init__(self, resp):
        self.resp = resp

    def __call__(self, url, params=None):
        return self.resp


@pytest.mark.parametrize(
    "memento, ok",
    [("Sat, 02 Jun 2019 20:34:23 GMT", True), ("Mon, 03 Jun 2019 08:00:00 GMT", False), (None, False)],
)
def test_page_refuses_anything_but_the_exact_capture(tmp_path, monkeypatch, memento, ok):
    monkeypatch.setattr(ff, "CACHE", tmp_path)
    headers = {"memento-datetime": memento} if memento else {}
    f = ff.Fetcher()
    monkeypatch.setattr(f, "_get", _Fake(httpx.Response(200, headers=headers, content=b"<title>x</title>")))
    html = f.page("20190602203423", "https://www.fmscout.com/a-football-manager-2019-wonderkids.html")
    assert (html is not None) == ok
    assert (tmp_path / "pages" / "20190602203423.html").exists() == ok


def test_a_redirect_to_another_capture_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "CACHE", tmp_path)
    f = ff.Fetcher()
    resp = httpx.Response(302, headers={"location": "http://web.archive.org/web/20190701000000id_/x"})
    monkeypatch.setattr(f, "_get", _Fake(resp))
    assert f.page("20190602203423", "x") is None


# --- the pinned file -------------------------------------------------------------------------------------


def test_pinned_file_one_edition_per_as_of_captured_before_it():
    df = pd.read_csv(ff.OUT, keep_default_na=False, na_values=[""], dtype={"capture_ts": str})
    assert list(df.columns) == ff.COLUMNS
    g = df.groupby("as_of").agg(editions=("edition", "nunique"), captures=("capture_ts", "nunique"),
                                edition=("edition", "first"), ts=("capture_ts", "first"))  # fmt: skip
    assert (g["editions"] == 1).all() and (g["captures"] == 1).all()
    for as_of, r in g.iterrows():
        a = date.fromisoformat(as_of)
        assert ff.before(r["ts"], a), (as_of, r["ts"])
        assert r["edition"] == a.year  # FM YYYY is released the autumn before 1 July YYYY
    assert set(range(2013, 2020)) <= {date.fromisoformat(a).year for a in g.index}


def test_pinned_gzip_is_reproducible_bytes():
    raw = ff.OUT.read_bytes()
    assert raw[4:8] == b"\x00\x00\x00\x00"  # mtime 0, so the sha256 depends on the rows only
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, filename="") as gz:
        gz.write(gzip.decompress(raw))
    assert hashlib.sha256(buf.getvalue()).hexdigest() == hashlib.sha256(raw).hexdigest()


def test_band_maps_every_class_used_in_the_tested_editions():
    df = pd.read_csv(ff.OUT, keep_default_na=False, na_values=[""], dtype={"pa_class": str})
    df["pa_class"] = df["pa_class"].fillna("")
    for ed in range(2015, 2020):
        assert set(df.loc[df["edition"] == ed, "pa_class"]) <= set(fv.BAND[ed]), ed
    assert not df.loc[df["edition"].isin([2013, 2014]), "pa_classes_in_edition"].any()


# --- the join's rules ------------------------------------------------------------------------------------


def test_age_on_counts_whole_years():
    dob = pd.Series(pd.to_datetime(["1998-07-01", "1998-07-02", "1998-06-30"]))
    assert fv.age_on(dob, date(2018, 7, 1)).tolist() == [20, 19, 20]


def test_clubs_agree_on_prefix_not_on_generic_words():
    assert fv.clubs_agree(fv.club_tokens("Man City"), fv.club_tokens("Manchester City"))
    assert fv.clubs_agree(fv.club_tokens("Koln"), fv.club_tokens("1.FC Köln"))
    assert not fv.clubs_agree(fv.club_tokens("Man City"), fv.club_tokens("Leicester City"))


def _pairs(rows):
    df = pd.DataFrame(rows, columns=["entry", "player_id", "overlap", "club", "n_entry", "n_player"])
    df["age_diff"] = 0
    return fv.keep_candidates(df)


def test_lone_token_needs_club_agreement():
    p = _pairs([(0, 10, 1, 0, 2, 2), (1, 11, 1, 1, 2, 2), (2, 12, 1, 0, 1, 2)])
    # entry 0 ("Jones, Curtis" -> a different Curtis) dropped; club agreement keeps entry 1; a one-word
    # name ("Gerson") needs only its one token
    assert sorted(p["entry"]) == [1, 2]


def test_mutual_best_and_ties():
    p = _pairs([
        (0, 10, 2, 0, 2, 2), (0, 11, 1, 1, 2, 2),  # entry 0: 10 wins on names over 11 (club only breaks ties)
        (1, 12, 2, 0, 2, 2), (1, 13, 2, 0, 2, 2),  # entry 1: tie between 12 and 13
        (2, 14, 2, 1, 2, 2), (2, 15, 2, 0, 2, 2),  # entry 2: club breaks the tie for 14
    ])  # fmt: skip
    match, ps, es = fv.resolve(p)
    assert match == {10: 0, 14: 2}
    assert ps[11] == fv.NOT_LISTED  # a namesake of a matched entry is simply not listed
    assert ps[12] == ps[13] == fv.AMBIGUOUS
    assert ps[15] == fv.NOT_LISTED
    assert es == {0: fv.MATCHED, 1: fv.AMBIGUOUS, 2: fv.MATCHED}


def test_one_player_two_entries_is_refused_on_his_side():
    p = _pairs([(0, 10, 2, 0, 2, 2), (1, 10, 2, 0, 2, 2)])
    match, ps, es = fv.resolve(p)
    assert match == {} and ps[10] == fv.AMBIGUOUS and es == {0: fv.AMBIGUOUS, 1: fv.AMBIGUOUS}


def test_train_cohorts_match_the_ea_test():
    assert fv.train_cohort_dates(date(2018, 7, 1)) == [date(2013, 7, 1), date(2014, 7, 1), date(2015, 7, 1)]
    assert fv.train_cohort_dates(date(2019, 7, 1))[-1] == date(2016, 7, 1)


def test_later_windows_are_refused():
    fv._join_cache.clear()
    with pytest.raises(SystemExit):
        fv.fm_join(None, date(2020, 7, 1))
