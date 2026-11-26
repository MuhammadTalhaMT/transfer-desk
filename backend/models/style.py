"""Style similarity: cosine between EA FC attribute profiles, standardised within position group per as_of.

A "plays like X" request keeps only candidates whose profile is close to X's. Similarity describes a profile
(EA editors' ratings of crossing, tackling, pace and so on); `reports/style.md` tests whether it predicts
anything about a signing's first season, and it does not show that it does.

Vectors (`style_vectors`):
- Attributes: the `attr_` columns of `backend.data.ea.ea_as_of`, less `attr_goalkeeping_speed` (EA rates it
  for goalkeepers only, so it is missing for 93% of the 1 July 2018 pool). Outfield groups use the 29
  outfield attributes; the goalkeeper group uses those and the 5 goalkeeping ones (a keeper's kicking and
  passing are part of how he plays). An attribute a group does not use is 0 in its vectors.
- Position group: Transfermarkt `sub_position` (the pool's position, a `players` column assumed stable over a
  career) mapped to six groups (`POSITION_GROUPS`). A frame with `position_group` already set keeps it.
- Step 1, column standardisation: each attribute becomes (x - mean) / sd, mean and sd taken over the
  population rows of the same position group and, when the frame has an `as_of` column, the same as_of. So an
  attribute every player in the group rates highly (passing for midfielders) counts no more than any other.
- Step 2, level removal: each player's own mean over his group's attributes is subtracted from his
  standardised values. Without it, a player rated above his group on everything has a vector dominated by
  that constant, and two players of the same overall level look alike whatever their shape. With it, the
  cosine of two vectors is the Pearson correlation of their standardised profiles: same shape scores near 1
  at any overall level (`tests/models/test_style.py`, the A/C example). Quality is left to the value model.
- Missing values: an attribute missing for one player (composure, absent from FIFA 15 and 16 rows) is set to
  his own level after step 2, so it neither helps nor hurts. A player missing more than half his group's
  attributes, unmatched to EA, or with no position group gets no vector (NaN).

Population (`population_frame`): the as-of candidate pool with 900+ minutes in the 365 days before as_of
(`backend.models.cohorts.COHORT_MIN_PREV_MINUTES`, the backtest pool and the Spec default), all positions,
with EA rows as of the same date. The style test and the live tool both standardise against it, so a
threshold chosen on the test means the same thing when serving. Players outside it (the reference, a
candidate under 900 minutes) are standardised with the population's mean and sd but do not move them.

Similarity (`similarity`): cosine against the reference player's vector, indexed by player_id. NaN when
either vector is missing, and between a goalkeeper and an outfield player (their profiles use different
attributes, so the number would mean nothing). Across outfield groups the number is defined but means less:
each profile is relative to its own group, so a full-back compared with a forward reference says "stands out
from full-backs the way he stands out from forwards", not "has his ratings".

As-of: every attribute comes from `ea_as_of`, which reads each player's latest EA row dated strictly before
as_of; positions and minutes come from the as-of pool. Source and licence of the ratings:
`backend.data.citation.EXTERNAL_SOURCES` (EA FC legacy file, jsulz/FIFA23 on Hugging Face, scraped from
sofifa.com; MIT declared on the compilation only, the ratings are EA's).
"""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd

from backend.data.asof import candidate_pool
from backend.data.ea import ATTR_COLUMNS, MATCHED, ea_as_of

# Chosen on TUNE_YEARS (2018, 2019) by the rule in reports/style.md (scripts/style_test.py): the style test
# found no evidence that similarity predicts 900+ minutes, so the threshold is the highest grid value at which
# the median reference keeps at least 10% of his position (17% at 0.3, 9% at 0.4). No later year was read.
STYLE_THRESHOLD = 0.3

POPULATION_MIN_MINUTES = 900  # cohorts.COHORT_MIN_PREV_MINUTES; not imported, so this module needs no model code
GOALKEEPER = "Goalkeeper"
POSITION_GROUPS: dict[str, str] = {
    "Goalkeeper": "goalkeeper",
    "Centre-Back": "centre_back",
    "Left-Back": "full_back",
    "Right-Back": "full_back",
    "Defensive Midfield": "central_midfield",
    "Central Midfield": "central_midfield",
    "Attacking Midfield": "attacking_wide",
    "Left Midfield": "attacking_wide",
    "Right Midfield": "attacking_wide",
    "Left Winger": "attacking_wide",
    "Right Winger": "attacking_wide",
    "Second Striker": "forward",
    "Centre-Forward": "forward",
}
GK_GROUP = POSITION_GROUPS[GOALKEEPER]
STYLE_COLUMNS: list[str] = [c for c in ATTR_COLUMNS if c != "attr_goalkeeping_speed"]
OUTFIELD_COLUMNS: list[str] = [c for c in STYLE_COLUMNS if not c.startswith("attr_goalkeeping_")]
MIN_PRESENT_SHARE = 0.5


def group_columns(group: str) -> list[str]:
    """The attributes a position group's vectors use."""
    return STYLE_COLUMNS if group == GK_GROUP else OUTFIELD_COLUMNS


def _with_group(frame: pd.DataFrame) -> pd.DataFrame:
    df = frame.copy()
    if "position_group" not in df.columns:
        if "sub_position" not in df.columns:
            raise ValueError("style_vectors needs a sub_position or position_group column")
        df["position_group"] = df["sub_position"].map(POSITION_GROUPS)
    return df


def _keys(df: pd.DataFrame) -> list[str]:
    return ["as_of", "position_group"] if "as_of" in df.columns else ["position_group"]


def style_vectors(ea_frame: pd.DataFrame, population: pd.DataFrame | None = None, *,
                  remove_level: bool = True) -> pd.DataFrame:  # fmt: skip
    """player_id, position_group (and as_of when given), and `STYLE_COLUMNS` as standardised, level-removed
    values. Mean and sd come from `population` (default: `ea_frame` itself), per position group and as_of.
    `remove_level=False` skips step 2 (plain within-group z-scores): used only for the robustness row of the
    style test, never by the live filter.

    Rows with no vector (see the module docstring) carry NaN in every style column."""
    missing = [c for c in ["player_id", *STYLE_COLUMNS] if c not in ea_frame.columns]
    if missing:
        raise ValueError(f"style_vectors: frame is missing columns {missing}")
    df = _with_group(ea_frame)
    base = df if population is None else _with_group(population)
    keys = _keys(df)
    if keys != _keys(base):
        raise ValueError("style_vectors: frame and population must both have, or both lack, an as_of column")
    stats = base.groupby(keys, dropna=True)[STYLE_COLUMNS]
    mean = stats.mean()
    sd = stats.std(ddof=0)

    out = df[["player_id", *[k for k in keys if k != "position_group"], "position_group"]].copy()
    values = np.full((len(df), len(STYLE_COLUMNS)), np.nan)
    raw = df[STYLE_COLUMNS].to_numpy(dtype=float)
    key_rows = df[keys].itertuples(index=False, name=None)
    for i, key in enumerate(key_rows):
        group = key[-1]
        k = key if len(keys) > 1 else group
        if not isinstance(group, str) or k not in mean.index:
            continue
        cols = group_columns(group)
        idx = [STYLE_COLUMNS.index(c) for c in cols]
        x = raw[i, idx]
        present = ~np.isnan(x)
        if present.sum() < MIN_PRESENT_SHARE * len(cols):
            continue
        m = mean.loc[k, cols].to_numpy(dtype=float)
        s = sd.loc[k, cols].to_numpy(dtype=float)
        with np.errstate(invalid="ignore", divide="ignore"):
            z = np.where(s > 0, (x - m) / s, 0.0)
        if remove_level:
            z = z - np.nanmean(z)  # step 2: remove the player's own level
        row = np.zeros(len(STYLE_COLUMNS))
        row[idx] = np.where(np.isnan(z), 0.0, z)
        values[i] = row
    out[STYLE_COLUMNS] = values
    return out.reset_index(drop=True)


def similarity(vectors: pd.DataFrame, ref_id: int) -> pd.Series:
    """Cosine similarity of every row of `vectors` (from `style_vectors`) to player `ref_id`, indexed by
    player_id. All NaN when the reference has no vector or is not in the frame. A frame with as_of carries
    one as_of only here: compare within one date."""
    if "as_of" in vectors.columns and vectors["as_of"].nunique() > 1:
        raise ValueError("similarity: vectors span several as_of dates; pass one date's rows")
    ids = vectors["player_id"].astype("int64")
    out = pd.Series(np.nan, index=pd.Index(ids, name="player_id"), name="style_similarity")
    ref_rows = vectors[ids == int(ref_id)]
    if ref_rows.empty:
        return out
    ref = ref_rows.iloc[0]
    r = ref[STYLE_COLUMNS].to_numpy(dtype=float)
    if np.isnan(r).any() or not np.linalg.norm(r) > 0:
        return out
    v = vectors[STYLE_COLUMNS].to_numpy(dtype=float)
    norms = np.linalg.norm(v, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        cos = (v @ r) / (norms * np.linalg.norm(r))
    cos = np.where(norms > 0, cos, np.nan)
    ref_gk = ref["position_group"] == GK_GROUP
    cross = (vectors["position_group"] == GK_GROUP).to_numpy() != ref_gk
    cos = np.where(cross, np.nan, np.clip(cos, -1.0, 1.0))
    out[:] = cos
    return out


# ---------------------------------------------------------------- data access


def player_positions(con: duckdb.DuckDBPyConnection, player_ids: list[int]) -> pd.DataFrame:
    """player_id, sub_position from `players` (the pool's own position source) for the given ids."""
    if not player_ids:
        return pd.DataFrame({"player_id": pd.Series(dtype="int64"), "sub_position": pd.Series(dtype=object)})
    df = con.execute(
        "select player_id, sub_position from players where list_contains($ids, player_id)",
        {"ids": [int(i) for i in player_ids]},
    ).df()
    return df.astype({"player_id": "int64"})


def population_frame(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """The standardisation population on as_of: the all-position as-of pool with 900+ previous minutes, with
    its EA attributes (`ea_as_of`, same date). Rows not matched to EA are dropped."""
    pool = candidate_pool(con, as_of, [], None, POPULATION_MIN_MINUTES)[["player_id", "sub_position"]]
    pool = pool.astype({"player_id": "int64"})
    ea = ea_as_of(con, pool["player_id"].tolist(), as_of)
    df = pool.merge(ea, on="player_id", how="left", validate="one_to_one")
    return df[df["ea_match"] == MATCHED].reset_index(drop=True)


def similarity_to(
    con: duckdb.DuckDBPyConnection, ref_id: int, player_ids: list[int], as_of: date,
    population: pd.DataFrame | None = None,
) -> tuple[pd.Series, pd.DataFrame]:
    """Similarity of each of `player_ids` to `ref_id` on as_of, standardised against `population_frame`.
    `population`: that frame for the same con and as_of, when the caller already built it (it is not rebuilt).

    Returns (similarity indexed by distinct player_id, in the order given, NaN where there is no vector; the
    `ea_as_of` frame of the reference and the candidates, for citations)."""
    ids = list(dict.fromkeys([int(ref_id), *(int(i) for i in player_ids)]))
    pop = population_frame(con, as_of) if population is None else population
    ea = ea_as_of(con, ids, as_of)
    frame = player_positions(con, ids).merge(ea, on="player_id", how="right", validate="one_to_one")
    frame.loc[frame["ea_match"] != MATCHED, STYLE_COLUMNS] = np.nan
    sims = similarity(style_vectors(frame, population=pop), ref_id)
    want = pd.Index(list(dict.fromkeys(int(i) for i in player_ids)), name="player_id")
    return sims[~sims.index.duplicated()].reindex(want), ea
