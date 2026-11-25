"""Typed problem specification produced by the parse step and consumed by every tool."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, StrictInt

SubPosition = Literal[
    "Goalkeeper",
    "Centre-Back",
    "Left-Back",
    "Right-Back",
    "Defensive Midfield",
    "Central Midfield",
    "Attacking Midfield",
    "Left Midfield",
    "Right Midfield",
    "Left Winger",
    "Right Winger",
    "Second Striker",
    "Centre-Forward",
]

ProblemType = Literal["sign_one", "squad_fill"]
SpecStatus = Literal["ok", "needs_clarification", "unsupported"]


class PositionSlot(BaseModel):
    position: SubPosition
    count: int = Field(default=1, ge=1)


class Constraints(BaseModel):
    budget_eur: int
    slots: list[PositionSlot]
    age_min: int | None = None
    age_max: int | None = None
    foot: Literal["left", "right", "both"] | None = None
    target_league: str | None = Field(
        default=None, description="League the buying club plays in (Transfermarkt competition_id, e.g. ES1); drives adaptation"
    )
    source_leagues: list[str] = Field(
        default_factory=list,
        description="Leagues a candidate must be playing in at as_of (e.g. a candidate currently at an EPL club gives ['GB1']); empty means any",
    )
    min_prev_minutes: int = 900
    max_over_29: int | None = None
    max_non_eu: StrictInt | None = Field(
        default=None,
        description=(
            "Most signings without an EU/EEA/Swiss citizenship at as_of (a league's non-EU registration cap, e.g. "
            "the places a LaLiga club has left); None means no cap. Unknown citizenship counts as non-EU. Strict: a bool "
            "is rejected, never read as 0 or 1"
        ),
    )
    exclude_player_ids: list[int] = Field(default_factory=list)


class Weights(BaseModel):
    """Objective weights. Stated assumptions, swept for sensitivity by the solver.

    Defaults tuned on the 2018 and 2019 backtest windows by the rule in reports/sweep.md (the hand-set
    starting value was lam 1.0, kappa 0.5). Every run still shows its own 4 x 3 sensitivity grid.
    """

    lam: float = 0.5
    kappa: float = 0.5


class Spec(BaseModel):
    problem_type: ProblemType
    as_of: date
    constraints: Constraints
    weights: Weights = Field(default_factory=Weights)
    assumptions: list[str] = Field(default_factory=list)
    status: SpecStatus = "ok"
    clarification_question: str | None = None
    unsupported_reason: str | None = None
    source_text: str = ""
    applied_from_memory: list[str] = Field(default_factory=list)
