"""Country flags beside citizenships and league names (backend/api/flags.py). The SVGs are vendored from the
MIT-licensed npm package flag-icons into frontend/static/vendor/flags/; every name in the pinned snapshot must map
to a vendored SVG or sit on the explicit no-flag list, so a flag is never guessed and never wrong."""

from __future__ import annotations

import hashlib
import unicodedata

import duckdb
import pytest

from backend.api import context as cx
from backend.api import flags
from backend.config import settings

FLAGS_DIR = settings.root / "frontend" / "static" / "vendor" / "flags"


@pytest.fixture(scope="module")
def snapshot():
    path = next(iter(sorted((settings.root / "data").glob("*.duckdb"))), None)
    if path is None:
        pytest.skip("no DuckDB snapshot")
    con = duckdb.connect(str(path), read_only=True)
    try:
        citizenships = [r[0] for r in con.execute(
            "select distinct country_of_citizenship from players where country_of_citizenship is not null").fetchall()]
        leagues = con.execute(
            "select competition_id, country_name from competitions where type = 'domestic_league'").fetchall()
    finally:
        con.close()
    return {"citizenships": citizenships, "leagues": leagues}


def vendored() -> set[str]:
    return {p.stem for p in FLAGS_DIR.glob("*.svg")}


def test_every_citizenship_maps_to_a_vendored_svg_or_is_listed_without_one(snapshot):
    assert len(snapshot["citizenships"]) >= 200
    have = vendored()
    missing = []
    for name in snapshot["citizenships"]:
        code = flags.country_flag(name)
        if code is None:
            if name not in flags.NO_FLAG:
                missing.append(name)
        elif code not in have:
            missing.append(f"{name} -> {code}.svg not vendored")
    assert missing == []


def test_every_league_country_maps_to_a_vendored_svg_or_is_listed_without_one(snapshot):
    have = vendored()
    for league_id, country in snapshot["leagues"]:
        code = flags.league_flag(league_id)
        assert flags.league_country(league_id) == country
        assert (code in have) if code else (country in flags.NO_FLAG), (league_id, country, code)


def test_no_flag_names_never_get_a_flag():
    for name in flags.NO_FLAG:
        assert flags.country_flag(name) is None, name
        assert name not in flags.FLAG_CODES


def test_only_the_used_flags_are_vendored_with_the_license():
    used = set(flags.FLAG_CODES.values())
    assert vendored() == used
    lic = (FLAGS_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT" in lic and "Permission is hereby granted" in lic
    assert {p.name for p in FLAGS_DIR.iterdir()} == {f"{c}.svg" for c in used} | {"LICENSE"}


def test_only_known_aliases_share_a_flag():
    """Two names share a code only when they spell the same country, so a territory mapped to its sovereign's flag
    ("Guadeloupe": "fr") fails here."""
    by_code: dict[str, set[str]] = {}
    for name, code in flags.FLAG_CODES.items():
        by_code.setdefault(code, set()).add(name)
    shared = {code: names for code, names in by_code.items() if len(names) > 1}
    assert shared == {"tr": {"Turkey", "Türkiye"}, "nc": {"New Caledonia", "Neukaledonien"}}


def test_every_mapped_name_occurs_in_the_snapshot(snapshot):
    """No dead entries: each name in FLAG_CODES is a citizenship or a league country in the pinned snapshot, or a
    Wikidata citizenship the pool can show (backend/data/wikidata_p27.csv)."""
    from backend.data.citizenship import P27_MAP

    known = set(snapshot["citizenships"]) | {country for _, country in snapshot["leagues"] if country}
    known |= set(P27_MAP.loc[P27_MAP["kind"] == "country", "name"])
    assert sorted(set(flags.FLAG_CODES) - known) == []


def test_no_vendored_flag_is_another_countrys_flag_in_disguise():
    """flag-icons draws some territories with the sovereign's flag (Bonaire as the Dutch tricolour, Guadeloupe as
    the French). Those names are on the no-flag list, so every vendored SVG is a distinct drawing."""
    seen: dict[str, str] = {}
    for p in sorted(FLAGS_DIR.glob("*.svg")):
        body = p.read_text(encoding="utf-8").replace(f'id="flag-icons-{p.stem}"', "")
        h = hashlib.sha256(body.encode()).hexdigest()
        assert h not in seen, f"{p.stem}.svg draws the same flag as {seen.get(h)}.svg"
        seen[h] = p.stem


def test_uk_nations_and_respellings():
    assert flags.country_flag("England") == "gb-eng"
    assert flags.country_flag("Scotland") == "gb-sct"
    assert flags.country_flag("Wales") == "gb-wls"
    assert flags.country_flag("Northern Ireland") == "gb-nir"
    assert flags.country_flag("Turkey") == flags.country_flag("Türkiye") == "tr"
    assert flags.country_flag("United Kingdom") == "gb"  # a Wikidata citizenship: the state, not a home nation
    assert flags.country_flag(unicodedata.normalize("NFD", "Türkiye")) == "tr"
    assert flags.country_flag("Neukaledonien") == flags.country_flag("New Caledonia") == "nc"
    assert flags.country_flag("Korea, South") == "kr" and flags.country_flag("Korea, North") == "kp"
    assert flags.country_flag("DR Congo") == "cd" and flags.country_flag("Congo") == "cg"
    assert flags.country_flag("  Spain ") == "es"


def test_unknown_or_missing_names_get_no_flag():
    for v in (None, "", "   ", "Yugoslavia", "Atlantis", 42):
        assert flags.country_flag(v) is None


def test_league_flags_follow_the_league_country():
    assert flags.league_flag("GB1") == "gb-eng"
    assert flags.league_flag("SC1") == "gb-sct"
    assert flags.league_flag("RSK1") == "kr"  # "Korea, South": the comma is part of the country
    assert flags.league_flag("TR1") == "tr"
    assert flags.league_flag("ES1") == "es"
    for v in (None, "", "XX9", "NONE"):
        assert flags.league_flag(v) is None


def test_flag_lookups_never_raise_without_a_snapshot(monkeypatch):
    def boom():
        raise RuntimeError("no snapshot")

    monkeypatch.setattr(flags, "_league_countries", boom)
    assert flags.league_flag("GB1") is None and flags.league_country("GB1") is None


# ---------------------------------------------------------------- the context keys


def test_badge_carries_the_citizenship_flag():
    sco = {"player_id": 1, "name": "A B", "is_eu": False, "citizenship": "Scotland"}
    eu = {"player_id": 2, "name": "C D", "is_eu": True, "citizenship": "Spain"}
    unk = {"player_id": 3, "name": "E F", "is_eu": None, "citizenship": None}
    eu_blank = {"player_id": 4, "name": "G H", "is_eu": True, "citizenship": None}
    b = cx.eu_badges([sco, eu, unk, eu_blank], cap=3)
    assert b["1"]["flag"] == "gb-sct" and b["1"]["text"].startswith("Scotland, ")
    assert b["2"]["flag"] == "es"
    assert b["3"]["flag"] is None and b["4"]["flag"] is None


def test_badge_for_a_name_without_a_flag_has_none():
    p = {"player_id": 1, "name": "A B", "is_eu": False, "citizenship": "Chinese Taipei"}
    assert cx.eu_badges([p], cap=3)["1"]["flag"] is None


def test_settle_view_flags_both_leagues():
    v = cx.settle_view({"adaptation_rate": 0.5, "adaptation_n": 19, "league_id": "GB1"}, "LaLiga", "ES1")
    assert v["from_flag"] == "gb-eng" and v["to_flag"] == "es"


def test_settle_view_on_an_old_run_has_no_flags():
    v = cx.settle_view({"adaptation_rate": 0.5, "adaptation_n": 19}, None, None)
    assert v["from_flag"] is None and v["to_flag"] is None


def test_clarify_league_options_carry_flags():
    from datetime import date

    from backend.agent.spec import Constraints, Spec

    spec = Spec(problem_type="sign_one", as_of=date(2022, 7, 1), status="needs_clarification",
                clarification_question="Which league?", constraints=Constraints(budget_eur=1_000_000, slots=[]),
                source_text="a left back")  # fmt: skip
    opts = [{"value": "Premier League (GB1)", "label": "Premier League"}, {"value": "LaLiga (ES1)", "label": "LaLiga"},
            {"value": "Nowhere (XX9)", "label": "Nowhere"}]  # fmt: skip
    v = cx.clarify_view({"slot": "league", "question": "Which league?", "options": opts}, spec)
    assert [o.get("flag") for o in v["options"]] == ["gb-eng", "es", None]
    assert [o["value"] for o in v["options"]] == [o["value"] for o in opts]  # the posted answers are unchanged
    pos = cx.clarify_view({"slot": "position", "question": "Which position?",
                           "options": [{"value": "Left-Back", "label": "Left-Back"}]}, spec)  # fmt: skip
    assert pos["options"][0].get("flag") is None
