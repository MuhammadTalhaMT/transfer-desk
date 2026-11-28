"""Player photos (backend/data/photos): the licence, link and author filter, how a photo's date is read and stated
against the as-of date (display only, so the date never hides a photo), and the proof that the shipped photos file
and its code move no cache key (data_version, the backtest checkpoint key, the sweep part key, the model bundle and
cohort hashes)."""

from __future__ import annotations

import gzip
import json
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from backend.backtest import run as bt_run
from backend.backtest import sweep as bt_sweep
from backend.config import Settings, settings
from backend.data import fetch, photos
from backend.data.photos import Photo, export, licence_ok, period, photo_for, taken_on, why_none
from backend.models import cohorts
from backend.tools import registry

AS_OF = date(2022, 7, 1)
UP = "https://upload.wikimedia.org/wikipedia/commons/thumb/b/ba/X.jpg/"


def ph(pid: int = 1, *, licence: str = "CC BY-SA 3.0", taken: str = "2017-11-18", file: str = "X.jpg", **kw) -> Photo:
    base = Photo(
        player_id=pid, qid="Q1", file=file, thumb_url=UP + "250px-X.jpg", thumb_url_small=UP + "120px-X.jpg",
        author="A. Photographer", licence=licence, licence_url="https://creativecommons.org/licenses/by-sa/3.0",
        taken_text=taken, taken=taken_on(taken), commons_page_url=export.commons_page_url(file), fetched_at="2026-11-26",
    )  # fmt: skip
    return replace(base, **kw)


def only(*rows: Photo) -> dict[int, list[Photo]]:
    out: dict[int, list[Photo]] = {}
    for r in rows:
        out.setdefault(r.player_id, []).append(r)
    return out


# ---- licence filter


@pytest.mark.parametrize(
    "name",
    ["CC0", "CC0 1.0", "Public domain", "CC BY 2.0", "CC BY 4.0", "CC BY-SA 3.0", "CC BY-SA 4.0", "CC BY-SA 3.0 de",
     "CC BY-SA 2.0 igo", "CC BY", "CC BY-SA"],
)  # fmt: skip
def test_open_licences_pass(name):
    assert licence_ok(name)
    assert photo_for(1, AS_OF, photos=only(ph(licence=name))) is not None


@pytest.mark.parametrize(
    "name",
    ["CC BY-NC 2.0", "CC BY-ND 4.0", "CC BY-NC-SA 3.0", "GFDL", "Fair use", "All rights reserved", "",
     "CC BY-SA 3.0 or GFDL", "CC BY 2.0 nc", "CC BY-SA 3.0 ND", "cc by 2.0", "Attribution"],
)  # fmt: skip
def test_other_licences_count_as_no_photo(name):
    assert not licence_ok(name)
    assert photo_for(1, AS_OF, photos=only(ph(licence=name))) is None
    assert why_none(1, AS_OF, photos=only(ph(licence=name))) == "licence"


# ---- dates: stated, never a filter


@pytest.mark.parametrize("taken", ["2017-11-18", "2022-06-30", "2022-07-01", "2025-05-31", "2022", "", "circa"])
def test_any_date_shows(taken):
    assert photo_for(1, AS_OF, photos=only(ph(taken=taken))) is not None


def test_when_against_the_as_of_date():
    assert ph(taken="2022-06-30").when(AS_OF) == "before"
    assert ph(taken="2022-07-01").when(AS_OF) == "on"
    assert ph(taken="2025-05-31").when(AS_OF) == "after"
    assert ph(taken="2022").when(AS_OF) == "around" and ph(taken="2022-07").when(AS_OF) == "around"
    assert ph(taken="2022-06").when(AS_OF) == "before" and ph(taken="2022-08").when(AS_OF) == "after"
    assert ph(taken="").when(AS_OF) == "unknown" and ph(taken="2017-13-40").when(AS_OF) == "unknown"


def test_partial_dates_span_their_period():
    assert period("2022") == (date(2022, 1, 1), date(2022, 12, 31))
    assert period("2022-02") == (date(2022, 2, 1), date(2022, 2, 28))
    assert taken_on("2022") == date(2022, 12, 31) and taken_on("18/11/2017") is None


def test_the_photo_nearest_before_the_as_of_date_wins():
    rows = only(ph(taken="2014-09-03", file="Old.jpg"), ph(taken="2019-05-20", file="Mid.jpg"),
                ph(taken="2023-01-01", file="Later.jpg"), ph(taken="2025-01-01", file="Latest.jpg"),
                ph(taken="", file="Undated.jpg"))  # fmt: skip
    assert photo_for(1, AS_OF, photos=rows).file == "Mid.jpg"
    assert photo_for(1, date(2016, 7, 1), photos=rows).file == "Old.jpg"
    assert photo_for(1, date(2014, 7, 1), photos=rows).file == "Old.jpg"  # none before: the earliest after
    assert photo_for(1, AS_OF, photos=only(ph(taken="", file="Undated.jpg"))).file == "Undated.jpg"


def test_links_off_commons_and_placeholder_authors_are_refused():
    assert photo_for(1, AS_OF, photos=only(ph(thumb_url="https://example.org/x.jpg"))) is None
    assert photo_for(1, AS_OF, photos=only(ph(commons_page_url="javascript:alert(1)"))) is None
    # an en.wikipedia local file that shadows the Commons one (Callum Jones, 603937)
    local = "https://upload.wikimedia.org/wikipedia/en/thumb/7/79/X.jpg/"
    assert photo_for(1, AS_OF, photos=only(ph(thumb_url=local + "250px-X.jpg", thumb_url_small=local + "120px-X.jpg"))) is None
    for author in ("", "<none>", "Unknown", "anonymous"):
        assert photo_for(1, AS_OF, photos=only(ph(author=author))) is None
        assert why_none(1, AS_OF, photos=only(ph(author=author))) == "unusable"
    assert why_none(2, AS_OF, photos=only(ph())) == "none"


def test_licence_links_must_be_creative_commons():
    row = {"player_id": "1", "licence_url": "http://creativecommons.org/licenses/by-sa/3.0/", "taken_date": "2017"}
    assert photos._photo(row).licence_url == "https://creativecommons.org/licenses/by-sa/3.0/"
    assert photos._photo(row | {"licence_url": "https://evil.example/licenses/by/2.0"}).licence_url is None
    assert photos._photo(row | {"licence_url": "https://creativecommons.org/publicdomain/zero/1.0/"}).licence_url


def test_labels_and_years():
    p = ph(taken="2017-11-18")
    assert p.taken_label == "Nov 2017" and p.years_before(AS_OF) == 4 and p.precise
    assert ph(taken="2017").taken_label == "2017" and not ph(taken="2017").precise
    assert ph(taken="2018-02-03", taken_from="DateTime").uploaded_only


def test_export_parsing():
    assert export.date_text("2017-11-18 09:45:24") == "2017-11-18"
    assert export.date_text('<time class="dtstart" datetime="2014-09-03">3 September 2014</time>') == "2014-09-03"
    assert export.date_text("unknown date") == ""
    # a qualified date is not a date taken: it falls back to the upload time
    for qualified in ("circa 2010", "between 2001 and 2008", "before 20 August 2021", "2010s", "2014?"):
        assert export.date_text(qualified) == "", qualified
    # Exif date plus a later original upload date: the later one bounds the photo
    both = "30 October 2008 (according to Exif data) 12 September 2009 (original upload date)"
    assert export.date_text(both) == "2009-09-12"
    assert export.date_text("3 May 2014, 16:53:28 (according to Exif data)") == "2014-05-03"
    # a season spans two years, so its first year is no upper bound; "2009-10" reads as a season
    for season in ("2015/16", "2015-16 season", "2015\u201316", "Saison 2015/16", "2009-10"):
        assert export.date_text(season) == "", season
    assert export.date_text("2017-11") == "2017-11" and export.date_text("2015/06") == "2015-06"
    # authors: signature noise is cut, a credit that is only noise is kept
    assert export.clean_author("Steindy ( talk ) 20:41, 21 September 2015 (UTC)") == "Steindy"
    assert export.clean_author("Ivan Permission= see ticket") == "Ivan"
    assert export.clean_author("Original: Steindy / Derivative work: Danyele") == "Original: Steindy / Derivative work: Danyele"
    # camera-default and pre-adulthood dates are refused
    assert not export.plausible("1970-01-01", None)
    assert not export.plausible("2001-06-01", date(1990, 1, 1))
    assert export.plausible("2017-11-18", date(1989, 3, 21))
    assert export.plain_text('<a href="https://x">Josekale</a> &amp; friends') == "Josekale & friends"
    assert export.file_from_p18("http://commons.wikimedia.org/wiki/Special:FilePath/Russia-Spain%202017%20(11).jpg") == "Russia-Spain 2017 (11).jpg"  # noqa: E501
    assert export.commons_page_url("Russia-Spain 2017 (11).jpg") == "https://commons.wikimedia.org/wiki/File:Russia-Spain_2017_(11).jpg"  # noqa: E501
    thumb = export.upload_url("https://thumb.wikimedia.org/wikipedia/commons/thumb/b/ba/A.jpg/250px-A.jpg?utm_source=x")
    assert thumb == "https://upload.wikimedia.org/wikipedia/commons/thumb/b/ba/A.jpg/250px-A.jpg"
    assert export.small_thumb(thumb, "") == "https://upload.wikimedia.org/wikipedia/commons/thumb/b/ba/A.jpg/120px-A.jpg"
    assert export.upload_url("https://evil.example/x.jpg") == ""


# ---- the shipped file


def test_shipped_file_reads_and_holds_known_players():
    rows = photos.read(settings.root / photos.PINNED)
    assert len(rows) > 1000
    alba = photo_for(69751, AS_OF)  # Jordi Alba: File:Russia-Spain 2017 (11).jpg, CC BY-SA 3.0, 18 Nov 2017
    assert alba is not None and alba.licence.startswith("CC BY-SA") and alba.when(AS_OF) == "before"
    assert alba.thumb_url.startswith("https://upload.wikimedia.org/wikipedia/commons/") and "/250px-" in alba.thumb_url
    # Pedro Amador: his only photo is dated 31 May 2025; it shows, stated as after the 2022 decision date
    amador = photo_for(564544, AS_OF)
    assert amador is not None and amador.when(AS_OF) == "after"
    # every row is a Commons file: the en.wiki local "Callum Jones.jpg" (Fair use) is dropped at export
    assert all("/wikipedia/commons/" in p.thumb_url for ps in rows.values() for p in ps)
    assert 603937 not in rows


# ---- no cache key moves


def _key_tree(dst: Path, with_photos: bool) -> Path:
    """The files every cache key reads, copied under `dst`: backend/data/*.py, backend/models/*.py, the backtest
    harness, the solver, the Spec contract and the manifest; plus, when asked, the photos package and file."""
    root = settings.root
    for sub in ("backend/data", "backend/models"):
        (dst / sub).mkdir(parents=True, exist_ok=True)
        for p in (root / sub).glob("*.py"):
            shutil.copy(p, dst / sub / p.name)
    for rel in ("backend/backtest/run.py", "backend/backtest/windows.py", "backend/backtest/baselines.py",
                "backend/solver/milp.py", "backend/agent/spec.py", "data/manifest.json"):  # fmt: skip
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(root / rel, dst / rel)
    if with_photos:
        shutil.copytree(root / "backend/data/photos", dst / "backend/data/photos")
        (dst / "data/pinned").mkdir(parents=True, exist_ok=True)
        shutil.copy(root / photos.PINNED, dst / photos.PINNED)
    return dst


# The cache keys photo code must not move. First measured on 26 Nov 2026 before any photo code existed; re-keyed
# the same day after the calibration fix in 29996da (the final backtest's checkpoints are filed under these), and on
# 28 Nov 2026 after 21a40ac rewrote comments only, and the next commit fixed commit ids in comments and one report
# sentence in backend/backtest/sweep.py; source_tag moved again the same day when those commit ids were renumbered
# (sweep tag 9d8225 became 7fc322). The keys hash raw source, comments included; no computation changed, so the
# checkpoints under the old keys (95d49b6ccb78, 263c378b69ac, afadb238e327) hold the same results. A change here orphans the existing state/backtest and state/sweep checkpoints. Update only on a
# deliberate re-key.
BEFORE = {
    "source_hash": "9d05adc06d6f",
    "checkpoint_source": "9d05adc06d6fd60dd47b",
    "source_tag": "9d05adc06d6fd60dd47b7fc322-fee_model",
    "model_code_hash": "2608c9c09f66",
    "cohorts_source_hash": "189c900450bd",
    "pins_digest": "3632732871f5cb66f6807117fb70462f341f3d3db96ca49b6e16c6b43dd5a53c",
}


def _live_keys() -> dict[str, str]:
    return {
        "source_hash": bt_run._source_hash(),
        "checkpoint_source": bt_run.checkpoint_source(),
        "source_tag": bt_sweep.source_tag(),
        "model_code_hash": registry.model_code_hash(),
        "cohorts_source_hash": cohorts._source_hash(),
        "pins_digest": fetch.pins_digest(),
    }


def test_cache_keys_equal_the_values_before_photos():
    assert _live_keys() == BEFORE


def test_nothing_hashed_or_modelled_imports_photos():
    root = settings.root
    files = [*(root / "backend/data").glob("*.py"), *(root / "backend/models").glob("*.py"),
             *(root / "backend/backtest").glob("*.py"), *(root / "backend/solver").glob("*.py")]  # fmt: skip
    hits = [p.name for p in files if "photos" in p.read_text(encoding="utf-8")]
    assert hits == []


def _keys(monkeypatch, root: Path) -> tuple[str, str, str, str]:
    s = Settings(root=root, data_dir=root / "data", raw_dir=root / "data" / "raw", state_dir=root / "state")
    monkeypatch.setattr(bt_run, "settings", s)
    return bt_run._source_hash(), bt_run.checkpoint_source(), bt_sweep.source_tag(), fetch.pins_digest(root / "data/manifest.json")


def test_photos_move_no_cache_key(tmp_path, monkeypatch):
    """The checkpoint tag is data_version + checkpoint_source() + PRICE_MODEL and the sweep part dir is
    data_version + source_tag(); both hash backend/data/*.py and the manifest's pins. The keys computed over a copy
    of those inputs are the same with and without the photos package and the shipped photos file."""
    without = _keys(monkeypatch, _key_tree(tmp_path / "without", False))
    with_ = _keys(monkeypatch, _key_tree(tmp_path / "with", True))
    assert with_ == without
    monkeypatch.undo()
    # and the real repo, photos present, gives the same keys as the copy without them
    assert (bt_run._source_hash(), bt_run.checkpoint_source(), bt_sweep.source_tag(), fetch.pins_digest()) == without


def test_photos_are_outside_every_hashed_input():
    hashed = {p.name for p in (settings.root / "backend/data").glob("*.py")}
    assert "photos.py" not in hashed and (settings.root / "backend/data/photos/__init__.py").exists()
    manifest = json.loads((settings.root / "data/manifest.json").read_text(encoding="utf-8"))
    assert "wikidata_photos" not in json.dumps(manifest)
    assert not any("photos" in n for n in fetch.external_specs())


def test_data_version_ignores_the_photos_file():
    """data_version is `<max valuation date>-<h8>` over the pinned snapshot's table files only."""
    m = fetch.load_manifest()
    files = m["versions"][m["pinned"]]["files"]
    assert not any("photo" in n for n in files)
    assert fetch.content_hash(files) == m["pinned"].rsplit("-", 1)[1]
    with gzip.open(settings.root / photos.PINNED, "rt", encoding="utf-8") as f:
        assert f.readline().strip().split(",") == export.COLUMNS
