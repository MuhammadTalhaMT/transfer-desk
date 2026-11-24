"""Read-only DuckDB access to a pinned snapshot.

The first open of a data_version materialises its csv.gz files into `data/<data_version>.duckdb`
(built under a temporary name, then renamed, so concurrent readers never see a half-built file).
Every later open is `read_only=True`.

Only include-listed columns are materialised. Columns that describe the player or club as of the
scrape date (present-day value, present-day club, contract, club aggregates) are left out, so
no query against this database can read them. That includes the club id and league columns of
`player_valuations`, whose club id is often the present-day club written back onto old rows.
The as-of club comes from `transfers.to_club_id` and `appearances.player_club_id`; a club's
league in a season comes from its `domestic_league` games.
"""

from __future__ import annotations

import os
from pathlib import Path

import duckdb

from backend.config import settings
from backend.data.fetch import load_manifest

# table -> SELECT list over read_csv_auto(...). Explicit include-lists, never `*` for tables that
# carry present-day fields.
INCLUDE: dict[str, str] = {
    "players": """
        player_id, name, first_name, last_name, cast(date_of_birth as date) as date_of_birth,
        position, sub_position, foot, height_in_cm, country_of_birth, country_of_citizenship
    """,
    "appearances": """
        appearance_id, game_id, player_id, player_club_id, date, competition_id,
        yellow_cards, red_cards, goals, assists, minutes_played
    """,
    "player_valuations": "player_id, date, market_value_in_eur, current_club_name",
    "transfers": """
        player_id, transfer_date, transfer_season, from_club_id, to_club_id, from_club_name,
        to_club_name, transfer_fee, market_value_in_eur, player_name
    """,
    "games": """
        game_id, competition_id, competition_type, season, round, date, home_club_id, away_club_id,
        home_club_name, away_club_name, home_club_goals, away_club_goals,
        home_club_position, away_club_position
    """,
    "club_games": """
        game_id, club_id, own_goals, own_position, opponent_id, opponent_goals, opponent_position,
        hosting, is_win
    """,
    "clubs": "club_id, club_code, name",
    "competitions": "*",
    "game_events": """
        game_event_id, date, game_id, minute, type, club_id, player_id, player_in_id, player_assist_id
    """,
}
TABLES: list[str] = list(INCLUDE)


def pinned_version(manifest_path: Path | None = None) -> str:
    return load_manifest(manifest_path)["pinned"]


def raw_dir_for(version: str, manifest_path: Path | None = None) -> Path:
    entry = load_manifest(manifest_path)["versions"][version]
    p = Path(entry["raw_dir"])
    return p if p.is_absolute() else settings.root / p


# Bump when INCLUDE changes, so an existing database built with older columns is never reused.
SCHEMA_REV = 2


def snapshot_db_path(version: str) -> Path:
    return settings.data_dir / f"{version}-s{SCHEMA_REV}.duckdb"


def materialise(version: str) -> Path:
    """Build `data/<version>.duckdb` from the raw files once. Returns its path."""
    path = snapshot_db_path(version)
    if path.exists():
        return path
    raw = raw_dir_for(version)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        for table, cols in INCLUDE.items():
            src = (raw / f"{table}.csv.gz").as_posix()
            con.execute(
                f"create table {table} as select {cols} from read_csv_auto('{src}', header=true, sample_size=-1)"
            )
        con.execute("create table meta(key varchar primary key, value varchar)")
        con.execute("insert into meta values ('data_version', ?)", [version])
        con.execute("checkpoint")
    finally:
        con.close()
    os.replace(tmp, path)
    return path


def open_duck(data_version: str | None = None) -> duckdb.DuckDBPyConnection:
    """Read-only connection to a snapshot (the pinned one by default)."""
    version = data_version or pinned_version()
    return duckdb.connect(str(materialise(version)), read_only=True)


def data_version_of(con: duckdb.DuckDBPyConnection) -> str:
    return con.execute("select value from meta where key = 'data_version'").fetchone()[0]
