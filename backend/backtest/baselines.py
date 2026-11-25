"""Baseline pickers. Each one chooses from the same affordable pool the agent chooses from.

The affordable pool of a question: the as-of scored pool (900 prior-season minutes) at the
signing's sub_position, price_eur at most the budget, minus the buying club's own players.

- actual_signing: the player the club really signed (not a pick from the pool).
- max_mv: the highest as-of market value.
- youngest: the lowest age (players with no birth date are skipped).
- most_minutes: the most minutes in the 365 days before as_of.
- age_curve: the highest age curve value (`age_curve_table`): the median realised 24-month log growth
  of players of the same integer age at as_of and the same position group (Goalkeeper, Defender,
  Midfield, Attack; `POSITION_GROUP`), from training cohorts whose
  outcomes are dated before as_of. Ties break by the lower price, then the lower player_id. Players
  with no curve value (no birth date, or a cell too thin even after the age-only fallback) are skipped.
- random: a uniform draw, 1,000 draws per question from one `numpy.random.default_rng(7)` per
  window, drawn in the window's case order (signings sorted by date, player, club).

Ties break by the lower player_id, as the solver's do (age_curve first breaks them by the lower price).

squad_fill: every baseline fills the club-window's slots under the same shared total budget the agent
gets (`fill_shared`, `random_fill_shared`). Slots are filled in signing order; each slot takes the
rule's best candidate whose price still leaves enough budget to fill the remaining slots with the
cheapest candidates at their positions. Random takes a uniform draw from the same feasible set.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import date

import numpy as np
import pandas as pd

BASELINES: list[str] = ["actual_signing", "max_mv", "youngest", "age_curve", "most_minutes", "random"]
DETERMINISTIC: list[str] = ["max_mv", "youngest", "age_curve", "most_minutes"]
STRATEGIES: list[str] = ["agent", *BASELINES]
RANDOM_SEED = 7
RANDOM_DRAWS = 1000

_RULES = {
    "max_mv": ("mv_eur", False),
    "youngest": ("age", True),
    "most_minutes": ("prev_minutes", False),
    "age_curve": ("age_curve", False),
}
# extra sort keys (ascending) between the rule's column and player_id
_TIEBREAK = {"age_curve": ["price_eur"]}
YOUNG_AGES = (18, 19)  # the ages where the curve's cells are thinnest; the report shows their row counts and pool residuals
AGE_CURVE_MIN_N = 30  # growth rows a (position group, age) cell needs; thinner cells fall back to the age-only median
# Transfermarkt's position for each sub_position (players.position, one-to-one in the snapshot); static, so not a leak
POSITION_GROUP = {
    "Goalkeeper": "Goalkeeper",
    "Centre-Back": "Defender", "Left-Back": "Defender", "Right-Back": "Defender",
    "Defensive Midfield": "Midfield", "Central Midfield": "Midfield", "Attacking Midfield": "Midfield",
    "Left Midfield": "Midfield", "Right Midfield": "Midfield",
    "Centre-Forward": "Attack", "Second Striker": "Attack", "Left Winger": "Attack", "Right Winger": "Attack",
}


def age_curve_table(cohorts: pd.DataFrame, as_of: date, min_n: int = AGE_CURVE_MIN_N) -> pd.DataFrame:
    """Median realised 24-month log growth by position group and integer age, from outcomes dated before `as_of`.

    `cohorts`: training cohort rows (`training_cohorts(con, as_of)`) with as_of, sub_position, age (years at the
    cohort's as_of), y_growth (ln(mv_24m / mv_eur), NaN for left or censored players) and mv_24m_date. Only rows
    from cohorts dated before `as_of` whose 24-month value is dated before `as_of` are read, whatever the caller
    passes. age_years = floor(age); position_group = POSITION_GROUP[sub_position] (Goalkeeper, Defender, Midfield, Attack).

    One row per (position_group, age_years) over every group and age seen: `age_curve` is the cell median
    when the cell has at least `min_n` growth rows (basis "position"), else the median over every position at
    that age when that has `min_n` (basis "age"), else NaN (basis None). `n` is the cell's own row count.
    attrs: outcome_max_date (latest outcome read) and rows (growth rows read).
    """
    cut = pd.Timestamp(as_of)
    c = cohorts[cohorts["y_growth"].notna() & cohorts["age"].notna() & cohorts["sub_position"].notna()]
    c = c[(pd.to_datetime(c["as_of"]) < cut) & (pd.to_datetime(c["mv_24m_date"]) < cut)]
    c = c.assign(age_years=np.floor(c["age"].astype(float)).astype(int), position_group=c["sub_position"].map(POSITION_GROUP))
    c = c[c["position_group"].notna()]
    cell = c.groupby(["position_group", "age_years"])["y_growth"].agg(["median", "size"])
    by_age = c.groupby("age_years")["y_growth"].agg(["median", "size"])
    idx = pd.MultiIndex.from_product([sorted(c["position_group"].unique()), sorted(c["age_years"].unique())],
                                     names=["position_group", "age_years"])
    t = pd.DataFrame(index=idx).reset_index()
    t = t.merge(cell.reset_index(), on=["position_group", "age_years"], how="left")
    t = t.merge(by_age.add_prefix("age_").reset_index(), on="age_years", how="left")
    t["n"] = t["size"].fillna(0).astype(int)
    t["age_n"] = t["age_size"].fillna(0).astype(int)
    own = t["n"] >= min_n
    age_ok = ~own & (t["age_size"].fillna(0) >= min_n)
    t["age_curve"] = np.where(own, t["median"], np.where(age_ok, t["age_median"], np.nan)).astype(float)
    t["basis"] = pd.Series(["position" if o else "age" if a else None for o, a in zip(own, age_ok)], index=t.index, dtype=object)
    t = t[["position_group", "age_years", "age_curve", "n", "age_n", "basis"]].reset_index(drop=True)
    t.attrs["outcome_max_date"] = pd.to_datetime(c["mv_24m_date"]).max().date().isoformat() if len(c) else None
    t.attrs["rows"] = int(len(c))
    t.attrs["min_n"] = int(min_n)
    return t


def age_curve_summary(table: pd.DataFrame, ages: tuple[int, ...] = YOUNG_AGES) -> dict:
    """What stands behind an `age_curve_table`: its cut-off, its row count, and per age in `ages` (string keys) the
    position groups with a value, how many use their own cell, the range of their values and the range of training
    rows behind them (the cell's rows on its own cell, the age's rows over every group on the fallback)."""
    out = {"outcome_max_date": table.attrs.get("outcome_max_date"), "rows": int(table.attrs.get("rows", 0)),
           "min_n": int(table.attrs.get("min_n", AGE_CURVE_MIN_N)), "ages": {}}
    for a in ages:
        g = table[(table["age_years"] == a) & table["basis"].notna()]
        rows = np.where(g["basis"] == "position", g["n"], g["age_n"]).astype(int)
        has = len(g) > 0
        out["ages"][str(a)] = {
            "groups": int(len(g)),
            "own_cells": int((g["basis"] == "position").sum()),
            "value_min": float(g["age_curve"].min()) if has else None,
            "value_max": float(g["age_curve"].max()) if has else None,
            "rows_min": int(rows.min()) if has else 0,
            "rows_max": int(rows.max()) if has else 0,
        }
    return out


def young_pool_residuals(scored: pd.DataFrame, outcomes: pd.DataFrame, ages: tuple[int, ...] = YOUNG_AGES) -> dict:
    """Per age in `ages` (string keys): the window's valued pool players of that integer age with a curve value, and
    their mean (realised 24-month log growth - age curve value). Negative means the curve over-predicted them.

    `scored`: player_id, age, age_curve. `outcomes`: indexed by player_id, log_growth and left (`run.outcome_table`).
    """
    p = scored.set_index("player_id")[["age", "age_curve"]].join(outcomes[["log_growth", "left"]])
    p = p[~p["left"].fillna(True).astype(bool) & p["log_growth"].notna() & p["age_curve"].notna() & p["age"].notna()]
    res = p["log_growth"].astype(float) - p["age_curve"].astype(float)
    yrs = np.floor(p["age"].astype(float))
    out = {}
    for a in ages:
        r = res[yrs == a]
        out[str(a)] = {"n": int(len(r)), "mean_residual": float(r.mean()) if len(r) else None}
    return out


def with_age_curve(scored: pd.DataFrame, table: pd.DataFrame) -> pd.DataFrame:
    """`scored` plus `age_curve` (the table's value at the player's position group and floor(age); NaN when absent) and
    `age_curve_basis` (the table's basis: position, age, or none when there is no value)."""
    key = pd.MultiIndex.from_arrays([scored["sub_position"].map(POSITION_GROUP), np.floor(scored["age"].astype(float))])
    look = table.set_index(["position_group", table["age_years"].astype(float)])["age_curve"]
    basis = table.set_index(["position_group", table["age_years"].astype(float)])["basis"]
    out = scored.copy()
    out["age_curve"] = look.reindex(key).to_numpy(dtype=float)
    b = basis.reindex(key).to_numpy(dtype=object)
    out["age_curve_basis"] = [x if isinstance(x, str) else "none" for x in b]
    return out


def age_curve_basis_counts(scored: pd.DataFrame) -> dict[str, int]:
    """Pool rows by where their age curve value comes from: position (own cell), age (age-only fallback), none."""
    vc = scored["age_curve_basis"].value_counts() if "age_curve_basis" in scored else pd.Series(dtype=int)
    return {k: int(vc.get(k, 0)) for k in ("position", "age", "none")}


def attach_age_curve(cases: pd.DataFrame, scored: pd.DataFrame, id_cols: dict[str, str] | None = None) -> pd.DataFrame:
    """`cases` plus `{strategy}_age_curve`: the age curve value of each strategy's pick, looked up in `scored`.

    A pick outside `scored` (a real signing outside the 900-minute pool, a sweep variant's pick) gets NaN.
    """
    id_cols = id_cols or {"agent": "agent_id", "actual_signing": "player_id", **{r: f"{r}_id" for r in DETERMINISTIC}}
    curve = scored.set_index("player_id")["age_curve"] if "age_curve" in scored else pd.Series(dtype=float)
    out = cases.copy()
    for s, col in id_cols.items():
        if col not in out:
            continue
        ids = pd.to_numeric(out[col], errors="coerce")
        out[f"{s}_age_curve"] = curve.reindex(ids).to_numpy(dtype=float) if len(out) else np.zeros(0)
    return out


def _ordered(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """`df` without rows missing the rule's column, best first: the rule's column, its tie-breaks, then player_id."""
    col, ascending = _RULES[rule]
    extra = _TIEBREAK.get(rule, [])
    df = df.dropna(subset=[col])
    return df.sort_values([col, *extra, "player_id"], ascending=[ascending, *[True] * len(extra), True], kind="mergesort")


def affordable(scored: pd.DataFrame, position: str, budget_eur: float, exclude: set[int]) -> pd.DataFrame:
    """Rows of `scored` at `position` with price_eur <= budget, excluding `exclude`, sorted by player_id."""
    m = (scored["sub_position"] == position) & (scored["price_eur"] <= budget_eur)
    if exclude:
        m &= ~scored["player_id"].isin(exclude)
    return scored[m].sort_values("player_id")


def pick(aff: pd.DataFrame, rule: str, taken: set[int] = frozenset()) -> int | None:
    """player_id chosen by a deterministic baseline, skipping `taken` (squad slots)."""
    df = _ordered(aff[~aff["player_id"].isin(taken)], rule)
    if df.empty:
        return None
    return int(df["player_id"].iloc[0])


def random_ids(aff_ids: np.ndarray, rng: np.random.Generator, draws: int = RANDOM_DRAWS) -> np.ndarray:
    """`draws` uniform picks (with replacement across draws) from one question's affordable ids."""
    if len(aff_ids) == 0:
        return np.full(draws, -1, dtype=np.int64)
    return np.asarray(aff_ids, dtype=np.int64)[rng.integers(0, len(aff_ids), size=draws)]


class _Candidates:
    """Affordable candidates per slot position, sorted by price, for shared-budget squad fills."""

    def __init__(self, scored: pd.DataFrame, positions: list[str], budget_eur: float, exclude: set[int]):
        self.frames: dict[str, pd.DataFrame] = {}
        self.ids: dict[str, np.ndarray] = {}
        self.prices: dict[str, np.ndarray] = {}
        for pos in sorted(set(positions)):
            a = affordable(scored, pos, budget_eur, exclude)
            order = np.argsort(a["price_eur"].to_numpy(dtype=float), kind="stable")
            self.frames[pos] = a
            self.ids[pos] = a["player_id"].to_numpy(dtype=np.int64)[order]
            self.prices[pos] = a["price_eur"].to_numpy(dtype=float)[order]

    def reserve(self, positions: list[str], taken: set[int]) -> float:
        """Cheapest total that fills `positions` with players not in `taken` (inf when impossible)."""
        total = 0.0
        for pos, n in Counter(positions).items():
            got = 0
            for pid, pr in zip(self.ids[pos], self.prices[pos]):
                if int(pid) in taken:
                    continue
                total += float(pr)
                got += 1
                if got == n:
                    break
            if got < n:
                return math.inf
        return total


def fill_shared(scored: pd.DataFrame, positions: list[str], budget_eur: float, exclude: set[int], rule: str) -> list[int | None]:
    """Deterministic baseline squad under one shared budget: per slot in order, the rule's best feasible candidate."""
    c = _Candidates(scored, positions, budget_eur, exclude)
    taken: set[int] = set()
    left = float(budget_eur)
    ids: list[int | None] = []
    for i, pos in enumerate(positions):
        rest = positions[i + 1 :]
        bound = left - c.reserve(rest, taken)
        df = c.frames[pos]
        df = _ordered(df[(df["price_eur"] <= bound) & ~df["player_id"].isin(taken)], rule)
        chosen = None
        for pid, pr in zip(df["player_id"].to_numpy(dtype=np.int64), df["price_eur"].to_numpy(dtype=float)):
            if pr + c.reserve(rest, taken | {int(pid)}) <= left:
                chosen = int(pid)
                left -= float(pr)
                taken.add(chosen)
                break
        ids.append(chosen)
    return ids


def random_fill_shared(
    scored: pd.DataFrame, positions: list[str], budget_eur: float, exclude: set[int], rng: np.random.Generator, draws: int = RANDOM_DRAWS
) -> np.ndarray:
    """(slots x draws) ids: each draw fills the slots in order, uniform over the feasible candidates; -1 when none."""
    c = _Candidates(scored, positions, budget_eur, exclude)
    out = np.full((len(positions), draws), -1, dtype=np.int64)
    for d in range(draws):
        taken: set[int] = set()
        left = float(budget_eur)
        for i, pos in enumerate(positions):
            rest = positions[i + 1 :]
            ids, prices = c.ids[pos], c.prices[pos]
            k = int(np.searchsorted(prices, left - c.reserve(rest, taken), side="right"))
            if k == 0:
                continue
            chosen = -1
            for _ in range(20):  # rejection from the price-feasible prefix keeps the draw uniform over the feasible set
                j = int(rng.integers(0, k))
                pid = int(ids[j])
                if pid not in taken and prices[j] + c.reserve(rest, taken | {pid}) <= left:
                    chosen = j
                    break
            if chosen < 0:
                ok = [j for j in range(k) if int(ids[j]) not in taken and prices[j] + c.reserve(rest, taken | {int(ids[j])}) <= left]
                if not ok:
                    continue
                chosen = ok[int(rng.integers(0, len(ok)))]
            out[i, d] = int(ids[chosen])
            taken.add(int(ids[chosen]))
            left -= float(prices[chosen])
    return out
