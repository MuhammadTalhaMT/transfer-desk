"""Style vectors and similarity: synthetic profiles for the maths, one real date for the data path."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.data.ea import MATCHED
from backend.models.style import (
    GK_GROUP,
    OUTFIELD_COLUMNS,
    STYLE_COLUMNS,
    STYLE_THRESHOLD,
    population_frame,
    similarity,
    similarity_to,
    style_vectors,
)

PASSING = [c for c in OUTFIELD_COLUMNS if "passing" in c or "vision" in c or "crossing" in c or "curve" in c]
DEFENDING = [c for c in OUTFIELD_COLUMNS if "defending" in c or "interceptions" in c or "aggression" in c
             or "strength" in c]  # fmt: skip


def _frame(rows: dict[int, dict[str, float]], position: str = "Central Midfield") -> pd.DataFrame:
    df = pd.DataFrame([{"player_id": pid, "sub_position": position, **attrs} for pid, attrs in rows.items()])
    for c in STYLE_COLUMNS:
        if c not in df.columns:
            df[c] = 10.0  # goalkeeping attributes of outfield players: not used by their group
    return df


def _population(n: int = 300, seed: int = 0) -> dict[int, dict[str, float]]:
    rng = np.random.default_rng(seed)
    return {1000 + i: {c: float(60 + rng.normal(0, 8)) for c in OUTFIELD_COLUMNS} for i in range(n)}


def _profile(level: float, plus: list[str], minus: list[str]) -> dict[str, float]:
    """A midfielder 60 + level on every attribute, 12 above that on `plus` and 12 below on `minus`."""
    return {c: 60 + level + (12 if c in plus else -12 if c in minus else 0) for c in OUTFIELD_COLUMNS}


def test_player_is_most_similar_to_himself():
    rows = _population(50)
    vec = style_vectors(_frame(rows))
    sims = similarity(vec, 1007)
    assert sims.loc[1007] == pytest.approx(1.0)
    assert sims.idxmax() == 1007
    assert (sims.drop(1007) < 1.0 - 1e-9).all()


def test_column_standardising_stops_a_high_rated_attribute_group_dominating():
    """Every midfielder in the group rates high on passing (about 85) and middling elsewhere (about 60). On raw
    ratings that shared block points every vector the same way, so raw cosine is near 1 for everyone, a passer
    who does not defend (A) and a defender who does not pass (B) alike. Standardised within the group, A and B
    come apart."""
    rng = np.random.default_rng(1)
    rows = {1000 + i: {c: float((85 if c in PASSING else 60) + rng.normal(0, 4)) for c in OUTFIELD_COLUMNS}
            for i in range(300)}  # fmt: skip
    rows[1] = {c: (85 if c in PASSING else 60) + (8 if c in PASSING else -8 if c in DEFENDING else 0) for c in OUTFIELD_COLUMNS}
    rows[2] = {c: (85 if c in PASSING else 60) + (-8 if c in PASSING else 8 if c in DEFENDING else 0) for c in OUTFIELD_COLUMNS}
    df = _frame(rows)
    raw = df.set_index("player_id")[OUTFIELD_COLUMNS]

    def cos(u, v):
        return float(u @ v / (np.linalg.norm(u) * np.linalg.norm(v)))

    raw_sims = [cos(raw.loc[1].to_numpy(), raw.loc[i].to_numpy()) for i in raw.index if i != 1]
    assert min(raw_sims) > 0.95  # raw: everyone looks like A, B included
    assert cos(raw.loc[1].to_numpy(), raw.loc[2].to_numpy()) > 0.95
    sims = similarity(style_vectors(df), 1)
    assert sims[2] < -0.5  # standardised: B is A's opposite
    assert sims.drop([1, 2]).abs().median() < 0.5


def test_standardising_shape_not_level_decides_similarity():
    """A and C share a shape (passers who do not defend) at overall levels 20 points apart; B has A's level
    and the opposite shape. A must be closer to C than to B.

    Plain within-group z-scores fail this: A and B sit above the group on nearly everything, so the constant
    direction dominates their vectors (checked below). Removing each player's own level is what fixes it."""
    rows = _population()
    rows[1] = _profile(+15, PASSING, DEFENDING)  # A
    rows[2] = _profile(+15, DEFENDING, PASSING)  # B: same overall as A, opposite shape
    rows[3] = _profile(-5, PASSING, DEFENDING)  # C: A's shape, 20 points lower overall
    df = _frame(rows)
    overall = df.set_index("player_id")[OUTFIELD_COLUMNS].mean(axis=1)
    assert abs(overall[1] - overall[2]) < 1 and overall[1] - overall[3] == pytest.approx(20)

    sims = similarity(style_vectors(df), 1)
    assert sims[3] > 0.9
    assert sims[3] > sims[2]
    assert sims[2] < 0

    # the same data without level removal ranks B above C: the step the module adds is doing the work
    pop = df[OUTFIELD_COLUMNS]
    z = (pop - pop.mean()) / pop.std(ddof=0)
    a, b, c = (z.iloc[df.index[df["player_id"] == i][0]].to_numpy() for i in (1, 2, 3))

    def cos(u, v):
        return float(u @ v / (np.linalg.norm(u) * np.linalg.norm(v)))

    assert cos(a, b) > cos(a, c)


def test_population_sets_the_scale_and_outsiders_do_not_move_it():
    rows = _population(100)
    pop = _frame(rows)
    outsider = _frame({1: _profile(+30, PASSING, DEFENDING)})
    alone = style_vectors(pd.concat([pop, outsider]), population=pop)
    again = style_vectors(pd.concat([pop, outsider, _frame({2: _profile(-30, DEFENDING, PASSING)})]), population=pop)
    cols = ["player_id", *STYLE_COLUMNS]
    left = alone[cols].set_index("player_id")
    right = again[cols].set_index("player_id").loc[left.index]
    pd.testing.assert_frame_equal(left, right)


def test_missing_rows_and_goalkeepers_give_nan():
    rows = _population(40)
    rows[5] = {c: np.nan for c in OUTFIELD_COLUMNS}
    df = _frame(rows)
    keeper = _frame({9: {c: 50.0 for c in STYLE_COLUMNS}}, position="Goalkeeper")
    keeper2 = _frame({8: {c: 55.0 + i for i, c in enumerate(STYLE_COLUMNS)}}, position="Goalkeeper")
    vec = style_vectors(pd.concat([df, keeper, keeper2], ignore_index=True))
    sims = similarity(vec, 1001)
    assert np.isnan(sims[5])  # no attributes, no vector
    assert np.isnan(sims[9]) and np.isnan(sims[8])  # keeper against an outfield reference
    assert vec.loc[vec["player_id"] == 9, "position_group"].item() == GK_GROUP
    assert similarity(vec, 5).isna().all()  # a reference with no vector compares with nobody
    assert similarity(vec, 424242).isna().all()  # nor does one absent from the frame


def test_one_missing_attribute_is_neutral():
    rows = _population(60)
    full = style_vectors(_frame(rows))
    rows[1003] = {**rows[1003], "attr_mentality_composure": np.nan}
    gap = style_vectors(_frame(rows), population=_frame(_population(60)))
    v = gap.loc[gap["player_id"] == 1003, STYLE_COLUMNS].to_numpy()[0]
    assert not np.isnan(v).any()
    assert v[STYLE_COLUMNS.index("attr_mentality_composure")] == 0.0
    assert similarity(gap, 1003)[1003] == pytest.approx(1.0)
    assert similarity(full, 1003).notna().all()


def test_threshold_is_a_cosine():
    assert -1.0 < STYLE_THRESHOLD < 1.0


# ---------------------------------------------------------------- real data, one date

AS_OF = date(2022, 7, 1)
ALBA = 69751  # Jordi Alba, Left-Back


def test_real_similarity_to_jordi_alba(con):
    pop = population_frame(con, AS_OF)
    assert len(pop) > 3000 and (pop["ea_match"] == MATCHED).all()
    full_backs = pop.loc[pop["sub_position"].isin(["Left-Back", "Right-Back"]), "player_id"].tolist()
    sims, ea = similarity_to(con, ALBA, full_backs + [ALBA], AS_OF)
    assert sims[ALBA] == pytest.approx(1.0)
    assert sims.drop(ALBA).max() < 1.0
    assert sims.notna().mean() > 0.95
    # ratings read before the decision date only
    assert (pd.to_datetime(ea["ea_update_date"]).dropna() < pd.Timestamp(AS_OF)).all()
    # left-backs sit closer to a left-back than right-backs do, on average: a sanity check, not a test of style
    lb = pop.loc[pop["sub_position"] == "Left-Back", "player_id"]
    rb = pop.loc[pop["sub_position"] == "Right-Back", "player_id"]
    assert sims.reindex(lb).drop(ALBA, errors="ignore").mean() > sims.reindex(rb).mean()
