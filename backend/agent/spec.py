"""Typed problem specification produced by the parse step and consumed by every tool."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, StrictInt, model_serializer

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
            "Most signings who count as non-EU at as_of (a league's non-EU registration cap, e.g. the places a LaLiga "
            "club has left): no recorded citizenship is EU/EEA/Swiss, nor, in LaLiga, a Cotonou (ACP) state's. None "
            "means no cap. Unknown citizenship counts as non-EU. Strict: a bool "
            "is rejected, never read as 0 or 1"
        ),
    )
    exclude_player_ids: list[int] = Field(default_factory=list)
    squad_places_free: StrictInt | None = Field(
        default=None,
        ge=0,
        description=(
            "Registration places the club has free for these signings (LaLiga first team 25, Premier League 25 "
            "with at most 17 non-homegrown); None means the rule is off. When set, a signing that needs a place "
            "beyond these makes the solver choose who leaves (sale or loan). Strict: a bool is rejected"
        ),
    )
    similar_to: StrictInt | None = Field(
        default=None,
        description=(
            "Style reference (Transfermarkt player_id): keep only candidates whose EA FC attribute profile is close "
            "to his (backend/models/style.py). The parse gives a name only (similar_to_name); the validator resolves "
            "it to this id. Strict: a bool is rejected"
        ),
    )
    similar_to_name: str | None = Field(
        default=None,
        description=("The style reference as the request names him ('plays like Jordi Alba' -> 'Jordi Alba'); once the "
                     "validator resolves similar_to, the resolved player's full name"),
    )
    club_id: StrictInt | None = Field(
        default=None,
        description=(
            "The buying club (Transfermarkt club_id). Set from the club profile in memory, never by the parse; "
            "the squad rule reads this club's squad"
        ),
    )

    @model_serializer(mode="wrap")
    def _omit_unset_squad_fields(self, handler):
        """Leave the squad and style fields out of a dump while they are unset, so a Spec without them serialises
        exactly as it did before the fields existed (stored Specs, hashes and the backtest stay unchanged)."""
        out = handler(self)
        for k in ("squad_places_free", "club_id", "similar_to", "similar_to_name"):
            if out.get(k) is None:
                out.pop(k, None)
        return out


class Weights(BaseModel):
    """Objective weights. Stated assumptions, swept for sensitivity by the solver.

    Defaults tuned on the 2018 and 2019 backtest windows by the rule in reports/sweep.md, with fee-model
    prices (the hand-set starting value was lam 1.0, kappa 0.5; under the older flat price the rule chose
    lam 0.5, kappa 0.5). Every run still shows its own 4 x 3 sensitivity grid.
    """

    lam: float = 0.5
    kappa: float = 0.0
    theta: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description=(
            "Beat-probability floor (backend/solver/milp.py, row beat_floor): a signing's chance of staying valued "
            "in a covered league and beating his position median, w = (1 - p_left) * p_beat_pool, must reach theta "
            "times the best w among the selectable candidates at his position. 0 turns the floor off (the solver "
            "as it was before the floor); 1 takes the most likely beater, ties by the objective. Pre-registered "
            "test: docs/superpowers/specs/2026-11-26-beat-floor-design.md"
        ),
    )

    price_left: bool = Field(
        default=False,
        description=(
            "Price the chance of leaving (backend/solver/milp.py, `_coef`): the objective counts a signing's "
            "expected value only for the chance he is still valued in a covered league at the horizon, "
            "c = (1 - p_left) * ev - price + lam * p_fit * price - kappa * downside, so a leaver is worth 0, as the "
            "headline scores him. A missing p_left counts as 0 (the term as without the option). False is the "
            "solver as it was before the option. Departures are unchanged. Pre-registered test: "
            "docs/superpowers/specs/2026-11-26-left-and-calibration-design.md (Change 2)"
        ),
    )

    @model_serializer(mode="wrap")
    def _omit_zero_theta(self, handler):
        """Leave theta and price_left out of a dump while each equals its class default (today 0, the floor off,
        and False), so a Spec without either serialises exactly as it did before the fields existed (stored Specs,
        hashes and the backtest stay unchanged). Compared with the default, not with 0 or False: once a default is
        changed, a value saved explicitly at the old default is still written and reloads as saved."""
        out = handler(self)
        fields = type(self).model_fields
        for k in ("theta", "price_left"):
            if k in out and out[k] == fields[k].default:
                out.pop(k)
        return out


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
