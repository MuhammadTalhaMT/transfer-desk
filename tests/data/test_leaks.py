"""Leak guards: present-day snapshot columns must never reach data, model, backtest, solver, tool or scheduler code.

Two layers. The authoritative one is the DuckDB include-list: a forbidden column does not exist
in the materialised database, so no query can read it, whatever the alias. The source grep is a
second line that catches code reading the raw files or naming a forbidden column.
"""

from __future__ import annotations

import re

from backend.config import settings

GUARDED_DIRS = ["backend/data", "backend/models", "backend/backtest", "backend/solver", "backend/tools", "backend/scheduler"]

# Present-day columns. Each is a bare column name matched as a whole word, so `p.contract_expiration_date`
# or an alias in another table is caught too.
FORBIDDEN_NAMES = [
    "player_current_club_id",  # appearances
    "highest_market_value_in_eur",  # players
    "contract_expiration_date",  # players
    "current_club_id",  # players and player_valuations (present-day club written back onto old rows)
    "current_club_domestic_competition_id",  # players
    "player_club_domestic_competition_id",  # player_valuations (static league of that club)
    "domestic_competition_id",  # clubs (static league)
    "last_season",  # players
]
# Literal qualified references that are always forbidden.
FORBIDDEN_LITERALS = ["players.market_value_in_eur"]

# `market_value_in_eur` exists in players (present-day: forbidden) and in player_valuations and
# transfers (historical: allowed). Only these files may name it, and each reads it from
# player_valuations or transfers, never from players (players has no such column in the DuckDB).
MARKET_VALUE_ALLOWED = {
    "backend/data/duck.py",
    "backend/data/asof.py",
    "backend/data/price.py",
    "backend/scheduler/replay.py",  # `_EVENTS_SQL` reads it from player_valuations v
}


# `players.country_of_citizenship` is a scrape-date value (a later naturalisation is written back in time).
# It is a passthrough for the non-EU registration cap only: never a model feature, never set on a backtest
# Spec. Only these files may name it; citizenship.py reads it for `eu.cap_status`, which gives the pool its
# `citizenship` and `is_eu`.
CITIZENSHIP_ALLOWED = {
    "backend/data/duck.py",  # include-list
    "backend/data/asof.py",  # candidate pool passthrough
    "backend/data/eu.py",  # docstring stating the limit
    "backend/data/citizenship.py",  # every recorded citizenship for the cap (Transfermarkt plus Wikidata)
}
CITIZENSHIP_COLUMNS = {"citizenship", "is_eu", "citizenship_source", "country_of_citizenship"}

# `wikidata_citizenship` (Wikidata P27 as of the export) has the same scrape-date limit: registration-cap
# passthrough only. Besides the citizenship files, only the fetch, the DuckDB build and the source list may name it.
WIKIDATA_CITIZENSHIP_ALLOWED = CITIZENSHIP_ALLOWED | {
    "backend/data/fetch.py",
    "backend/data/citation.py",  # source and licence note
}


def _sources():
    for d in GUARDED_DIRS:
        root = settings.root / d
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            yield path.relative_to(settings.root).as_posix(), path.read_text(encoding="utf-8")


def test_no_snapshot_columns():
    hits = []
    for rel, text in _sources():
        for name in FORBIDDEN_NAMES:
            if re.search(rf"\b{name}\b", text):
                hits.append(f"{rel}: {name}")
        for lit in FORBIDDEN_LITERALS:
            if lit in text:
                hits.append(f"{rel}: {lit}")
        if rel not in MARKET_VALUE_ALLOWED and re.search(r"\bmarket_value_in_eur\b", text):
            hits.append(f"{rel}: market_value_in_eur (not on the allow-list)")
        if rel not in CITIZENSHIP_ALLOWED and re.search(r"\bcountry_of_citizenship\b", text):
            hits.append(f"{rel}: country_of_citizenship (not on the allow-list)")
        if rel not in WIKIDATA_CITIZENSHIP_ALLOWED and re.search(r"\bwikidata_citizenship\b", text):
            hits.append(f"{rel}: wikidata_citizenship (not on the allow-list)")
        if (
            rel not in EA_NAME_ONLY
            and re.search(r"\bea_players\b", text)
            and not re.search(r"\bfifa_update_date\b", text)
        ):
            hits.append(f"{rel}: ea_players read without fifa_update_date (EA rows are dated by edition)")
    assert hits == []


def test_api_football_images_are_display_only():
    """`data/pinned/api_football_images.csv.gz` (API-Football headshot and crest ids) is display only: within the
    guarded dirs only the photos package may name the file or its module."""
    hits = [rel for rel, text in _sources()
            if not rel.startswith("backend/data/photos/") and re.search(r"\bapi_football_(images|ids)\b", text)]  # fmt: skip
    assert hits == []


def test_citizenship_is_never_a_model_feature():
    """Citizenship and is_eu ride through the pool for the non-EU cap; no model may train or score on them."""
    from backend.models import value

    lists = {name: getattr(value, name) for name in dir(value) if name.endswith("FEATURES")}
    assert {"VALUE_FEATURES", "FIT_FEATURES", "NUMERIC_FEATURES", "CATEGORICAL_FEATURES"} <= set(lists)
    for name, cols in lists.items():
        assert CITIZENSHIP_COLUMNS.isdisjoint(cols), name


def test_backtest_never_sets_the_non_eu_cap():
    """A backtest Spec must not read the scrape-date citizenship through the cap."""
    for path in sorted((settings.root / "backend/backtest").rglob("*.py")):
        assert "max_non_eu" not in path.read_text(encoding="utf-8"), path


def test_grep_catches_aliases(tmp_path):
    """The bare-name grep catches aliased and unqualified uses that a literal search would miss."""
    samples = {
        "select p.contract_expiration_date from players p": "contract_expiration_date",
        "select v.current_club_id as club from player_valuations v": "current_club_id",
        "select player_club_domestic_competition_id from player_valuations": "player_club_domestic_competition_id",
        "select c.domestic_competition_id from clubs c": "domestic_competition_id",
    }
    for text, name in samples.items():
        assert re.search(rf"\b{name}\b", text)
    assert not re.search(r"\bcurrent_club_id\b", "current_club_name")


FORBIDDEN_DB_COLUMNS = {
    "appearances.player_current_club_id",
    "players.market_value_in_eur",
    "players.highest_market_value_in_eur",
    "players.contract_expiration_date",
    "players.current_club_id",
    "players.current_club_name",
    "players.current_club_domestic_competition_id",
    "players.last_season",
    "player_valuations.current_club_id",
    "player_valuations.player_club_domestic_competition_id",
    "clubs.domestic_competition_id",
    "clubs.total_market_value",
    "clubs.squad_size",
    "clubs.net_transfer_record",
    "clubs.last_season",
    # EA: the sofifa id is renamed `sofifa_id`, so it can never be joined as a Transfermarkt `player_id`;
    # URLs (present-day links), tags, traits and per-position ratings are left out.
    "ea_players.player_id",
    "ea_players.player_url",
    "ea_players.player_face_url",
    "ea_players.player_tags",
    "ea_players.player_traits",
    "ea_players.real_face",
    "ea_players.age",
}

# EA's contract (`club_contract_valid_until_year`), `wage_eur`, `release_clause_eur`, club (`club_name`,
# `club_team_id`) and `value_eur` are kept on purpose: each row is dated by its edition's `fifa_update_date`,
# so they are as EA recorded them on that date, not present-day values. They may be used only from rows
# with `fifa_update_date < as_of`; `test_no_snapshot_columns` requires every file reading `ea_players` to
# name `fifa_update_date`, and `test_ea_rows_are_dated_by_edition` checks the dating.
EA_DATED_BY_EDITION = {
    "club_contract_valid_until_year", "wage_eur", "release_clause_eur", "club_name", "club_team_id", "value_eur",
}  # fmt: skip
# Files that name the table without reading rows (pinning and the source list).
EA_NAME_ONLY = {"backend/data/fetch.py", "backend/data/citation.py"}

# Every external row-level table carries the date an as-of filter needs.
EXTERNAL_DATE_COLUMNS = {
    "ea_players": "fifa_update_date",
    "injuries": "from_date",
    "odds": "date",
}


def test_snapshot_db_has_no_snapshot_columns(con):
    """The materialised DuckDB keeps include-listed columns only, so snapshot fields cannot be queried."""
    cols = con.execute("select table_name, column_name from information_schema.columns").fetchall()
    present = {f"{t}.{c}" for t, c in cols}
    assert present & FORBIDDEN_DB_COLUMNS == set()
    assert {
        "appearances.player_club_id",
        "transfers.to_club_id",
        "games.competition_type",
        "player_valuations.market_value_in_eur",
    } <= present


def test_external_tables_are_include_listed(con):
    """The external tables hold exactly their include-lists, and every dated row has its date."""
    from backend.data.duck import EXTERNAL_INCLUDE, EXTERNAL_TABLES, ODDS_COLUMNS

    tables = {t for (t,) in con.execute("select table_name from information_schema.tables").fetchall()}
    assert set(EXTERNAL_TABLES) <= tables
    cols = lambda t: [c for (c,) in con.execute(f"select column_name from (describe {t})").fetchall()]  # noqa: E731
    assert cols("odds") == ODDS_COLUMNS
    assert cols("wikidata_citizenship") == [
        "player_id", "wikidata_qid", "citizenship_qid", "citizenship_label", "citizenship_iso2",
    ]  # fmt: skip
    assert cols("injuries") == [
        "player_id", "season_name", "injury_reason", "from_date", "end_date", "days_missed", "games_missed",
    ]  # fmt: skip
    assert set(EXTERNAL_INCLUDE) | {"odds"} == set(EXTERNAL_TABLES)
    for table, col in EXTERNAL_DATE_COLUMNS.items():
        assert col in cols(table), table
        (dtype,) = con.execute(f"select column_type from (describe {table}) where column_name = '{col}'").fetchone()
        assert dtype == "DATE", f"{table}.{col} is {dtype}"
        nulls = con.execute(f"select count(*) from {table} where {col} is null").fetchone()[0]
        assert nulls == 0, f"{table}.{col} has {nulls} null rows"


def test_ea_rows_are_dated_by_edition(con):
    """One row per player and edition, each dated by its update, so an as-of read can pick the latest. The
    contract, wage, release clause, club and value columns live only on those dated rows."""
    dup, editions, versions = con.execute(
        "select count(*) - count(distinct (sofifa_id, fifa_version)), count(distinct fifa_update_date), "
        "count(distinct fifa_version) from ea_players"
    ).fetchone()
    assert dup == 0
    assert editions == versions == 9  # FIFA 15 to 23, one update date per edition
    cols = {c for (c,) in con.execute("select column_name from (describe ea_players)").fetchall()}
    assert EA_DATED_BY_EDITION | {"fifa_update_date"} <= cols


def test_ea_guard_catches_undated_reads():
    """The grep flags a file that reads ea_players without naming its edition date."""
    undated = "select wage_eur from ea_players where sofifa_id = 1"
    dated = "select wage_eur from ea_players where fifa_update_date < ?"
    flag = lambda t: bool(re.search(r"\bea_players\b", t)) and not re.search(r"\bfifa_update_date\b", t)  # noqa: E731
    assert flag(undated) and not flag(dated)


def test_guard_scans_existing_code():
    scanned = {rel for rel, _ in _sources()}
    for d in GUARDED_DIRS:
        assert any(rel.startswith(f"{d}/") for rel in scanned), d
    assert {"backend/tools/registry.py", "backend/tools/reveal.py"} <= scanned
