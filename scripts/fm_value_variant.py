"""FM Wonderkids value-model variant: do FMScout's yearly Football Manager wonderkid lists improve the value
model's under-22 predictions? Pre-registered test, same harness and rule as scripts/ea_value_variant.py.

Run (from the repo root):
    env -u ANTHROPIC_API_KEY -u API_FOOTBALL_KEY OMP_NUM_THREADS=4 uv run python scripts/fm_value_variant.py
    ... --diagnose   (age offsets and a single-token match sample; reads no outcome, writes nothing)

Writes reports/fm.json; reports/fm.md is written from it by hand.

Source: data/pinned/fm_wonderkids.csv.gz, written by scripts/fm_wonderkids_fetch.py. For each as_of it holds
the newest edition's list as captured by the Wayback Machine strictly before as_of (FM13 for 1 July 2013 up
to FM19 for 1 July 2019). Only as_of 2013 to 2019 are read here.

Join (`fm_join`), per as_of, against Transfermarkt players known on as_of (a valuation or an appearance dated
before it, as `backend/data/ea.py` does):
- an FM entry is one (name, listed age, club) of the edition; a player listed in two position tables is one
  entry with the higher rating and band;
- age: FM lists age on the game's start date, which the pages state as 1 July of the year before the
  edition ("not older than 20 years old by July 1st, 2018, in-game" for FM19). Transfermarkt age is taken
  on REF_DATE = 1 July of edition - 1, and a pair is a candidate only when |listed age - that age| <= AGE_TOL;
- names: `name_tokens` (imported from backend/data/ea.py); overlap = number of shared tokens;
- club: Transfermarkt club at the capture date (latest of transfers.to_club_id with transfer_date before it
  and appearances.player_club_id with date before it, so never after as_of), named by transfers.to_club_name
  or clubs.name. Clubs agree when a non-generic token of one is a prefix of a token of the other ("man" and
  "manchester"), tokens of 3+ letters;
- a pair is a candidate when it shares min(2, entry tokens, player tokens) or more tokens (a full name
  match; a one-word name such as "Gerson" needs its one token), or shares one token and the clubs agree.
  With no birth date to anchor it, a lone shared token was often wrong (`keep_candidates`).
  score = 2 * overlap + club agreement, so the club only breaks ties among full matches;
- mutual best: a pair is accepted only when its score is strictly the highest on both sides. A tie on
  either side is refused. A Transfermarkt player who is not matched is `ambiguous` when he is among the top
  scorers of an entry that nobody matched, else `not_listed`.

Features (fixed before any outcome was read):
- fm_listed: 1 when matched; 0 when not_listed and eligible by the edition's own age cap (Transfermarkt age
  on REF_DATE <= AGE_CAP = 20, the cap every page states or shows); NaN when ambiguous, not eligible, with no
  birth date, or for an as_of with no list.
- fm_rating: FMScout's recommendation rating R of the matched entry (NaN otherwise). FM13 has no rating
  column, so it is NaN for the 2013 cohort.
- fm_pa_band: the row's potential-ability colour class mapped through each edition's own legend (`BAND`) to
  0 (PA -8, fixed below 150, or unmarked), 1 (PA -85, or fixed 150-159 from FM18), 2 (PA -9 or better, or
  fixed 150+ in FM15 to FM17, 160+ from FM18). FM13 and FM14 use no classes, so NaN there.

Metric, harness and bootstrap: imported from scripts/feature_selection.py (training cohorts 1 July 2013 to 1
July T-3, as in reports/features.json and reports/ea.json: `train_cohort_dates`, the real QuantileValueModel,
under-22 Spearman of predicted q50 growth against realised 24-month log growth, paired club-clustered
bootstrap, 1,000 resamples, seed 0, no refit). Test years TUNE_YEARS.

Rule (fixed before the run): adopt only if the under-22 change is above zero in both 2018 and 2019 with both
95% intervals above zero. No window 2020 to 2023 is read. Nothing is wired into a model either way.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.backtest.windows import TUNE_YEARS, window_as_of  # noqa: E402
from backend.config import settings  # noqa: E402
from backend.data.duck import data_version_of, open_duck  # noqa: E402
from backend.data.ea import name_tokens  # noqa: E402
from backend.models.cohorts import build_cohort  # noqa: E402
from backend.models.value import category_lists  # noqa: E402
from scripts.feature_selection import B, SEED, U22, _nulls, evaluate, log  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "pinned" / "fm_wonderkids.csv.gz"
FM_FEATURES = ["fm_listed", "fm_rating", "fm_pa_band"]
ARMS = {"base": [], "fm": FM_FEATURES}
MATCH_YEARS = range(2013, 2020)
LAST_YEAR = 2019
AGE_CAP = 20
AGE_TOL = 1
MATCHED, AMBIGUOUS, NOT_LISTED = "matched", "ambiguous", "not_listed"
GENERIC = frozenset({"club", "football", "futbol", "futebol", "calcio", "sport", "sports", "sporting", "clube",
                     "association", "societa", "sportiva", "united", "city", "real", "athletic", "atletico"})  # fmt: skip
# Per edition, row class -> band, from each page's own legend (see the module docstring).
BAND: dict[int, dict[str, int]] = {
    2015: {"": 0, "pah": 0, "pag": 2},  # -8 white, PA<150 green, -9 or 150+ gold
    2016: {"": 0, "pah": 0, "pab": 1, "pag": 2},  # -8, PA<150 green, -85 blue, -9/-95/150+ gold
    2017: {"": 0, "pab": 1, "pag": 2},  # -8, -85 blue, -9/-95/150+ gold
    2018: {"": 0, "pab": 1, "pah": 2, "pag": 2},  # -8, -85/150-159 blue, -9/160-169 green, -95/-10/170+ gold
    2019: {"paf": 0, "": 0, "pab": 1, "pah": 2, "pag": 2},  # adds PA 149- purple
}

_KNOWN_SQL = """
select player_id from player_valuations where date < $as_of
union
select player_id from appearances where date < $as_of
"""
_CLUB_SQL = """
with u as (
  select player_id, transfer_date as d, 1 as src, to_club_id as club_id, to_club_name as club_name
  from transfers where transfer_date < $cap and list_contains($ids, player_id)
  union all
  select player_id, date as d, 0 as src, player_club_id as club_id, null as club_name
  from appearances where date < $cap and list_contains($ids, player_id)
)
select u.player_id, u.club_id, coalesce(u.club_name, c.name) as club_name
from u left join clubs c on c.club_id = u.club_id
qualify row_number() over (partition by u.player_id order by u.d desc, u.src desc) = 1
"""


def train_cohort_dates(test_as_of: date) -> list[date]:
    """1 July 2013 to 1 July T-3: the training cohorts of reports/features.json and reports/ea.json.

    `score.cohort_dates` now stops at T-4 (commit 3a69e45 moved the calibration cohort to T-3 so its
    growth window is unclipped). The rank metric uses no calibration cohort, and a T-3 cohort's growth
    window ends before the test date, so T-3 stays a training cohort here, as in the EA test."""
    return [date(y, 7, 1) for y in range(2013, test_as_of.year - 2)]


def load_fm(as_of: date) -> pd.DataFrame:
    """The as_of's list as FM entries: entry, edition, capture_ts, name, age, club, rating, band, tokens."""
    df = pd.read_csv(DATA, keep_default_na=False, na_values=[""], dtype={"capture_ts": str, "pa_class": str})
    df = df[df["as_of"] == as_of.isoformat()].copy()
    if df.empty:
        return df
    ed = int(df["edition"].iloc[0])
    df["pa_class"] = df["pa_class"].fillna("")
    df["band"] = df["pa_class"].map(BAND[ed]).astype(float) if ed in BAND else np.nan
    g = df.groupby(["name", "age", "club"], dropna=False, sort=False)
    out = g.agg(edition=("edition", "first"), capture_ts=("capture_ts", "first"), rating=("rating", "max"),
                band=("band", "max"), n_tables=("table", "size")).reset_index()  # fmt: skip
    out.insert(0, "entry", np.arange(len(out)))
    out["tokens"] = [name_tokens(n) for n in out["name"]]
    out["club_tokens"] = [club_tokens(c) for c in out["club"]]
    return out


def club_tokens(name) -> frozenset[str]:
    return frozenset(t for t in name_tokens(name) if t not in GENERIC)


def clubs_agree(a: frozenset[str], b: frozenset[str]) -> bool:
    return any(x.startswith(y) or y.startswith(x) for x in a for y in b)


def age_on(dob: pd.Series, d: date) -> pd.Series:
    """Whole years of age on d."""
    dob = pd.to_datetime(dob)
    before_bday = (dob.dt.month > d.month) | ((dob.dt.month == d.month) & (dob.dt.day > d.day))
    return (d.year - dob.dt.year - before_bday.astype(int)).astype("Int64")


def strict_best(pairs: pd.DataFrame, side: str, other: str) -> pd.Series:
    """For each `side` id: the `other` id with strictly the highest score, or NA when the top is tied."""
    if pairs.empty:
        return pd.Series(dtype="Int64")
    top = pairs.groupby(side)["score"].transform("max")
    best = pairs[pairs["score"] == top]
    n = best.groupby(side)[other].transform("count")
    out = best[n == 1].set_index(side)[other]
    return out.reindex(pairs[side].unique()).astype("Int64")


def candidates(fm: pd.DataFrame, tm: pd.DataFrame, tol: int = AGE_TOL) -> pd.DataFrame:
    """entry, player_id, overlap, age_diff, n_entry, n_player (token counts) for pairs sharing a name token
    within the age tolerance.

    tm: player_id, age_ref (age on REF_DATE), tokens."""
    index: dict[str, list[int]] = {}
    for i, toks in enumerate(tm["tokens"]):
        for t in toks:
            index.setdefault(t, []).append(i)
    tm_ids, tm_age, tm_tok = tm["player_id"].to_numpy(), tm["age_ref"].to_numpy(), tm["tokens"].to_list()
    rows = []
    for e, age, toks in zip(fm["entry"], fm["age"], fm["tokens"]):
        seen = {i for t in toks for i in index.get(t, ())}
        for i in seen:
            d = int(age) - int(tm_age[i])
            if abs(d) <= tol:
                rows.append((int(e), int(tm_ids[i]), len(toks & tm_tok[i]), d, len(toks), len(tm_tok[i])))
    return pd.DataFrame(rows, columns=["entry", "player_id", "overlap", "age_diff", "n_entry", "n_player"])


def keep_candidates(pairs: pd.DataFrame) -> pd.DataFrame:
    """Pairs with a full name match (overlap >= min(2, entry tokens, player tokens)) or agreeing clubs, scored
    2 * overlap + club. A lone shared token with no club agreement is dropped: in a hand sample of 40 such
    matches at 2018-07-01 a quarter were wrong (a youth missing from Transfermarkt taken by a namesake)."""
    full = pairs["overlap"] >= np.minimum(2, np.minimum(pairs["n_entry"], pairs["n_player"]))
    out = pairs[full | (pairs["club"] == 1)].copy()
    out["score"] = 2 * out["overlap"] + out["club"]
    return out.reset_index(drop=True)


def resolve(pairs: pd.DataFrame) -> tuple[dict[int, int], dict[int, str], dict[int, str]]:
    """Mutual strict best on `score`. Returns (player -> entry matched), player status, entry status."""
    if pairs.empty:
        return {}, {}, {}
    p_best = strict_best(pairs, "player_id", "entry")
    e_best = strict_best(pairs, "entry", "player_id")
    match = {int(p): int(e) for p, e in p_best.items() if pd.notna(e) and pd.notna(e_best.get(int(e))) and int(e_best[int(e)]) == p}
    matched_entries = set(match.values())
    e_top = pairs.groupby("entry")["score"].max()
    open_top = pairs[~pairs["entry"].isin(matched_entries) & (pairs["score"] == pairs["entry"].map(e_top))]
    amb = set(open_top["player_id"].astype(int)) - set(match)
    p_status = {int(p): MATCHED if p in match else AMBIGUOUS if p in amb else NOT_LISTED for p in pairs["player_id"].unique()}
    e_status = {int(e): MATCHED if e in matched_entries else AMBIGUOUS for e in pairs["entry"].unique()}
    return match, p_status, e_status


def ref_date(edition: int) -> date:
    return date(edition - 1, 7, 1)


def capture_date(ts: str) -> date:
    return date(int(ts[:4]), int(ts[4:6]), int(ts[6:8]))


def tm_reference(con, as_of: date, ref: date) -> pd.DataFrame:
    """Transfermarkt players known on as_of, with birth date, age on ref and name tokens."""
    known = con.execute(_KNOWN_SQL, {"as_of": as_of}).df()["player_id"].astype("int64")
    tm = con.execute("select player_id, name, first_name, last_name, date_of_birth from players where date_of_birth is not null").df()
    tm["player_id"] = tm["player_id"].astype("int64")
    tm = tm[tm["player_id"].isin(set(known))].reset_index(drop=True)
    tm["age_ref"] = age_on(tm["date_of_birth"], ref)
    tm["tokens"] = [name_tokens(a, b, c) for a, b, c in zip(tm["name"], tm["first_name"], tm["last_name"])]
    return tm


def tm_clubs(con, ids: list[int], cap: date) -> pd.DataFrame:
    if not ids:
        return pd.DataFrame(columns=["player_id", "club_id", "club_name"])
    df = con.execute(_CLUB_SQL, {"cap": cap, "ids": ids}).df()
    df["player_id"] = df["player_id"].astype("int64")
    return df


_join_cache: dict[date, dict] = {}


def fm_join(con, as_of: date) -> dict:
    """Everything about one as_of's join: fm entries, pairs, matches and statuses, the TM reference ages."""
    if as_of in _join_cache:
        return _join_cache[as_of]
    if as_of.year > LAST_YEAR:
        raise SystemExit(f"as_of {as_of} is after {LAST_YEAR}: windows 2020 to 2023 are not read")
    fm = load_fm(as_of)
    if fm.empty:
        out = dict(fm=fm, edition=None, capture_ts=None, pairs=pd.DataFrame(), match={}, p_status={}, e_status={}, tm=None)
        _join_cache[as_of] = out
        return out
    ed, ts = int(fm["edition"].iloc[0]), str(fm["capture_ts"].iloc[0])
    tm = tm_reference(con, as_of, ref_date(ed))
    near = tm[tm["age_ref"].between(int(fm["age"].min()) - AGE_TOL, min(int(fm["age"].max()), AGE_CAP + 2) + AGE_TOL)]
    pairs = candidates(fm, near.reset_index(drop=True))
    clubs = tm_clubs(con, sorted(pairs["player_id"].unique().tolist()), capture_date(ts))
    ctok = {int(p): club_tokens(n) for p, n in zip(clubs["player_id"], clubs["club_name"])}
    etok = dict(zip(fm["entry"], fm["club_tokens"]))
    pairs["club"] = [int(clubs_agree(etok[e], ctok.get(p, frozenset()))) for e, p in zip(pairs["entry"], pairs["player_id"])]
    pairs = keep_candidates(pairs)
    match, p_status, e_status = resolve(pairs)
    out = dict(fm=fm, edition=ed, capture_ts=ts, pairs=pairs, match=match, p_status=p_status, e_status=e_status,
               tm=tm[["player_id", "date_of_birth", "age_ref"]].set_index("player_id"))  # fmt: skip
    _join_cache[as_of] = out
    return out


def fm_features(con, player_ids: list[int], as_of: date) -> pd.DataFrame:
    """player_id, fm_status, FM_FEATURES for each requested player (see the module docstring)."""
    j = fm_join(con, as_of)
    ids = pd.Series(list(dict.fromkeys(int(i) for i in player_ids)), dtype="int64")
    out = pd.DataFrame({"player_id": ids})
    if j["edition"] is None:
        out["fm_status"] = "no_list"
        for c in FM_FEATURES:
            out[c] = np.nan
        return out
    dob = con.execute("select player_id, date_of_birth from players where list_contains($ids, player_id)", {"ids": ids.tolist()}).df()
    dob = dob.astype({"player_id": "int64"}).set_index("player_id")["date_of_birth"]
    age_ref = age_on(out["player_id"].map(dob), ref_date(j["edition"]))
    eligible = (age_ref <= AGE_CAP).fillna(False).to_numpy(dtype=bool)
    status = out["player_id"].map(j["p_status"]).fillna(NOT_LISTED)
    out["fm_status"] = np.where(status == NOT_LISTED, np.where(eligible, NOT_LISTED, "not_eligible"), status)
    entry = out["player_id"].map(j["match"])
    fm = j["fm"].set_index("entry")
    out["fm_listed"] = np.select([out["fm_status"] == MATCHED, out["fm_status"] == NOT_LISTED], [1.0, 0.0], np.nan)
    out["fm_rating"] = entry.map(fm["rating"]).astype(float)
    out["fm_pa_band"] = entry.map(fm["band"]).astype(float)
    return out


def with_fm(con, cohort: pd.DataFrame, as_of: date) -> pd.DataFrame:
    df = cohort.copy()
    df["player_id"] = df["player_id"].astype("int64")
    return df.merge(fm_features(con, df["player_id"].tolist(), as_of), on="player_id", how="left", validate="one_to_one")


def status_shares(df: pd.DataFrame) -> dict:
    s = df["fm_status"]
    return dict(n=len(df), **{k: int((s == k).sum()) for k in (MATCHED, AMBIGUOUS, NOT_LISTED, "not_eligible", "no_list")})


def match_rates(con) -> list[dict]:
    out = []
    for year in MATCH_YEARS:
        as_of = window_as_of(year)
        j = fm_join(con, as_of)
        fm, pairs = j["fm"], j["pairs"]
        es = pd.Series([j["e_status"].get(int(e), "none") for e in fm["entry"]]) if len(fm) else pd.Series(dtype=str)
        m = pairs.merge(pd.DataFrame({"player_id": list(j["match"]), "entry": list(j["match"].values())}), on=["player_id", "entry"])
        df = with_fm(con, build_cohort(con, as_of, cache=True), as_of)
        u22 = df[df["y_growth"].notna() & (df["age"] < U22)]
        out.append(dict(
            as_of=as_of.isoformat(), edition=j["edition"], capture_ts=j["capture_ts"], ref_date=ref_date(j["edition"]).isoformat(),
            list_entries=len(fm), list_matched=int((es == MATCHED).sum()), list_ambiguous=int((es == AMBIGUOUS).sum()),
            list_no_candidate=int((es == "none").sum()),
            matched_age_diff={str(k): int(v) for k, v in m["age_diff"].value_counts().sort_index().items()},
            matched_single_token=int((m["overlap"] == 1).sum()), matched_club_agree=int(m["club"].sum()),
            pool=status_shares(df), valued_under_22=status_shares(u22),
        ))  # fmt: skip
        log(out[-1])
    return out


def diagnose(con) -> None:
    """Age offsets on unique 2+ token pairs (wide tolerance) at REF_DATE and at the capture date, and a sample
    of single-token matches. Reads no outcome."""
    for year in MATCH_YEARS:
        as_of = window_as_of(year)
        fm = load_fm(as_of)
        ed, ts = int(fm["edition"].iloc[0]), str(fm["capture_ts"].iloc[0])
        tm = tm_reference(con, as_of, ref_date(ed))
        pairs = candidates(fm, tm[tm["age_ref"].between(10, 26)].reset_index(drop=True), tol=3)
        p2 = pairs[pairs["overlap"] >= 2]
        p2 = p2[p2.groupby("entry")["player_id"].transform("count").eq(1) & p2.groupby("player_id")["entry"].transform("count").eq(1)]
        cap_age = age_on(p2["player_id"].map(tm.set_index("player_id")["date_of_birth"]), capture_date(ts))
        at_cap = (p2["entry"].map(fm.set_index("entry")["age"]).astype(int) - cap_age.astype(int)).value_counts().sort_index()
        log(f"{as_of} FM{ed} capture {ts}: unique 2+ token pairs {len(p2)}; listed - age on {ref_date(ed)}: "
            f"{p2['age_diff'].value_counts().sort_index().to_dict()}; listed - age at capture: {at_cap.to_dict()}")
    j = fm_join(con, window_as_of(2018))
    pairs = j["pairs"]
    m = pairs.merge(pd.DataFrame({"player_id": list(j["match"]), "entry": list(j["match"].values())}), on=["player_id", "entry"])
    log(f"2018-07-01 matched {len(m)}: single token {int((m['overlap'] == 1).sum())}, club agree {int(m['club'].sum())}")
    one = pd.concat([m[m["overlap"] == 1].sample(min(25, int((m["overlap"] == 1).sum())), random_state=0),
                     m[(m["overlap"] >= 2) & (m["club"] == 0)].sample(15, random_state=0)])
    names = con.execute("select player_id, name, date_of_birth from players where list_contains($ids, player_id)",
                        {"ids": one["player_id"].astype(int).tolist()}).df().set_index("player_id")  # fmt: skip
    fm = j["fm"].set_index("entry")
    for _, r in one.iterrows():
        log(f"  {fm.at[r['entry'], 'name']!r} ({fm.at[r['entry'], 'age']:.0f}, {fm.at[r['entry'], 'club']}) -> "
            f"{names.at[r['player_id'], 'name']!r} ({names.at[r['player_id'], 'date_of_birth']}) club agree {r['club']}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--diagnose", action="store_true")
    args = ap.parse_args(argv)
    t_all = time.perf_counter()
    con = open_duck()
    if args.diagnose:
        diagnose(con)
        return
    dv = data_version_of(con)
    rates = match_rates(con)
    rows: list[dict] = []
    sizes: dict = {}
    for year in range(TUNE_YEARS[0], TUNE_YEARS[1] + 1):
        as_of = window_as_of(year)
        train_dates = train_cohort_dates(as_of)
        train = pd.concat(
            [with_fm(con, build_cohort(con, d, outcome_before=as_of, cache=True), d) for d in train_dates],
            ignore_index=True,
        )
        test = with_fm(con, build_cohort(con, as_of, cache=True), as_of)
        cats = category_lists(train)
        g_tr = train[train["y_growth"].notna()].reset_index(drop=True)
        g_te = test[test["y_growth"].notna()].reset_index(drop=True)
        u_tr = g_tr[g_tr["age"] < U22]
        u_te = g_te[g_te["age"] < U22]
        sizes[year] = dict(
            train_cohorts=[d.isoformat() for d in train_dates], train_growth_rows=len(g_tr),
            train_under_22=len(u_tr), train_under_22_listed=int((u_tr["fm_listed"] == 1).sum()),
            train_under_22_not_listed=int((u_tr["fm_listed"] == 0).sum()),
            train_under_22_with_rating=int(u_tr["fm_rating"].notna().sum()),
            train_under_22_with_band=int(u_tr["fm_pa_band"].notna().sum()),
            test_growth_rows=len(g_te), test_under_22=len(u_te), test_under_22_listed=int((u_te["fm_listed"] == 1).sum()),
            test_under_22_not_listed=int((u_te["fm_listed"] == 0).sum()),
        )  # fmt: skip
        log(f"{year}: sizes {sizes[year]}")
        evaluate("all rows", ARMS, g_tr, g_te, cats, "base", year, rows)

    u22 = [r for r in rows if r["arm"] == "fm" and r["rows"] == "under_22"]
    point = all(r["delta"] > 0 for r in u22)
    strict = point and all(r["ci_lo"] > 0 for r in u22)
    decision = dict(
        rule="adopt only if the under-22 change is above zero in 2018 and 2019 with both 95% intervals above zero",
        point_estimates_positive_both_years=point, intervals_above_zero_both_years=strict,
        adopted=False, call="adopt (not wired: needs its own change)" if strict else "tested, not adopted",
    )  # fmt: skip
    res = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    log(res.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    out = dict(
        data_version=dv, generated=date.today().isoformat(), bootstrap=B, seed=SEED,
        omp_num_threads=os.environ.get("OMP_NUM_THREADS"), seconds=round(time.perf_counter() - t_all, 1),
        fm_features=FM_FEATURES, age_cap=AGE_CAP, age_tol=AGE_TOL, band=BAND, match_rates=rates,
        sizes={str(k): v for k, v in sizes.items()}, results=rows, bootstrap_unit="club (as-of club)", decision=decision,
    )  # fmt: skip
    path = settings.reports_dir / "fm.json"
    path.write_text(json.dumps(_nulls(out), indent=1, default=float, allow_nan=False))
    log(f"wrote {path} in {out['seconds']} s")


if __name__ == "__main__":
    sys.exit(main())
