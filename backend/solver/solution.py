"""Solver output types. Pydantic so a Solution serialises to JSON for the API, store and frontend."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from backend.data.citation import Citation


class Pick(BaseModel):
    player_id: int
    name: str
    sub_position: str
    price_eur: float
    ev_eur: float
    growth_q10: float
    growth_q50: float
    growth_q90: float
    p_fit: float
    p_beat_pool: float
    objective_contrib: float
    citations: list[Citation] = Field(default_factory=list)


class Solution(BaseModel):
    """Result of `backend.solver.milp.solve`.

    status: "optimal" or "infeasible". An infeasible Solution has no picks,
        objective_value 0.0, and an empty sensitivity sweep.
    binding_constraints: names from {"budget", "slot:<position>", "age", "foot",
        "max_over_29", "max_non_eu", "exclusions"}. When optimal, a constraint is listed if dropping it
        alone strictly improves the objective (slots are never listed: dropping one
        changes the question). When infeasible, a constraint is listed if relaxing it
        alone restores feasibility.
    deciding_constraint: when optimal, a sentence naming the constraint or objective
        term that separates the pick from the best excluded or runner-up candidate.
        When infeasible, the suggested relaxation(s), one per binding constraint,
        joined with "; ".
    sensitivity: one dict per (lam, kappa) in {0, 0.5, 1, 2} x {0, 0.5, 1} with keys
        lam, kappa, top_pick_id, top_pick_name, changed, pick_ids. `changed` is True when the
        selected set differs from the one at the Spec's own weights (for sign_one, the pick).
        In squad_fill, top_pick is the pick with the highest contribution under that cell.
    solver: the PuLP solver class that produced the answer ("pulp.HiGHS", "pulp.HiGHS_CMD"
        or "pulp.COIN_CMD").
    """

    status: Literal["optimal", "infeasible"]
    picks: list[Pick] = Field(default_factory=list)
    top_alternatives: list[Pick] = Field(default_factory=list)
    runner_up: Pick | None = None
    deciding_constraint: str | None = None
    binding_constraints: list[str] = Field(default_factory=list)
    objective_value: float = 0.0
    lp_text: str = ""
    sensitivity: list[dict] = Field(default_factory=list)
    solver: str = ""
