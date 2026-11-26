"""Registry plumbing: result_hash of a Series, and the citations of budget_curve (same as solve_spec)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.tools import registry

AS_OF = date(2022, 7, 1)


def test_result_hash_sees_a_difference_pandas_would_truncate():
    a = pd.Series(np.arange(200, dtype=float), index=range(200), name="style_similarity")
    b = a.copy()
    b.iloc[100] += 1.0
    assert "..." in str(a) and str(a) == str(b)  # the old hash input could not tell them apart
    assert registry.result_hash(a) != registry.result_hash(b)
    assert registry.result_hash(a) == registry.result_hash(a.copy())


def test_result_hash_of_a_series_depends_on_the_index():
    a = pd.Series([1.0, 2.0], index=[10, 11])
    assert registry.result_hash(a) != registry.result_hash(pd.Series([1.0, 2.0], index=[10, 12]))


@pytest.fixture(scope="module")
def solved():
    spec = Spec(problem_type="sign_one", as_of=AS_OF, source_text="left back under 3M",
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"))  # fmt: skip
    cur = registry.duck()
    pool = registry.query_players(spec, con=cur).data
    scored = registry.estimate_value(pool["player_id"].tolist(), AS_OF, target_league="ES1", pool=pool, con=cur).data
    return spec, scored, registry.solve_spec(spec, scored=scored, con=cur)


def test_budget_curve_carries_the_citations_of_solve_spec(solved):
    spec, scored, solve_res = solved
    res = registry.budget_curve(spec, scored=scored, solution=solve_res.data)
    assert solve_res.citations and res.citations == solve_res.citations


def test_result_hash_of_an_object_series_with_unhashable_values_does_not_raise():
    s = pd.Series([[1, 2], {"a": 1}], index=[1, 2], name="x")
    assert registry.result_hash(s) == registry.result_hash(s.copy())
    assert registry.result_hash(s) != registry.result_hash(pd.Series([[1, 3], {"a": 1}], index=[1, 2], name="x"))
