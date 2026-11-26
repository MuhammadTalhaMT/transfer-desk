"""Column contracts shared by the data layer, models, solver and backtest."""

CANDIDATE_COLUMNS: list[str] = [
    "player_id",
    "name",
    "sub_position",
    "foot",
    "age",
    "height_cm",
    "club_id",
    "club_name",
    "league_id",
    "mv_eur",
    "mv_slope_6m",
    "mv_slope_12m",
    "mv_slope_24m",
    "days_since_valuation",
    "prev_minutes",
    "prev_starts_share",
    "ga_per90",
    "cards_per90",
    "club_strength",
    "league_strength",
    "price_eur",
    "adaptation_rate",
    "adaptation_n",
    # Passthrough for the non-EU registration cap (backend/data/eu.py); never a model feature.
    "citizenship",
    "is_eu",
    "citizenship_source",
]

SCORE_COLUMNS: list[str] = [
    "growth_q10",
    "growth_q50",
    "growth_q90",
    "ev_eur",
    "downside_eur",
    "p_fit",
    "p_beat_pool",
]

SCORED_COLUMNS: list[str] = CANDIDATE_COLUMNS + SCORE_COLUMNS
