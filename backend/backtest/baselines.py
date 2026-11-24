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
"""

from __future__ import annotations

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
