"""Odds-implied team strength from football-data.co.uk closing 1X2 odds, as of a date.

`odds_strength(con, as_of)` returns `club_id, implied_rating`: one Bradley-Terry rating per club, fitted per
league on the matches dated in [as_of - 365 days, as_of). Kick-off odds are known before the match and the
result after it, so `date < as_of` is the whole as-of rule (data-leakage.md).

Prices. Each match uses one complete home/draw/away triple, first present wins:
- `ps_close_*`: Pinnacle closing odds (98.7% to 100% of rows per season to 2024/25, 44% in 2025/26);
- `avg_close_*`: market-average closing odds (football-data.co.uk from 2019/20, the extra-league files always);
- `avg_*`: market-average odds taken before closing (BbAv* / Avg*). Pre-closing, so labelled `avg_pre`.
A price of 1.0 or less, or a missing leg, skips that source. `source_shares` reports the mix for a window.

De-vig: proportional. p_k = (1/o_k) / sum_j (1/o_j) over home, draw and away.

Model and fit. The outcome model is Davidson's draw-aware Bradley-Terry, the one `elo.py` scores matches with:
P(home), P(draw), P(away) proportional to exp(r_h + h), nu * exp((r_h + h + r_a) / 2), exp(r_a). Under it
log(P(home) / P(away)) = r_h + h - r_a exactly, whatever nu is, so the club ratings and the home advantage
are fitted by least squares of that log ratio, one equation per match, with the ratings constrained to sum to
zero over the league's rated clubs. The draw parameter is not needed for the ratings and is not fitted. This is
closed form and deterministic. Proportional de-vig leaves the home/away ratio unchanged, so the choice of
de-vig does not move the ratings; it only matters for the probabilities `devig` returns.

Scale. Ratings are reported in Elo points: r * 400 / ln(10). With Davidson, a gap of d Elo points gives the
same home/away odds ratio as elo.py's `_outcome_probs` with that gap, so a 100-point gap here means what it
means there.

Within-league only. football-data.co.uk holds domestic league matches, so clubs of two leagues never meet in
this table and nothing in it links one league's scale to another's. Each league is centred on its own mean:
`implied_rating` is club strength relative to the league mean (the rated clubs of that league in the window,
equally weighted). Putting leagues on one scale would need another source (Elo's European games, say), and
then the rating is no longer odds alone, so it is not done here. Compare across leagues only beside a league
strength feature.

Coverage limits:
- a club needs MIN_MATCHES matches in the window to be rated (and to count in the league mean); a club
  promoted into a league has no top-flight odds before its first match there, so on 1 July it is absent;
- Ukraine (UKR1) is not in the odds table, and a snapshot built without the `odds` table gives an empty frame;
- clubs are linked to Transfermarkt ids through `data/pinned/football_data_club_map.csv`, built once from
  `games` by `build_club_map` (`python -m backend.data.odds` rewrites it). A team name with no Transfermarkt
  club (a lower-tier side seen only in relegation play-offs) keeps its own key and is never returned; with
  two play-off matches it falls under MIN_MATCHES, so in practice those matches are dropped before the fit.

Source: football-data.co.uk (`EXTERNAL_SOURCES["odds"]` in citation.py for the url and licence note).
"""

from __future__ import annotations

import math
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from backend.config import settings
from backend.data.fetch import FOOTBALL_DATA_EXTRA, FOOTBALL_DATA_LEAGUES
from backend.data.football_data import ODDS_COLUMNS

WINDOW_DAYS = 365
MIN_MATCHES = 10
ELO_POINTS = 400.0 / math.log(10.0)
COLUMNS = ["club_id", "implied_rating"]
ODDS_LEAGUES: list[str] = sorted({*FOOTBALL_DATA_LEAGUES.values(), *FOOTBALL_DATA_EXTRA.values()})
CLUB_MAP_PATH = settings.data_dir / "pinned" / "football_data_club_map.csv"
MAP_COLUMNS = ["competition_id", "fd_team", "from_season", "to_season", "club_id", "tm_name", "matched_games", "share"]

# source label -> (home, draw, away) columns, in order of preference
SOURCES: dict[str, tuple[str, str, str]] = {
    "ps_close": ("ps_close_home", "ps_close_draw", "ps_close_away"),
    "avg_close": ("avg_close_home", "avg_close_draw", "avg_close_away"),
    "avg_pre": ("avg_home", "avg_draw", "avg_away"),
}


def _day(as_of) -> date:
    return pd.Timestamp(as_of).date()


# --- prices ---------------------------------------------------------------------------------------------------


def devig(df: pd.DataFrame) -> pd.DataFrame:
    """`p_home, p_draw, p_away, source` per row of `df` (odds columns): the first complete source in `SOURCES`
    order, de-vigged proportionally. A row with no usable source gets NaN and source None."""
    n = len(df)
    p = np.full((n, 3), np.nan)
    src = np.full(n, None, dtype=object)
    for name, cols in SOURCES.items():
        o = df[list(cols)].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
        ok = np.all(np.isfinite(o) & (o > 1.0), axis=1) & (src == None)  # noqa: E711 (elementwise)
        inv = 1.0 / o[ok]
        p[ok] = inv / inv.sum(axis=1, keepdims=True)
        src[ok] = name
    return pd.DataFrame({"p_home": p[:, 0], "p_draw": p[:, 1], "p_away": p[:, 2], "source": src}, index=df.index)


def _has_odds(con) -> bool:
    """False for a snapshot built without the `odds` table (duck.py leaves it out when a football-data file is
    missing or differs, and says so in `meta.odds_status`)."""
    return con.execute("select count(*) from information_schema.tables where table_name = 'odds'").fetchone()[0] > 0


def _window(con, as_of) -> pd.DataFrame:
    """Odds rows dated in [as_of - WINDOW_DAYS, as_of); empty with `ODDS_COLUMNS` when the table is absent."""
    if not _has_odds(con):
        return pd.DataFrame(columns=ODDS_COLUMNS)
    d = _day(as_of)
    return con.execute(
        "select * from odds where date >= $start and date < $as_of order by competition_id, date, home_team, away_team",
        {"start": d - timedelta(days=WINDOW_DAYS), "as_of": d},
    ).df()


def source_shares(con, as_of) -> dict[str, float]:
    """Share of the window's matches priced from each source, and the share with no usable price ('none')."""
    w = _window(con, as_of)
    s = devig(w)["source"].fillna("none")
    n = max(len(s), 1)
    return {k: float((s == k).sum() / n) for k in [*SOURCES, "none"]}


# --- the fit ----------------------------------------------------------------------------------------------------


def _fit_league(home: np.ndarray, away: np.ndarray, y: np.ndarray) -> tuple[dict, float]:
    """Least squares of y = log(p_home / p_away) = r_home + h - r_away, ratings summing to zero over the clubs
    kept. Clubs with fewer than MIN_MATCHES matches are dropped (repeatedly, since dropping one lowers others'
    counts), then the largest connected set of clubs is kept. Returns (key -> rating in natural units, h)."""
    keep = np.ones(len(y), bool)
    while True:
        keys = pd.Series(np.concatenate([home[keep], away[keep]]))
        cnt = keys.value_counts()
        ok = set(cnt.index[cnt >= MIN_MATCHES])
        new = keep & np.array([h in ok and a in ok for h, a in zip(home, away)])
        if new.sum() == keep.sum():
            break
        keep = new
    if not keep.any():
        return {}, float("nan")
    hk, ak, yk = home[keep], away[keep], y[keep]
    clubs = sorted(set(hk) | set(ak), key=str)
    ix = {c: i for i, c in enumerate(clubs)}
    hi = np.array([ix[c] for c in hk])
    ai = np.array([ix[c] for c in ak])
    k = len(clubs)
    graph = coo_matrix((np.ones(len(hi)), (hi, ai)), shape=(k, k))
    _, lab = connected_components(graph, directed=False)
    main = np.bincount(lab).argmax()
    m = (lab[hi] == main) & (lab[ai] == main)
    sub = [c for c in clubs if lab[ix[c]] == main]
    six = {c: i for i, c in enumerate(sub)}
    hs = np.array([six[c] for c in hk[m]])
    as_ = np.array([six[c] for c in ak[m]])
    n, ks = int(m.sum()), len(sub)
    X = np.zeros((n + 1, ks + 1))
    X[np.arange(n), hs] = 1.0
    X[np.arange(n), as_] = -1.0
    X[:n, ks] = 1.0  # home advantage
    X[n, :ks] = 1.0  # sum-to-zero row: the fit is invariant to a common shift, so this costs no residual
    t = np.concatenate([yk[m], [0.0]])
    beta, *_ = np.linalg.lstsq(X, t, rcond=None)
    return dict(zip(sub, beta[:ks])), float(beta[ks])


def _ratings(con, as_of, club_map: pd.DataFrame | None = None) -> pd.DataFrame:
    """club_id, competition_id, implied_rating, home_adv (Elo points) for the clubs rated at as_of."""
    out_cols = ["club_id", "competition_id", "implied_rating", "home_adv"]
    w = _window(con, as_of)
    if w.empty:
        return pd.DataFrame(columns=out_cols)
    p = devig(w)
    w = w.loc[p["source"].notna()].copy()
    p = p.loc[w.index]
    w["y"] = np.log(p["p_home"] / p["p_away"])
    by_season = club_map_by_season(load_club_map() if club_map is None else club_map)
    ids = by_season.set_index(["competition_id", "season", "fd_team"])["club_id"]
    for side in ("home", "away"):
        key = pd.MultiIndex.from_arrays([w["competition_id"], w["season"].astype("int64"), w[f"{side}_team"]])
        cid = pd.Series(ids.reindex(key).to_numpy(), index=w.index)
        # an unmapped name keeps its own key and is never returned (the minimum-match rule drops play-off sides)
        w[f"{side}_key"] = [int(c) if pd.notna(c) else f"name:{comp}:{t}"
                            for c, comp, t in zip(cid, w["competition_id"], w[f"{side}_team"])]  # fmt: skip
    rows = []
    for comp, g in w.groupby("competition_id", sort=True):
        r, h = _fit_league(g["home_key"].to_numpy(object), g["away_key"].to_numpy(object), g["y"].to_numpy(float))
        for key, v in r.items():
            if isinstance(key, int):
                rows.append((key, comp, v * ELO_POINTS, h * ELO_POINTS))
    out = pd.DataFrame(rows, columns=out_cols)
    if out.empty:
        return out
    out["club_id"] = out["club_id"].astype("int64")
    return out.sort_values(["competition_id", "club_id"]).reset_index(drop=True)


def odds_strength(con, as_of, *, club_map: pd.DataFrame | None = None) -> pd.DataFrame:
    """`club_id, implied_rating` for every club with MIN_MATCHES or more priced matches in [as_of - 365 days,
    as_of): Davidson Bradley-Terry rating fitted per league on de-vigged closing odds, in Elo points, relative to
    its league's mean. `club_map` replaces the committed name map (tests)."""
    r = _ratings(con, as_of, club_map)
    if r.empty:
        return pd.DataFrame({"club_id": pd.Series(dtype="int64"), "implied_rating": pd.Series(dtype="float64")})
    return r[COLUMNS].sort_values("club_id").reset_index(drop=True)


def club_leagues(con, as_of, *, club_map: pd.DataFrame | None = None) -> pd.DataFrame:
    """club_id, competition_id: the league each rated club's `implied_rating` is relative to at as_of."""
    return _ratings(con, as_of, club_map)[["club_id", "competition_id"]]


# --- club-name map -------------------------------------------------------------------------------------------------

# Each odds row against the snapshot's games of the same league: same score, date within a day. Only rows with
# exactly one candidate game vote, so two games with the same date and score cannot cross-vote.
_VOTES_SQL = """
with o as (select row_number() over (order by competition_id, date, home_team, away_team) as rid, * from odds),
m as (
    select o.rid, o.competition_id, o.season, o.home_team, o.away_team, g.home_club_id, g.away_club_id
    from o join games g on g.competition_id = o.competition_id and g.home_club_goals = o.home_goals
      and g.away_club_goals = o.away_goals and abs(g.date - o.date) <= 1
),
u as (select * from m qualify count(*) over (partition by rid) = 1),
v as (
    select competition_id, season, home_team as fd_team, home_club_id as club_id from u
    union all
    select competition_id, season, away_team, away_club_id from u
)
select competition_id, fd_team, season, club_id, count(*) as n from v group by all
"""

_NAMES_SQL = """
select distinct competition_id, season, t as fd_team from (
    select competition_id, season, home_team as t from odds
    union all
    select competition_id, season, away_team from odds
)
"""


def _normalise_map(df: pd.DataFrame) -> pd.DataFrame:
    df = df[MAP_COLUMNS].copy()
    df["competition_id"] = df["competition_id"].astype(str)
    df["fd_team"] = df["fd_team"].astype(str)
    for c in ("from_season", "to_season", "matched_games"):
        df[c] = df[c].astype("int64")
    df["club_id"] = pd.to_numeric(df["club_id"]).astype("Int64")
    df["tm_name"] = df["tm_name"].astype(object).where(df["tm_name"].notna(), None)
    df["share"] = df["share"].astype(float).round(4)
    return df.sort_values(["competition_id", "fd_team", "from_season"]).reset_index(drop=True)


def build_club_map(con) -> pd.DataFrame:
    """football-data.co.uk team name -> Transfermarkt club_id per league and run of seasons, from `games`.

    Votes come from odds rows that match exactly one snapshot game of the same league (same score, date within a
    day). Each (league, name, season) takes its majority club. A season with no vote (a lower-tier club's
    play-off rows, which Transfermarkt files apart) takes the nearest voted season of the same name, earlier
    first. Consecutive seasons with the same club are merged into one row; a name that changes club (Belenenses,
    the club in 2012 to 2017 and the SAD from 2018) gets one row per run. A name with no vote in any season has
    no Transfermarkt club and a null club_id.

    A name map, not a feature: it reads every season at once, and no outcome reaches a rating through it.
    """
    votes = con.execute(_VOTES_SQL).df()
    names = con.execute(_NAMES_SQL).df()
    votes["tot"] = votes.groupby(["competition_id", "fd_team", "season"])["n"].transform("sum")
    win = votes.sort_values(["n", "club_id"], ascending=[False, True]).drop_duplicates(["competition_id", "fd_team", "season"])
    clubs = dict(con.execute("select club_id, name from clubs").fetchall())
    rows = []
    for (comp, team), g in names.groupby(["competition_id", "fd_team"], sort=True):
        seasons = sorted(g["season"].astype(int))
        wv = win[(win["competition_id"] == comp) & (win["fd_team"] == team)].set_index("season")
        voted = sorted(int(s) for s in wv.index)
        assign = []
        for s in seasons:
            if not voted:
                assign.append((s, None, 0, 0))
                continue
            if s in wv.index:
                ref = s
            else:
                earlier = [v for v in voted if v < s]
                ref = earlier[-1] if earlier else min(v for v in voted if v > s)
            n, tot = (int(wv.at[s, "n"]), int(wv.at[s, "tot"])) if s in wv.index else (0, 0)
            assign.append((s, int(wv.at[ref, "club_id"]), n, tot))
        run: list = []
        for item in assign + [None]:
            if run and (item is None or item[1] != run[-1][1]):
                cid = run[0][1]
                n, tot = sum(x[2] for x in run), sum(x[3] for x in run)
                rows.append(dict(competition_id=comp, fd_team=team, from_season=run[0][0], to_season=run[-1][0],
                                 club_id=cid, tm_name=clubs.get(cid) if cid is not None else None,
                                 matched_games=n, share=n / tot if tot else 0.0))  # fmt: skip
                run = []
            if item is not None:
                run.append(item)
    return _normalise_map(pd.DataFrame(rows, columns=MAP_COLUMNS))


def load_club_map(path: Path | None = None) -> pd.DataFrame:
    df = pd.read_csv(path or CLUB_MAP_PATH, dtype={"competition_id": str, "fd_team": str, "tm_name": object},
                     keep_default_na=False, na_values={"club_id": [""], "tm_name": [""]})  # fmt: skip
    return _normalise_map(df)


def club_map_by_season(club_map: pd.DataFrame) -> pd.DataFrame:
    """competition_id, season, fd_team, club_id: the map expanded to one row per season of each run."""
    rows = [
        (r.competition_id, s, r.fd_team, r.club_id)
        for r in club_map.itertuples(index=False)
        for s in range(int(r.from_season), int(r.to_season) + 1)
    ]
    out = pd.DataFrame(rows, columns=["competition_id", "season", "fd_team", "club_id"])
    out["season"] = out["season"].astype("int64")
    out["club_id"] = out["club_id"].astype("Int64")
    return out


def main() -> None:  # pragma: no cover - writes the committed map
    from backend.data.duck import open_duck

    con = open_duck()
    m = build_club_map(con)
    m.to_csv(CLUB_MAP_PATH, index=False)
    print(f"wrote {CLUB_MAP_PATH}: {len(m)} rows, {int(m['club_id'].isna().sum())} without a Transfermarkt club")


if __name__ == "__main__":
    sys.exit(main())
