"""Tactical fit features and their plain-words description, for a player and a buying club at as_of.

`tactical_features(con, rows, as_of)`: rows carry `player_id` and the buying club (`club_col`, default
`buyer_club_id`; the test passes the label club `next_club_id`). One output row per input row, same index,
with the `TAC_FEATURES` columns (numeric, NaN when a part is missing, never imputed) and the part flags
`PART_FLAGS` (True when that part is filled).

Parts (`TAC_PARTS`, the model columns), all read before as_of (see each module):
1. system: `tac_system_familiarity` (share of his league starts in his last two completed seasons that came
   in the buyer's main family). Filled when known.
2. role: `tac_role_familiarity` (share of his starts in the role his position takes in the buyer's
   defensive-line type). Filled when known. By the role table, 8 of 14 positions keep one role whatever the
   line (GK, the central midfield roles, wingers, SS, CF), so for them this measures position consistency.
3. manager: `tac_manager_continuity` (1 if the buyer's manager at as_of led most of its last completed season,
   else 0). Filled when known.
4. style (API-Football): `tac_style_match` (cosine of his per-90 profile and the role template),
   `tac_team_pass_rel` (buyer's passes per 990 minutes over its league's mean) and `tac_player_pass_rel` (his
   passes per 90 over his position group's mean; it is his own and does not depend on the buyer, so it can be
   present when the rest of the part is not). Filled when style match is known. Without a cache on disk the
   part is NaN and described as not fetched.
`DESCRIPTION_ONLY` columns, returned and described but never in a model arm (review I5): `club_family_share`
(share of the buyer's last completed season's games in its main family) and `new_manager_same_family` (for a
new manager: 1 if his main family at his previous club is the club's, else 0; NaN when he is not new).

API-Football scope (`api_at`): at an as_of only the league-seasons usable then (`style.season_ready` before
as_of) are read and matched, and their page digest is recorded (`api_digest`), so pages of later seasons never
change features at an earlier as_of.

`tactical_description(con, rows, as_of)`: per input row, a dict of the four parts in plain words with their
numbers, sources and dates, for the panel. It is a description; whether it predicts playing time is decided
by `scripts/tactical_test.py` (design: docs/superpowers/specs/2026-11-26-tactical-fit-design.md).

Loaded inputs are held per data version in `_DATA` (`load_data`); the API page set is rescanned at most every
`RESCAN_SECONDS` (never when it is None: the test script pins one page set per run).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from backend.data.tactics import apif
from backend.data.tactics.cache import data_version
from backend.data.tactics.games import (
    club_games,
    club_system,
    family_words,
    league_seasons,
    manager_table,
)
from backend.data.tactics.lineups import ROLE_WORDS, familiarity, history, league_starts
from backend.data.tactics.match import mapping, season_keys
from backend.data.tactics.style import (
    VECTOR,
    cosine,
    player_pass_rel,
    season_profiles,
    season_ready,
    standardise,
    team_pass_rates,
    templates,
)

TAC_PARTS: dict[str, list[str]] = {
    "system": ["tac_system_familiarity"],
    "role": ["tac_role_familiarity"],
    "manager": ["tac_manager_continuity"],
    "style": ["tac_style_match", "tac_team_pass_rel", "tac_player_pass_rel"],
}
TAC_FEATURES: list[str] = [c for cols in TAC_PARTS.values() for c in cols]
# reported in the description and the coverage tables, never a model input (design addendum, review I5)
DESCRIPTION_ONLY = ["club_family_share", "new_manager_same_family"]
PART_KEY = {"system": "tac_system_familiarity", "role": "tac_role_familiarity",
            "manager": "tac_manager_continuity", "style": "tac_style_match"}  # fmt: skip
PART_FLAGS = {p: f"has_{p}" for p in TAC_PARTS}
TM_SOURCE = "Transfermarkt games.csv and game_lineups.csv (pinned snapshot {version})"
API_SOURCE = "API-Football /players season statistics (local cache, {n} league-seasons usable at {as_of})"
RESCAN_SECONDS: float | None = 600.0  # None: one page set for the life of the process (the test script)


@dataclass
class TacticsData:
    version: str
    cg: pd.DataFrame
    ls: pd.DataFrame
    starts: pd.DataFrame
    snapshot_end: pd.Timestamp
    keys: pd.DataFrame
    club_names: pd.DataFrame
    # API-Football, every complete league-season on disk; the parts usable at an as_of come from `api_at`
    entries: pd.DataFrame
    status: pd.DataFrame
    digest: str
    ready: pd.DataFrame
    profiles: pd.DataFrame
    team_rates: pd.DataFrame
    scanned_at: float = 0.0
    by_digest: dict = field(default_factory=dict)


@dataclass
class ApiState:
    """The API-Football inputs usable at one as_of: league-seasons with ready < as_of, and the player and
    team mappings built from those pages only."""
    digest: str
    seasons: pd.DataFrame
    players: pd.DataFrame
    teams: pd.DataFrame


_TM: dict[str, tuple] = {}
_DATA: dict[tuple, TacticsData] = {}


def _tm_inputs(con: duckdb.DuckDBPyConnection, version: str) -> tuple:
    if version not in _TM:
        cg = club_games(con)
        ls = league_seasons(cg)
        keys = season_keys(apif.league_map(), ls)
        names = cg[["club_id", "club_name", "competition_id", "season"]].drop_duplicates(
            ["club_id", "competition_id", "season"])
        _TM[version] = (cg, ls, league_starts(con), cg["date"].max(), keys, names)
    return _TM[version]


def load_data(con: duckdb.DuckDBPyConnection, refresh: bool = False, cache: Path | None = None) -> TacticsData:
    """Every input the features need, built or read from the state/tactics cache.

    Transfermarkt inputs are held per data version. The API page set is rescanned at most every
    `RESCAN_SECONDS` (never when it is None, as the test script sets it, so one run reads one page set) or on
    `refresh=True`; a rescan that finds the same digest keeps the loaded tables."""
    version = data_version(con)
    cache = Path(cache) if cache is not None else apif.CACHE
    key = (version, str(cache))
    now = time.monotonic()
    old = _DATA.get(key)
    if old is not None and not refresh and (RESCAN_SECONDS is None or now - old.scanned_at < RESCAN_SECONDS):
        return old
    cg, ls, starts, end, keys, names = _tm_inputs(con, version)
    ent, status, digest = apif.load(con, cache)
    if old is not None and old.digest == digest:
        old.scanned_at = now
        return old
    if not len(ent):
        ent = apif.empty_entries()
    seasons = status[status["complete"]][["api_league_id", "api_season"]] if len(status) else ent[["api_league_id", "api_season"]]
    ready = season_ready(seasons, keys, ls)
    data = TacticsData(
        version=version, cg=cg, ls=ls, starts=starts, snapshot_end=end, keys=keys, club_names=names, entries=ent,
        status=status, digest=digest, ready=ready, profiles=season_profiles(ent, ready),
        team_rates=team_pass_rates(ent) if len(ent) else pd.DataFrame(
            columns=["api_league_id", "api_season", "team_id", "team_pass_rate", "team_pass_rel"]),
        scanned_at=now,
    )
    _DATA[key] = data
    return data


def api_at(con: duckdb.DuckDBPyConnection, d: TacticsData, as_of: date) -> ApiState:
    """The league-seasons usable at as_of and the player and team mappings of those pages only, so pages of
    later seasons (still downloading, or fetched later) never change features at an earlier as_of."""
    k2 = ["api_league_id", "api_season"]
    st = d.status
    if not len(st) or not len(d.entries):
        empty = pd.DataFrame(columns=k2)
        return ApiState("empty", empty, pd.DataFrame(columns=["api_player_id", "player_id", "method", "score"]),
                        pd.DataFrame(columns=[*k2, "team_id", "club_id", "team_method"]))  # fmt: skip
    use = st[st["complete"]].merge(d.ready, on=k2)
    use = use[use["ready"] < pd.Timestamp(as_of)]
    digest = apif.digest_of(use["signature"]) if len(use) else "none"
    if digest not in d.by_digest:
        ent = d.entries.merge(use[k2], on=k2)
        if ent.empty:
            players = pd.DataFrame(columns=["api_player_id", "player_id", "method", "score"])
            teams = pd.DataFrame(columns=[*k2, "team_id", "club_id", "team_method"])
        else:
            players, teams = mapping(con, ent, digest, d.keys, d.club_names)
        d.by_digest[digest] = ApiState(digest, use[[*k2, "ready", "ready_rule"]].reset_index(drop=True), players, teams)
    return d.by_digest[digest]


def api_digest(con: duckdb.DuckDBPyConnection, as_of: date) -> dict:
    """The page digest and league-season count used at as_of (the test script records it per cohort)."""
    d = load_data(con)
    a = api_at(con, d, as_of)
    return dict(as_of=str(as_of), digest=a.digest, league_seasons=int(len(a.seasons)), all_pages_digest=d.digest)


def _style(con: duckdb.DuckDBPyConnection, d: TacticsData, t: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Style columns for target rows t (player_id, club_id, competition_id, season, season_year, position,
    main_family), same index."""
    out = pd.DataFrame(index=t.index, columns=["tac_style_match", "tac_team_pass_rel", "tac_player_pass_rel",
                                               "profile_season", "template_source", "template_minutes",
                                               "template_players"], dtype=float)  # fmt: skip
    out["template_source"] = out["template_source"].astype(object)
    a = api_at(con, d, as_of)
    if d.profiles.empty or a.players.empty:
        return out
    std = standardise(d.profiles, as_of)
    std["pass_rel"] = player_pass_rel(std)
    pm = a.players.dropna(subset=["player_id"])[["api_player_id", "player_id"]].astype({"player_id": "int64"})
    std = std.merge(pm, on="api_player_id", how="inner")
    usable = std[std["has_profile"].astype(bool)]
    # his latest usable season
    mine = usable.sort_values("api_season", ascending=False).drop_duplicates("player_id")
    mine = mine.set_index("player_id")
    pid = t["player_id"].astype("int64")
    pv = mine.reindex(pid)[VECTOR].to_numpy(dtype=float)
    out["profile_season"] = mine.reindex(pid)["api_season"].to_numpy(dtype=float)
    out["tac_player_pass_rel"] = mine.reindex(pid)["pass_rel"].to_numpy(dtype=float)

    tv = np.full((len(t), len(VECTOR)), np.nan)
    ok = t["season_year"].notna() & t["position"].notna()
    for y in sorted(t.loc[ok, "season_year"].unique()):
        sel = ok & (t["season_year"] == y)
        vec = usable[usable["api_season"] == int(y)][["player_id", *VECTOR]].drop_duplicates("player_id")
        tm = templates(t.loc[sel, ["player_id", "club_id", "competition_id", "season", "position", "main_family"]],
                       d.starts, vec)  # fmt: skip
        idx = np.flatnonzero(sel.to_numpy())
        tv[idx] = tm[VECTOR].to_numpy(dtype=float)
        out.loc[sel, "template_source"] = tm["template_source"].to_numpy()
        out.loc[sel, "template_minutes"] = tm["template_minutes"].to_numpy()
        out.loc[sel, "template_players"] = tm["template_players"].to_numpy()
    out["tac_style_match"] = cosine(pv, tv)

    rates = d.team_rates.merge(a.seasons[["api_league_id", "api_season"]], on=["api_league_id", "api_season"])
    team = a.teams.merge(d.keys, on=["api_league_id", "api_season"]).merge(
        rates, on=["api_league_id", "api_season", "team_id"])
    team = team.drop_duplicates(["club_id", "competition_id", "season"]).set_index(["club_id", "competition_id", "season"])
    k = list(zip(t["club_id"], t["competition_id"], t["season"]))
    out["tac_team_pass_rel"] = [float(team["team_pass_rel"].get(x, np.nan)) if pd.notna(x[0]) else np.nan for x in k]
    return out


def _detail(con: duckdb.DuckDBPyConnection, rows: pd.DataFrame, as_of: date, club_col: str) -> pd.DataFrame:
    d = load_data(con)
    t = pd.DataFrame(index=rows.index)
    t["player_id"] = pd.to_numeric(rows["player_id"], errors="coerce").astype("int64")
    t["club_id"] = pd.to_numeric(rows[club_col], errors="coerce").astype(float)
    sysf = club_system(d.cg, d.ls, as_of).rename(columns={"games": "club_games", "label": "club_season_label"})
    sysf = sysf.merge(d.ls[["competition_id", "season", "season_year"]], on=["competition_id", "season"], how="left")
    sysf["club_id"] = sysf["club_id"].astype(float)
    t = t.join(sysf.drop_duplicates("club_id").set_index("club_id"), on="club_id")
    h = history(d.starts, d.ls, as_of, snapshot_end=d.snapshot_end)
    fam = familiarity(h, t[["player_id", "main_family", "def_line"]])
    fam = fam.drop(columns=["player_id", "main_family", "def_line"]).rename(columns={
        "starts": "p_starts", "family_known": "p_family_known", "in_family": "p_in_family",
        "role_known": "p_role_known", "in_role": "p_in_role"})
    t = t.join(fam)
    mgr = manager_table(d.cg, d.ls, as_of)
    mgr["club_id"] = mgr["club_id"].astype(float)
    mgr = mgr.drop(columns=["main_family"]).set_index("club_id")
    t = t.join(mgr, on="club_id")
    t = t.join(_style(con, d, t, as_of))
    t["tac_system_familiarity"] = t["system_familiarity"].astype(float)
    t["club_family_share"] = t["family_share"].where(t["tac_system_familiarity"].notna()).astype(float)
    t["tac_role_familiarity"] = t["role_familiarity"].astype(float)
    t["tac_manager_continuity"] = t["continuity"].astype(float)
    t["new_manager_same_family"] = t["new_manager_same_family"].astype(float)
    for p, col in PART_KEY.items():
        t[PART_FLAGS[p]] = t[col].notna()
    t["_version"] = d.version
    t["_api_seasons"] = int(len(api_at(con, d, as_of).seasons))
    t["_api_fetched"] = bool(len(d.entries))
    return t


def tactical_features(con: duckdb.DuckDBPyConnection, rows: pd.DataFrame, as_of: date,
                      club_col: str = "buyer_club_id") -> pd.DataFrame:  # fmt: skip
    """player_id, the buyer club, `TAC_FEATURES`, `DESCRIPTION_ONLY` and `PART_FLAGS`, one row per input row
    (same index)."""
    if rows.empty:
        return pd.DataFrame(columns=["player_id", club_col, *TAC_FEATURES, *DESCRIPTION_ONLY, *PART_FLAGS.values()])
    t = _detail(con, rows, as_of, club_col)
    out = t[["player_id", *TAC_FEATURES, *DESCRIPTION_ONLY, *PART_FLAGS.values()]].copy()
    out.insert(1, club_col, rows[club_col])
    return out


def _pct(x) -> str:
    return f"{100 * x:.0f}%"


def _describe(r: pd.Series, as_of: date) -> dict:
    club = r.get("club_name") if isinstance(r.get("club_name"), str) else "The club"
    tm = TM_SOURCE.format(version=r["_version"])
    season = r.get("club_season_label")
    parts: dict[str, dict] = {}

    if pd.notna(r.get("main_family")):
        words = (f"{club} started {family_words(r['main_family'])} in {int(r['main_family_games'])} of "
                 f"{int(r['family_known'])} league games in {season}")
        if pd.notna(r.get("manager_main")):
            words += f" under {r['manager_main']}"
        if pd.notna(r["tac_system_familiarity"]):
            words += (f"; he made {int(r['p_in_family'])} of his {int(r['p_family_known'])} league starts with a "
                      f"known formation in that system in his last two completed seasons")
        parts["system"] = dict(text=words + ".", club_family=r["main_family"], club_family_games=r["main_family_games"],
                               club_games=r["family_known"], club_family_share=r.get("club_family_share"),
                               club_season=season,
                               familiarity=r["tac_system_familiarity"], source=tm,
                               dates=[str(pd.Timestamp(r["season_first"]).date()), str(pd.Timestamp(r["season_last"]).date())])  # fmt: skip
    else:
        parts["system"] = dict(text=f"No completed league season for {club} in the data before {as_of}.", source=tm)

    if pd.notna(r.get("tac_role_familiarity")):
        rw = ROLE_WORDS.get(r["target_role"], r["target_role"])
        parts["role"] = dict(
            text=(f"His usual position is {r['position']}; with {club}'s line that is a start {rw}. He made "
                  f"{int(r['p_in_role'])} of {int(r['p_role_known'])} league starts {rw} in his last two completed seasons."),
            position=r["position"], role=r["target_role"], starts_in_role=r["p_in_role"], starts=r["p_role_known"],
            familiarity=r["tac_role_familiarity"], source=tm)
    else:
        parts["role"] = dict(text="No league starts with a known role in his last two completed seasons.", source=tm)

    if pd.notna(r.get("tac_manager_continuity")):
        if r["tac_manager_continuity"] == 1.0:
            text = (f"{r['manager_now']} led {club} in most of its {season} league games and was named in its latest "
                    f"league game before {as_of} ({pd.Timestamp(r['manager_now_date']).date()}); a change after that "
                    "game, or during play-off rounds the data does not hold, is not seen.")
        else:
            text = (f"{r['manager_now']} was named in {club}'s latest league game before {as_of} "
                    f"({pd.Timestamp(r['manager_now_date']).date()}); "
                    f"{r['manager_main']} led most of the {season} games.")
            if pd.notna(r.get("prev_family")):
                text += (f" At {r['prev_club_name']} he started {family_words(r['prev_family'])} in "
                         f"{int(r['prev_family_games'])} of {int(r['prev_games'])} league games.")
        parts["manager"] = dict(text=text, manager_now=r["manager_now"], manager_season=r["manager_main"],
                                continuity=r["tac_manager_continuity"], previous_club=r.get("prev_club_name"),
                                previous_family=r.get("prev_family"),
                                new_manager_same_family=r.get("new_manager_same_family"),
                                note="Managers are matched by name.", source=tm)  # fmt: skip
    else:
        parts["manager"] = dict(text="Manager not known for the last completed season.", source=tm)

    api = API_SOURCE.format(n=r["_api_seasons"], as_of=as_of)
    if not r["_api_fetched"]:
        parts["style"] = dict(text="API-Football statistics not fetched.", source=None)
    elif pd.notna(r.get("tac_style_match")):
        src = "players who started there for the club" if r["template_source"] == "club" else (
            "starters at that position across the league in the same system")
        parts["style"] = dict(
            text=(f"His {int(r['profile_season'])} per-90 profile against {src} in {season}: style match "
                  f"{r['tac_style_match']:.2f} (1 is the same shape, 0 unrelated)."),
            style_match=r["tac_style_match"], profile_season=r["profile_season"], template=r["template_source"],
            template_minutes=r["template_minutes"], team_pass_rel=r["tac_team_pass_rel"],
            player_pass_rel=r["tac_player_pass_rel"], source=api)
        if pd.notna(r["tac_team_pass_rel"]) and pd.notna(r["tac_player_pass_rel"]):
            parts["style"]["text"] += (f" {club} passed at {_pct(r['tac_team_pass_rel'])} of its league's rate; he "
                                       f"passes at {_pct(r['tac_player_pass_rel'])} of his position's rate.")
    else:
        parts["style"] = dict(text="No API-Football profile or role template for this pair.", source=api)
    return parts


def tactical_description(con: duckdb.DuckDBPyConnection, rows: pd.DataFrame, as_of: date,
                         club_col: str = "buyer_club_id") -> list[dict]:  # fmt: skip
    """One dict per input row: player_id, club_id, as_of and the four parts (text, numbers, source, dates)."""
    if rows.empty:
        return []
    t = _detail(con, rows, as_of, club_col)
    return [dict(player_id=int(r["player_id"]), club_id=r["club_id"], as_of=str(as_of), parts=_describe(r, as_of))
            for _, r in t.iterrows()]
