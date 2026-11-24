"""Leak guards: present-day snapshot columns must never reach data, model or backtest code."""

from __future__ import annotations

from pathlib import Path

from backend.config import settings

SNAPSHOT_COLUMNS = [
    "player_current_club_id",
    "highest_market_value_in_eur",
    "contract_expiration_date",
    "players.market_value_in_eur",
]
GUARDED_DIRS = ["backend/data", "backend/models", "backend/backtest"]


def test_no_snapshot_columns():
    hits = []
    for d in GUARDED_DIRS:
        root = settings.root / d
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            text = path.read_text()
            for col in SNAPSHOT_COLUMNS:
                if col in text:
                    hits.append(f"{path.relative_to(settings.root)}: {col}")
    assert hits == []


def test_snapshot_db_has_no_snapshot_columns(con):
    """The materialised DuckDB keeps include-listed columns only, so snapshot fields cannot be queried."""
    cols = con.execute("select table_name, column_name from information_schema.columns").fetchall()
    present = {f"{t}.{c}" for t, c in cols}
    forbidden = {
        "appearances.player_current_club_id",
        "players.market_value_in_eur",
        "players.highest_market_value_in_eur",
        "players.contract_expiration_date",
        "players.current_club_id",
        "players.current_club_name",
        "players.current_club_domestic_competition_id",
        "players.last_season",
        "clubs.domestic_competition_id",
        "clubs.total_market_value",
        "clubs.squad_size",
        "clubs.net_transfer_record",
    }
    assert present & forbidden == set()
    assert {"player_valuations.current_club_id", "appearances.player_club_id"} <= present


def test_guard_scans_existing_code():
    assert (settings.root / "backend/data").exists()
    assert any(Path(settings.root / "backend/data").rglob("*.py"))
