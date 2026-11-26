"""Solver output types. Pydantic so a Solution serialises to JSON for the API, store and frontend."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_serializer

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


class Departure(BaseModel):
    """An own player the solver lets go to free a registration place for the signings.

    mode: "sell" (a signing in reverse: price_eur comes in, ev_eur and the season's playing contribution go out)
        or "loan" (the asset stays; only the season's playing contribution goes). minutes_share is his share
        of the club's league minutes in the 365 days before as_of (`backend/data/squad.py`).
    objective_contrib: what letting him go adds to the objective (usually negative: the cost of making room).
    """

    player_id: int
    name: str
    sub_position: str
    age: float | None = None
    mode: Literal["sell", "loan"]
    price_eur: float
    ev_eur: float
    minutes_share: float
    objective_contrib: float
    citations: list[Citation] = Field(default_factory=list)


class Solution(BaseModel):
    """Result of `backend.solver.milp.solve`.

    status: "optimal" or "infeasible". An infeasible Solution has no picks,
        objective_value 0.0, and an empty sensitivity sweep.
    binding_constraints: names from {"budget", "slot:<position>", "age", "foot", "style",
        "max_over_29", "max_non_eu", "exclusions", "squad_places"}. When optimal, a constraint is listed if dropping it
        alone strictly improves the objective (slots are never listed: dropping one
        changes the question). "squad_places" is also listed whenever departures are chosen, because the
        squad rule then shaped the answer, even when dropping it would lower the objective (a departure
        that adds value, such as a sale above the player's expected value, disappears with the rule). When
        infeasible, a constraint is listed if relaxing it alone restores feasibility.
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
    outgoing: own players chosen to leave (sell or loan) so the signings fit the free registration places
        (`Constraints.squad_places_free`). Empty when the squad rule is off or no one needs to leave; an empty
        list is left out of the dump, so a Solution without the rule serialises exactly as before it existed.
        With the rule on, "squad_places" can join the binding names (see binding_constraints) and each
        sensitivity dict also carries
        departure_ids (sorted) and departures_changed.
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
    outgoing: list[Departure] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_empty_outgoing(self, handler):
        out = handler(self)
        if not out.get("outgoing"):
            out.pop("outgoing", None)
        return out
