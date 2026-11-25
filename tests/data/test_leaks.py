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
# Spec. Only these files may name it; asof.py selects it as `citizenship` for `eu.is_eu`.
CITIZENSHIP_ALLOWED = {
    "backend/data/duck.py",  # include-list
    "backend/data/asof.py",  # candidate pool passthrough
    "backend/data/eu.py",  # docstring stating the limit
}
CITIZENSHIP_COLUMNS = {"citizenship", "is_eu", "country_of_citizenship"}


def _sources():
    for d in GUARDED_DIRS:
        root = settings.root / d
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            yield str(path.relative_to(settings.root)), path.read_text()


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
        assert "max_non_eu" not in path.read_text(), path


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


def test_guard_scans_existing_code():
    scanned = {rel for rel, _ in _sources()}
    for d in GUARDED_DIRS:
        assert any(rel.startswith(f"{d}/") for rel in scanned), d
    assert {"backend/tools/registry.py", "backend/tools/reveal.py"} <= scanned
