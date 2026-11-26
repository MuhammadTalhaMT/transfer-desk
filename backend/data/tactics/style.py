"""Style match from API-Football season totals: per-90 profiles, role templates, team pass rate.

Profile (`season_profiles`, `standardise`). For each API player and API season, from his entries in that season
(all leagues and teams on disk, complete league-seasons only, `apif.load`):
- minutes: the sum over his entries; only player-seasons with 900+ minutes have a profile;
- position group: the API position (Defender, Midfielder, Attacker) of his entry with most minutes. Choice:
  goalkeepers get no profile (their outfield counts say nothing about a keeper's style);
- per-90 rates of passes, key passes, tackles, interceptions, duels and dribble attempts, each over the minutes
  of the entries where that count is recorded (an API null is "not recorded", not zero), NaN when those
  minutes are under 900; duels won share (won / total) and dribble success share (success / attempts) over the
  entries where both are recorded, NaN when there are none or their minutes are under 900. Pass accuracy is not
  used (the design lists the eight above; LaLiga leaves it blank on many rows);
- ready date (`season_ready`): an API league-season is usable only after its season is over, and the
  Transfermarkt games do not always show the end (play-off and split rounds of BE1, DK1, SC1, UKR1 and others
  are not in the snapshot, while API totals include them). So its ready date is the later of the tied
  Transfermarkt league-season's last game and the season's end floor: 30 June of the year after the season
  starts for a season played across two years (August to May), 31 December of its year for a calendar-year
  season (first and last Transfermarkt game in the same year). With no Transfermarkt games for it (leagues
  the snapshot covers from 2024 only), the floor of 30 June after its year. A profile's ready date is the
  latest of its league-seasons'; it is used at as_of only when that date is before as_of (season totals cannot
  be split by date). Limit: a season that ran past 30 June of its second year with no Transfermarkt games to
  show it (2019/20 seasons in leagues the snapshot does not cover then) would still leak into a 1 July 2020
  as_of; safe for the 2018 and 2019 windows, to check before any 2020 window is read.
- standardised within position group and API season over the profiles usable at as_of (the population), then
  the player's own mean over his present values is removed, as `backend.models.style` does for EA ratings. A
  player with fewer than four of the eight values has no profile. Missing values stay missing (no fill): the
  cosine is taken over the values present in both the profile and the template, and needs four of them.

Player profile at as_of: his latest usable season (via the API to Transfermarkt match).

Role template (`templates`): for the buyer's last completed season (Transfermarkt league-season, API season of
the same number) and the player's position (`lineups.main_position`), the minutes-weighted mean profile of the
players who started there for the buyer, weighted by their minutes in those starts (each value over the
minutes of the players who have it). Choice: the candidate is
left out of his own template (a stayer started for his own club; his own profile would be compared with
itself). When the players with a profile have fewer than 900 such minutes, the league template is used: the
same over every club's starts at that position in that league-season in games where the team used the
buyer's main family. Under 900 minutes there too: NaN. `style_match` is the cosine of the player's profile and
the template.

Team style (`team_pass_rates`): a team's passes per 990 player-minutes (eleven players for ninety minutes)
over its entries with passes recorded in that API league-season, relative to the mean over the league's teams
(`team_pass_rel`, 1.0 is the league's average). Choice: a team whose entries with passes recorded cover under
half its minutes, or under 9,900 minutes, has no rate. The player's own rate is his passes per 90 relative to
the mean of his position group's population that season (`player_pass_rel`).
"""

from __future__ import annotations

import warnings
from datetime import date

import numpy as np
import pandas as pd

MIN_MINUTES = 900
COUNTS = ["passes", "key_passes", "tackles", "interceptions", "duels", "dribbles"]
SHARES = {"duels_won_share": ("duels_won", "duels"), "dribble_success_share": ("dribbles_won", "dribbles")}
PROFILE = ["passes_p90", "key_passes_p90", "tackles_p90", "interceptions_p90", "duels_p90", "duels_won_share",
           "dribbles_p90", "dribble_success_share"]  # fmt: skip
VECTOR = [f"v_{c}" for c in PROFILE]
GROUPS = {"Defender": "defender", "Midfielder": "midfielder", "Attacker": "attacker"}
MIN_PRESENT = 4
TEAM_MINUTES = 990.0
MIN_TEAM_MINUTES = 9900.0
MIN_TEAM_COVERAGE = 0.5


def fallback_ready(api_season: int) -> pd.Timestamp:
    return pd.Timestamp(date(int(api_season) + 1, 6, 30))


def season_ready(seasons: pd.DataFrame, keys: pd.DataFrame, ls: pd.DataFrame) -> pd.DataFrame:
    """api_league_id, api_season, ready, ready_rule for each API league-season in `seasons`.

    keys: `match.season_keys` (API league-season to Transfermarkt competition_id, season). ls:
    `games.league_seasons`. ready = max(Transfermarkt last game, season-end floor), module docstring."""
    k2 = ["api_league_id", "api_season"]
    s = seasons[k2].drop_duplicates().merge(keys, on=k2, how="left").merge(
        ls[["competition_id", "season", "first_date", "last_date"]], on=["competition_id", "season"], how="left")
    s = s.sort_values([*k2, "last_date"]).drop_duplicates(k2, keep="last")
    y = s["api_season"].astype(int)
    tied = s["last_date"].notna()
    calendar = tied & (s["first_date"].dt.year == s["last_date"].dt.year)
    floor = pd.to_datetime([f"{a + 1}-06-30" for a in y], format="%Y-%m-%d")
    floor = pd.Series(floor, index=s.index).where(~calendar, pd.to_datetime([f"{a}-12-31" for a in y], format="%Y-%m-%d"))
    s["ready"] = np.where(tied & (s["last_date"] > floor), s["last_date"], floor)
    s["ready"] = pd.to_datetime(s["ready"])
    s["ready_rule"] = np.where(~tied, "no Transfermarkt games: 30 June after", np.where(
        s["last_date"] > floor, "Transfermarkt last game", np.where(calendar, "31 December", "30 June after")))
    return s[[*k2, "ready", "ready_rule"]].reset_index(drop=True)


def season_profiles(ent: pd.DataFrame, ready: pd.DataFrame) -> pd.DataFrame:
    """One row per (api_player_id, api_season) with 900+ minutes and an outfield group: minutes, group,
    the raw PROFILE values, ready (date after which it may be used).

    ready: `season_ready` (api_league_id, api_season, ready); a league-season missing from it gets the
    30 June floor."""
    e = ent[ent["minutes"].fillna(0) > 0].copy()
    if e.empty:
        return pd.DataFrame(columns=["api_player_id", "api_season", "minutes", "group", *PROFILE, "ready"])
    e = e.merge(ready[["api_league_id", "api_season", "ready"]], on=["api_league_id", "api_season"], how="left")
    e["last_date"] = e["ready"].where(e["ready"].notna(), e["api_season"].map(fallback_ready))
    k = ["api_player_id", "api_season"]
    for c in COUNTS:
        e[f"{c}__m"] = e["minutes"].where(e[c].notna(), 0.0)
    for name, (num, den) in SHARES.items():
        ok = e[num].notna() & e[den].notna()
        e[f"{name}__n"] = e[num].where(ok, 0.0)
        e[f"{name}__d"] = e[den].where(ok, 0.0)
        e[f"{name}__m"] = e["minutes"].where(ok, 0.0)
    g = e.groupby(k)
    out = g.agg(minutes=("minutes", "sum"), ready=("last_date", "max")).reset_index()
    top = e.sort_values([*k, "minutes"], ascending=[True, True, False]).groupby(k).head(1)[[*k, "position"]]
    out = out.merge(top, on=k)
    out["group"] = out["position"].map(GROUPS)
    sums = g[[*COUNTS, *[f"{c}__m" for c in COUNTS], *[f"{n}__{x}" for n in SHARES for x in "ndm"]]].sum().reset_index()
    out = out.merge(sums, on=k)
    for c in COUNTS:
        m = out[f"{c}__m"]
        out[f"{c}_p90"] = np.where(m >= MIN_MINUTES, 90.0 * out[c] / m.where(m > 0), np.nan)
    for name in SHARES:
        d, m = out[f"{name}__d"], out[f"{name}__m"]
        out[name] = np.where((d > 0) & (m >= MIN_MINUTES), out[f"{name}__n"] / d.where(d > 0), np.nan)
    out = out[(out["minutes"] >= MIN_MINUTES) & out["group"].notna()]
    return out[["api_player_id", "api_season", "minutes", "group", *PROFILE, "ready"]].reset_index(drop=True)


def standardise(prof: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Profiles usable at as_of with VECTOR columns: z-scored within (group, api_season) over the usable
    population, own mean over his present values removed, missing values NaN; `has_profile` False (and every
    value NaN) under MIN_PRESENT values."""
    p = prof[prof["ready"] < pd.Timestamp(as_of)].copy()
    if p.empty:
        return p.assign(**{c: pd.Series(dtype=float) for c in VECTOR}, has_profile=pd.Series(dtype=bool))
    keys = ["group", "api_season"]
    x = p[PROFILE].astype(float)
    mean = x.groupby([p[k] for k in keys]).transform("mean")
    sd = x.groupby([p[k] for k in keys]).transform(lambda s: s.std(ddof=0))
    z = ((x - mean) / sd.where(sd > 0)).to_numpy()
    z = np.where(np.isnan(x.to_numpy()), np.nan, np.where(np.isnan(z), 0.0, z))
    present = (~np.isnan(z)).sum(axis=1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # a row with no value at all: mean of nothing
        lvl = np.nanmean(z, axis=1)
    v = z - lvl[:, None]  # a missing value stays missing
    v[present < MIN_PRESENT] = np.nan
    p["has_profile"] = present >= MIN_PRESENT
    p[VECTOR] = v
    return p.reset_index(drop=True)


def cosine(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Row-wise cosine over the components present in both rows; NaN with fewer than MIN_PRESENT of them or
    a zero norm."""
    a, b = np.atleast_2d(a).astype(float), np.atleast_2d(b).astype(float)
    both = ~np.isnan(a) & ~np.isnan(b)
    a0, b0 = np.where(both, a, 0.0), np.where(both, b, 0.0)
    na, nb = np.linalg.norm(a0, axis=1), np.linalg.norm(b0, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        c = (a0 * b0).sum(axis=1) / (na * nb)
    ok = (both.sum(axis=1) >= MIN_PRESENT) & (na > 0) & (nb > 0) & np.isfinite(c)
    return np.where(ok, np.clip(c, -1.0, 1.0), np.nan)


def _weighted(starts: pd.DataFrame, vec: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Per keys and player: minutes and vector, for players with a profile (vec: player_id, VECTOR)."""
    s = starts.groupby([*keys, "player_id"])["minutes"].sum().reset_index()
    return s.merge(vec, on="player_id", how="inner")


def templates(targets: pd.DataFrame, starts: pd.DataFrame, vec: pd.DataFrame) -> pd.DataFrame:
    """Leave-one-out minutes-weighted templates per target row.

    targets: player_id, club_id, competition_id, season, position, main_family (the buyer's last completed
    season and the player's position). starts: league starts (lineups) with minutes and family.
    vec: player_id, VECTOR (profiles of the template season, one per player).
    Returns VECTOR columns of the template, template_source ("club", "league" or None), template_minutes,
    template_players, indexed like targets."""
    t = targets.reset_index(drop=True).copy()
    t["row_"] = np.arange(len(t))
    st = starts.copy()
    st["minutes"] = st["minutes"].fillna(0.0)
    out = np.full((len(t), len(VECTOR)), np.nan)
    src = np.array([None] * len(t), dtype=object)
    mins = np.full(len(t), np.nan)
    npl = np.full(len(t), np.nan)

    def fill(keys: list[str], st_keys: pd.DataFrame, label: str) -> None:
        w = _weighted(st_keys, vec, keys)
        if w.empty:
            return
        cm = [f"{c}__m" for c in VECTOR]
        w[cm] = w[VECTOR].notna().to_numpy() * w["minutes"].to_numpy()[:, None]
        w[VECTOR] = w[VECTOR].fillna(0.0).mul(w["minutes"], axis=0)
        tot = w.groupby(keys)[["minutes", *VECTOR, *cm]].sum()
        cnt = w.groupby(keys)["player_id"].size().rename("n")
        own = w.set_index([*keys, "player_id"])
        need = t[pd.isna(src)]
        for r in need.itertuples():
            key = tuple(getattr(r, k) for k in keys)
            if key not in tot.index:
                continue
            m = tot.loc[key, "minutes"]
            s = tot.loc[key, VECTOR].to_numpy(dtype=float)
            c = tot.loc[key, cm].to_numpy(dtype=float)
            n = cnt.loc[key]
            if (*key, r.player_id) in own.index:  # leave the candidate out
                o = own.loc[(*key, r.player_id)]
                m, n = m - o["minutes"], n - 1
                s, c = s - o[VECTOR].to_numpy(dtype=float), c - o[cm].to_numpy(dtype=float)
            if m >= MIN_MINUTES:
                with np.errstate(invalid="ignore", divide="ignore"):
                    out[r.row_] = np.where(c > 0, s / np.where(c > 0, c, 1.0), np.nan)
                src[r.row_] = label
                mins[r.row_] = m
                npl[r.row_] = n

    club_keys = ["club_id", "competition_id", "season", "position"]
    fill(club_keys, st, "club")
    lg = st.rename(columns={"family": "main_family"})
    fill(["competition_id", "season", "position", "main_family"], lg, "league")
    res = pd.DataFrame(out, columns=VECTOR)
    res["template_source"] = src
    res["template_minutes"] = mins
    res["template_players"] = npl
    res.index = targets.index
    return res


def team_pass_rates(ent: pd.DataFrame) -> pd.DataFrame:
    """api_league_id, api_season, team_id, team_pass_rate (per 990 player-minutes), team_pass_rel."""
    e = ent[ent["minutes"].fillna(0) > 0]
    k = ["api_league_id", "api_season", "team_id"]
    tot = e.groupby(k)["minutes"].sum().rename("team_minutes")
    rec = e[e["passes"].notna()].groupby(k).agg(pass_minutes=("minutes", "sum"), passes=("passes", "sum"))
    t = pd.concat([tot, rec], axis=1).reset_index()
    ok = (t["pass_minutes"] >= MIN_TEAM_MINUTES) & (t["pass_minutes"] >= MIN_TEAM_COVERAGE * t["team_minutes"])
    t["team_pass_rate"] = np.where(ok, TEAM_MINUTES * t["passes"] / t["pass_minutes"], np.nan)
    lg = t.groupby(["api_league_id", "api_season"])["team_pass_rate"].transform("mean")
    t["team_pass_rel"] = t["team_pass_rate"] / lg
    return t[[*k, "team_pass_rate", "team_pass_rel"]]


def player_pass_rel(std: pd.DataFrame) -> pd.Series:
    """passes_p90 relative to the mean of its (group, api_season) population, aligned with std."""
    m = std.groupby(["group", "api_season"])["passes_p90"].transform("mean")
    return std["passes_p90"] / m
