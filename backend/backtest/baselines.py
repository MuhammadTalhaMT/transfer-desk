"""Baseline pickers. Each one chooses from the same affordable pool the agent chooses from.

The affordable pool of a question: the as-of scored pool (900 prior-season minutes) at the
signing's sub_position, price_eur at most the budget, minus the buying club's own players.

- actual_signing: the player the club really signed (not a pick from the pool).
- max_mv: the highest as-of market value.
- youngest: the lowest age (players with no birth date are skipped).
- most_minutes: the most minutes in the 365 days before as_of.
- random: a uniform draw, 1,000 draws per question from one `numpy.random.default_rng(7)` per
  window, drawn in the window's case order (signings sorted by date, player, club).

Ties break by the lower player_id, as the solver's do.

squad_fill: every baseline fills the club-window's slots under the same shared total budget the agent
gets (`fill_shared`, `random_fill_shared`). Slots are filled in signing order; each slot takes the
rule's best candidate whose price still leaves enough budget to fill the remaining slots with the
cheapest candidates at their positions. Random takes a uniform draw from the same feasible set.
"""

from __future__ import annotations

import math
from collections import Counter

import numpy as np
import pandas as pd

BASELINES: list[str] = ["actual_signing", "max_mv", "youngest", "most_minutes", "random"]
DETERMINISTIC: list[str] = ["max_mv", "youngest", "most_minutes"]
STRATEGIES: list[str] = ["agent", *BASELINES]
RANDOM_SEED = 7
RANDOM_DRAWS = 1000

_RULES = {
    "max_mv": ("mv_eur", False),
    "youngest": ("age", True),
    "most_minutes": ("prev_minutes", False),
}


def affordable(scored: pd.DataFrame, position: str, budget_eur: float, exclude: set[int]) -> pd.DataFrame:
    """Rows of `scored` at `position` with price_eur <= budget, excluding `exclude`, sorted by player_id."""
    m = (scored["sub_position"] == position) & (scored["price_eur"] <= budget_eur)
    if exclude:
        m &= ~scored["player_id"].isin(exclude)
    return scored[m].sort_values("player_id")


def pick(aff: pd.DataFrame, rule: str, taken: set[int] = frozenset()) -> int | None:
    """player_id chosen by a deterministic baseline, skipping `taken` (squad slots)."""
    col, ascending = _RULES[rule]
    df = aff[~aff["player_id"].isin(taken)].dropna(subset=[col])
    if df.empty:
        return None
    df = df.sort_values([col, "player_id"], ascending=[ascending, True])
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
    col, ascending = _RULES[rule]
    taken: set[int] = set()
    left = float(budget_eur)
    ids: list[int | None] = []
    for i, pos in enumerate(positions):
        rest = positions[i + 1 :]
        bound = left - c.reserve(rest, taken)
        df = c.frames[pos].dropna(subset=[col])
        df = df[(df["price_eur"] <= bound) & ~df["player_id"].isin(taken)]
        df = df.sort_values([col, "player_id"], ascending=[ascending, True])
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
