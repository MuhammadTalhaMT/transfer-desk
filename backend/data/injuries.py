"""Injury history as of a date, for the player profile and the explanation's risk line only.

Never a model input: not `p_fit`, not `p_left`, not value (reports/injuries.md says why: the injury file
covers players who stopped playing early far less often than players still active, so a missing or short
record partly measures who the 2026 scrape followed, not health).

`injuries_as_of(con, player_ids, as_of)` returns one row per requested player (in request order, duplicates
dropped) and two `Citation`s: the injury file, and the Transfermarkt appearances that place each player in his
coverage cohort.

- `days_missed_365`, `days_missed_730`: days out injured in [as_of - N days, as_of). Each row covers
  `from_date` to `end_date` inclusive (Transfermarkt counts its own days that way), so its exclusive end is
  `end_date + 1`. A row with a null `end_date`, or one that ends on or after `as_of`, is still open on
  `as_of` and is clipped there. Rows are merged per player before counting, so two overlapping rows count
  each day once and a count can never exceed its window. The table's own day and game counts are never
  read: for an open injury they run to the scrape date.
- `muscle_count_730`: muscular injuries (`is_muscular`) starting in [as_of - 730 days, as_of), one per
  start date: two muscular reasons logged for the same player on the same day are one episode.
- `acl_ever`: any cruciate ligament row (`is_cruciate`) starting before `as_of`. Transfermarkt does not
  say anterior or posterior, and the reasons include strains and operations, so this is "any cruciate
  ligament record", not a confirmed ACL rupture.
- `injured_on_as_of`: a row with `from_date < as_of` and a null `end_date` or `end_date >= as_of`. This is
  the one column that also reads `EXCLUDED_REASONS`: a player out with Corona virus or Ill on `as_of` is not
  available, so the risk line must not read him as fit.
- `has_injury_rows`: the player has at least one counted row starting before `as_of`. This is the no-row
  flag go/no-go measured at +0.29 log-odds of leaving: show it, never feed it to a model.
- `injury_last_app_year`, `injury_cohort_coverage`: the player's coverage cohort (below) and its coverage.

Rows read: `from_date < as_of` only, exact duplicates dropped, and `EXCLUDED_REASONS` ("Corona virus" and
"Ill") left out of every injury history count, `has_injury_rows` and coverage: a player whose only rows are
illness has no injury history here.

Coverage rule. A player with no counted row gets 0 days, 0 muscle injuries and False flags only when his
cohort's coverage is above `COVERAGE_MIN`; otherwise every injury column is missing (a False `acl_ever` for an
untracked player would be the same false zero as 0 days), except that an open row of any reason on `as_of`
still sets `injured_on_as_of` True. His cohort is the calendar year of his last
appearance before `as_of`. A cohort's coverage is the share of its regulars (`REGULAR_APPEARANCES` or more
appearances before `as_of`, the go/no-go check's definition) with at least one counted row starting before
`as_of`. Everything is read from rows dated before `as_of`. A cohort with fewer than `MIN_REGULARS`
regulars has no coverage (too few to measure, e.g. 5 regulars last appeared in 2013), and a player with no
appearance before `as_of` has no cohort; both get missing values. A player who is not a regular takes his
cohort's coverage, measured on regulars; non-regulars are covered less often (go/no-go section A), so a
0 for a short career is weaker evidence than a 0 for a regular.

A player with rows always gets numbers, even in a cohort below the floor, and a tracked player with nothing
in a window gets a real 0.

Limit (data-leakage.md): Transfermarkt rows carry no entry date, so a row is assumed knowable on its
`from_date`; an injury recorded later can still reach an earlier `as_of`. About 130 rows with no end date
start before 2024 (some in 2011 to 2015); under the open-injury rule those players count as injured on every
later `as_of` and fill both windows. reports/injuries.md counts the open rows at each 1 July window and how
many of them have an appearance between their start and `as_of`.

`python -m backend.data.injuries` writes reports/injuries.md.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from fractions import Fraction

import duckdb
import numpy as np
import pandas as pd

from backend.data.citation import Citation
from backend.data.duck import data_version_of

EXCLUDED_REASONS: tuple[str, ...] = ("Corona virus", "Ill")
COVERAGE_MIN = 0.6  # strict: a cohort at exactly 0.6 does not pass
REGULAR_APPEARANCES = 50
MIN_REGULARS = 30
WINDOWS = (365, 730)

# Muscular: the reason names a muscle or a muscle site, and is not a bone, tendon, bruise or operation row.
# Against the pinned file this keeps 31 distinct reasons, e.g. "Hamstring injury", "muscular problems",
# "Torn muscle fiber", "Adductor pain", "Groin strain", and leaves out "Groin surgery", "Muscle contusion",
# "Hairline fracture in the muscles", "Bone bleeding in the thigh" and "Inflammation of the biceps tendon in
# the thigh" (tests/data/test_injuries.py pins the set). Generic "strain" with no site is not counted.
MUSCLE_KEYWORDS: tuple[str, ...] = ("muscle", "muscular", "hamstring", "thigh", "calf", "adductor", "groin")
MUSCLE_EXCLUDE: tuple[str, ...] = ("surgery", "bone", "fracture", "contusion", "tendon")
CRUCIATE_KEYWORD = "cruciate"

COLUMNS = [
    "player_id", "days_missed_365", "days_missed_730", "muscle_count_730", "acl_ever", "injured_on_as_of",
    "has_injury_rows", "injury_last_app_year", "injury_cohort_coverage",
]  # fmt: skip
DTYPES = {
    "player_id": "int64", "days_missed_365": "float64", "days_missed_730": "float64",
    "muscle_count_730": "Int64", "acl_ever": "boolean", "injured_on_as_of": "boolean",
    "has_injury_rows": "bool", "injury_last_app_year": "Int64", "injury_cohort_coverage": "float64",
}  # fmt: skip

_EXCLUDED_SQL = ", ".join(f"'{r}'" for r in EXCLUDED_REASONS)
_COUNTED = f"from_date < $as_of and coalesce(injury_reason, '') not in ({_EXCLUDED_SQL})"
_OPEN = "from_date < $as_of and coalesce(end_date >= $as_of, true)"  # any reason; a null end is still open


def is_muscular(reason: str | None) -> bool:
    r = (reason or "").lower()
    return any(k in r for k in MUSCLE_KEYWORDS) and not any(x in r for x in MUSCLE_EXCLUDE)


def is_cruciate(reason: str | None) -> bool:
    return CRUCIATE_KEYWORD in (reason or "").lower()


def injury_coverage(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """Per year of last appearance before `as_of`: regulars, regulars with a counted injury row before `as_of`,
    their share, and whether the cohort passes (at least MIN_REGULARS regulars, share above COVERAGE_MIN)."""
    df = con.execute(
        f"""
        with apps as (
            select player_id, year(max(date)) as last_app_year, count(*) as n
            from appearances where date < $as_of group by 1
        ),
        tracked as (select distinct player_id from injuries where {_COUNTED})
        select a.last_app_year, count(*) as regulars, count(t.player_id) as with_rows
        from apps a left join tracked t using (player_id)
        where a.n >= $min_apps
        group by 1 order by 1
        """,
        {"as_of": as_of, "min_apps": REGULAR_APPEARANCES},
    ).df()
    df = df.astype({"last_app_year": "int64", "regulars": "int64", "with_rows": "int64"})
    df["coverage"] = df["with_rows"] / df["regulars"]
    floor = Fraction(str(COVERAGE_MIN))
    df["passes"] = [
        bool(n >= MIN_REGULARS and k * floor.denominator > n * floor.numerator)
        for n, k in zip(df["regulars"], df["with_rows"], strict=True)
    ]
    return df.reset_index(drop=True)


def _days_in_window(rows: pd.DataFrame, as_of: date, days: int) -> pd.Series:
    """Per player, days covered by the union of his rows within [as_of - days, as_of)."""
    lo = pd.Timestamp(as_of - timedelta(days=days))
    hi = pd.Timestamp(as_of)
    start = rows["from_date"].clip(lower=lo)
    end = (rows["end_date"] + pd.Timedelta(days=1)).fillna(hi).clip(upper=hi)  # exclusive end, open rows clipped
    iv = pd.DataFrame({"player_id": rows["player_id"], "start": start, "end": end})
    iv = iv[iv["start"] < iv["end"]].sort_values(["player_id", "start", "end"])
    if iv.empty:
        return pd.Series(dtype="float64")
    reach = iv.groupby("player_id")["end"].cummax()
    prev = reach.groupby(iv["player_id"]).shift()
    island = (prev.isna() | (iv["start"] > prev)).cumsum()
    merged = iv.assign(island=island.to_numpy()).groupby(["player_id", "island"]).agg(start=("start", "min"), end=("end", "max"))
    return (merged["end"] - merged["start"]).dt.days.groupby("player_id").sum().astype("float64")


def _empty() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=DTYPES[c]) for c in COLUMNS})


def injuries_citations(n_players: int, as_of: date, data_version: str) -> list[Citation]:
    """The injury file (salimt scrape, its licence note) and the Transfermarkt appearances behind the cohort."""
    d = as_of.isoformat()
    injuries = (
        f"{n_players} players; from_date<{d}; open injuries clipped at as_of; excluding "
        f"{', '.join(EXCLUDED_REASONS)} from history (not from injured_on_as_of); no-row zeros only where cohort "
        f"coverage > {COVERAGE_MIN}"
    )
    appearances = (
        f"{n_players} players and every regular ({REGULAR_APPEARANCES}+ appearances); date<{d}; "
        "year of last appearance = injury coverage cohort"
    )
    return [
        Citation(table="injuries", key=injuries, as_of=as_of, data_version=data_version),
        Citation(table="appearances", key=appearances, as_of=as_of, data_version=data_version),
    ]


def injuries_as_of(
    con: duckdb.DuckDBPyConnection, player_ids: list[int], as_of: date
) -> tuple[pd.DataFrame, list[Citation]]:
    """Injury columns for each requested player as of `as_of` (see the module docstring), plus their Citations."""
    ids = list(dict.fromkeys(int(p) for p in player_ids))
    cite = injuries_citations(len(ids), as_of, data_version_of(con))
    if not ids:
        return _empty(), cite
    req = pd.DataFrame({"player_id": np.asarray(ids, dtype="int64")})
    params = {"as_of": as_of, "ids": ids}
    rows = con.execute(
        f"""
        select distinct player_id, injury_reason, from_date, end_date
        from injuries
        where player_id in (select unnest($ids::bigint[])) and {_COUNTED}
        """,
        params,
    ).df()
    open_ids = con.execute(
        f"select distinct player_id from injuries where player_id in (select unnest($ids::bigint[])) and {_OPEN}",
        params,
    ).df()["player_id"].astype("int64")
    last = con.execute(
        """
        select player_id, year(max(date)) as last_app_year
        from appearances
        where player_id in (select unnest($ids::bigint[])) and date < $as_of
        group by 1
        """,
        params,
    ).df()
    for c in ("from_date", "end_date"):
        rows[c] = pd.to_datetime(rows[c])
    rows["player_id"] = rows["player_id"].astype("int64")
    lo730 = pd.Timestamp(as_of - timedelta(days=730))

    g = rows.groupby("player_id")
    out = req.set_index("player_id")
    out["days_missed_365"] = _days_in_window(rows, as_of, 365)
    out["days_missed_730"] = _days_in_window(rows, as_of, 730)
    muscle = rows[(rows["from_date"] >= lo730) & rows["injury_reason"].map(is_muscular)]
    out["muscle_count_730"] = muscle.groupby("player_id")["from_date"].nunique()
    out["acl_ever"] = g["injury_reason"].agg(lambda s: any(is_cruciate(r) for r in s))
    out["has_injury_rows"] = out.index.isin(rows["player_id"].unique())

    cov = injury_coverage(con, as_of).set_index("last_app_year")
    out["injury_last_app_year"] = last.set_index("player_id")["last_app_year"]
    out["injury_cohort_coverage"] = out["injury_last_app_year"].map(cov["coverage"])
    passes = out["injury_last_app_year"].map(cov["passes"]).eq(True)  # False when there is no cohort or the cohort is below the floor

    known = out["has_injury_rows"] | passes
    for c in ("days_missed_365", "days_missed_730", "muscle_count_730"):
        out[c] = out[c].fillna(0).where(known)
    out["acl_ever"] = out["acl_ever"].astype("boolean").fillna(False).where(known)
    # An open row of any reason is a positive record, so it holds whatever the cohort's coverage.
    injured = pd.Series(pd.NA, index=out.index, dtype="boolean")
    injured[known] = False
    injured[out.index.isin(open_ids)] = True
    out["injured_on_as_of"] = injured
    out = out.reset_index()
    return out[COLUMNS].astype(DTYPES).reset_index(drop=True), cite


# ---------------------------------------------------------------------------------------------- report

REPORT_AS_OF = [date(y, 7, 1) for y in range(2018, 2024)]  # the backtest's 1 July windows


def coverage_reading(tables: dict[date, pd.DataFrame]) -> str:
    """One paragraph reading the coverage tables (`injury_coverage` indexed by last_app_year, one per as_of)."""
    dates = sorted(tables)
    years = sorted(set().union(*(t.index for t in tables.values())))
    current = [tables[d].loc[d.year, "coverage"] for d in dates if d.year in tables[d].index]
    never = [y for y in years if all(not t.loc[y, "passes"] for t in tables.values() if y in t.index)]
    always = [y for y in years if all(t.loc[y, "passes"] for t in tables.values() if y in t.index)]
    flips = [y for y in years if y not in never and y not in always]
    parts = ["Reading:"]
    if current:
        parts.append(
            f"the current-year cohort (players still playing on `as_of`) is at {min(current):.1%} to {max(current):.1%}."
        )
    if never:
        parts.append(
            f"Cohorts {', '.join(map(str, never))} never pass, so a player who last played then and has no row is "
            "unknown, not healthy."
        )
    later = [y for y in always if not never or y > max(never)]
    if later and all(y in always for y in years if y >= min(later)):
        parts.append(f"Every cohort from {min(later)} on passes at every window.")
    for y in flips:
        cells = ", ".join(f"{tables[d].loc[y, 'coverage']:.1%} at {d.isoformat()}" for d in dates if y in tables[d].index)
        parts.append(
            f"Near the floor the result moves with `as_of` (cohort {y}: {cells}): players who reappear later leave "
            "the cohort, so its regulars and its share change."
        )
    return " ".join(parts)


def _span(values: list[int]) -> str:
    lo, hi = min(values), max(values)
    if hi == 0:
        return "none"
    return f"{lo:,}" if lo == hi else f"{lo:,} to {hi:,}"


def _open_rows(con: duckdb.DuckDBPyConnection, as_of: date) -> tuple[int, int, int, int]:
    """Counted rows open on `as_of`, of which with no end date, and how many of each the player played after."""
    return con.execute(
        f"""
        with o as (select distinct player_id, injury_reason, from_date, end_date from injuries where {_COUNTED}
                   and coalesce(end_date >= $as_of, true)),
        played as (
            select o.*, exists (select 1 from appearances a where a.player_id = o.player_id
                                and a.date > o.from_date and a.date < $as_of) as played_after
            from o
        )
        select count(*), count(*) filter (where end_date is null),
               count(*) filter (where played_after), count(*) filter (where played_after and end_date is null)
        from played
        """,
        {"as_of": as_of},
    ).fetchone()


def _report(con: duckdb.DuckDBPyConnection) -> str:
    dv = data_version_of(con)
    tables = {d: injury_coverage(con, d).set_index("last_app_year") for d in REPORT_AS_OF}
    years = sorted(set().union(*(t.index for t in tables.values())))
    head = "| Last appearance | " + " | ".join(d.isoformat() for d in REPORT_AS_OF) + " |"
    sep = "|---|" + "---:|" * len(REPORT_AS_OF)
    lines = [head, sep]
    for y in years:
        cells = []
        for d in REPORT_AS_OF:
            t = tables[d]
            if y not in t.index:
                cells.append("")
                continue
            r = t.loc[y]
            mark = "" if r["passes"] else " (no)"
            cells.append(f"{r['coverage']:.1%} of {int(r['regulars']):,}{mark}")
        lines.append(f"| {y} | " + " | ".join(cells) + " |")
    cov_table = "\n".join(lines)
    reading = coverage_reading(tables)

    opens = {d: _open_rows(con, d) for d in REPORT_AS_OF}
    open_txt = "; ".join(f"{d.isoformat()}: {o[0]:,}" for d, o in opens.items())
    open_null = [o[1] for o in opens.values()]
    played = [o[2] for o in opens.values()]
    played_null = [o[3] for o in opens.values()]
    stale = con.execute(
        "select count(*), count(distinct player_id) from injuries where end_date is null and from_date < date '2024-01-01'"
    ).fetchone()
    nulls = con.execute("select count(*) from injuries where end_date is null").fetchone()[0]
    excl = con.execute(
        f"select injury_reason, count(*) from injuries where injury_reason in ({_EXCLUDED_SQL}) group by 1 order by 1"
    ).fetchall()
    ill_like = con.execute(
        "select injury_reason, count(*) n from injuries where injury_reason in "
        "('flu', 'influenza', 'Quarantine', 'cold', 'Fever', 'Stomach flu', 'Virus', 'infection') group by 1 order by n desc"
    ).fetchall()
    muscle_n = con.execute("select injury_reason, count(*) from injuries group by 1").fetchall()
    n_muscle_reasons = sum(1 for r, _ in muscle_n if is_muscular(r))
    n_muscle_rows = sum(n for r, n in muscle_n if is_muscular(r))
    n_acl_rows = sum(n for r, n in muscle_n if is_cruciate(r))

    excl_txt = ", ".join(f'"{r}" {n:,}' for r, n in excl)
    ill_txt = ", ".join(f'"{r}" {n:,}' for r, n in ill_like)
    return f"""# Injuries: profile and explanation only

Generated by `uv run python -m backend.data.injuries`. Snapshot `{dv}`; injury file: Transfermarkt via
salimt/football-datasets, `player_injuries_updated_20260929.csv` (pinned in `data/manifest.json`, no licence
stated). Module: `backend/data/injuries.py`.

## Why injuries never feed `p_fit`, `p_left` or value

Source: the go/no-go research check of 26 Nov 2026, which lives outside this repo in the research notes
(check 2 of that note; the note itself is not published). It ran on snapshot
`2026-06-12-c629edba` with the same injury file; every figure in this section is quoted from it, not computed
here.

- The file is survivor-biased. Among players with 50+ appearances, 58% to 62% of those who last played in
  2014 to 2016 have an injury row, against 85% to 87% of those still playing in 2022 or later (section A,
  coverage by year of last appearance, rows of any date).
- Same era, same exposure: of players with 900+ minutes in 2015/16, 49.2% of those who stopped by 2018 have
  an injury row dated July 2014 to June 2017, against 70.4% of those still playing in 2024 or later. The gap
  holds within every age band (21 to 33 points) and within all 14 leagues (size-weighted mean +17.4 points),
  so league logging quality does not explain it (section B).
- "No injury row" predicts leaving the covered leagues in every cohort 2015 to 2023, by 1.4 to 10.4 points
  after age and minutes (section C). A model given raw days missed would learn that a clean record means a
  player is more likely to leave. Even with a no-row flag, the flag adds +0.29 log-odds of leaving on the
  2021 to 2023 pool.
- Signal among survivors is small and mostly already in previous minutes: 0 to 120 days missed lowers
  P(900+ minutes next season) by 2.6 points [-4.6, -0.7] after previous minutes, and with a no-row flag the
  coefficient is -0.021 [-0.047, +0.001], not established at 95%. Days missed adds nothing measurable to
  24-month value growth once minutes are in (section D).

So the plan's rung 6 is dropped: injuries are not a model feature. They are shown in the player profile and
in the explanation's risk line (for example "missed 143 days in the last two years"), where the heavy-absence
drop (181+ days: 53.9% reach 900+ minutes against 57.7% to 62.7%) can back the line. Every value carries a
citation with the source's licence note.

## Coverage rule and per-cohort coverage

A player with no injury row is given 0 days only when his cohort's coverage is above {COVERAGE_MIN}; otherwise
every injury column is missing, except that an open row of any reason ("Corona virus" and "Ill" included)
still marks him injured on `as_of`. Cohort: calendar year of his last appearance before `as_of`. Coverage: share
of that cohort's regulars ({REGULAR_APPEARANCES}+ appearances before `as_of`) with at least one injury row
starting before `as_of` ("Corona virus" and "Ill" rows not counted). Only rows dated before `as_of` are read.
A cohort with fewer than {MIN_REGULARS} regulars has no coverage. A player with rows always gets numbers.

Coverage of regulars by year of last appearance, at each backtest window (1 July, snapshot `{dv}`); "(no)"
marks a cohort that does not pass, so its players with no row get missing values:

{cov_table}

{reading} Coverage here counts only rows and appearances dated before `as_of`; at 2023-07-01 the past cohorts
are within a point of the go/no-go check's any-date shares for regulars (2014 58.3%, 2015 58.6%, 2016 61.7%,
2017 66.8%, 2018 67.9%, section A).

## What the module counts

- Days missed in the last 365 and 730 days: each row from `from_date` to `end_date` inclusive, rows merged
  per player so overlapping rows count each day once. A row still open on `as_of` (no end date, or an end on
  or after `as_of`) is clipped at `as_of`. The file's own days and games missed are never read: for an open
  injury they are counted to the scrape date.
- Muscle injuries starting in the last 730 days, one per start date: {n_muscle_reasons} distinct reasons, {n_muscle_rows:,} rows
  in the file (keyword list in the module).
- Any cruciate ligament record before `as_of`: {n_acl_rows:,} rows. Transfermarkt does not say anterior or
  posterior, and the reasons include strains and operations.
- Injured on `as_of`: a row of any reason started before it and still open on it.
- Excluded from every injury history count, the has-rows flag and coverage: {excl_txt} rows. They do count
  for injured on `as_of`, so a player out with Covid or ill on `as_of` never reads as available. This reads the
  plan's "Corona virus and Ill rows are excluded" as applying to injury history, not to availability.

## Limits and open questions

- Rows carry no entry date. A row is assumed knowable on its `from_date`; one entered later can still reach
  an earlier `as_of` (data-leakage.md).
- Open rows are taken at their word. {nulls:,} rows have no end date, and {stale[0]:,} of them
  ({stale[1]:,} players) start before 2024, some in 2011 to 2015: under the open-injury rule those players count
  as injured on every later `as_of` with both windows full. Counted rows open on each 1 July window
  ({open_txt}) include {_span(open_null)} with no end date. On the same windows, {_span(played_null)} of the
  no-end rows and {_span(played)} of all open rows belong to a player with an appearance between the row's start
  and `as_of`. So the no-end rule does not mark as injured anyone who played again: the long-open rows belong
  to players who did not play again. No cap is applied.
- Only "Corona virus" and "Ill" are excluded from injury history. Other illness rows stay in as injuries:
  {ill_txt}. Whether to exclude them is open.
- Non-regulars take their cohort's coverage, measured on regulars, and are covered less often (go/no-go
  section A: 40% to 65% of all players against 58% to 87% of regulars), so a 0 for a short career is weaker
  evidence than a 0 for a regular.
- Coverage also varies by league (Ukraine 3% to 17%, Germany 80% to 95%, go/no-go section B); the cohort
  rule does not split by league.
"""


def main(argv: list[str] | None = None) -> int:
    from backend.config import settings
    from backend.data.duck import open_duck

    con = open_duck()
    try:
        text = _report(con)
    finally:
        con.close()
    path = settings.root / "reports" / "injuries.md"
    path.write_text(text)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
