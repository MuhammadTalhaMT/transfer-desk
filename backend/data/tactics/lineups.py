"""Player role history from Transfermarkt `game_lineups.csv`: league starts by listed position and by his team's
formation family in that game, and the system and role familiarity the tactical-fit design defines.

Starts (`league_starts`): `starting_lineup` rows of domestic-league games (substitutes are not starts), joined
to the formation of the player's own team in that game (`games.club_games`) and to his minutes in it
(`appearances.minutes_played`, used to weight role templates in style.py). A duplicated (game, player) row is
kept once.

Role (`ROLE_MAP`, one explicit table): the role is read from the listed position and his team's defensive line
in that game. Only the back line and the wide players change role with the line: a centre-back in a back three
or five is a back-three centre-back; a "Left-Back" or "Left Midfield" start in a back three or five is a left
wing-back; in a back four a "Left-Back" is a left full-back and a "Left Midfield" a left wide midfielder.
Other positions keep one role whatever the line. Sweeper is read as a centre-back. The generic positions some
lineups carry ("Attack", "Defender", "Midfield", "midfield") and unknown lines have no role.

Window (`history`). A player's last two completed seasons are, for each competition, its two latest
completed league-seasons (`games.completed_seasons` rank 1 and 2, decided from dates, so calendar-year leagues
work). His starts in those league-seasons (all dated before as_of) are his history. Choice: this is per
competition, not "the two latest seasons he started in", so a player whose last covered starts are older than
that has no history (NaN), not a stale one. Among those league-seasons he keeps his own two latest by the
season's last game, so a player who changed competition carries two league-seasons, not up to four.

Familiarity (`familiarity`), for a player and a buyer:
- system familiarity = starts in the buyer's main family / starts with a known family. NaN when he has no
  start with a known family or the buyer's family is unknown. Starts in games with no parsable formation are
  left out of both counts (missing data, not a mismatch).
- his position: his most frequent specific listed position over his history (generic positions ignored),
  ties to the position of his latest start.
- target role: `ROLE_MAP[(his position, buyer's defensive-line type)]`.
- role familiarity = starts whose role equals the target role / starts with a known role. NaN when he has no
  start with a known role, no position, or the buyer's line is unknown.
"""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd

from backend.data.tactics.cache import cache_dir, cached, raw_file
from backend.data.tactics.games import club_games, completed_seasons, league_seasons

# (lineup position, defensive line) -> role. One explicit table; anything not here has no role.
ROLE_MAP: dict[tuple[str, int], str] = {
    ("Goalkeeper", 3): "goalkeeper",
    ("Goalkeeper", 4): "goalkeeper",
    ("Goalkeeper", 5): "goalkeeper",
    ("Sweeper", 3): "centre_back_in_three",
    ("Sweeper", 4): "centre_back_in_two",
    ("Sweeper", 5): "centre_back_in_three",
    ("Centre-Back", 3): "centre_back_in_three",
    ("Centre-Back", 4): "centre_back_in_two",
    ("Centre-Back", 5): "centre_back_in_three",
    ("Left-Back", 3): "left_wing_back",
    ("Left-Back", 4): "left_full_back",
    ("Left-Back", 5): "left_wing_back",
    ("Right-Back", 3): "right_wing_back",
    ("Right-Back", 4): "right_full_back",
    ("Right-Back", 5): "right_wing_back",
    ("Left Midfield", 3): "left_wing_back",
    ("Left Midfield", 4): "left_wide_midfielder",
    ("Left Midfield", 5): "left_wing_back",
    ("Right Midfield", 3): "right_wing_back",
    ("Right Midfield", 4): "right_wide_midfielder",
    ("Right Midfield", 5): "right_wing_back",
    ("Defensive Midfield", 3): "defensive_midfielder",
    ("Defensive Midfield", 4): "defensive_midfielder",
    ("Defensive Midfield", 5): "defensive_midfielder",
    ("Central Midfield", 3): "central_midfielder",
    ("Central Midfield", 4): "central_midfielder",
    ("Central Midfield", 5): "central_midfielder",
    ("Attacking Midfield", 3): "attacking_midfielder",
    ("Attacking Midfield", 4): "attacking_midfielder",
    ("Attacking Midfield", 5): "attacking_midfielder",
    ("Left Winger", 3): "left_winger",
    ("Left Winger", 4): "left_winger",
    ("Left Winger", 5): "left_winger",
    ("Right Winger", 3): "right_winger",
    ("Right Winger", 4): "right_winger",
    ("Right Winger", 5): "right_winger",
    ("Second Striker", 3): "second_striker",
    ("Second Striker", 4): "second_striker",
    ("Second Striker", 5): "second_striker",
    ("Centre-Forward", 3): "centre_forward",
    ("Centre-Forward", 4): "centre_forward",
    ("Centre-Forward", 5): "centre_forward",
}
SPECIFIC_POSITIONS = sorted({p for p, _ in ROLE_MAP})
ROLE_WORDS = {
    "goalkeeper": "in goal",
    "centre_back_in_three": "at centre-back in a back three or five",
    "centre_back_in_two": "at centre-back in a back four",
    "left_wing_back": "at left wing-back",
    "right_wing_back": "at right wing-back",
    "left_full_back": "at left-back in a back four",
    "right_full_back": "at right-back in a back four",
    "left_wide_midfielder": "in left midfield in a back four",
    "right_wide_midfielder": "in right midfield in a back four",
    "defensive_midfielder": "in defensive midfield",
    "central_midfielder": "in central midfield",
    "attacking_midfielder": "in attacking midfield",
    "left_winger": "on the left wing",
    "right_winger": "on the right wing",
    "second_striker": "as a second striker",
    "centre_forward": "at centre-forward",
}


def role_of(position, line) -> str | None:
    if not isinstance(position, str) or pd.isna(line):
        return None
    return ROLE_MAP.get((position, int(line)))


_LINEUPS_SQL = """
select game_id, player_id, club_id, position
from read_csv_auto('{src}', header=true, sample_size=-1)
where type = 'starting_lineup' and player_id is not null and club_id is not null
"""


def starts_from(lineups: pd.DataFrame, cg: pd.DataFrame, minutes: pd.DataFrame | None = None) -> pd.DataFrame:
    """League starts: lineup rows (game_id, player_id, club_id, position) joined to the (game, club) rows of
    `club_games` (league games only) and, when given, minutes (game_id, player_id, minutes)."""
    lu = lineups.drop_duplicates(["game_id", "player_id"]).astype({"game_id": "int64", "player_id": "int64",
                                                                   "club_id": "int64"})  # fmt: skip
    keep = ["game_id", "club_id", "competition_id", "season", "date", "def_line", "strikers", "family"]
    s = lu.merge(cg[keep], on=["game_id", "club_id"], how="inner")
    s["role"] = [role_of(p, ln) for p, ln in zip(s["position"], s["def_line"])]
    if minutes is not None:
        s = s.merge(minutes, on=["game_id", "player_id"], how="left")
    else:
        s["minutes"] = np.nan
    return s.sort_values(["date", "game_id", "player_id"]).reset_index(drop=True)


def league_starts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Every league start of the snapshot with position, family, role and minutes (cached)."""
    def build() -> pd.DataFrame:
        lu = con.execute(_LINEUPS_SQL.format(src=raw_file(con, "game_lineups.csv.gz"))).df()
        mins = con.execute(
            "select game_id, player_id, sum(minutes_played) as minutes from appearances group by 1, 2"
        ).df()
        return starts_from(lu, club_games(con), mins)
    return cached(cache_dir(con) / "league_starts.parquet", build)


def history(starts: pd.DataFrame, ls: pd.DataFrame, as_of: date, snapshot_end=None) -> pd.DataFrame:
    """Starts in each competition's two latest completed league-seasons, dated before as_of (docstring)."""
    done = completed_seasons(ls, as_of, snapshot_end)
    two = done[done["rank"] <= 2][["competition_id", "season", "last_date"]]
    h = starts.merge(two, on=["competition_id", "season"], how="inner")
    h = h[h["date"] < pd.Timestamp(as_of)]
    # his own two latest league-seasons among them, by the season's last game (a winter mover or a player
    # between a calendar-year and a European league would otherwise carry up to four)
    seasons = h[["player_id", "competition_id", "season", "last_date"]].drop_duplicates()
    seasons = seasons.sort_values(["player_id", "last_date", "competition_id"], ascending=[True, False, True])
    keep = seasons.groupby("player_id").head(2)[["player_id", "competition_id", "season"]]
    h = h.merge(keep, on=["player_id", "competition_id", "season"], how="inner")
    return h.drop(columns=["last_date"]).sort_values(["date", "game_id", "player_id"]).reset_index(drop=True)


def main_position(h: pd.DataFrame) -> pd.DataFrame:
    """player_id, position (most frequent specific position, ties to his latest start), position_starts."""
    d = h[h["position"].isin(SPECIFIC_POSITIONS)]
    if d.empty:
        return pd.DataFrame(columns=["player_id", "position", "position_starts"])
    c = d.groupby(["player_id", "position"]).agg(n=("game_id", "size"), last=("date", "max")).reset_index()
    c = c.sort_values(["player_id", "n", "last", "position"], ascending=[True, False, False, True])
    return c.groupby("player_id").head(1)[["player_id", "position", "n"]].rename(columns={"n": "position_starts"})


def familiarity(h: pd.DataFrame, targets: pd.DataFrame) -> pd.DataFrame:
    """System and role familiarity per target row.

    `targets`: player_id, main_family (the buyer's), def_line (the buyer's defensive-line type). Returns the
    targets' index with: starts, family_known, in_family, system_familiarity, position, target_role,
    role_known, in_role, role_familiarity."""
    t = targets[["player_id", "main_family", "def_line"]].copy()
    t["_row"] = np.arange(len(t))
    pos = main_position(h)
    t = t.merge(pos, on="player_id", how="left")
    t["target_role"] = [role_of(p, ln) for p, ln in zip(t["position"], t["def_line"])]

    hh = h[["player_id", "family", "role"]].merge(t[["_row", "player_id", "main_family", "target_role"]],
                                                  on="player_id", how="inner")  # fmt: skip
    hh["fam_known"] = hh["family"].notna()
    hh["in_fam"] = hh["fam_known"] & (hh["family"] == hh["main_family"])
    hh["role_known"] = hh["role"].notna()
    hh["in_role"] = hh["role_known"] & (hh["role"] == hh["target_role"])
    agg = hh.groupby("_row").agg(starts=("player_id", "size"), family_known=("fam_known", "sum"),
                                 in_family=("in_fam", "sum"), role_known=("role_known", "sum"),
                                 in_role=("in_role", "sum"))  # fmt: skip
    t = t.merge(agg, left_on="_row", right_index=True, how="left")
    for c in ["starts", "family_known", "in_family", "role_known", "in_role"]:
        t[c] = t[c].fillna(0).astype(int)
    fam_ok = (t["family_known"] > 0) & t["main_family"].notna()
    t["system_familiarity"] = np.where(fam_ok, t["in_family"] / t["family_known"].where(t["family_known"] > 0), np.nan)
    role_ok = (t["role_known"] > 0) & t["target_role"].notna()
    t["role_familiarity"] = np.where(role_ok, t["in_role"] / t["role_known"].where(t["role_known"] > 0), np.nan)
    t = t.sort_values("_row")
    t.index = targets.index
    return t.drop(columns=["_row"])


def history_as_of(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    cg = club_games(con)
    return history(league_starts(con), league_seasons(cg), as_of, snapshot_end=cg["date"].max())
