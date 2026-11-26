"""The style filter in the MILP: only candidates at or above STYLE_THRESHOLD, NaN fails, relaxation names it."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.agent.spec import Constraints, PositionSlot, Spec, Weights
from backend.models.style import STYLE_THRESHOLD
from backend.solver.milp import solve

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = date(2022, 7, 1)


@pytest.fixture(scope="module")
def pool() -> pd.DataFrame:
    return pd.read_parquet(FIXTURES / "pool_2022_lb.parquet")


def spec(budget=3_000_000, **kw) -> Spec:
    return Spec(problem_type="sign_one", as_of=AS_OF, weights=Weights(lam=1.0, kappa=0.5),
                constraints=Constraints(budget_eur=budget, slots=[PositionSlot(position="Left-Back")],
                                        target_league="ES1", **kw))  # fmt: skip


def with_sims(pool: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    df = pool.copy()
    df["style_similarity"] = rng.uniform(-0.6, 0.8, len(df))
    df.loc[df.index[::7], "style_similarity"] = np.nan  # no EA row
    return df


def test_picks_only_similar_players(pool):
    df = with_sims(pool)
    free = solve(spec(), df)
    styled = solve(spec(similar_to=69751, similar_to_name="Jordi Alba"), df)
    assert styled.status == "optimal"
    sims = df.set_index("player_id")["style_similarity"]
    for p in [*styled.picks, *styled.top_alternatives]:
        assert sims[p.player_id] >= STYLE_THRESHOLD
    ok = df[(df["style_similarity"] >= STYLE_THRESHOLD) & (df["price_eur"] <= 3_000_000)]
    best = (ok["ev_eur"] - ok["price_eur"] + ok["p_fit"] * ok["price_eur"] - 0.5 * ok["downside_eur"]).max()
    assert styled.objective_value == pytest.approx(best, rel=1e-6)
    assert styled.objective_value <= free.objective_value + 1e-6
    assert "style" in styled.lp_text


def test_no_reference_means_no_filter(pool):
    df = with_sims(pool)
    assert solve(spec(), df).objective_value == pytest.approx(solve(spec(), pool).objective_value)


def test_missing_column_raises(pool):
    with pytest.raises(ValueError, match="style_similarity"):
        solve(spec(similar_to=69751), pool)


def test_infeasible_names_the_style_relaxation(pool):
    df = pool.copy()
    df["style_similarity"] = STYLE_THRESHOLD - 0.2
    sol = solve(spec(similar_to=69751, similar_to_name="Jordi Alba"), df)
    assert sol.status == "infeasible"
    assert "style" in sol.binding_constraints
    assert "similarity 0.3 or more to Jordi Alba" in sol.deciding_constraint
