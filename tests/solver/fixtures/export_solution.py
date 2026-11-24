"""Export the PDF-case Solution (sign_one, Left-Back, budget EUR 3M, target ES1, as of 2022-07-01)
on the TEST-ONLY fixture pool to `solution_2022_lb.json`, for frontend previews.

The scores in the fixture are a hand-written stand-in (see make_pool.py), so this JSON shows
the shape of a real Solution, not a recommendation.

Run from the repo root:  uv run python tests/solver/fixtures/export_solution.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.solver.milp import solve

HERE = Path(__file__).resolve().parent

SPEC = Spec(
    problem_type="sign_one",
    as_of=date(2022, 7, 1),
    constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"),
    source_text="we need a left back under 3M EUR who fits LaLiga",
)

if __name__ == "__main__":
    sol = solve(SPEC, pd.read_parquet(HERE / "pool_2022_lb.parquet"))
    out = HERE / "solution_2022_lb.json"
    out.write_text(sol.model_dump_json(indent=2) + "\n")
    print(f"wrote {out}: {sol.status}, pick {sol.picks[0].name}, objective {sol.objective_value:,.0f}")
    print("deciding:", sol.deciding_constraint)
    print("binding:", sol.binding_constraints)
    for s in sol.sensitivity:
        print(s)
