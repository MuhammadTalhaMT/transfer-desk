"""Join API-Football players to Transfermarkt `player_id`, and API teams to Transfermarkt clubs.

Names (`fold`, `name_tokens`): Unicode NFKD with combining marks dropped, plus explicit folds for letters NFKD
does not decompose (ø to o, æ to ae, ł to l, ß to ss, dotless ı to i, đ to d, œ to oe, upper case too), then
case folded and split on anything that is not a letter or digit. Tokens of one character (initials such as
"M.") and name particles (de, da, van, der and so on, `PARTICLES`) are dropped. A player's token set is the
union over his name, first name and last name.

Players (`match_players`), one-to-one, never guessed:
1. Candidates: Transfermarkt players with the same date of birth. The name score is the number of shared
   tokens; a candidate needs at least one. When the API player has 900+ minutes in a league-season the
   snapshot covers, a candidate must have a Transfermarkt league appearance in at least one such
   league-season ("not_in_league" when none is left): a shared surname and birth date alone is not enough.
2. The candidates with the highest score are kept. One left: matched ("name").
3. Teams: each API (league, season, team) is mapped to the Transfermarkt club most of its step-2 matched
   players appeared for in the same league-season (at least two players and at least half of them). A team
   with no such majority is mapped by club name tokens when one Transfermarkt club of that league-season
   shares the most tokens with it (at least one, generic words such as FC dropped). Two API teams on one
   Transfermarkt club and league-season: a players mapping beats a name mapping, then the most votes wins; an
   exact tie maps neither.
4. A tie left after step 2 is broken by club: the candidates who appeared for the mapped club of one of his
   API teams in that league-season. One left: matched ("club"). Otherwise unmatched ("ambiguous").
5. A Transfermarkt player claimed by more than one API player keeps the one with the higher score (the others:
   "lost_claim"); on an equal top score none of them is matched ("conflict").
Scope (`features.api_at`): for an as_of, only the API league-seasons usable at it (`style.season_ready` before
as_of) are matched, so pages of later seasons never change earlier features.
API league-seasons are tied to Transfermarkt ones through `apif_leagues.json` (competition id) and the
season number (`games.league_seasons.season_year`).

Match rates (`match_rates`) per league-season, both ways: share of API players with 900+ minutes in that
league-season who are matched, and share of Transfermarkt players with 900+ league minutes there who are.

The mapping is persisted under `state/tactics/<data_version>/<code hash>/` keyed by the digest of the pages matched.
Dates of birth and names are as the two sources hold them today (not dated); they identify a player and
are never a feature.
"""

from __future__ import annotations

import re
import unicodedata

import duckdb
import numpy as np
import pandas as pd

from backend.data.tactics.cache import cache_dir, cached

FOLDS = str.maketrans({
    "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ł": "l", "Ł": "L", "ß": "ss", "ı": "i", "đ": "d", "Đ": "D",
    "œ": "oe", "Œ": "OE",
})  # fmt: skip
PARTICLES = {"de", "da", "do", "dos", "das", "del", "della", "di", "du", "van", "von", "der", "den", "ten", "ter",
             "la", "le", "el", "al", "y", "e", "bin", "ibn", "mc"}  # fmt: skip
CLUB_WORDS = {"fc", "cf", "ac", "sc", "sv", "fk", "sk", "cd", "ud", "rc", "as", "ss", "club", "de", "football",
              "futbol", "calcio", "sport", "sporting", "afc", "bk", "if", "kv", "krc", "rcd", "sd", "ca", "us",
              "vfb", "vfl", "tsg", "fsv", "ogc", "losc", "stade", "olympique", "real", "atletico", "united",
              "city"}  # fmt: skip
MIN_TEAM_VOTES = 2
MIN_MINUTES = 900


def fold(s) -> str:
    if not isinstance(s, str):
        return ""
    s = unicodedata.normalize("NFKD", s.translate(FOLDS))
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def name_tokens(*names) -> frozenset[str]:
    out: set[str] = set()
    for n in names:
        out |= {t for t in re.findall(r"[a-z0-9]+", fold(n)) if len(t) > 1 and t not in PARTICLES}
    return frozenset(out)


def club_tokens(name) -> frozenset[str]:
    return frozenset(t for t in re.findall(r"[a-z0-9]+", fold(name)) if len(t) > 2 and t not in CLUB_WORDS)


def season_keys(league_map: pd.DataFrame, ls: pd.DataFrame) -> pd.DataFrame:
    """api_league_id, api_season, competition_id, season: API league-seasons tied to Transfermarkt ones."""
    k = league_map[["competition_id", "api_league_id"]].merge(
        ls[["competition_id", "season", "season_year"]], on="competition_id")
    return k.rename(columns={"season_year": "api_season"})[["api_league_id", "api_season", "competition_id", "season"]]


def _api_players(ent: pd.DataFrame) -> pd.DataFrame:
    p = ent.sort_values(["api_season", "api_league_id"]).groupby("api_player_id").agg(
        name=("name", "first"), firstname=("firstname", "first"), lastname=("lastname", "first"),
        birth_date=("birth_date", "first")).reset_index()
    p["tokens"] = [name_tokens(a, b, c) for a, b, c in zip(p["name"], p["firstname"], p["lastname"])]
    return p


def match_players(ent: pd.DataFrame, tm: pd.DataFrame, tm_clubs: pd.DataFrame, keys: pd.DataFrame,
                  club_names: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:  # fmt: skip
    """(players, teams) mappings.

    ent: API entries (`apif` columns). tm: player_id, name, first_name, last_name, date_of_birth.
    tm_clubs: player_id, club_id, competition_id, season (his league clubs per Transfermarkt league-season).
    keys: `season_keys`. club_names: club_id, club_name, competition_id, season.
    players: api_player_id, player_id (NaN when unmatched), method, score.
    teams: api_league_id, api_season, team_id, club_id, team_method."""
    ap = _api_players(ent)
    t = tm[["player_id", "name", "first_name", "last_name", "date_of_birth"]].copy()
    t["date_of_birth"] = pd.to_datetime(t["date_of_birth"], errors="coerce")
    t["tm_tokens"] = [name_tokens(a, b, c) for a, b, c in zip(t["name"], t["first_name"], t["last_name"])]
    pairs = ap[["api_player_id", "birth_date", "tokens"]].dropna(subset=["birth_date"]).merge(
        t[["player_id", "date_of_birth", "tm_tokens"]], left_on="birth_date", right_on="date_of_birth")
    pairs["score"] = [len(a & b) for a, b in zip(pairs["tokens"], pairs["tm_tokens"])]
    has_dob = set(pairs["api_player_id"])
    pairs = pairs[pairs["score"] >= 1]
    named = set(pairs["api_player_id"])
    pairs = _in_league(pairs, ent, tm_clubs, keys)
    off_league = named - set(pairs["api_player_id"])
    best = pairs.groupby("api_player_id")["score"].transform("max")
    top = pairs[pairs["score"] == best][["api_player_id", "player_id", "score"]]
    n_top = top.groupby("api_player_id")["player_id"].transform("size")
    first = top[n_top == 1].assign(method="name")

    teams = map_teams(ent, first, tm_clubs, keys, club_names)

    tied = top[n_top > 1]
    second = pd.DataFrame(columns=["api_player_id", "player_id", "score", "method"])
    if len(tied):
        e = ent[ent["api_player_id"].isin(tied["api_player_id"])][["api_player_id", "api_league_id", "api_season", "team_id"]]
        e = e.merge(teams, on=["api_league_id", "api_season", "team_id"]).merge(keys, on=["api_league_id", "api_season"])
        cand = tied.merge(e[["api_player_id", "club_id", "competition_id", "season"]], on="api_player_id")
        cand = cand.merge(tm_clubs[["player_id", "club_id", "competition_id", "season"]],
                          on=["player_id", "club_id", "competition_id", "season"])  # fmt: skip
        cand = cand.drop_duplicates(["api_player_id", "player_id"])
        one = cand.groupby("api_player_id")["player_id"].transform("size") == 1
        second = cand[one][["api_player_id", "player_id", "score"]].assign(method="club")

    m = pd.concat([first, second], ignore_index=True)
    # one-to-one on the Transfermarkt side: the higher score keeps him, an equal top score leaves none
    top_score = m.groupby("player_id")["score"].transform("max")
    lost = set(m.loc[m["score"] < top_score, "api_player_id"])
    m = m[m["score"] == top_score]
    dup = m.groupby("player_id")["api_player_id"].transform("size") > 1
    conflict = set(m.loc[dup, "api_player_id"])
    m = m[~dup]

    out = ap[["api_player_id"]].merge(m, on="api_player_id", how="left")
    out["method"] = out["method"].astype(object)
    ambiguous = set(tied["api_player_id"])
    for i in out.index[out["player_id"].isna()]:
        a = out.at[i, "api_player_id"]
        out.at[i, "method"] = ("conflict" if a in conflict else "lost_claim" if a in lost
                               else "ambiguous" if a in ambiguous else "not_in_league" if a in off_league
                               else "no_name_match" if a in has_dob else "no_dob_match")  # fmt: skip
    out["player_id"] = out["player_id"].astype("Int64")
    out["score"] = out["score"].astype(float)
    return out.reset_index(drop=True), teams


def _in_league(pairs: pd.DataFrame, ent: pd.DataFrame, tm_clubs: pd.DataFrame, keys: pd.DataFrame) -> pd.DataFrame:
    """Drop a candidate who never played in the Transfermarkt league-seasons where the API player has 900+
    minutes, when he has any such league-season (players with none keep every candidate)."""
    k2 = ["api_league_id", "api_season"]
    big = ent[ent["minutes"].fillna(0) >= MIN_MINUTES][["api_player_id", *k2]].merge(keys, on=k2)
    cov = big[["api_player_id", "competition_id", "season"]].drop_duplicates()
    if cov.empty:
        return pairs
    app = tm_clubs[["player_id", "competition_id", "season"]].drop_duplicates()
    hit = pairs[["api_player_id", "player_id"]].merge(cov, on="api_player_id").merge(
        app, on=["player_id", "competition_id", "season"])[["api_player_id", "player_id"]].drop_duplicates()
    checked = pairs["api_player_id"].isin(set(cov["api_player_id"]))
    ok = pairs.merge(hit.assign(_hit=True), on=["api_player_id", "player_id"], how="left")["_hit"].fillna(False).to_numpy()
    return pairs[~checked.to_numpy() | ok]


def map_teams(ent: pd.DataFrame, matched: pd.DataFrame, tm_clubs: pd.DataFrame, keys: pd.DataFrame,
              club_names: pd.DataFrame) -> pd.DataFrame:  # fmt: skip
    """API (league, season, team) -> Transfermarkt club_id, by matched players' clubs, else by name tokens."""
    e = ent[["api_player_id", "api_league_id", "api_season", "team_id", "team_name"]]
    allteams = e.drop_duplicates(["api_league_id", "api_season", "team_id"])[
        ["api_league_id", "api_season", "team_id", "team_name"]]
    v = e.merge(matched[["api_player_id", "player_id"]], on="api_player_id").merge(keys, on=["api_league_id", "api_season"])
    v = v.merge(tm_clubs[["player_id", "club_id", "competition_id", "season"]], on=["player_id", "competition_id", "season"])
    k3 = ["api_league_id", "api_season", "team_id"]
    if len(v):
        votes = v.groupby([*k3, "club_id"])["api_player_id"].nunique().rename("votes").reset_index()
        voters = v.groupby(k3)["api_player_id"].nunique().rename("voters").reset_index()
        votes = votes.merge(voters, on=k3).sort_values([*k3, "votes", "club_id"], ascending=[True] * 3 + [False, True])
        best = votes.groupby(k3).head(1)
        best = best[(best["votes"] >= MIN_TEAM_VOTES) & (best["votes"] * 2 >= best["voters"])]
        by_players = best[[*k3, "club_id", "votes"]].assign(team_method="players")
    else:
        by_players = pd.DataFrame(columns=[*k3, "club_id", "votes", "team_method"])
    rest = allteams.merge(by_players[k3], on=k3, how="left", indicator=True)
    rest = rest[rest["_merge"] == "left_only"].drop(columns="_merge").merge(keys, on=["api_league_id", "api_season"])
    names = club_names.drop_duplicates(["club_id", "competition_id", "season"])
    by_name = []
    for r in rest.itertuples():
        pool = names[(names["competition_id"] == r.competition_id) & (names["season"] == r.season)]
        if pool.empty:
            continue
        tt = club_tokens(r.team_name)
        sc = np.array([len(tt & club_tokens(n)) for n in pool["club_name"]])
        if sc.max(initial=0) >= 1 and (sc == sc.max()).sum() == 1:
            by_name.append(dict(api_league_id=r.api_league_id, api_season=r.api_season, team_id=r.team_id,
                                club_id=int(pool["club_id"].iloc[int(sc.argmax())]), votes=0, team_method="name"))  # fmt: skip
    out = pd.concat([by_players, pd.DataFrame(by_name, columns=[*k3, "club_id", "votes", "team_method"])], ignore_index=True)
    # one API team per Transfermarkt club and league-season: a players mapping beats a name mapping, then the
    # most votes wins; an exact tie keeps neither
    out["_rank"] = (out["team_method"] == "players").astype(int)
    out = out.sort_values(["api_league_id", "api_season", "club_id", "_rank", "votes", "team_id"],
                          ascending=[True, True, True, False, False, True])  # fmt: skip
    g = out.groupby(["api_league_id", "api_season", "club_id"])
    first, second = g.nth(0), g.nth(1)
    tie = second.merge(first, on=["api_league_id", "api_season", "club_id", "_rank", "votes"])
    tie = tie[["api_league_id", "api_season", "club_id"]].drop_duplicates()
    out = first.merge(tie.assign(_tie=True), on=["api_league_id", "api_season", "club_id"], how="left")
    out = out[out["_tie"].isna()].drop(columns=["_tie", "_rank", "votes"])
    return out.astype({"api_league_id": "int64", "api_season": "int64", "team_id": "int64", "club_id": "int64"}).reset_index(drop=True)


def match_rates(ent: pd.DataFrame, players: pd.DataFrame, keys: pd.DataFrame, tm_minutes: pd.DataFrame) -> pd.DataFrame:
    """Per API league-season: API players with 900+ minutes and the share matched; Transfermarkt players
    with 900+ league minutes in the tied league-season and the share matched to an API player with an entry
    there. tm_minutes: player_id, competition_id, season, minutes."""
    k2 = ["api_league_id", "api_season"]
    pm = ent.groupby([*k2, "api_player_id"])["minutes"].sum().reset_index()
    pm = pm[pm["minutes"] >= MIN_MINUTES].merge(players[["api_player_id", "player_id"]], on="api_player_id", how="left")
    a = pm.groupby(k2).agg(api_900=("api_player_id", "size"), api_900_matched=("player_id", lambda s: int(s.notna().sum())))
    a = a.reset_index()
    a["api_match_rate"] = a["api_900_matched"] / a["api_900"]
    present = ent[k2 + ["api_player_id"]].drop_duplicates().merge(
        players[["api_player_id", "player_id"]].dropna(), on="api_player_id").merge(keys, on=k2)
    tmm = tm_minutes[tm_minutes["minutes"] >= MIN_MINUTES].merge(keys, on=["competition_id", "season"])
    tmm = tmm.merge(present[[*k2, "player_id"]].assign(hit=True).drop_duplicates(), on=[*k2, "player_id"], how="left")
    b = tmm.groupby([*k2, "competition_id", "season"]).agg(
        tm_900=("player_id", "size"), tm_900_matched=("hit", lambda s: int(s.notna().sum()))).reset_index()
    b["tm_match_rate"] = b["tm_900_matched"] / b["tm_900"]
    return a.merge(b, on=k2, how="outer").sort_values(k2).reset_index(drop=True)


# ---------------------------------------------------------------- data access

_TM_CLUBS_SQL = """
select a.player_id, a.player_club_id as club_id, g.competition_id, g.season, sum(a.minutes_played) as minutes
from appearances a join games g on g.game_id = a.game_id
where g.competition_type = 'domestic_league'
group by 1, 2, 3, 4
"""


def tm_frames(con: duckdb.DuckDBPyConnection) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(players: player_id, name, first_name, last_name, date_of_birth; league clubs per player and season)."""
    tm = con.execute("select player_id, name, first_name, last_name, date_of_birth from players").df()
    clubs = con.execute(_TM_CLUBS_SQL).df()
    return tm, clubs


def mapping(con: duckdb.DuckDBPyConnection, ent: pd.DataFrame, digest: str, keys: pd.DataFrame,
            club_names: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:  # fmt: skip
    """(players, teams) mappings for the cached pages, persisted under state/tactics keyed by digest."""
    base = cache_dir(con)
    store: dict[str, pd.DataFrame] = {}

    def run() -> None:
        if not store:
            tm, clubs = tm_frames(con)
            store["players"], store["teams"] = match_players(ent, tm, clubs, keys, club_names)

    def players() -> pd.DataFrame:
        run()
        return store["players"]

    def teams() -> pd.DataFrame:
        run()
        return store["teams"]

    return cached(base / f"apif_players_{digest}.parquet", players), cached(base / f"apif_teams_{digest}.parquet", teams)
