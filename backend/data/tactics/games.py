"""Club systems and managers from Transfermarkt `games.csv` (starting formation and manager per league game).

Formation family (`parse_formation`, `family_code`). The listed starting formation, with an optional
"Starting Line-up: " prefix stripped, is a dash-separated list of outfield lines summing to ten, then an
optional word (Attacking, Defending, flat, double 6, Diamond). Two numbers are read from it:
- defensive line: the first number, kept when it is 3, 4 or 5 (a back three, four or five); anything else
  (0, 1, 2, 6 or 7 at the back, a handful of games) is unknown (NaN);
- central strikers: from the front line, the last number. 1 is one striker; 2 is two; 3 is a front three,
  read as one central striker between two wide forwards (4-3-3, 3-4-3, 5-2-3); 4 is read as two central
  strikers with two wide forwards (4-2-4, 3-3-4, 5-1-4); 0, 5 and 6 at the front are unknown. The trailing
  word never changes either number (4-4-2 Diamond has two strikers, 5-4-1 Diamond one).
The family is the pair, coded "back4_1cf", and is NaN when either number is unknown. Every string in the
pinned snapshot is listed with its parse in `tests/data/test_tactics_games.py`.

Completed season (`completed_seasons`). A league-season (competition_id, season) is completed for as_of when
its last domestic-league game is dated before as_of, read from all of its games, not from rows already
filtered to as_of. Season labels are never compared across leagues: Transfermarkt labels a calendar-year
season by the year before (MLS season 2024 is played in 2025), so every rule here works on dates. Choice: when
as_of is after the snapshot's last league game (serving past the snapshot), the latest season of a league
may be cut off by the snapshot, so a season counts as completed only when the league's next season exists in
the data, or every club played the same whole number of rounds, at least two (`full_rounds`), or its clubs
played at least 80% as many games as in the previous season (split formats such as A1 and C1). Leagues that
shrank (FR1 380 to 306 games) keep their latest full season; a calendar-year season still in progress at the
snapshot end (MLS, BRA1, NO1, SE1 2025) is not completed. For any as_of inside the snapshot, which covers
every backtest date, the rule is exactly the date rule.

Club system (`club_system`). The club's last completed season is its league-season that is the latest
completed season of its competition (rank 1). Choice: a club with no game in that season (promoted from a
division the snapshot does not cover) has no last completed season and its system is NaN, rather than a
system read from an older season. Main family: the most frequent family over its games in that season with
a known family; ties go to the family used most recently. The share is main-family games over games with a
known family. The defensive-line type (used for roles) is the most frequent defensive line over its games
with a known line, chosen separately, ties again to the most recent.

Managers (`manager_table`). Manager at as_of: the manager named for the club in its latest league game dated
before as_of. Manager of the last completed season: the one named in most of its games in that season, ties
to the most recent. Continuity is 1 when they are the same person (names compared after case folding and
whitespace collapsing), 0 when not, NaN when either is unknown. When the manager is new, his previous club is
the club (other than the buyer) of his latest league game before as_of as a manager; his family there is the
main family over all his league games for that club before as_of, with the same tie rule. `new_manager_same_family` is 1 when that family equals the club's main family, 0 when not, NaN when he
is not new or either family is unknown. Limit: managers are matched by name only.

As-of: every table here is built from games dated before as_of (the completed-season rule implies it for
seasons; the manager at as_of reads `date < as_of` directly).
"""

from __future__ import annotations

import re
from datetime import date

import duckdb
import numpy as np
import pandas as pd

from backend.data.tactics.cache import cache_dir, cached, raw_file

PREFIX = "Starting Line-up:"
_SHAPE = re.compile(r"^(\d+(?:-\d+)+)(?:\s+(.+))?$")
DEF_LINES = (3, 4, 5)
STRIKERS_BY_FRONT = {1: 1, 2: 2, 3: 1, 4: 2}
FULL_SEASON_SHARE = 0.8
LINE_WORDS = {3: "a back three", 4: "a back four", 5: "a back five"}
STRIKER_WORDS = {1: "one central striker", 2: "two central strikers"}


def parse_formation(s) -> tuple[float, float]:
    """(defensive line, central strikers) of a formation string, NaN where unknown (module docstring)."""
    if not isinstance(s, str):
        return (np.nan, np.nan)
    t = s.strip()
    if t.startswith(PREFIX):
        t = t[len(PREFIX):].strip()
    m = _SHAPE.match(t)
    if not m:
        return (np.nan, np.nan)
    lines = [int(x) for x in m.group(1).split("-")]
    if sum(lines) != 10:
        return (np.nan, np.nan)
    line = float(lines[0]) if lines[0] in DEF_LINES else np.nan
    st = STRIKERS_BY_FRONT.get(lines[-1])
    return (line, float(st) if st is not None else np.nan)


def family_code(line: float, strikers: float) -> str | None:
    if pd.isna(line) or pd.isna(strikers):
        return None
    return f"back{int(line)}_{int(strikers)}cf"


def family_words(code: str | None) -> str | None:
    """'back4_1cf' -> 'a back four with one central striker'."""
    if not isinstance(code, str):
        return None
    m = re.fullmatch(r"back(\d)_(\d)cf", code)
    if not m:
        return None
    return f"{LINE_WORDS[int(m.group(1))]} with {STRIKER_WORDS[int(m.group(2))]}"


def season_label(first: date, last: date) -> str:
    """'2021/22' for a season across two calendar years, '2021' for a calendar-year one."""
    first, last = pd.Timestamp(first), pd.Timestamp(last)
    return str(first.year) if first.year == last.year else f"{first.year}/{str(last.year)[2:]}"


def normalise_name(s) -> str | None:
    if not isinstance(s, str) or not s.strip():
        return None
    return " ".join(s.split()).casefold()


# ---------------------------------------------------------------- frames


def club_games_from(games: pd.DataFrame) -> pd.DataFrame:
    """One row per (league game, club) from a games frame with home_/away_ columns.

    Input columns: game_id, competition_id, season, date, home_club_id, away_club_id, home_club_formation,
    away_club_formation, home_club_manager_name, away_club_manager_name, home_club_name, away_club_name."""
    parts = []
    for side in ("home", "away"):
        p = games[["game_id", "competition_id", "season", "date"]].copy()
        p["club_id"] = games[f"{side}_club_id"]
        p["club_name"] = games[f"{side}_club_name"]
        p["formation"] = games[f"{side}_club_formation"]
        p["manager"] = games[f"{side}_club_manager_name"]
        parts.append(p)
    df = pd.concat(parts, ignore_index=True)
    df = df[df["club_id"].notna()].copy()
    df["club_id"] = df["club_id"].astype("int64")
    df["date"] = pd.to_datetime(df["date"])
    parsed = df["formation"].map(parse_formation)
    df["def_line"] = [p[0] for p in parsed]
    df["strikers"] = [p[1] for p in parsed]
    df["family"] = [family_code(a, b) for a, b in zip(df["def_line"], df["strikers"])]
    df["manager_key"] = df["manager"].map(normalise_name)
    return df.sort_values(["date", "game_id", "club_id"]).reset_index(drop=True)


_GAMES_SQL = """
select game_id, competition_id, season, date, home_club_id, away_club_id, home_club_name, away_club_name,
       home_club_formation, away_club_formation, home_club_manager_name, away_club_manager_name
from read_csv_auto('{src}', header=true, sample_size=-1)
where competition_type = 'domestic_league'
"""


def club_games(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Every domestic-league (game, club) row of the snapshot with its formation family and manager (cached)."""
    def build() -> pd.DataFrame:
        g = con.execute(_GAMES_SQL.format(src=raw_file(con, "games.csv.gz"))).df()
        return club_games_from(g)
    return cached(cache_dir(con) / "club_games.parquet", build)


def league_seasons(cg: pd.DataFrame) -> pd.DataFrame:
    """competition_id, season, first_date, last_date, n_games (distinct games), season_year (calendar year
    of the first game, the API-Football season number of the same season), label, and the round shape:
    n_clubs, min_club_games, max_club_games."""
    g = cg.groupby(["competition_id", "season"]).agg(
        first_date=("date", "min"), last_date=("date", "max"), n_games=("game_id", "nunique"),
        n_clubs=("club_id", "nunique"),
    ).reset_index()
    per_club = cg.groupby(["competition_id", "season", "club_id"])["game_id"].nunique()
    shape = per_club.groupby(["competition_id", "season"]).agg(["min", "max"]).rename(
        columns={"min": "min_club_games", "max": "max_club_games"}).reset_index()
    g = g.merge(shape, on=["competition_id", "season"], how="left")
    g["season_year"] = g["first_date"].dt.year.astype("int64")
    g["label"] = [season_label(a, b) for a, b in zip(g["first_date"], g["last_date"])]
    return g


def full_rounds(ls: pd.DataFrame) -> pd.Series:
    """True when every club played the same number of games, at least two full rounds of the others and a
    whole number of rounds (20 clubs: 38, 18 clubs: 34, 12 clubs: 22 or 33)."""
    others = ls["n_clubs"] - 1
    g = ls["max_club_games"]
    return (ls["min_club_games"] == g) & (others >= 1) & (g >= 2 * others) & (g % others.where(others > 0, 1) == 0)


def completed_seasons(ls: pd.DataFrame, as_of: date, snapshot_end: date | None = None) -> pd.DataFrame:
    """League-seasons completed for as_of, with `rank` 1 for each competition's latest, 2 for the one before.

    Inside the snapshot (as_of on or before its last league game, every backtest date) the rule is the date
    rule. After it (serving), a season whose last game is before as_of may have been cut off by the snapshot,
    so it counts only when the league's next season exists in the data (it started before the snapshot end,
    so before as_of), or the season is complete in shape (`full_rounds`), or its clubs played at least 80% as
    many games as in the league's previous season (split and short-tournament formats: A1, C1, AUS1, MEX1).
    A league that shrank is fine (TR1 36 to 34 games a club); an in-progress calendar-year season (13 to 18
    games against 30 to 38) is not completed."""
    cut = pd.Timestamp(as_of)
    done = ls[ls["last_date"] < cut].copy()
    if snapshot_end is not None and cut > pd.Timestamp(snapshot_end):
        nxt = ls[ls["first_date"] < cut].groupby("competition_id")["first_date"].max()
        has_next = done["first_date"] < done["competition_id"].map(nxt)
        o = ls.sort_values(["competition_id", "first_date"])
        prev = o.groupby("competition_id")["max_club_games"].shift().reindex(done.index)
        as_long = done["max_club_games"] >= FULL_SEASON_SHARE * prev
        done = done[has_next | full_rounds(done) | as_long.fillna(False)]
    done["rank"] = done.groupby("competition_id")["last_date"].rank(ascending=False, method="first").astype(int)
    return done.sort_values(["competition_id", "rank"]).reset_index(drop=True)


def _mode_recent(df: pd.DataFrame, keys: list[str], value: str) -> pd.DataFrame:
    """Most frequent `value` per `keys` (NaN values ignored), ties to the most recent `date`.
    Returns keys, value, `<value>_n` (its count) and `<value>_known` (rows with a known value)."""
    d = df[df[value].notna()]
    if d.empty:
        return pd.DataFrame(columns=[*keys, value, f"{value}_n", f"{value}_known"])
    c = d.groupby([*keys, value]).agg(n=("date", "size"), last=("date", "max")).reset_index()
    c = c.sort_values([*keys, "n", "last", value], ascending=[True] * len(keys) + [False, False, True])
    top = c.groupby(keys).head(1).rename(columns={"n": f"{value}_n"}).drop(columns="last")
    known = d.groupby(keys).size().rename(f"{value}_known").reset_index()
    return top.merge(known, on=keys)


def last_completed_games(cg: pd.DataFrame, ls: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Each club's games in its last completed season (the rank-1 season of its competition), as of as_of."""
    done = completed_seasons(ls, as_of, snapshot_end=cg["date"].max())
    r1 = done[done["rank"] == 1][["competition_id", "season", "first_date", "last_date", "label"]]
    g = cg.merge(r1, on=["competition_id", "season"], how="inner")
    g = g[g["date"] < pd.Timestamp(as_of)]
    # a club in two rank-1 seasons (two competitions) keeps the one that ended last
    latest = g.groupby("club_id")["last_date"].transform("max")
    return g[g["last_date"] == latest]


def club_system(cg: pd.DataFrame, ls: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Per club: its last completed season, main family and share, and defensive-line type (docstring)."""
    g = last_completed_games(cg, ls, as_of)
    keys = ["club_id"]
    base = g.groupby(keys).agg(
        competition_id=("competition_id", "first"), season=("season", "first"), label=("label", "first"),
        season_first=("first_date", "first"), season_last=("last_date", "first"),
        club_name=("club_name", "last"), games=("game_id", "nunique"),
    ).reset_index()
    fam = _mode_recent(g, keys, "family").rename(
        columns={"family": "main_family", "family_n": "main_family_games", "family_known": "family_known"})
    line = _mode_recent(g, keys, "def_line").rename(
        columns={"def_line_n": "def_line_games", "def_line_known": "def_line_known"})
    out = base.merge(fam, on=keys, how="left").merge(line, on=keys, how="left")
    out["family_share"] = out["main_family_games"].astype(float) / out["family_known"].astype(float)
    out["def_line"] = out["def_line"].astype(float)
    return out


def manager_table(cg: pd.DataFrame, ls: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Per club with a league game before as_of: manager now, manager of the last completed season,
    continuity, and a new manager's previous club and family there (module docstring)."""
    cut = pd.Timestamp(as_of)
    before = cg[cg["date"] < cut]
    now = before.sort_values(["date", "game_id"]).groupby("club_id").tail(1)
    now = now[["club_id", "manager", "manager_key", "date"]].rename(
        columns={"manager": "manager_now", "manager_key": "now_key", "date": "manager_now_date"})
    g = last_completed_games(cg, ls, as_of)
    main = _mode_recent(g, ["club_id"], "manager_key").rename(
        columns={"manager_key": "main_key", "manager_key_n": "manager_main_games", "manager_key_known": "manager_games"})
    names = g.dropna(subset=["manager_key"]).groupby(["club_id", "manager_key"])["manager"].last()
    main["manager_main"] = [names.get((c, k)) for c, k in zip(main["club_id"], main["main_key"])]
    sysf = club_system(cg, ls, as_of)[["club_id", "main_family"]]
    out = now.merge(main, on="club_id", how="left").merge(sysf, on="club_id", how="left")
    known = out["now_key"].notna() & out["main_key"].notna()
    out["continuity"] = np.where(known, (out["now_key"] == out["main_key"]).astype(float), np.nan)
    out["new_manager"] = known & (out["now_key"] != out["main_key"])

    prev_cols = ["prev_club_id", "prev_club_name", "prev_competition_id", "prev_season", "prev_family",
                 "prev_family_games", "prev_games"]  # fmt: skip
    for c in prev_cols:
        out[c] = np.nan
    out["prev_club_name"] = out["prev_club_name"].astype(object)
    out["prev_competition_id"] = out["prev_competition_id"].astype(object)
    out["prev_family"] = out["prev_family"].astype(object)
    mgr = before.dropna(subset=["manager_key"])
    for i in out.index[out["new_manager"]]:
        club, key = out.at[i, "club_id"], out.at[i, "now_key"]
        his = mgr[(mgr["manager_key"] == key) & (mgr["club_id"] != club)]
        if his.empty:
            continue
        last = his.iloc[-1]
        there = his[his["club_id"] == last["club_id"]]  # all his league games there before as_of
        fam = _mode_recent(there.assign(k=1), ["k"], "family")
        out.at[i, "prev_club_id"] = last["club_id"]
        out.at[i, "prev_club_name"] = last["club_name"]
        out.at[i, "prev_competition_id"] = last["competition_id"]
        out.at[i, "prev_season"] = last["season"]
        out.at[i, "prev_games"] = there["game_id"].nunique()
        if not fam.empty:
            out.at[i, "prev_family"] = fam["family"].iloc[0]
            out.at[i, "prev_family_games"] = fam["family_n"].iloc[0]
    both = out["new_manager"] & out["prev_family"].notna() & out["main_family"].notna()
    out["new_manager_same_family"] = np.where(both, (out["prev_family"] == out["main_family"]).astype(float), np.nan)
    return out.drop(columns=["now_key", "main_key"]).reset_index(drop=True)
