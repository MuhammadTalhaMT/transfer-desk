"""API-Football player headshots and club crests: a pinned map from Transfermarkt ids to API-Football ids.

Display only, like the Wikidata photos: never a model feature, a price or a ranking, never read by
backend/models, backend/backtest or backend/solver, and not pinned in `data/manifest.json` (a pin would change
`pins_digest`, which every backtest, sweep and model cache key includes). The images themselves are not stored:
API-Football serves them by id at `PLAYER_URL` and `TEAM_URL`, so the file holds ids only.

Build (`build`, `python -m backend.data.photos.api_football_ids`): offline, no key, no network. It reads the
API-Football `/players` cache on disk (data/raw-ext/api-football/players/, complete league-seasons only, through
`backend.data.tactics.apif.load`) and joins it to Transfermarkt with the tactics matcher as it is
(`backend.data.tactics.match.match_players`), once over every complete league-season (no as-of scope: an id
never changes what a model sees).

- Players: an API player matched one-to-one to a Transfermarkt `player_id` by date of birth and name tokens
  (method "name"), or by the club when two candidates tie on name (method "club"). Unmatched players are left out.
  The matcher's league check (a candidate must have played in a league-season where the API player has 900+
  minutes) only works where the snapshot holds that league-season, so for most of the cache's seasons in 17 leagues
  a shared birth date and one shared name token are enough. A first name is often that token (Thomas Goddeeris
  against Thomas Doyle, both born 30 June 1992), and a face shown against the wrong name is worse than initials, so
  `drop_weak` drops such a match (method "weak_name", not written): one with a name score of 1, no league-checked
  season, and no surname evidence, that is no Transfermarkt last-name token among the API player's name tokens and
  none within `SURNAME_RATIO` of one (difflib ratio after the matcher's folding, which keeps transliterations such
  as Vorobyev and Vorobjev, Djurasek and Durasek). A single-name player (Pedri, Tachi) has his name as last name.
  A weak match with surname evidence is still dropped when both sides record a given name and they disagree
  (`given_name_evidence`: Brandon Thomas-Asante against Thomas Marijnissen, Diego Martinez against Juan Gabriel
  Patino Martinez). Checked by hand on 28 Nov 2026: of 1,797 weak matches, 104 dropped, most of them a different
  player, about 25 the right one under a nickname or a transliteration the checks miss (Makis for Serafeim, Al-Dawsari
  for Al Dossary). Wrong pairs found by eye that pass these checks are listed in `HAND_REJECTED` (Transfermarkt
  id) and never shown: Hyun-ju Lee against Han-Bin Lee (same surname and initial).
- Clubs: the matcher maps each API (league, season, team) to the Transfermarkt club most of its matched players
  appeared for in that league-season ("players"), else by club name tokens ("name"). It can only do that where the
  snapshot holds the same league-season, and for 17 of the 31 leagues the snapshot holds only its last two seasons
  while the cache ends before them. The rest are mapped by the matched players' Transfermarkt transfers
  ("transfers", `transfer_votes`): each matched player votes for every club he was at between 1 January of the API
  season and 30 June after it (the club of his latest earlier transfer, and each club he moved to in that span),
  and the API team takes the club with the most votes when it has at least `MIN_TRANSFER_VOTES`, at least half the
  players who have a club in the span, and strictly more than the next club.
  All those per-league-season rows are collapsed (`team_choice`): each club takes the API team it was mapped to in
  the most league-seasons (a tie gives it none, "tie"); an API team chosen by more than one club stays with the
  club that has strictly the most league-seasons on it, and an equal count gives none of them a crest
  ("conflict"). The method written is the strongest source among the pair's league-seasons: "players", then
  "transfers", then "name".

Columns (`COLUMNS`): kind ("player" or "team"), tm_id (Transfermarkt player_id or club_id), api_id
(API-Football player or team id), method. Sorted, gzipped with a zero mtime, so the same cache gives the same bytes.

API-Football images are the provider's current ones and carry no date, so a credit states no date against as_of.
Names and dates of birth join the two sources here and are not written to the file.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import difflib
import io
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

from backend.config import settings

PINNED = "data/pinned/api_football_images.csv.gz"  # relative to the repo root
COLUMNS = ["kind", "tm_id", "api_id", "method"]
PLAYER_URL = "https://media.api-sports.io/football/players/{}.png"
TEAM_URL = "https://media.api-sports.io/football/teams/{}.png"
PHOTO_CREDIT = "Photo: API-Football"
CREST_CREDIT = "Crest: API-Football"
PLAYER_METHODS = ("name", "club")
TEAM_METHODS = ("players", "transfers", "name")  # strongest first
# Player matches checked by eye and found to be another player: Transfermarkt id to the reason. Dropped when the
# map is built and again when it is read, so the pinned file needs no rebuild for a new entry.
HAND_REJECTED = {709166: "Hyun-ju Lee (born 2003-02-07) matched to Han-Bin Lee's API-Football headshot"}
MIN_TRANSFER_VOTES = 3
SURNAME_RATIO = 0.75
GIVEN_RATIO = 0.5
# letters the matcher's fold leaves as they are, folded here for the surname check only (and the soft hyphen dropped)
_EXTRA_FOLDS = str.maketrans({"Þ": "Th", "þ": "th", "ð": "d", "Ə": "E", "ə": "e", "\u00ad": ""})


@dataclass(frozen=True)
class ApiImage:
    kind: str  # "player" or "team"
    tm_id: int
    api_id: int
    method: str

    @property
    def url(self) -> str:
        return (PLAYER_URL if self.kind == "player" else TEAM_URL).format(self.api_id)


# ---------------------------------------------------------------- build


def surname_evidence(tm_last: str | None, tm_name: str | None, api_names: tuple) -> bool:
    """True when the Transfermarkt last name (the display name when none is recorded) shows in the API player's
    names: one of its tokens is an API name word, or within `SURNAME_RATIO` of one, or the whole last name is within
    `SURNAME_RATIO` of the API last name (letters only). Particles count on the API side, and on the Transfermarkt
    side when the last name has nothing else ("ten Den", "Das")."""
    from backend.data.tactics.match import fold, name_tokens

    def words(*names) -> frozenset[str]:
        return frozenset(t for n in names if isinstance(n, str) for t in re.findall(r"[a-z0-9]+", fold(n.translate(_EXTRA_FOLDS))) if len(t) > 1)

    def letters(n) -> str:
        return "".join(re.findall(r"[a-z0-9]+", fold(n.translate(_EXTRA_FOLDS)))) if isinstance(n, str) else ""

    last_name = tm_last if isinstance(tm_last, str) and tm_last.strip() else tm_name
    last = name_tokens(last_name.translate(_EXTRA_FOLDS)) if isinstance(last_name, str) else frozenset()
    last = last or words(last_name)
    api = words(*api_names)
    if last & api:
        return True
    if any(difflib.SequenceMatcher(None, a, b).ratio() >= SURNAME_RATIO for a in last for b in api):
        return True
    a, b = letters(last_name), letters(api_names[-1])
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= SURNAME_RATIO


def given_name_evidence(tm_first: str | None, api_first: str | None) -> bool:
    """True when either side has no given name, or one API given name starts with the same letter as the
    Transfermarkt one or is within `GIVEN_RATIO` of it (letters only, after folding): Dave and David, Yegor and Ehor
    pass; Brandon and Thomas, Diego and Juan Gabriel do not."""
    from backend.data.tactics.match import fold

    def letters(n: str) -> str:
        return "".join(re.findall(r"[a-z0-9]+", fold(n.translate(_EXTRA_FOLDS))))

    tm = letters(tm_first) if isinstance(tm_first, str) else ""
    api = [w for w in (letters(x) for x in (api_first.split() if isinstance(api_first, str) else [])) if w]
    if not tm or not api:
        return True
    return any(w[0] == tm[0] or difflib.SequenceMatcher(None, tm, w).ratio() >= GIVEN_RATIO for w in api)


def drop_weak(players: pd.DataFrame, ent: pd.DataFrame, tm: pd.DataFrame, keys: pd.DataFrame) -> pd.DataFrame:
    """`players` with the weak matches (module docstring) unmatched, method "weak_name". tm: player_id, name,
    last_name. keys: `match.season_keys`."""
    from backend.data.tactics.match import MIN_MINUTES

    k2 = ["api_league_id", "api_season"]
    checked = set(ent.loc[ent["minutes"].fillna(0) >= MIN_MINUTES, ["api_player_id", *k2]].merge(keys, on=k2)["api_player_id"])
    cand = players[players["player_id"].notna() & (players["score"] == 1) & ~players["api_player_id"].isin(checked)]
    if cand.empty:
        return players
    api = ent.sort_values(["api_season", "api_league_id"]).drop_duplicates("api_player_id")[
        ["api_player_id", "name", "firstname", "lastname"]]
    c = cand[["api_player_id", "player_id"]].merge(api, on="api_player_id").merge(
        tm[["player_id", "name", "first_name", "last_name"]].rename(columns={"name": "tm_name"}), on="player_id")
    weak = {a for a, first, last, nm, n, f, ln in zip(c["api_player_id"], c["first_name"], c["last_name"], c["tm_name"],
                                                       c["name"], c["firstname"], c["lastname"])
            if not (surname_evidence(last, nm, (n, f, ln)) and given_name_evidence(first, f))}  # fmt: skip
    out = players.copy()
    hit = out["api_player_id"].isin(weak)
    out.loc[hit, "player_id"] = pd.NA
    out.loc[hit, "method"] = "weak_name"
    return out


def player_rows(players: pd.DataFrame) -> list[list[str]]:
    """Rows for the matched players of `match.match_players` (api_player_id, player_id, method)."""
    m = players[players["player_id"].notna() & players["method"].isin(PLAYER_METHODS)]
    return [["player", str(int(p)), str(int(a)), str(meth)] for a, p, meth in zip(m["api_player_id"], m["player_id"], m["method"])
            if int(p) not in HAND_REJECTED]  # fmt: skip


def transfer_votes(ent: pd.DataFrame, players: pd.DataFrame, teams: pd.DataFrame, transfers: pd.DataFrame) -> pd.DataFrame:
    """API (league, season, team) rows the matcher left unmapped, mapped by the matched players' transfers (module
    docstring). transfers: player_id, transfer_date, to_club_id. Returns the `teams` columns, team_method
    "transfers"."""
    k3 = ["api_league_id", "api_season", "team_id"]
    cols = [*k3, "club_id", "team_method"]
    if ent.empty:
        return pd.DataFrame(columns=cols)
    rest = ent[k3].drop_duplicates().merge(teams[k3], on=k3, how="left", indicator=True)
    rest = rest[rest["_merge"] == "left_only"].drop(columns="_merge")
    matched = players.dropna(subset=["player_id"])[["api_player_id", "player_id"]]
    e = ent[["api_player_id", *k3]].drop_duplicates().merge(rest, on=k3).merge(matched, on="api_player_id")
    tr = transfers.dropna(subset=["to_club_id", "transfer_date"])[["player_id", "transfer_date", "to_club_id"]].copy()
    tr["transfer_date"] = pd.to_datetime(tr["transfer_date"])
    x = e.merge(tr, on="player_id")
    if x.empty:
        return pd.DataFrame(columns=cols)
    start = pd.to_datetime(x["api_season"].astype(str) + "-01-01")
    end = pd.to_datetime((x["api_season"] + 1).astype(str) + "-06-30")
    during = x[(x["transfer_date"] >= start) & (x["transfer_date"] <= end)]
    before = x[x["transfer_date"] < start].sort_values("transfer_date").groupby(["api_player_id", *k3]).tail(1)
    held = pd.concat([during, before])[["api_player_id", *k3, "to_club_id"]].drop_duplicates()
    if held.empty:
        return pd.DataFrame(columns=cols)
    votes = held.groupby([*k3, "to_club_id"])["api_player_id"].nunique().rename("votes").reset_index()
    voters = held.groupby(k3)["api_player_id"].nunique().rename("voters").reset_index()
    votes = votes.merge(voters, on=k3).sort_values([*k3, "votes", "to_club_id"], ascending=[True] * 3 + [False, True])
    g = votes.groupby(k3)
    best = g.head(1).merge(g.nth(1)[[*k3, "votes"]].rename(columns={"votes": "next"}), on=k3, how="left")
    best["next"] = best["next"].fillna(0)
    ok = best[(best["votes"] >= MIN_TRANSFER_VOTES) & (best["votes"] * 2 >= best["voters"]) & (best["votes"] > best["next"])]
    out = ok.rename(columns={"to_club_id": "club_id"})[[*k3, "club_id"]].assign(team_method="transfers")
    return out.astype({c: "int64" for c in [*k3, "club_id"]}).reset_index(drop=True)


def team_choice(teams: pd.DataFrame) -> tuple[pd.DataFrame, Counter]:
    """One API team per Transfermarkt club from per-league-season team rows (api_league_id, api_season, team_id,
    club_id, team_method). Returns (club_id, team_id, method, seasons) and the count of clubs left out by reason
    ("tie", "conflict")."""
    dropped: Counter = Counter()
    cols = ["club_id", "team_id", "method", "seasons"]
    if teams.empty:
        return pd.DataFrame(columns=cols), dropped
    rank = {m: i for i, m in enumerate(TEAM_METHODS)}
    t = teams.assign(rank=teams["team_method"].map(rank).fillna(len(TEAM_METHODS)).astype(int))
    pairs = t.groupby(["club_id", "team_id"]).agg(seasons=("api_season", "nunique"), rank=("rank", "min")).reset_index()
    top = pairs.groupby("club_id")["seasons"].transform("max")
    best = pairs[pairs["seasons"] == top]
    n_best = best.groupby("club_id")["team_id"].transform("size")
    dropped["tie"] = int(best.loc[n_best > 1, "club_id"].nunique())
    best = best[n_best == 1]
    # an API team chosen by several clubs stays with the one that has strictly the most league-seasons on it
    most = best.groupby("team_id")["seasons"].transform("max")
    n_most = best[best["seasons"] == most].groupby("team_id")["club_id"].transform("size").reindex(best.index).fillna(0)
    keep = (best["seasons"] == most) & (n_most == 1)
    dropped["conflict"] = int((~keep).sum())
    best = best[keep]
    out = best.assign(method=[TEAM_METHODS[r] if r < len(TEAM_METHODS) else "name" for r in best["rank"]])[cols]
    return out.sort_values("club_id").reset_index(drop=True), dropped


def team_rows(choice: pd.DataFrame) -> list[list[str]]:
    return [["team", str(int(c)), str(int(t)), str(m)] for c, t, m in zip(choice["club_id"], choice["team_id"], choice["method"])]


def sort_rows(rows: list[list[str]]) -> list[list[str]]:
    return sorted(rows, key=lambda r: (r[0], int(r[1]), int(r[2])))


def write(rows: list[list[str]], out: Path) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    w.writerows(sort_rows(rows))
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        gz.write(buf.getvalue().encode("utf-8"))


def match_cache(con, cache: Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(entries, players, teams) for every complete league-season of the API cache: players from the tactics
    matcher less the weak matches (`drop_weak`), teams from the matcher plus the teams it left unmapped that the
    remaining players' transfers map (`transfer_votes`)."""
    from backend.data.tactics import apif
    from backend.data.tactics.games import club_games, league_seasons
    from backend.data.tactics.match import match_players, season_keys, tm_frames

    ent, _status, _digest = apif.load(con, Path(cache) if cache is not None else apif.CACHE)
    if ent.empty:
        return ent, pd.DataFrame(columns=["api_player_id", "player_id", "method", "score"]), pd.DataFrame(
            columns=["api_league_id", "api_season", "team_id", "club_id", "team_method"])
    cg = club_games(con)
    keys = season_keys(apif.league_map(), league_seasons(cg))
    names = cg[["club_id", "club_name", "competition_id", "season"]].drop_duplicates(["club_id", "competition_id", "season"])
    tm, clubs = tm_frames(con)
    players, teams = match_players(ent, tm, clubs, keys, names)
    players = drop_weak(players, ent, tm, keys)
    transfers = con.execute("select player_id, transfer_date, to_club_id from transfers").df()
    teams = pd.concat([teams.assign(team_method=teams["team_method"].astype(str)),
                       transfer_votes(ent, players, teams, transfers)], ignore_index=True)
    return ent, players, teams


def build(con, out: Path | None = None, cache: Path | None = None) -> dict:
    """Write the id map (default: the pinned file) and return its counts."""
    ent, players, teams = match_cache(con, cache)
    choice, dropped = team_choice(teams)
    rows = player_rows(players) + team_rows(choice)
    path = Path(out) if out is not None else settings.root / PINNED
    write(rows, path)
    pm = Counter(r[3] for r in rows if r[0] == "player")
    tmeth = Counter(r[3] for r in rows if r[0] == "team")
    return {
        "path": str(path),
        "api_players": int(ent["api_player_id"].nunique()) if len(ent) else 0,
        "players": sum(pm.values()),
        "player_methods": dict(pm),
        "player_unmatched": {k: int(v) for k, v in players.loc[players["player_id"].isna(), "method"].value_counts().items()},
        "api_teams": int(ent["team_id"].nunique()) if len(ent) else 0,
        "teams": sum(tmeth.values()),
        "team_methods": dict(tmeth),
        "teams_dropped": dict(dropped),
    }


# ---------------------------------------------------------------- read


def read(path: Path) -> dict[tuple[str, int], ApiImage]:
    """Every row of an id map, by (kind, tm_id). A missing file gives no images."""
    if not path.exists():
        return {}
    with gzip.open(path, "rb") as f:
        text = f.read().decode("utf-8")
    out: dict[tuple[str, int], ApiImage] = {}
    for r in csv.DictReader(io.StringIO(text)):
        try:
            img = ApiImage(kind=r["kind"], tm_id=int(r["tm_id"]), api_id=int(r["api_id"]), method=r.get("method") or "")
        except (KeyError, TypeError, ValueError):
            continue
        if img.kind == "player" and img.tm_id in HAND_REJECTED:
            continue
        if img.kind in ("player", "team"):
            out[(img.kind, img.tm_id)] = img
    return out


@lru_cache(maxsize=1)
def _pinned() -> dict[tuple[str, int], ApiImage]:
    return read(settings.root / PINNED)


def _lookup(kind: str, tm_id) -> ApiImage | None:
    try:
        key = (kind, int(tm_id))
    except (TypeError, ValueError):
        return None
    return _pinned().get(key)


def headshot_for(player_id) -> ApiImage | None:
    """The player's API-Football headshot, or None when the map does not hold him."""
    return _lookup("player", player_id)


def crest_for(club_id) -> ApiImage | None:
    """The club's API-Football crest, or None when the map does not hold it."""
    return _lookup("team", club_id)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the API-Football image id map from the local /players cache (offline).")
    ap.add_argument("--out", type=Path, default=None, help=f"output path (default {PINNED})")
    args = ap.parse_args(argv)
    from backend.data.duck import open_duck

    con = open_duck()
    try:
        counts = build(con, out=args.out)
    finally:
        con.close()
    for k, v in counts.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
