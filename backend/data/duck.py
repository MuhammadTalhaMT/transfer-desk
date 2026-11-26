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

External tables (pinned in the manifest's `external` section, read from `data/raw-ext/`):
- `ea_players`: EA FC (FIFA 15 to 23) legacy file, one row per player per edition. Every value is as
  the game's editors recorded it on `fifa_update_date` (club, contract end year, wage, ratings), so
  an as-of read takes the latest row with `fifa_update_date < as_of`. EA's own player id is kept as
  `sofifa_id`: it is not a Transfermarkt id and there is no `player_id` column to join on by mistake.
- `injuries`: Transfermarkt injury history. Filter `from_date < as_of`; for an injury still open on
  `as_of`, `end_date`, `days_missed` and `games_missed` were not knowable, so clip at `as_of`.
- `wikidata_citizenship`: every non-deprecated P27 citizenship of each item with a Transfermarkt id.
  Undated (as of the export), the same scrape-date limit as the snapshot's citizenship column:
  registration-cap passthrough only, never a model feature.
- `odds`: football-data.co.uk results, shots and closing 1X2 odds per match, 13 of the 14 covered
  leagues (no Ukraine), seasons 2012/13 to 2025/26. Filter `date < as_of`.

Every external file is checked against its pin (`fetch.digest`) before it is loaded. A core file (EA,
injuries, Wikidata) that is missing or differs stops the build. The odds source never does: if any
football-data.co.uk file is missing or differs, the database is built without the `odds` table and
`meta.odds_status` says `missing: <files>` (else `complete`). `meta.external_hash` records the pins the
database was built from; `materialise` rebuilds the database when the manifest's pins differ from it, or
when odds were missing and the files now match.
"""

from __future__ import annotations

import os
from pathlib import Path

import duckdb
import pandas as pd

from backend.config import settings
from backend.data.fetch import (
    EA_FILE,
    FOOTBALL_DATA_EXTRA,
    FOOTBALL_DATA_LEAGUES,
    FOOTBALL_DATA_SEASONS,
    FOOTBALL_DATA_THROUGH,
    INJURIES_FILE,
    WIKIDATA_FILE,
    SnapshotMismatch,
    digest,
    external_dir,
    external_hash,
    football_data_file,
    load_manifest,
    short_digest,
)
from backend.data.football_data import FD_INT, ODDS_COLUMNS, parse_football_data

__all__ = ["ODDS_COLUMNS", "parse_football_data"]  # re-exported: the odds parser lives in football_data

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

# 35 EA attribute ratings (outfield and goalkeeping), plus the six summary ratings.
EA_ATTRIBUTES: list[str] = [
    "attacking_crossing", "attacking_finishing", "attacking_heading_accuracy", "attacking_short_passing",
    "attacking_volleys", "skill_dribbling", "skill_curve", "skill_fk_accuracy", "skill_long_passing",
    "skill_ball_control", "movement_acceleration", "movement_sprint_speed", "movement_agility",
    "movement_reactions", "movement_balance", "power_shot_power", "power_jumping", "power_stamina",
    "power_strength", "power_long_shots", "mentality_aggression", "mentality_interceptions",
    "mentality_positioning", "mentality_vision", "mentality_penalties", "mentality_composure",
    "defending_marking_awareness", "defending_standing_tackle", "defending_sliding_tackle",
    "goalkeeping_diving", "goalkeeping_handling", "goalkeeping_kicking", "goalkeeping_positioning",
    "goalkeeping_reflexes", "goalkeeping_speed",
]  # fmt: skip
EA_SUMMARY: list[str] = ["pace", "shooting", "passing", "dribbling", "defending", "physic"]

# External table -> (file under the raw-ext directory, SELECT list, row filter). Explicit include-lists:
# the EA file's URLs, face flags, tags, traits, jersey numbers and per-position ratings are left out.
# Rows that cannot be placed in time (injuries without `from_date`) or joined (a Wikidata Transfermarkt
# id that is not a number) are dropped.
EXTERNAL_INCLUDE: dict[str, tuple[str, str, str]] = {
    "ea_players": (
        EA_FILE,
        """
        player_id as sofifa_id, fifa_version, fifa_update, cast(fifa_update_date as date) as fifa_update_date,
        short_name, long_name, cast(dob as date) as dob, player_positions, overall, potential,
        value_eur, wage_eur, release_clause_eur, club_contract_valid_until_year,
        cast(club_joined_date as date) as club_joined_date, club_loaned_from, club_team_id, club_name,
        club_position, league_id, league_name, league_level, nationality_name, nation_position,
        height_cm, weight_kg, preferred_foot, weak_foot, skill_moves, international_reputation, work_rate,
        """
        + ", ".join(EA_SUMMARY + EA_ATTRIBUTES),
        "fifa_update_date is not null",
    ),
    "injuries": (
        INJURIES_FILE,
        """
        player_id, season_name, injury_reason, cast(from_date as date) as from_date,
        cast(end_date as date) as end_date, cast(days_missed as integer) as days_missed,
        cast(games_missed as integer) as games_missed
        """,
        "from_date is not null",
    ),
    "wikidata_citizenship": (
        WIKIDATA_FILE,
        """
        cast(tm_player_id as bigint) as player_id, wikidata_qid, nullif(citizenship_qid, '') as citizenship_qid,
        nullif(citizenship_label, '') as citizenship_label, nullif(citizenship_iso2, '') as citizenship_iso2
        """,
        "try_cast(tm_player_id as bigint) is not null",
    ),
}
EXTERNAL_TABLES: list[str] = [*EXTERNAL_INCLUDE, "odds"]


def pinned_version(manifest_path: Path | None = None) -> str:
    return load_manifest(manifest_path)["pinned"]


def raw_dir_for(version: str, manifest_path: Path | None = None) -> Path:
    entry = load_manifest(manifest_path)["versions"][version]
    p = Path(entry["raw_dir"])
    return p if p.is_absolute() else settings.root / p


# Bump when INCLUDE, EXTERNAL_INCLUDE or the table build change, so an existing database built with older
# columns is never reused. A change of external pins needs no bump: `materialise` compares meta.external_hash
# with the manifest and rebuilds. 3: external tables (EA, injuries, Wikidata, odds).
SCHEMA_REV = 3


def snapshot_db_path(version: str) -> Path:
    return settings.data_dir / f"{version}-s{SCHEMA_REV}.duckdb"


def materialise(version: str) -> Path:
    """Build `data/<version>-s<REV>.duckdb` from the raw files, or rebuild it when `stale_reason` says so.
    Returns its path. The build goes to a temporary file that replaces the old one in one step."""
    path = snapshot_db_path(version)
    if path.exists() and stale_reason(path) is None:
        return path
    raw = raw_dir_for(version)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        build_tables(con, version, raw)
    except BaseException:
        con.close()
        tmp.with_name(tmp.name + ".wal").unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)  # a failed build leaves no partial file; the old database stays as it was
        raise
    con.close()
    os.replace(tmp, path)
    return path


def stale_reason(path: Path, manifest: dict | None = None) -> str | None:
    """Why the database at `path` must be rebuilt, or None when it is current: its `meta.external_hash`
    differs from the manifest's external pins, or it was built without odds and the odds files now match."""
    manifest = manifest or load_manifest()
    try:
        meta = meta_of(path)
    except duckdb.Error as exc:
        return f"unreadable meta ({exc})"
    want = external_hash(manifest)
    if meta.get("external_hash") != want:
        return f"built from external pins {meta.get('external_hash')}, the manifest pins {want}"
    status = meta.get("odds_status", "")
    if status != "complete":
        files = manifest["external"]["files"]
        names = status.removeprefix("missing: ").split(", ") if status.startswith("missing: ") else None
        names = [n for n in names or odds_files(files) if n in files]
        if not external_problems(external_dir(manifest), files, names):
            return f"odds status {status!r}, and the odds files now match their pins"
    return None


def meta_of(path: Path) -> dict[str, str]:
    """The `meta` table of the database at `path` (data_version, external_hash, odds_status)."""
    con = duckdb.connect(str(path), read_only=True)
    try:
        return dict(con.execute("select key, value from meta").fetchall())
    finally:
        con.close()


def odds_files(files: dict[str, dict]) -> list[str]:
    return sorted(n for n, spec in files.items() if spec.get("table") == "odds")


def external_problems(ext: Path, files: dict[str, dict], names: list[str] | None = None) -> dict[str, str]:
    """File -> what is wrong with it ('missing', or the digest that differs from its pin), for `names` (all)."""
    out: dict[str, str] = {}
    for name in sorted(files if names is None else names):
        spec, p = files[name], ext / name
        if not p.exists():
            out[name] = "missing"
        elif (got := digest(p, spec)) != spec["sha256"]:
            out[name] = f"digest {short_digest(got)} is not the pinned {spec['sha256'][:12]}"
    return out


def build_tables(con: duckdb.DuckDBPyConnection, version: str, raw: Path, ext: Path | None = None) -> None:
    """Create every snapshot and external table plus `meta` in `con`. Shared with `tools.registry`.

    Raises `SnapshotMismatch` when a core external file is missing or differs from its pin; odds files
    that are missing or differ leave the `odds` table out and are listed in `meta.odds_status`.
    """
    manifest = load_manifest()
    files = manifest["external"]["files"]
    ext = Path(ext) if ext else external_dir(manifest)
    problems = external_problems(ext, files)
    core = {n: why for n, why in problems.items() if files[n].get("table") != "odds"}
    if core:
        lines = "\n".join(f"{n}: {why}" for n, why in core.items())
        raise SnapshotMismatch(f"{len(core)} external file(s) under {ext} do not match the manifest (run `tda fetch`):\n{lines}")
    bad_odds = sorted(n for n in problems if n not in core)
    for table, cols in INCLUDE.items():
        src = (Path(raw) / f"{table}.csv.gz").as_posix()
        con.execute(f"create table {table} as select {cols} from read_csv_auto('{src}', header=true, sample_size=-1)")
    for table, (f, cols, where) in EXTERNAL_INCLUDE.items():
        src = (ext / f).as_posix()
        opts = ", all_varchar=true" if table == "wikidata_citizenship" else ""
        con.execute(
            f"create table {table} as select {cols} from read_csv('{src}', header=true, sample_size=-1{opts}) "
            f"where {where}"
        )
    if not bad_odds:
        con.register("odds_src", odds_frame(ext))
        con.execute(
            "create table odds as select * replace (cast(date as date) as date) from odds_src "
            "order by competition_id, date, home_team"
        )
        con.unregister("odds_src")
    odds_status = "complete" if not bad_odds else "missing: " + ", ".join(bad_odds)
    con.execute("create table meta(key varchar primary key, value varchar)")
    con.execute(
        "insert into meta values ('data_version', ?), ('external_hash', ?), ('odds_status', ?)",
        [version, external_hash(manifest), odds_status],
    )
    con.execute("checkpoint")


def odds_frame(ext: Path) -> pd.DataFrame:
    """Every pinned football-data.co.uk file as one frame with `ODDS_COLUMNS`."""
    rows: list[dict] = []
    for year in FOOTBALL_DATA_SEASONS:
        for code, comp in FOOTBALL_DATA_LEAGUES.items():
            rows += parse_football_data((ext / football_data_file(code, year)).read_bytes(), code, comp, year)
    for code, comp in FOOTBALL_DATA_EXTRA.items():
        data = (ext / football_data_file(code)).read_bytes()
        rows += parse_football_data(data, code, comp, None, FOOTBALL_DATA_THROUGH)
    df = pd.DataFrame(rows, columns=ODDS_COLUMNS)
    df["season"] = df["season"].astype("int32")
    for c in FD_INT:
        df[c] = df[c].astype("Int32")
    return df


def open_duck(data_version: str | None = None) -> duckdb.DuckDBPyConnection:
    """Read-only connection to a snapshot (the pinned one by default)."""
    version = data_version or pinned_version()
    return duckdb.connect(str(materialise(version)), read_only=True)


def data_version_of(con: duckdb.DuckDBPyConnection) -> str:
    return con.execute("select value from meta where key = 'data_version'").fetchall()[0][0]
