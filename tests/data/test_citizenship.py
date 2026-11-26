"""Every recorded citizenship of a player: Transfermarkt's one value plus Wikidata P27 (and EA, when passed)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from backend.config import settings
from backend.data.citizenship import P27_MAP, citizenships, combine
from backend.data.eu import ACP_STATES, EU_EEA_SWISS


def _tm_names(con) -> set[str]:
    sql = "select distinct country_of_citizenship from players where country_of_citizenship is not null"
    return {r[0] for r in con.execute(sql).fetchall()}


def test_map_rows_are_well_formed():
    assert P27_MAP["qid"].is_unique
    assert set(P27_MAP["kind"]) == {"country", "historical", "other"}
    countries = P27_MAP[P27_MAP["kind"] == "country"]
    assert countries["name"].str.strip().astype(bool).all()
    assert (P27_MAP.loc[P27_MAP["kind"] != "country", "name"] == "").all()


def test_every_p27_value_of_a_pool_player_is_mapped(con):
    """A P27 value for a player with an appearance in the data range is a country (with a name) or is listed as
    a former state or a non-country. An unlisted value would be dropped silently."""
    seen = {r[0] for r in con.execute(
        """select distinct w.citizenship_qid from wikidata_citizenship w
           where w.citizenship_qid is not null
             and w.player_id in (select player_id from appearances where date >= $start)""",
        {"start": settings.data_start},
    ).fetchall()}  # fmt: skip
    assert sorted(seen - set(P27_MAP["qid"])) == []


def test_every_mapped_name_is_a_transfermarkt_spelling_or_flagged(con):
    """Names follow Transfermarkt's spelling; a country Transfermarkt never uses keeps Wikidata's English label and
    says so in the note, so a respelled EU state cannot slip through as non-EU."""
    tm = _tm_names(con)
    countries = P27_MAP[P27_MAP["kind"] == "country"]
    stray = countries[~countries["name"].isin(tm) & ~countries["note"].str.startswith("not a Transfermarkt spelling")]
    assert stray.empty, stray.to_dict("records")


def test_eu_and_acp_keys_are_reachable(con):
    """Every key in eu.py is a name some source can produce, so no member state is read as non-EU by spelling."""
    names = _tm_names(con) | set(P27_MAP.loc[P27_MAP["kind"] == "country", "name"])
    assert sorted(set(EU_EEA_SWISS) - names) == []
    assert sorted(set(ACP_STATES) - names) == []


def test_combine_keeps_transfermarkt_first_and_dedupes():
    assert combine("Argentina", ["Argentina", "Italy", "Spain"]) == ["Argentina", "Italy", "Spain"]
    assert combine("Türkiye", ["Turkey"]) == ["Türkiye"]
    assert combine(None, ["Belgium"]) == ["Belgium"]
    assert combine(None, []) == []
    assert combine("  ", [None, "", "Ghana"]) == ["Ghana"]


def test_combine_drops_a_realm_already_recorded_as_its_part():
    """Wikidata records the UK and the Danish realm; Transfermarkt records the home nation or the Faroes. The realm
    adds nothing for a Scot, and for a Faroese it would wrongly read as EU (eu.py: Faroese are outside the EU)."""
    assert combine("Scotland", ["United Kingdom"]) == ["Scotland"]
    assert combine("Faroe Islands", ["Denmark"]) == ["Faroe Islands"]
    assert combine("Guadeloupe", ["France"]) == ["Guadeloupe"]
    assert combine("Jamaica", ["United Kingdom"]) == ["Jamaica", "United Kingdom"]
    assert combine("Denmark", ["Faroe Islands"]) == ["Denmark", "Faroe Islands"]  # Transfermarkt's value is kept


def test_citizenships_reads_both_sources(con):
    df = citizenships(con, [28003, 234803, 428568, 255508, 1390649])
    assert list(df.columns) == ["player_id", "citizenships", "sources"]
    got = dict(zip(df["player_id"], df["citizenships"]))
    src = dict(zip(df["player_id"], df["sources"]))
    assert got[28003] == ["Argentina", "Italy", "Spain"]  # Messi
    assert src[28003] == ["Transfermarkt", "Wikidata", "Wikidata"]
    assert got[234803] == ["Scotland"]  # Robertson: Wikidata's United Kingdom is his home nation's realm
    assert got[428568] == ["Faroe Islands"]  # Lamhauge: Kingdom of Denmark dropped
    assert got[255508] == ["Ghana", "Spain"]  # Iñaki Williams
    assert got[1390649] == ["Cote d'Ivoire"]  # Wikidata's "Ivory Coast" in Transfermarkt's spelling


def test_citizenships_keeps_order_and_unknown_players(con):
    df = citizenships(con, [14279, 99_999_999, 4742])
    assert list(df["player_id"]) == [14279, 99_999_999, 4742]
    assert df["citizenships"].tolist() == [["Portugal"], [], ["Belgium"]]  # 4742: no Transfermarkt value
    assert df["sources"].tolist() == [["Transfermarkt"], [], ["Wikidata"]]
    assert citizenships(con, []).empty


def test_extra_nationality_is_added_after_the_others(con):
    extra = pd.DataFrame({"player_id": [12751, 12751, 14279], "nationality": ["Ireland", None, " "]})
    df = citizenships(con, [12751, 14279], extra=extra)
    got = dict(zip(df["player_id"], df["citizenships"]))
    assert got[12751] == ["Scotland", "Ireland"]
    assert dict(zip(df["player_id"], df["sources"]))[12751] == ["Transfermarkt", "extra"]
    assert got[14279] == ["Portugal"]


def test_extra_needs_its_columns(con):
    with pytest.raises(ValueError, match="nationality"):
        citizenships(con, [1], extra=pd.DataFrame({"player_id": [1]}))


def test_cite_names_the_pinned_wikidata_export(con):
    """The citation of a Wikidata-sourced citizenship carries the export date, file hash and licence."""
    from backend.data.citizenship import cite, wikidata_pin

    on, sha = wikidata_pin()
    assert on and sha and len(sha) == 8
    c = cite(date(2022, 7, 1), "v1", player_id=371998)
    assert c.table == "wikidata_citizenship" and c.licence == "CC0"
    assert c.url == "https://www.wikidata.org/wiki/Property:P2446"
    assert "player_id=371998" in c.key and f"Wikidata export of {on}" in c.key and sha in c.key and "CC0" in c.key
