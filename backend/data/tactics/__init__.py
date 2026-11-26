"""Tactical fit: how the buying club plays against how the player has been used and plays, read before as_of.

Design and pre-registered test: docs/superpowers/specs/2026-11-26-tactical-fit-design.md; the test is
scripts/tactical_test.py. Entry points: `features.tactical_features` and `features.tactical_description`.

What it reads:
- Transfermarkt `games.csv.gz` of the pinned snapshot (raw file, read with DuckDB `read_csv_auto` on an
  explicit column list): per domestic-league game, date, season, clubs, starting formation and manager of each
  side. These columns are not in the DuckDB build (`games.py`).
- Transfermarkt `game_lineups.csv.gz` (raw file, explicit columns): starting line-ups with each player's listed
  position (`lineups.py`). Minutes per game come from the DuckDB `appearances` table.
- The DuckDB `players` table (name, first and last name, date of birth) and `appearances` joined to `games`
  (league clubs per player and season), to match API-Football players (`match.py`).
- The API-Football `/players` cache in data/raw-ext/api-football/players (`apif.py`; fetched by `fetch_api.py`
  with the user's key, never committed), complete league-seasons only (`style.py`).

As-of rules:
- A league-season is completed for as_of when its last domestic-league game is dated before as_of
  (`games.completed_seasons`), decided on dates, so calendar-year leagues work.
- Formations, managers and lineups: rows dated before as_of. A club's system and the manager of its season come
  from its last completed season; the manager at as_of is the one named in its latest league game before as_of.
- API-Football season totals are used only after their season is over (`style.season_ready`: the later of the
  Transfermarkt last game and 30 June after, or 31 December for a calendar-year season), since they cannot be
  split by date; only the league-seasons usable at as_of are read and matched (`features.api_at`), so later
  pages never change earlier features; the standardisation population is the profiles usable at as_of.
- Names and dates of birth identify players for the join only and are never a feature.

Derived tables are cached as parquet under state/tactics/<data_version>/<code hash>/ (gitignored; the code hash
covers every module here, so a changed definition never reads an older table); tables built from the API cache
carry the page-set digest in their names. None of these modules is hashed into a backtest or cohort
cache key (those hash backend/data/*.py, not this subpackage).
"""
