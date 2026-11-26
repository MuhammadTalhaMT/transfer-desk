"""Walk-forward backtest: for each summer window, what the agent would have signed, scored 24 months on.

One window, as_of = 1 July Y, in two phases.

Decide (reads dated strictly before as_of, through `con`):
- `bundle_for(con, as_of)`: models trained by `train_models(con, as_of)` (outcomes before as_of),
  cached in state/models/bundles/.
- the as-of pool: `candidate_pool(con, as_of, [], league, 900)`, scored by the bundle. One pool per
  buying club's league (it drives the adaptation rate and so p_fit); the players are the same in
  every one.
- prices (`price.PRICE_MODEL`): with "fee_model" (the default) a price depends on the buyer: every
  question, club-window, baseline, random draw and evaluation reads the price for that question's
  buying club (to_club_id) from one table, `_buyer_prices` (one fee model prediction for every
  (buyer, pool player at its positions) pair, plus each real signing for his own buyer). With the older
  "flat" ratio every player has one price, as-of market value x the median fee/value ratio before
  as_of, the same in every pool and for the real signing (`proxy_price(con, [player], as_of)`).
- budget_eur = ceil(the real signing's price for his buyer), so the signing is affordable to himself.
- sign_one: `solve` over the pool at the signing's sub_position under that budget, excluding the
  buying club's own players. Default weights `Weights()` (lam 0.5, kappa 0, tuned in sweep.py). `solve` also re-solves on its
  4 x 3 (lam, kappa) grid; each cell's pick is stored as `w<lam>_<kappa>_id` and evaluated as
  `w<lam>_<kappa>_beat` with the agent's own rules, so one run also yields the weight sweep.
- beat floor (sweep.py, part "floor"): each sign_one question is also solved at lam 0.5, kappa 0 with the beat
  floor theta in FLOOR_THETAS (`milp.floor_picks`, the pick `solve` would return at that theta). Stored as
  `w0.5_0_t<theta>_id`, with the ex-ante figures the pre-registered Step 0 reads (`_feasible`: candidates who
  could be the pick, `_age`, `_ask_eur`: price for this buyer, `_w`), and evaluated as `w0.5_0_t<theta>_beat`
  etc. with the agent's own rules (`_strategy_cols`). `ratio_id` is the Step 0b diagnostic, the argmax of
  growth_q50 - ln(price / mv) over the affordable pool (ties to the lower player_id), evaluated as `ratio_*`.
  `agent_age` and `agent_w` are the agent pick's, for the comparison; `agent_feasible` is the comparator's
  feasible-set size, `floor_picks` at theta 0 (the same definition as the floor cells' `_feasible`).
- pricing the chance of leaving (sweep.py, part "left"; docs/superpowers/specs/2026-11-26-left-and-calibration-
  design.md, Change 2): each sign_one question is also solved at lam 0.5, kappa 0, theta 0 with
  `Weights.price_left` on (`floor_picks` at theta 0, the pick `solve` would return for that Spec), same pool and
  prices. Stored as `LEFT_KEY` + `_id`, with the ex-ante figures its Step 0 reads (`_age`, `_ask_eur`: price for
  this buyer, `_p_left`), and evaluated as `LEFT_KEY` + `_beat` etc. with the agent's own rules. `agent_p_left` is
  the comparator's. Decided in the tune windows only (`LEFT_CELL_YEARS`), so no holdout checkpoint holds the
  candidate's outcomes before the decision. Every Weights the backtest builds for a fixed cell (this one, the floor
  cells, the squad hindsight) names price_left, so adopting the option moves only the agent's `Weights()`.
- squad_fill: each club with 2 or more priced fee-paid signings (1 July to 31 August) in the window,
  whatever the sign_one question set; slots are their positions,
  budget is ceil(sum of their proxied prices).
- baselines over the same affordable pool (see baselines.py).

Evaluate (reads on or after as_of, through `future_con`):
- the question itself (`real_signings`: summer movers into covered clubs by default, or the old
  fee-paid signings, 1 July to 31 August; see windows.py);
- 24-month value: the cohort definition (`cohorts._growth`): latest valuation in [as_of + 640,
  as_of + 820] days; none means the player left the covered leagues (left), its own outcome;
- league minutes in season Y.

Metrics (per strategy, over questions where the agent's affordable pool is non-empty):
- growth: exp(median over valued picks of (ln(mv_24m / mv_as_of) - season median)) - 1, where the
  season median is over every valued player in the window's pool. Fractional.
- beat_rate: share of valued picks with `beat_label` = 1 (24-month log growth above the median of
  the same sub_position in the window's pool, valued players only). Left picks are excluded and
  reported as left_share.
- hit_rate: share of questions, both picks valued, where the pick's growth beats the actual signing's.
- minutes_share: mean of (domestic league minutes in season Y) / (90 x league games of the club he
  played most league minutes for). 0 when he played no covered league minutes.
- regret: median over questions of (hindsight best value created - pick's value created) / budget,
  value created = mv_24m - price_eur, hindsight best over the valued affordable pool. NaN when the
  pick left.
- left_share: share of picks with no valuation in the 24-month window (left the covered leagues).
- coverage: share of valued picks with ln growth inside [growth_q10, growth_q90].
"""

from __future__ import annotations

import hashlib
import itertools
import math
import os
import time
import warnings
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import joblib
import numpy as np
import pandas as pd

from backend.agent.spec import Constraints, PositionSlot, Spec, Weights
from backend.backtest import baselines as bl
from backend.backtest.windows import (DEFAULT_YEARS, HEADLINE_YEARS, TUNE_YEARS, QuestionSource, club_league_map,
                                      question_tags, real_signings, window_as_of)
from backend.config import settings
from backend.data.asof import candidate_pool
from backend.data.schema import CANDIDATE_COLUMNS
from backend.data import price as price_model
from backend.data.asof import mv_as_of
from backend.data.price import proxy_price
from backend.models.beat import beat_label
from backend.models.cohorts import GROWTH_HORIZON_DAYS, _growth, build_cohort, data_version
from backend.models.fit import reliability as ece_reliability
from backend.models.score import ModelBundle, train_models, training_cohorts
from backend.solver.milp import KAPPA_GRID, LAM_GRID, beat_w, floor_picks, solve

POOL_MIN_MINUTES = 900  # the Spec default and the training cohort's pool definition
N_BINS = 5
WEIGHT_CELLS: list[tuple[float, float]] = [(float(a), float(b)) for a, b in itertools.product(LAM_GRID, KAPPA_GRID)]


FLOOR_THETAS: tuple[float, ...] = (0.80, 0.90, 0.95, 1.00)  # docs/superpowers/specs/2026-11-26-beat-floor-design.md
FLOOR_WEIGHTS: tuple[float, float] = (0.5, 0.0)  # lam, kappa of the floor cells: the comparator's
# docs/superpowers/specs/2026-11-26-left-and-calibration-design.md (Change 2): the comparator's lam and kappa, theta 0,
# price_left on. Column prefix of the cell, e.g. w0.5_0_pleft_id. Not "_left": w0.5_0_left is already the weights
# grid cell's leaver column.
LEFT_WEIGHTS: tuple[float, float] = FLOOR_WEIGHTS
LEFT_KEY = f"w{LEFT_WEIGHTS[0]:g}_{LEFT_WEIGHTS[1]:g}_pleft"  # cell_key(*LEFT_WEIGHTS) + "_pleft"
LEFT_CELL_YEARS: tuple[int, int] = TUNE_YEARS  # first and last window year the cell is decided in (the tune windows)


def cell_key(lam: float, kappa: float) -> str:
    """Column prefix of one (lam, kappa) cell of the solver's sensitivity grid, e.g. w1_0.5."""
    return f"w{float(lam):g}_{float(kappa):g}"


def floor_key(theta: float) -> str:
    """Column prefix of one beat-floor cell (lam 0.5, kappa 0, floor theta), e.g. w0.5_0_t0.9."""
    return f"{cell_key(*FLOOR_WEIGHTS)}_t{float(theta):g}"


def ratio_pick(aff: pd.DataFrame) -> int | None:
    """Step 0b diagnostic: argmax of growth_q50 - ln(price / mv) over the affordable pool, ties to the lower
    player_id. Rows without a positive price and value are skipped. Never used to choose anything."""
    price, mv = aff["price_eur"].astype(float), aff["mv_eur"].astype(float)
    ok = (price > 0) & (mv > 0) & aff["growth_q50"].notna()
    if not ok.any():
        return None
    r = aff.loc[ok, "growth_q50"].astype(float) - np.log(price[ok] / mv[ok])
    best = r.max()
    return int(aff.loc[r.index[np.isclose(r, best, rtol=0, atol=1e-12)], "player_id"].min())


# ---------------------------------------------------------------- results


@dataclass
class WindowResult:
    as_of: date
    data_version: str
    cases: pd.DataFrame  # sign_one, one row per question
    squads: pd.DataFrame  # squad_fill, one row per club-window
    metrics: dict  # strategy -> sign_one metrics
    squad_metrics: dict  # strategy -> squad_fill metrics
    calibration: dict  # name -> reliability rows
    coverage: dict
    counts: dict
    bundle_info: dict
    random: dict  # metric -> (cases x draws) float32 matrix, rows aligned with cases
    ece_data: dict  # name -> DataFrame(p, y): pool beat, pool fit, agent picks beat, for ECE by year group
    squad_random: dict
    season_median_log_growth: float
    random_seed: int = bl.RANDOM_SEED
    seconds: float = 0.0
    # per (lam, kappa) cell of the solver grid: {lam, kappa, beats, n, left, picks}, summed over optimal questions
    weight_grid: list = field(default_factory=list)
    # `price.PRICE_MODEL` when the window was decided; the report states the basis from it
    price_model: str = "flat"


@dataclass
class BacktestReport:
    windows: list[WindowResult]
    data_version: str
    seconds: float
    headline_years: tuple[int, int] = HEADLINE_YEARS
    generated: str = field(default_factory=lambda: date.today().isoformat())
    # the same windows on the old fee-paid question set, for the report's secondary table (empty when not run)
    fee_paid: list[WindowResult] = field(default_factory=list)

    def window_years(self) -> list[int]:
        return [w.as_of.year for w in self.windows]

    def headline(self) -> list[WindowResult]:
        a, b = self.headline_years
        return [w for w in self.windows if a <= w.as_of.year <= b]


# ---------------------------------------------------------------- models


def _source_hash() -> str:
    h = hashlib.sha256()
    root = settings.root / "backend"
    for p in sorted((root / "data").glob("*.py")) + sorted((root / "models").glob("*.py")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    # the manifest's content pins (snapshot and external files): a re-pin must not reuse old bundles
    from backend.data.fetch import pins_digest

    h.update(pins_digest(settings.data_dir / "manifest.json").encode())
    return h.hexdigest()[:12]


def bundle_path(con: duckdb.DuckDBPyConnection, as_of: date, horizon_days: int = GROWTH_HORIZON_DAYS) -> Path:
    """The default horizon keeps the historical file name; any other horizon adds `__h<days>`."""
    suffix = "" if horizon_days == GROWTH_HORIZON_DAYS else f"__h{int(horizon_days)}"
    return settings.state_dir / "models" / "bundles" / f"{data_version(con)}-{_source_hash()}" / f"{as_of.isoformat()}{suffix}.joblib"


def bundle_for(con: duckdb.DuckDBPyConnection, as_of: date, horizon_days: int = GROWTH_HORIZON_DAYS) -> ModelBundle:
    """The window's model bundle, trained once per (data_version, model source, as_of, horizon) and cached."""
    path = bundle_path(con, as_of, horizon_days)
    if path.exists():
        b = ModelBundle.load(path)
        if b.test_as_of == as_of:
            return b
    b = train_models(con, as_of, cache=True, horizon_days=horizon_days)
    # pid in the temp name: parallel sweep processes may train the same bundle at once
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    b.save(tmp)
    tmp.replace(path)
    return b


def _score(bundle: ModelBundle, pool: pd.DataFrame, as_of: date, dv: str) -> pd.DataFrame:
    """Score a pool built on snapshot `dv`; data_version is set as a column so it survives filters and merges."""
    s = bundle.score(pool, as_of, data_version=dv)
    s["data_version"] = s.attrs["data_version"]
    s["player_id"] = s["player_id"].astype("int64")
    return s


# ---------------------------------------------------------------- decide


@dataclass
class Decisions:
    as_of: date
    data_version: str
    # base scored pool (league_hint None), all positions. Under the fee model its price_eur is the
    # no-buyer price: every decision and metric reprices per question from `buyer_prices`
    scored: pd.DataFrame
    cases: pd.DataFrame
    squads: pd.DataFrame
    random_ids: np.ndarray  # (cases x draws), -1 where the question has no affordable pool
    squad_random_ids: list  # per club-window: (slots x draws)
    counts: dict
    bundle_info: dict
    bundle: ModelBundle | None = None
    # agent (and weight-cell) picks outside `scored`, possible only when the agent's pool uses another
    # min_prev_minutes: player_id, sub_position, mv_eur, price_eur, so evaluation can value them
    extra_pool: pd.DataFrame | None = None
    # fee model only (None under the flat ratio): price per (buyer_club_id, player_id) for every
    # buying club of the window, see `_buyer_prices`
    buyer_prices: pd.Series | None = None
    price_model: str = "flat"  # `price.PRICE_MODEL` at decide time


def _league(v) -> str | None:
    return None if v is None or (not isinstance(v, str) and pd.isna(v)) else str(v)


def _spec(
    problem: str,
    as_of: date,
    budget: int,
    slots: dict[str, int],
    league: str | None,
    exclude: list[int],
    min_prev_minutes: int = POOL_MIN_MINUTES,
) -> Spec:
    return Spec(
        problem_type=problem,
        as_of=as_of,
        constraints=Constraints(
            budget_eur=int(budget),
            slots=[PositionSlot(position=p, count=n) for p, n in slots.items()],
            target_league=league,
            min_prev_minutes=int(min_prev_minutes),
            exclude_player_ids=sorted(int(i) for i in exclude),
        ),
        weights=Weights(),
        source_text="backtest",
    )


# ---------------------------------------------------------------- per-buyer prices (fee model)


def _buyer_prices(con: duckdb.DuckDBPyConnection, as_of: date, sig: pd.DataFrame, pools: list[pd.DataFrame]) -> pd.Series | None:
    """Per-question pricing when `price.PRICE_MODEL` is "fee_model"; None (flat ratio, nothing changes) otherwise.

    Rewrites sig's actual_price_eur / fee_value_ratio in place to the real signing's price for his own
    buyer (to_club_id), and returns the price of every pool player at the positions each buying club
    asks for (its questions' and club-window's slots), for that club, indexed (buyer_club_id,
    player_id). The real signings are added for their own buyer. One fee model prediction covers
    every pair.
    """
    if price_model.PRICE_MODEL != "fee_model":
        return None
    priced = sig["actual_mv_eur"].astype(float) > 0
    rows = sig[priced]
    mv = mv_as_of(con, rows["player_id"].astype(int).unique().tolist(), as_of).set_index("player_id")
    own = mv.loc[rows["player_id"].astype(int)].reset_index()
    ratio = price_model.model_ratio(con, own, as_of, rows["to_club_id"].astype(float).to_numpy())
    sig.loc[priced, "fee_value_ratio"] = ratio
    sig.loc[priced, "actual_price_eur"] = price_model.price_eur(rows["actual_mv_eur"].astype(float).to_numpy(), ratio)

    players = pd.concat(pools).drop_duplicates("player_id")
    by_pos = {pos: g for pos, g in players.groupby("sub_position")}
    want = rows.groupby("to_club_id")["sub_position"].unique()
    parts = []
    for cid, positions in want.items():
        found = [by_pos[p] for p in positions if p in by_pos]
        if found:  # a club whose positions have no pool player falls through to empty_pool, as under flat
            parts.append(pd.concat(found).assign(buyer_club_id=int(cid)))
    pairs = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["buyer_club_id", "player_id", "mv_eur"])
    pairs["price_eur"] = price_model.price_eur(
        pairs["mv_eur"].astype(float).to_numpy(),
        price_model.model_ratio(con, pairs, as_of, pairs["buyer_club_id"].astype(float).to_numpy()),
    ) if len(pairs) else np.array([], dtype=float)
    own = pd.DataFrame({"buyer_club_id": rows["to_club_id"].astype(int), "player_id": rows["player_id"].astype(int),
                        "price_eur": sig.loc[priced, "actual_price_eur"].astype(float)})
    # own first: a real signing who is also in his buyer's pool keeps the price his budget came from
    table = pd.concat([own, pairs[["buyer_club_id", "player_id", "price_eur"]]], ignore_index=True)
    table = table.drop_duplicates(["buyer_club_id", "player_id"])
    return table.set_index(["buyer_club_id", "player_id"])["price_eur"].sort_index()


def _lookup(prices: pd.Series, buyers, ids) -> np.ndarray:
    """Price per (buyer, player) pair; NaN where the pair is not priced (or the id is missing)."""
    b = np.asarray(buyers, dtype=float).ravel()
    i = np.asarray(ids, dtype=float).ravel()
    ok = ~np.isnan(b) & ~np.isnan(i)
    out = np.full(len(i), np.nan)
    if ok.any():
        key = pd.MultiIndex.from_arrays([b[ok].astype("int64"), i[ok].astype("int64")])
        out[ok] = prices.reindex(key).to_numpy(dtype=float)
    return out


def _priced(frame: pd.DataFrame, prices: pd.Series | None, club_id, positions=None) -> pd.DataFrame:
    """`frame` priced for buyer `club_id`, unchanged under the flat ratio.

    With the fee model, rows are first narrowed to `positions` (the buyer's slots; the table prices
    only those), and every remaining row must be priced.
    """
    if prices is None:
        return frame
    if positions is not None:
        frame = frame[frame["sub_position"].isin(list(positions))]
    p = _lookup(prices, np.full(len(frame), float(club_id)), frame["player_id"].to_numpy())
    if np.isnan(p).any():
        raise ValueError(f"{int(np.isnan(p).sum())} players have no price for buyer {club_id}")
    return frame.assign(price_eur=p)


def _out_for(out: pd.DataFrame, prices: pd.Series | None, club_id) -> pd.DataFrame:
    """The outcome table with price and value created for buyer `club_id` (unchanged under the flat ratio).

    Players not priced for that buyer (other clubs' real signings) get NaN, so they cannot be mixed in.
    """
    if prices is None:
        return out
    p = _lookup(prices, np.full(len(out), float(club_id)), out.index.to_numpy())
    return out.assign(price_eur=p, value_created=out["mv_24m"].astype(float).to_numpy() - p)


def decide_window(
    con: duckdb.DuckDBPyConnection,
    as_of: date,
    signings: pd.DataFrame,
    *,
    limit: int | None = None,
    squad_limit: int | None = None,
    agent_min_minutes: int = POOL_MIN_MINUTES,
    horizon_days: int = GROWTH_HORIZON_DAYS,
    squad_signings: pd.DataFrame | None = None,
) -> Decisions:
    """Agent and baseline picks for every question in the window. Reads only rows dated before as_of.

    Sweep parameters (defaults reproduce the backtest):
    - `agent_min_minutes`: the min_prev_minutes of the pool the agent solves over. The questions,
      baselines, random draws and the beat benchmark stay on the 900-minute pool (`scored`), so a
      variant changes only what the agent may pick.
    - `horizon_days`: the outcome horizon the bundle is trained on (`bundle_for`).
    `squad_signings` poses the squad_fill questions (default `signings`); run_window passes the fee-paid set.
    """
    bundle = bundle_for(con, as_of, horizon_days)
    dv = data_version(con)
    base_pool = candidate_pool(con, as_of, [], None, POOL_MIN_MINUTES)
    scored = _score(bundle, base_pool, as_of, dv)
    # age_curve baseline: median growth by position group and age over the training cohorts (outcomes before as_of)
    curve = bl.age_curve_table(pd.concat(training_cohorts(con, as_of, horizon_days=horizon_days)), as_of)
    scored = bl.with_age_curve(scored, curve)
    league_of = club_league_map(candidate_pool(con, as_of, [], None, 0))
    variant_pool = int(agent_min_minutes) != POOL_MIN_MINUTES
    by_league: dict[str | None, pd.DataFrame] = {} if variant_pool else {None: scored}

    def scored_for(league: str | None) -> pd.DataFrame:
        if league not in by_league:
            by_league[league] = _score(bundle, candidate_pool(con, as_of, [], league, int(agent_min_minutes)), as_of, dv)
        return by_league[league]

    agent_base = scored_for(None)
    # a club's own players are excluded from every pool; with a variant pool its roster may hold
    # players outside the 900-minute pool, so rosters come from both
    club_players: dict[int, set[int]] = {}
    for frame in (scored, agent_base) if variant_pool else (scored,):
        for cid, pid in zip(frame["club_id"], frame["player_id"]):
            if pd.notna(cid):
                club_players.setdefault(int(cid), set()).add(int(pid))
    in_scored = set(scored["player_id"].astype(int))
    extra_rows: dict[int, dict] = {}

    n_sign = len(signings)
    if squad_signings is not None:  # priced in the same pass, split off after it
        signings = pd.concat([signings.assign(_squad=False), squad_signings.assign(_squad=True)], ignore_index=True)
    sig = signings.copy()
    n_questions = len(sig)
    prices = proxy_price(con, sig["player_id"].astype(int).unique().tolist(), as_of)
    prices = prices[["player_id", "mv_eur", "price_eur", "ratio", "valuation_date"]].rename(
        columns={"mv_eur": "actual_mv_eur", "price_eur": "actual_price_eur", "ratio": "fee_value_ratio",
                 "valuation_date": "actual_valuation_date"}
    )
    sig = sig.merge(prices, on="player_id", how="left")
    buyer_prices = _buyer_prices(con, as_of, sig, [scored] if not variant_pool else [scored, agent_base])
    priced = sig["actual_mv_eur"].astype(float) > 0
    sig = sig[priced].reset_index(drop=True)
    sig["budget_eur"] = sig["actual_price_eur"].map(lambda p: int(math.ceil(p)))
    sig["buyer_league"] = sig["to_club_id"].map(lambda c: league_of.get(int(c)))
    sig["actual_in_pool"] = sig["player_id"].isin(set(scored["player_id"]))
    all_sig = sig
    n_questions, squad_sig = n_sign, all_sig
    if squad_signings is not None:
        squad_sig = all_sig[all_sig["_squad"]].reset_index(drop=True)
        sig = all_sig = all_sig[~all_sig["_squad"]].reset_index(drop=True)
    if limit is not None:
        sig = sig.head(limit).reset_index(drop=True)

    by_id = scored.set_index("player_id")
    rng = np.random.default_rng(bl.RANDOM_SEED)
    rows, rand = [], []
    for i, s in sig.iterrows():
        pos, budget, league = s["sub_position"], int(s["budget_eur"]), _league(s["buyer_league"])
        exclude = club_players.get(int(s["to_club_id"]), set())
        aff = bl.affordable(_priced(scored, buyer_prices, s["to_club_id"], [pos]), pos, budget, exclude)
        row = {
            "case_id": i,
            "as_of": as_of.isoformat(),
            "player_id": int(s["player_id"]),
            "name": s["name"],
            "sub_position": pos,
            "transfer_date": s["transfer_date"].date().isoformat(),
            "to_club_id": int(s["to_club_id"]),
            "to_club_name": s["to_club_name"],
            "buyer_league": league,
            "actual_in_pool": bool(s["actual_in_pool"]),
            "actual_mv_eur": float(s["actual_mv_eur"]),
            "actual_price_eur": float(s["actual_price_eur"]),
            # the pool needs a valuation within 365 days of as_of; proxy_price has no such limit
            "actual_valuation_age_days": int((pd.Timestamp(as_of) - pd.Timestamp(s["actual_valuation_date"])).days),
            "fee_value_ratio": float(s["fee_value_ratio"]),
            "budget_eur": budget,
            "fee_check": float(s["fee_eur"]),
            "n_affordable": int(len(aff)),
            "data_version": dv,
            # already at the buyer at as_of (a move dated in June): out of every strategy's pool here
            "actual_is_buyers_own": int(s["player_id"]) in exclude,
        } | question_tags(s)
        if s["actual_in_pool"]:
            a = by_id.loc[int(s["player_id"])]
            row |= {"actual_p_beat": float(a["p_beat_pool"]), "actual_q10": float(a["growth_q10"]), "actual_q90": float(a["growth_q90"])}
        if aff.empty:
            row["status"] = "empty_pool"
        else:
            spec = _spec("sign_one", as_of, budget, {pos: 1}, league, list(exclude), agent_min_minutes)
            pool = scored_for(league)
            pos_pool = _priced(pool[pool["sub_position"] == pos], buyer_prices, s["to_club_id"])
            sol = solve(spec, pos_pool)
            row["status"] = sol.status
            if sol.status == "optimal":
                for cell in sol.sensitivity:
                    ids = cell.get("pick_ids") or []
                    row[f"{cell_key(cell['lam'], cell['kappa'])}_id"] = int(ids[0]) if ids else np.nan
                # beat floor cells (ex ante: ids, feasible-set size, age, price, w), the same pool and prices
                # price_left pinned False: the floor test's cells are defined without it, whatever the default
                fw = Weights(lam=FLOOR_WEIGHTS[0], kappa=FLOOR_WEIGHTS[1], price_left=False)
                fspec = spec.model_copy(update={"weights": fw})
                fp = floor_picks(fspec, pos_pool, (0.0, *FLOOR_THETAS))  # theta 0: the comparator's feasible set
                info = pos_pool.set_index("player_id")
                w_of = dict(zip(pos_pool["player_id"].astype(int), beat_w(pos_pool)))
                cell_ids = set()
                for th in FLOOR_THETAS:
                    k, f = floor_key(th), fp[float(th)]
                    pid = f["id"]
                    row[f"{k}_id"] = int(pid) if pid is not None else np.nan
                    row[f"{k}_feasible"] = int(f["n_feasible"])
                    row[f"{k}_age"] = float(info.at[pid, "age"]) if pid is not None else np.nan
                    row[f"{k}_ask_eur"] = float(info.at[pid, "price_eur"]) if pid is not None else np.nan
                    row[f"{k}_w"] = float(w_of[int(pid)]) if pid is not None else np.nan
                    if pid is not None:
                        cell_ids.add(int(pid))
                row["floor_W"] = float(fp[float(FLOOR_THETAS[0])]["W"])
                row["agent_feasible"] = int(fp[0.0]["n_feasible"])
                # pricing the chance of leaving (ex ante: id, age, price, p_left), the same pool and prices; tune
                # windows only, so no holdout checkpoint holds the candidate's outcomes before the decision
                if LEFT_CELL_YEARS[0] <= as_of.year <= LEFT_CELL_YEARS[1]:
                    lw = Weights(lam=LEFT_WEIGHTS[0], kappa=LEFT_WEIGHTS[1], price_left=True)
                    lid = floor_picks(spec.model_copy(update={"weights": lw}), pos_pool, (0.0,))[0.0]["id"]
                    pl_of = dict(zip(pos_pool["player_id"].astype(int), pos_pool["p_left"].astype(float)))
                    row[f"{LEFT_KEY}_id"] = int(lid) if lid is not None else np.nan
                    row[f"{LEFT_KEY}_age"] = float(info.at[lid, "age"]) if lid is not None else np.nan
                    row[f"{LEFT_KEY}_ask_eur"] = float(info.at[lid, "price_eur"]) if lid is not None else np.nan
                    row[f"{LEFT_KEY}_p_left"] = float(pl_of[int(lid)]) if lid is not None else np.nan  # raw: NaN kept
                    if lid is not None:
                        cell_ids.add(int(lid))
                aid = int(sol.picks[0].player_id)
                row["agent_age"] = float(info.at[aid, "age"])
                row["agent_w"] = float(w_of[aid])
                if variant_pool:
                    picked = {int(sol.picks[0].player_id)} | {int(c["pick_ids"][0]) for c in sol.sensitivity if c.get("pick_ids")} | cell_ids
                    for r in pos_pool[pos_pool["player_id"].isin(picked - in_scored)].itertuples():
                        extra_rows[int(r.player_id)] = {"player_id": int(r.player_id), "sub_position": r.sub_position,
                                                        "mv0": float(r.mv_eur), "price_eur": float(r.price_eur)}
                p = sol.picks[0]
                row |= {
                    "agent_id": p.player_id,
                    "agent_name": p.name,
                    "agent_price_eur": p.price_eur,
                    "agent_ev_eur": p.ev_eur,
                    "agent_p_fit": p.p_fit,
                    "agent_p_beat": p.p_beat_pool,
                    "agent_q10": p.growth_q10,
                    "agent_q50": p.growth_q50,
                    "agent_q90": p.growth_q90,
                    "agent_citation_dv": p.citations[0].data_version if p.citations else "unknown",
                }
                # from the pool the agent solved over (a variant pool's pick may be outside `scored`)
                row["agent_p_left"] = float(pos_pool.loc[pos_pool["player_id"] == p.player_id, "p_left"].iloc[0])
            for rule in bl.DETERMINISTIC:
                row[f"{rule}_id"] = bl.pick(aff, rule)
            rp = ratio_pick(aff)
            row["ratio_id"] = rp if rp is not None else np.nan
            row["ratio_age"] = float(aff.set_index("player_id").at[rp, "age"]) if rp is not None else np.nan
        rows.append(row)
        rand.append(bl.random_ids(aff["player_id"].to_numpy(), rng))
    cases = bl.attach_age_curve(pd.DataFrame(rows), scored)
    random_ids = np.vstack(rand) if rand else np.zeros((0, bl.RANDOM_DRAWS), dtype=np.int64)

    # squad_fill: clubs with 2+ priced signings in the window (`squad_sig`)
    squads, squad_rand = [], []
    srng = np.random.default_rng(bl.RANDOM_SEED)
    groups = [(cid, g) for cid, g in squad_sig.groupby("to_club_id", sort=True) if len(g) >= 2]
    if squad_limit is not None:
        groups = groups[:squad_limit]
    for cid, g in groups:
        g = g.sort_values(["transfer_date", "player_id"])
        slots = dict(Counter(g["sub_position"]))
        budget = int(math.ceil(g["actual_price_eur"].sum()))
        league = _league(g["buyer_league"].iloc[0])
        exclude = club_players.get(int(cid), set())
        pool = scored_for(league)
        pool = _priced(pool[pool["sub_position"].isin(slots)], buyer_prices, cid)
        sq_scored = _priced(scored, buyer_prices, cid, slots)
        spec = _spec("squad_fill", as_of, budget, slots, league, list(exclude))
        sol = solve(spec, pool)
        row = {
            "as_of": as_of.isoformat(),
            "to_club_id": int(cid),
            "to_club_name": g["to_club_name"].iloc[0],
            "buyer_league": league,
            "slots": ";".join(f"{p}x{n}" for p, n in slots.items()),
            "n_slots": int(len(g)),
            "budget_eur": budget,
            "fee_check": float(g["fee_eur"].sum()),
            "status": sol.status,
            "actual_ids": [int(x) for x in g["player_id"]],
            "actual_mv_eur": [float(x) for x in g["actual_mv_eur"]],
            "actual_price_eur": [float(x) for x in g["actual_price_eur"]],
            "agent_ids": [p.player_id for p in sol.picks],
            "slot_positions": list(g["sub_position"]),
            "slot_budgets": [int(math.ceil(x)) for x in g["actual_price_eur"]],
            "data_version": dv,
        }
        # baselines share the agent's total budget across slots (no per-slot cap), no player twice
        for rule in bl.DETERMINISTIC:
            row[f"{rule}_ids"] = bl.fill_shared(sq_scored, row["slot_positions"], budget, exclude, rule)
        squad_rand.append(bl.random_fill_shared(sq_scored, row["slot_positions"], budget, exclude, srng))
        squads.append(row)

    counts = {
        "questions": int(n_questions),
        "priced": int(len(all_sig)),
        "unpriced": int(n_questions - len(all_sig)),
        "evaluated": int(len(cases)),
        "buyer_in_covered_league": int(all_sig["buyer_league"].notna().sum()),
        "actual_in_pool": int(all_sig["actual_in_pool"].sum()),
        "club_windows": int(len(squads)),
        "pool_size": int(len(scored)),
        "agent_min_minutes": int(agent_min_minutes),
        "agent_pool_size": int(len(agent_base)),
        "horizon_days": int(horizon_days),
        "age_curve_basis": bl.age_curve_basis_counts(scored),
        "age_curve": bl.age_curve_summary(curve),
    }
    info = {
        "test_as_of": bundle.test_as_of.isoformat(),
        "train_as_ofs": [d.isoformat() for d in bundle.train_as_ofs],
        "calibration_as_of": bundle.calibration_as_of.isoformat(),
        "outcome_max_date": bundle.outcome_max_date.isoformat(),
        "coverage_80_calibration": float(bundle.coverage_80),
        "calibration_left_share": float(bundle.diagnostics.get("calibration_left_share", float("nan"))),
        "train_rows": int(bundle.cohort_sizes.get("train_rows", 0)),
        "train_growth_rows": int(bundle.cohort_sizes.get("train_growth_rows", 0)),
        "calibration_rows": int(bundle.cohort_sizes.get("calibration_rows", 0)),
        "calibration_growth_rows": int(bundle.cohort_sizes.get("calibration_growth_rows", 0)),
        "calibration_beat_rows": int(bundle.cohort_sizes.get("calibration_beat_rows", 0)),
        "data_version": bundle.data_version,
    }
    return Decisions(
        as_of=as_of,
        data_version=dv,
        scored=scored,
        cases=cases,
        squads=pd.DataFrame(squads),
        random_ids=random_ids,
        squad_random_ids=squad_rand,
        counts=counts,
        bundle_info=info,
        bundle=bundle,
        extra_pool=pd.DataFrame(list(extra_rows.values()), columns=["player_id", "sub_position", "mv0", "price_eur"]),
        buyer_prices=buyer_prices,
        price_model=price_model.PRICE_MODEL,
    )


# ---------------------------------------------------------------- evaluate


def _minutes_share(con: duckdb.DuckDBPyConnection, ids: list[int], as_of: date) -> pd.Series:
    """Domestic league minutes in season Y over 90 x league games of his main club (see module doc)."""
    cur = con.cursor()
    try:
        df = cur.execute(
            """
            with a as (
                select a.player_id, a.player_club_id as club_id, g.competition_id, a.minutes_played as m
                from appearances a join games g on g.game_id = a.game_id
                where g.competition_type = 'domestic_league' and g.season = $season
                  and a.date >= $as_of and list_contains($ids, a.player_id)
            ),
            pm as (select player_id, club_id, competition_id, sum(m) as m from a group by all),
            main as (
                select * from pm
                qualify row_number() over (partition by player_id order by m desc, club_id) = 1
            ),
            tot as (select player_id, sum(m) as mins from pm group by player_id),
            cg as (
                select club_id, competition_id, count(*) as n from (
                    select home_club_id as club_id, competition_id from games
                    where competition_type = 'domestic_league' and season = $season
                    union all
                    select away_club_id, competition_id from games
                    where competition_type = 'domestic_league' and season = $season
                ) group by all
            )
            select tot.player_id, tot.mins, cg.n
            from tot join main using (player_id)
            left join cg on cg.club_id = main.club_id and cg.competition_id = main.competition_id
            """,
            {"season": as_of.year, "as_of": as_of, "ids": [int(i) for i in ids]},
        ).df()
    finally:
        cur.close()
    share = (df["mins"].astype(float) / (90.0 * df["n"].astype(float))).clip(upper=1.0)
    out = pd.Series(0.0, index=pd.Index([int(i) for i in ids], name="player_id"))
    out.loc[df["player_id"].astype(int).to_numpy()] = share.fillna(0.0).to_numpy()
    return out


def outcome_table(
    future_con: duckdb.DuckDBPyConnection,
    as_of: date,
    scored: pd.DataFrame,
    extra: pd.DataFrame,
    horizon_days: int = GROWTH_HORIZON_DAYS,
) -> tuple[pd.DataFrame, float]:
    """Per player: mv0, price, 24-month value, log growth, left, beat, minutes share.

    Under the fee model price_eur and value_created here are the no-buyer price (pool players) or the
    real signing's own-buyer price; `evaluate_window` reprices every metric per question
    (`_out_for`, `_strategy_cols`), so read these two columns only under the flat ratio.

    `extra`: players outside the pool (real signings) with player_id, sub_position, mv0, price_eur.
    Returns the table (indexed by player_id) and the season median log growth over the pool.
    `horizon_days` moves the value window (default 24 months); the columns keep their names.
    """
    base = scored[["player_id", "sub_position", "mv_eur", "price_eur"]].rename(columns={"mv_eur": "mv0"})
    base["in_pool"] = True
    extra = extra[~extra["player_id"].isin(base["player_id"])].drop_duplicates("player_id")
    extra = extra.assign(in_pool=False)[["player_id", "sub_position", "mv0", "price_eur", "in_pool"]]
    t = pd.concat([base, extra], ignore_index=True)
    t["player_id"] = t["player_id"].astype("int64")
    g = _growth(future_con, t[["player_id"]], as_of, None, horizon_days)
    t = t.merge(g[["player_id", "mv_24m", "y_left"]], on="player_id", how="left", validate="one_to_one")
    t["log_growth"] = np.log(t["mv_24m"].astype(float) / t["mv0"].astype(float))
    t["left"] = t["y_left"].astype(bool)

    pool = t[t["in_pool"]].copy()
    pool["y_growth"], pool["y_left"], pool["y_censored"] = pool["log_growth"], pool["left"], False
    t["beat"] = np.nan
    t.loc[t["in_pool"], "beat"] = beat_label(pool).to_numpy()
    pos_median = pool[~pool["left"]].groupby("sub_position")["log_growth"].median()
    out = ~t["in_pool"] & ~t["left"]
    med = t.loc[out, "sub_position"].map(pos_median).astype(float)  # float even when no row is outside the pool
    t.loc[out, "beat"] = np.where(med.notna(), (t.loc[out, "log_growth"] > med).astype(float), np.nan)
    season_median = float(pool.loc[~pool["left"], "log_growth"].median())
    t["value_created"] = t["mv_24m"].astype(float) - t["price_eur"].astype(float)
    ms = _minutes_share(future_con, t["player_id"].tolist(), as_of)
    t["minutes_share"] = t["player_id"].map(ms).astype(float)
    return t.set_index("player_id"), season_median


def _hindsight_best(scored: pd.DataFrame, out: pd.DataFrame, pos: str, budget: float, exclude: set[int]) -> float:
    aff = bl.affordable(scored, pos, budget, exclude)
    v = out.reindex(aff["player_id"])["value_created"]
    return float(v.max()) if v.notna().any() else np.nan


def _strategy_cols(cases: pd.DataFrame, out: pd.DataFrame, season_median: float, prefix: str, ids: pd.Series,
                   prices: pd.Series | None = None) -> None:
    """`prices`: the fee model's (buyer, player) prices; each pick is then priced for its own question's buyer."""
    o = out.reindex(ids.astype("float").astype("Int64"))
    if prices is not None:
        p = _lookup(prices, cases["to_club_id"].to_numpy(dtype=float), ids.to_numpy(dtype=float))
        o = o.assign(price_eur=p, value_created=o["mv_24m"].to_numpy(dtype=float) - p)
    cases[f"{prefix}_log_growth"] = o["log_growth"].to_numpy(dtype=float)
    cases[f"{prefix}_dlog"] = cases[f"{prefix}_log_growth"] - season_median
    cases[f"{prefix}_left"] = o["left"].to_numpy(dtype=object)
    cases[f"{prefix}_beat"] = o["beat"].to_numpy(dtype=float)
    cases[f"{prefix}_minutes_share"] = o["minutes_share"].to_numpy(dtype=float)
    cases[f"{prefix}_value_created"] = o["value_created"].to_numpy(dtype=float)
    cases[f"{prefix}_price_eur"] = o["price_eur"].to_numpy(dtype=float)
    cases[f"{prefix}_regret"] = (cases["hindsight_value"] - cases[f"{prefix}_value_created"]) / cases["budget_eur"]
    # leavers counted as losses: a pick with no 24-month value created minus its price
    left = o["left"].to_numpy(dtype=float) > 0.5
    vc_ll = np.where(left, -cases[f"{prefix}_price_eur"].to_numpy(dtype=float), cases[f"{prefix}_value_created"].to_numpy(dtype=float))
    cases[f"{prefix}_regret_ll"] = (cases["hindsight_value"].to_numpy(dtype=float) - vc_ll) / cases["budget_eur"].to_numpy(dtype=float)


def evaluate_window(
    future_con: duckdb.DuckDBPyConnection,
    dec: Decisions,
    seconds: float = 0.0,
    *,
    horizon_days: int = GROWTH_HORIZON_DAYS,
) -> WindowResult:
    as_of, scored = dec.as_of, dec.scored
    cases = dec.cases.copy()
    extra = pd.DataFrame(
        {
            "player_id": cases["player_id"].astype("int64") if len(cases) else pd.Series(dtype="int64"),
            "sub_position": cases["sub_position"] if len(cases) else pd.Series(dtype=str),
            "mv0": cases["actual_mv_eur"] if len(cases) else pd.Series(dtype=float),
            "price_eur": cases["actual_price_eur"] if len(cases) else pd.Series(dtype=float),
        }
    )
    squads = dec.squads.copy()
    if len(squads):
        sx = []
        for r in squads.itertuples():
            for pid, pos, mv, pr in zip(r.actual_ids, r.slot_positions, r.actual_mv_eur, r.actual_price_eur):
                sx.append({"player_id": pid, "sub_position": pos, "mv0": mv, "price_eur": pr})
        extra = pd.concat([extra, pd.DataFrame(sx)], ignore_index=True)
    if dec.extra_pool is not None and len(dec.extra_pool):
        extra = pd.concat([extra, dec.extra_pool], ignore_index=True)
    out, season_median = outcome_table(future_con, as_of, scored, extra, horizon_days)

    club_players: dict[int, set[int]] = {}
    for cid, pid in zip(scored["club_id"], scored["player_id"]):
        if pd.notna(cid):
            club_players.setdefault(int(cid), set()).add(int(pid))

    ok = cases["status"] == "optimal" if len(cases) else pd.Series(dtype=bool)
    bp = getattr(dec, "buyer_prices", None)  # None under the flat ratio
    outs: dict = {}

    def out_for(cid):
        if cid not in outs:
            outs[cid] = _out_for(out, bp, cid)
        return outs[cid]

    cases["hindsight_value"] = [
        _hindsight_best(_priced(scored, bp, r.to_club_id, [r.sub_position]), out_for(r.to_club_id), r.sub_position, r.budget_eur,
                        club_players.get(r.to_club_id, set())) if r.status == "optimal" else np.nan
        for r in cases.itertuples()
    ]
    id_cols = {"agent": "agent_id", "actual_signing": "player_id", **{r: f"{r}_id" for r in bl.DETERMINISTIC}}
    for s, col in id_cols.items():
        ids = cases[col].where(ok) if col in cases else pd.Series(np.nan, index=cases.index)
        _strategy_cols(cases, out, season_median, s, ids, bp)
    weight_grid = _weight_cells(cases, out, ok)
    # beat floor cells, the price_left cell and the Step 0b ratio pick: the agent's outcome rules, priced for the
    # question's buyer
    for prefix in [*(floor_key(t) for t in FLOOR_THETAS), LEFT_KEY, "ratio"]:
        if f"{prefix}_id" in cases:
            cases = cases.copy()  # one block per prefix: many single-column inserts fragment the frame
            _strategy_cols(cases, out, season_median, prefix, cases[f"{prefix}_id"].where(ok), bp)

    # random: (cases x draws) matrices over the same questions
    rid = dec.random_ids
    flat = out.reindex(rid.ravel())
    shape = rid.shape
    mask = (rid < 0) | ~ok.to_numpy()[:, None] if len(cases) else np.zeros(shape, dtype=bool)

    def mat(col: str) -> np.ndarray:
        m = np.array(flat[col].to_numpy(dtype=float), copy=True).reshape(shape)
        m[mask] = np.nan
        return m

    hind = cases["hindsight_value"].to_numpy(dtype=float)[:, None] if len(cases) else np.zeros((0, 1))
    budget = cases["budget_eur"].to_numpy(dtype=float)[:, None] if len(cases) else np.ones((0, 1))
    rnd = {
        "dlog": (mat("log_growth") - season_median).astype(np.float32),
        "beat": mat("beat").astype(np.float32),
        "minutes_share": mat("minutes_share").astype(np.float32),
        "regret": ((hind - mat("value_created")) / budget).astype(np.float32),
        "left": np.where(mask, np.nan, flat["left"].to_numpy(dtype=float).reshape(shape)).astype(np.float32),
    }
    if bp is not None:
        rp = _lookup(bp, np.repeat(cases["to_club_id"].to_numpy(dtype=float), shape[1]), np.where(rid < 0, np.nan, rid).ravel())
        rp = rp.reshape(shape)
        rp[mask] = np.nan
        rnd["regret"] = ((hind - (mat("mv_24m") - rp)) / budget).astype(np.float32)
        vc_ll = np.where(rnd["left"] > 0.5, -rp, mat("mv_24m") - rp)
    else:
        vc_ll = np.where(rnd["left"] > 0.5, -mat("price_eur"), mat("value_created"))
    rnd["regret_ll"] = ((hind - vc_ll) / budget).astype(np.float32)

    sel = cases[ok] if len(cases) else cases
    metrics = {s: strategy_metrics(sel, s) for s in id_cols}
    metrics["random"] = random_metrics(sel, {k: v[ok.to_numpy()] if len(cases) else v for k, v in rnd.items()})

    squads, squad_metrics, squad_rnd = _evaluate_squads(dec, squads, out, season_median, club_players, out_for if bp is not None else None)

    cal = {
        "picks": reliability(sel.get("agent_p_beat"), sel.get("agent_beat")),
        "picks_distinct": reliability(*_distinct(sel)),
        "pool": reliability(scored.set_index("player_id")["p_beat_pool"], out["beat"].reindex(scored["player_id"]).to_numpy()),
    }
    pool_q = scored.set_index("player_id")[["growth_q10", "growth_q90"]].join(out[["log_growth", "left"]])
    pool_q = pool_q[~pool_q["left"].astype(bool) & pool_q["log_growth"].notna()]
    inside = (pool_q["log_growth"] >= pool_q["growth_q10"]) & (pool_q["log_growth"] <= pool_q["growth_q90"])
    coverage = {
        "pool": float(inside.mean()) if len(inside) else np.nan,
        "pool_n": int(len(inside)),
        "pool_hits": int(inside.sum()),
        "picks": metrics["agent"]["coverage"],
        "picks_n": metrics["agent"]["coverage_n"],
    }
    ece_data = _ece_data(future_con, dec, scored, out, sel, horizon_days)
    counts = dict(dec.counts)
    counts |= {
        "optimal": int(ok.sum()) if len(cases) else 0,
        "empty_pool": int((cases["status"] == "empty_pool").sum()) if len(cases) else 0,
        "infeasible": int((cases["status"] == "infeasible").sum()) if len(cases) else 0,
        "distinct_agent_picks": int(sel["agent_id"].nunique()) if len(sel) else 0,
        "pool_valued": int((~out.loc[out["in_pool"], "left"]).sum()),
        "pool_left": int(out.loc[out["in_pool"], "left"].sum()),
    }
    if "age_curve" in scored:
        counts["age_curve_pool_residual"] = bl.young_pool_residuals(scored, out)
    return WindowResult(
        as_of=as_of,
        data_version=dec.data_version,
        cases=cases,
        squads=squads,
        metrics=metrics,
        squad_metrics=squad_metrics,
        calibration=cal,
        coverage=coverage,
        counts=counts,
        bundle_info=dec.bundle_info,
        random=rnd,
        ece_data=ece_data,
        squad_random=squad_rnd,
        season_median_log_growth=season_median,
        seconds=seconds,
        weight_grid=weight_grid,
        price_model=getattr(dec, "price_model", "flat"),
    )


def _weight_cells(cases: pd.DataFrame, out: pd.DataFrame, ok: pd.Series) -> list[dict]:
    """Evaluate every (lam, kappa) cell's sign_one pick exactly as the agent's: `w<lam>_<kappa>_beat` and
    `_left` columns on `cases` (the agent's beat and left rules, same outcome table), and per-cell sums
    over optimal questions. beats / n is the cell's beat rate; at the default cell it equals the agent's."""
    rows = []
    for lam, kappa in WEIGHT_CELLS:
        k = cell_key(lam, kappa)
        if not len(cases) or f"{k}_id" not in cases:
            rows.append({"lam": lam, "kappa": kappa, "beats": 0, "n": 0, "left": 0, "picks": 0})
            continue
        ids = cases[f"{k}_id"].where(ok)
        o = out.reindex(ids.astype("float").astype("Int64"))
        cases[f"{k}_beat"] = o["beat"].to_numpy(dtype=float)
        cases[f"{k}_left"] = o["left"].to_numpy(dtype=object)
        beat = cases[f"{k}_beat"].to_numpy(dtype=float)
        left = pd.Series(cases[f"{k}_left"]).astype(float).to_numpy()
        rows.append(
            {
                "lam": lam,
                "kappa": kappa,
                "beats": int(np.nansum(beat == 1.0)),
                "n": int((~np.isnan(beat)).sum()),
                "left": int(np.nansum(left == 1.0)),
                "picks": int(ids.notna().sum()),
            }
        )
    return rows


def weight_grid_rates(windows: list[WindowResult]) -> list[dict]:
    """Pooled beat rate per (lam, kappa) cell over `windows`: sum of beats over sum of n."""
    acc = {(lam, kappa): {"lam": lam, "kappa": kappa, "beats": 0, "n": 0, "left": 0, "picks": 0} for lam, kappa in WEIGHT_CELLS}
    for w in windows:
        for r in getattr(w, "weight_grid", None) or []:
            a = acc[(float(r["lam"]), float(r["kappa"]))]
            for k in ("beats", "n", "left", "picks"):
                a[k] += int(r[k])
    return [a | {"beat_rate": (a["beats"] / a["n"]) if a["n"] else np.nan} for a in acc.values()]


def _ece_data(
    future_con: duckdb.DuckDBPyConnection,
    dec: Decisions,
    scored: pd.DataFrame,
    out: pd.DataFrame,
    sel: pd.DataFrame,
    horizon_days: int = GROWTH_HORIZON_DAYS,
) -> dict:
    """(p, y) pairs for out-of-time ECE: the whole pool and the agent's picks.

    beat_pool: p_beat_pool against `beat_label`, valued pool players.
    fit_pool: p_fit against y_fit (900+ target-league minutes next season) on the window's open cohort,
    scored with the cohort's own adaptation rates (movers get the rate into the league they joined).
    beat_picks: the agent's sign_one picks, valued only, one row per (window, player).
    """
    beat = pd.DataFrame({"p": scored["p_beat_pool"].to_numpy(dtype=float), "y": out["beat"].reindex(scored["player_id"]).to_numpy(dtype=float)})
    res = {"beat_pool": beat.dropna().reset_index(drop=True)}
    fit = pd.DataFrame(columns=["p", "y"])
    if dec.bundle is not None:
        cohort = build_cohort(future_con, dec.as_of, outcome_before=None, cache=True, horizon_days=horizon_days)
        sc = dec.bundle.score(cohort[CANDIDATE_COLUMNS], dec.as_of, data_version=dec.data_version)
        fit = pd.DataFrame({"p": sc["p_fit"].to_numpy(dtype=float), "y": cohort["y_fit"].to_numpy(dtype=float)}).dropna()
    res["fit_pool"] = fit.reset_index(drop=True)
    p, y = _distinct(sel)
    res["beat_picks"] = pd.DataFrame({"p": np.asarray(p, dtype=float), "y": np.asarray(y, dtype=float)}).dropna().reset_index(drop=True)
    if "p_left" in scored.columns:
        res["left_pool"] = pd.DataFrame(
            {"p": scored["p_left"].to_numpy(dtype=float), "y": out["left"].reindex(scored["player_id"]).to_numpy(dtype=float)}
        ).dropna().reset_index(drop=True)
    return res


def ece(frames: list[pd.DataFrame]) -> dict:
    """ECE over 5 quantile bins (`backend/models/fit.py` `reliability`: count-weighted |mean predicted - observed|
    over quantile bins of the prediction), on the concatenated (p, y) rows."""
    frames = [f for f in frames if f is not None and len(f)]
    if not frames:
        return {"n": 0, "base_rate": np.nan, "mean_p": np.nan, "ece": np.nan}
    d = pd.concat(frames, ignore_index=True)
    return ece_reliability(d["p"].to_numpy(), d["y"].to_numpy())


def _distinct(sel: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    if sel.empty or "agent_id" not in sel:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    d = sel.drop_duplicates(subset=["as_of", "agent_id"])
    return d["agent_p_beat"], d["agent_beat"]


def _evaluate_squads(dec: Decisions, squads: pd.DataFrame, out: pd.DataFrame, season_median: float, club_players: dict,
                     out_for=None):
    """`out_for(club_id)`: the outcome table priced for that buyer (fee model); None uses `out` for every club."""
    strategies = ["agent", "actual_signing", *bl.DETERMINISTIC]
    if squads.empty:
        return squads, {s: _empty_squad_metrics() for s in [*strategies, "random"]}, {}
    scored = dec.scored
    bp = getattr(dec, "buyer_prices", None) if out_for is not None else None
    base_out = out

    def club_out(cid) -> pd.DataFrame:
        return base_out if out_for is None else out_for(cid)

    def portfolio(ids: list, out: pd.DataFrame = base_out) -> dict:
        ids = [int(i) for i in ids if i is not None and not (isinstance(i, float) and math.isnan(i))]
        o = out.reindex(ids)
        valued = o[~o["left"].astype(bool) & o["mv_24m"].notna()]
        n = len(ids)
        res = {"n": n, "left": float(o["left"].astype(bool).mean()) if n else np.nan}
        res["dlog"] = float(np.log(valued["mv_24m"].sum() / valued["mv0"].sum()) - season_median) if len(valued) else np.nan
        res["beat"] = float(valued["beat"].mean()) if len(valued) else np.nan
        res["minutes_share"] = float(o["minutes_share"].mean()) if n else np.nan
        res["value"] = float(o["value_created"].sum()) if n and o["value_created"].notna().all() else np.nan
        # leavers counted as losses: worth 0 at 24 months, never beat, value created = -price
        lv = o["left"].astype(bool).to_numpy()
        with np.errstate(divide="ignore"):
            res["dlog_ll"] = float(np.log(valued["mv_24m"].sum() / o["mv0"].sum()) - season_median) if n and o["mv0"].sum() > 0 else np.nan
        res["beat_ll"] = _nanmean(np.where(lv, 0.0, o["beat"].to_numpy(dtype=float))) if n else np.nan
        vc = np.where(lv, -o["price_eur"].to_numpy(dtype=float), o["value_created"].to_numpy(dtype=float))
        res["value_ll"] = float(vc.sum()) if n and not np.isnan(vc).any() else np.nan
        res["filled"] = n
        return res

    hind = []
    for r in squads.itertuples():
        hind.append(_squad_hindsight(dec, _priced(scored, bp, r.to_club_id, set(r.slot_positions)), club_out(r.to_club_id), r,
                                     club_players.get(r.to_club_id, set())))
    squads["hindsight_value"] = hind
    for s in strategies:
        col = {"agent": "agent_ids", "actual_signing": "actual_ids"}.get(s, f"{s}_ids")
        res = [portfolio(ids, club_out(cid)) if st == "optimal" else {}
               for ids, st, cid in zip(squads[col], squads["status"], squads["to_club_id"])]
        for k in ["dlog", "left", "beat", "minutes_share", "value", "dlog_ll", "beat_ll", "value_ll", "filled"]:
            squads[f"{s}_{k}"] = [x.get(k, np.nan) for x in res]
        squads[f"{s}_regret"] = (squads["hindsight_value"] - squads[f"{s}_value"]) / squads["budget_eur"]
        squads[f"{s}_regret_ll"] = (squads["hindsight_value"] - squads[f"{s}_value_ll"]) / squads["budget_eur"]

    ok = (squads["status"] == "optimal").to_numpy()
    # random portfolios: per club-window, per draw
    draws = bl.RANDOM_DRAWS
    rd = {k: np.full((len(squads), draws), np.nan, dtype=np.float32)
          for k in ["dlog", "beat", "minutes_share", "regret", "left", "dlog_ll", "beat_ll", "regret_ll"]}
    for i, (r, ids) in enumerate(zip(squads.itertuples(), dec.squad_random_ids)):
        if not ok[i]:
            continue
        bad = (ids < 0).any(axis=0)  # draws that could not fill every slot under the shared budget
        out = club_out(r.to_club_id)
        o_mv24 = out["mv_24m"].reindex(ids.ravel()).to_numpy(dtype=float).reshape(ids.shape)
        o_mv0 = out["mv0"].reindex(ids.ravel()).to_numpy(dtype=float).reshape(ids.shape)
        o_left = out["left"].reindex(ids.ravel()).to_numpy(dtype=float).reshape(ids.shape)
        o_beat = out["beat"].reindex(ids.ravel()).to_numpy(dtype=float).reshape(ids.shape)
        o_min = out["minutes_share"].reindex(ids.ravel()).to_numpy(dtype=float).reshape(ids.shape)
        o_val = out["value_created"].reindex(ids.ravel()).to_numpy(dtype=float).reshape(ids.shape)
        valued = o_left < 0.5
        mv24 = np.where(valued, o_mv24, 0.0).sum(0)
        mv0 = np.where(valued, o_mv0, 0.0).sum(0)
        with np.errstate(divide="ignore", invalid="ignore"):
            rd["dlog"][i] = np.where(mv0 > 0, np.log(mv24 / mv0) - season_median, np.nan)
            nb = np.where(valued, 1.0, 0.0).sum(0)
            rd["beat"][i] = np.where(nb > 0, np.where(valued, o_beat, 0.0).sum(0) / nb, np.nan)
        rd["minutes_share"][i] = o_min.mean(0)
        rd["left"][i] = o_left.mean(0)
        val = o_val.sum(0)
        rd["regret"][i] = np.where(np.isnan(val), np.nan, (r.hindsight_value - val) / r.budget_eur)
        o_price = out["price_eur"].reindex(ids.ravel()).to_numpy(dtype=float).reshape(ids.shape)
        mv0_all = o_mv0.sum(0)
        with np.errstate(divide="ignore", invalid="ignore"):
            rd["dlog_ll"][i] = np.where(mv0_all > 0, np.log(mv24 / mv0_all) - season_median, np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            rd["beat_ll"][i] = np.nanmean(np.where(valued, o_beat, 0.0), axis=0)
        val_ll = np.where(valued, o_val, -o_price).sum(0)
        rd["regret_ll"][i] = (r.hindsight_value - val_ll) / r.budget_eur
        for k in rd:
            rd[k][i, bad] = np.nan
    sel = squads[ok]
    m = {s: _squad_metrics(sel, s) for s in strategies}
    m["random"] = _squad_random_metrics({k: v[ok] for k, v in rd.items()})
    return squads, m, rd


def _squad_hindsight(dec: Decisions, scored: pd.DataFrame, out: pd.DataFrame, r, exclude: set[int]) -> float:
    """Best realised value created by any portfolio meeting the club-window's slots and budget.

    Solved with the same MILP, with realised 24-month values as ev_eur and no fit or risk terms.
    Players who left are not candidates (no realised value).
    """
    slots = dict(Counter(r.slot_positions))
    pool = scored[scored["sub_position"].isin(slots) & ~scored["player_id"].isin(exclude)].copy()
    o = out.reindex(pool["player_id"])
    pool["ev_eur"] = o["mv_24m"].to_numpy(dtype=float)
    pool = pool[pool["ev_eur"].notna()]
    pool["p_fit"], pool["downside_eur"] = 0.0, 0.0
    # price_left pinned False: hindsight values realised outcomes as they are, whatever the agent's default
    hw = Weights(lam=0.0, kappa=0.0, price_left=False)
    spec = _spec("squad_fill", dec.as_of, r.budget_eur, slots, None, []).model_copy(update={"weights": hw})
    sol = solve(spec, pool)
    if sol.status != "optimal":
        return np.nan
    return float(sum(p.ev_eur - p.price_eur for p in sol.picks))


# ---------------------------------------------------------------- metrics


def _growth_of(dlog) -> float:
    a = np.asarray(dlog, dtype=float)
    a = a[~np.isnan(a)]
    return float(np.expm1(np.median(a))) if len(a) else np.nan


def _nanmean(x) -> float:
    a = np.asarray(x, dtype=float)
    a = a[~np.isnan(a)]
    return float(a.mean()) if len(a) else np.nan


def _nanmedian(x) -> float:
    a = np.asarray(x, dtype=float)
    a = a[~np.isnan(a)]
    return float(np.median(a)) if len(a) else np.nan


def strategy_metrics(sel: pd.DataFrame, s: str) -> dict:
    if sel.empty or f"{s}_dlog" not in sel:
        return {"n": 0, "valued": 0, "growth": np.nan, "beat_rate": np.nan, "hit_rate": np.nan, "left_share": np.nan,
                "minutes_share": np.nan, "regret": np.nan, "coverage": np.nan, "coverage_n": 0}
    dlog = sel[f"{s}_dlog"].astype(float)
    left = sel[f"{s}_left"].astype(float)
    has = sel[f"{s}_left"].notna()
    both = dlog.notna() & sel["actual_signing_dlog"].notna()
    hit = (dlog[both] > sel.loc[both, "actual_signing_dlog"]).mean() if s != "actual_signing" and both.any() else np.nan
    cov, cov_n = np.nan, 0
    qcols = {"agent": ("agent_q10", "agent_q90"), "actual_signing": ("actual_q10", "actual_q90")}.get(s)
    if qcols and qcols[0] in sel:
        lg = sel[f"{s}_log_growth"].astype(float)
        m = lg.notna() & sel[qcols[0]].notna()
        cov_n = int(m.sum())
        cov = float(((lg[m] >= sel.loc[m, qcols[0]]) & (lg[m] <= sel.loc[m, qcols[1]])).mean()) if cov_n else np.nan
    return {
        "n": int(has.sum()),
        "valued": int(dlog.notna().sum()),
        "growth": _growth_of(dlog),
        "beat_rate": _nanmean(sel[f"{s}_beat"]),
        "hit_rate": float(hit) if not (isinstance(hit, float) and math.isnan(hit)) else np.nan,
        "left_share": _nanmean(left[has]),
        "minutes_share": _nanmean(sel[f"{s}_minutes_share"][has]),
        "regret": _nanmedian(sel[f"{s}_regret"]),
        "coverage": cov,
        "coverage_n": cov_n,
    }


def random_metrics(sel: pd.DataFrame, rnd: dict) -> dict:
    """Each metric computed per draw over the window's questions, then averaged over the 1,000 draws."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN columns are expected (every draw left)
        return _random_metrics(sel, rnd)


def _random_metrics(sel: pd.DataFrame, rnd: dict) -> dict:
    dlog = rnd["dlog"].astype(float)
    draws = dlog.shape[1]
    if dlog.shape[0] == 0:
        return {"n": 0, "valued": 0, "growth": np.nan, "beat_rate": np.nan, "hit_rate": np.nan, "left_share": np.nan,
                "minutes_share": np.nan, "regret": np.nan, "growth_p05": np.nan, "growth_p95": np.nan, "draws": draws,
                "coverage": np.nan, "coverage_n": 0}
    with np.errstate(all="ignore"):
        g = np.expm1(np.nanmedian(dlog, axis=0))
        actual = sel["actual_signing_dlog"].to_numpy(dtype=float)[:, None]
        both = ~np.isnan(dlog) & ~np.isnan(actual)
        hits = np.where(both, dlog > actual, False).sum(0) / np.maximum(both.sum(0), 1)
        out = {
            "n": int(dlog.shape[0]),
            "valued": float(np.mean((~np.isnan(dlog)).sum(0))),
            "growth": float(np.nanmean(g)),
            "growth_p05": float(np.nanpercentile(g, 5)),
            "growth_p95": float(np.nanpercentile(g, 95)),
            "beat_rate": float(np.nanmean(np.nanmean(rnd["beat"].astype(float), axis=0))),
            "hit_rate": float(np.mean(hits)),
            "left_share": float(np.nanmean(np.nanmean(rnd["left"].astype(float), axis=0))),
            "minutes_share": float(np.nanmean(np.nanmean(rnd["minutes_share"].astype(float), axis=0))),
            "regret": float(np.nanmean(np.nanmedian(rnd["regret"].astype(float), axis=0))),
            "coverage": np.nan,
            "coverage_n": 0,
            "draws": int(draws),
        }
    return {k: (round(v, 12) if isinstance(v, float) and not math.isnan(v) else v) for k, v in out.items()}


def _empty_squad_metrics() -> dict:
    return {"n": 0, "growth": np.nan, "beat_rate": np.nan, "left_share": np.nan, "minutes_share": np.nan, "regret": np.nan, "hit_rate": np.nan}


def _squad_metrics(sel: pd.DataFrame, s: str) -> dict:
    if sel.empty:
        return _empty_squad_metrics()
    both = sel[f"{s}_dlog"].notna() & sel["actual_signing_dlog"].notna()
    hit = float((sel.loc[both, f"{s}_dlog"] > sel.loc[both, "actual_signing_dlog"]).mean()) if s != "actual_signing" and both.any() else np.nan
    return {
        "n": int(len(sel)),
        "growth": _growth_of(sel[f"{s}_dlog"]),
        "beat_rate": _nanmean(sel[f"{s}_beat"]),
        "left_share": _nanmean(sel[f"{s}_left"]),
        "minutes_share": _nanmean(sel[f"{s}_minutes_share"]),
        "regret": _nanmedian(sel[f"{s}_regret"]),
        "hit_rate": hit,
    }


def _squad_random_metrics(rd: dict) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return _squad_random_metrics_inner(rd)


def _squad_random_metrics_inner(rd: dict) -> dict:
    d = rd["dlog"].astype(float)
    if d.shape[0] == 0:
        return _empty_squad_metrics() | {"draws": bl.RANDOM_DRAWS}
    with np.errstate(all="ignore"):
        return {
            "n": int(d.shape[0]),
            "growth": float(np.nanmean(np.expm1(np.nanmedian(d, axis=0)))),
            "beat_rate": float(np.nanmean(np.nanmean(rd["beat"].astype(float), axis=0))),
            "left_share": float(np.nanmean(np.nanmean(rd["left"].astype(float), axis=0))),
            "minutes_share": float(np.nanmean(np.nanmean(rd["minutes_share"].astype(float), axis=0))),
            "regret": float(np.nanmean(np.nanmedian(rd["regret"].astype(float), axis=0))),
            "hit_rate": np.nan,
            "draws": bl.RANDOM_DRAWS,
        }


def reliability(p, y, n_bins: int = N_BINS) -> list[dict]:
    """Equal-width bins of predicted p over [0, 1]; rows with a label only; empty bins dropped."""
    if p is None or y is None:
        return []
    p = np.asarray(p, dtype=float)
    y = np.asarray(y, dtype=float)
    m = ~np.isnan(p) & ~np.isnan(y)
    p, y = p[m], y[m]
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1], right=False), 0, n_bins - 1)
    rows = []
    for b in range(n_bins):
        sel = idx == b
        if sel.sum() == 0:
            continue
        rows.append(
            {
                "bin_mid": round(float((edges[b] + edges[b + 1]) / 2), 4),
                "predicted": float(p[sel].mean()),
                "observed": float(y[sel].mean()),
                "n": int(sel.sum()),
            }
        )
    return rows


# ---------------------------------------------------------------- pooled


def pooled(windows: list[WindowResult]) -> dict:
    """Sign_one metrics over the questions of several windows (each deflated by its own season)."""
    if not windows:
        return {}
    sel = pd.concat([w.cases[w.cases["status"] == "optimal"] for w in windows], ignore_index=True)
    # a strategy missing from older checkpoints (no `{s}_dlog` column) is skipped
    strategies = [s for s in ["agent", "actual_signing", *bl.DETERMINISTIC] if f"{s}_dlog" in sel]
    out = {s: strategy_metrics(sel, s) for s in strategies}
    rnd = {k: np.vstack([w.random[k][(w.cases["status"] == "optimal").to_numpy()] if len(w.cases) else w.random[k] for w in windows])
           for k in windows[0].random}
    out["random"] = random_metrics(sel, rnd)
    return out


def pooled_squads(windows: list[WindowResult]) -> dict:
    frames = [w.squads[w.squads["status"] == "optimal"] for w in windows if len(w.squads)]
    if not frames:
        return {}
    sel = pd.concat(frames, ignore_index=True)
    out = {s: _squad_metrics(sel, s) for s in ["agent", "actual_signing", *bl.DETERMINISTIC] if f"{s}_dlog" in sel}
    rds = [{k: v[(w.squads["status"] == "optimal").to_numpy()] for k, v in w.squad_random.items()} for w in windows if w.squad_random]
    if rds:
        out["random"] = _squad_random_metrics({k: np.vstack([r[k] for r in rds]) for k in rds[0]})
    return out


def pooled_calibration(windows: list[WindowResult], name: str) -> list[dict]:
    if name == "pool":
        # pool (p, y) pairs are not kept per window, so pooled bins are count-weighted merges of the per-window bins
        return _merge_bins([w.calibration["pool"] for w in windows])
    sel = pd.concat([w.cases[w.cases["status"] == "optimal"] for w in windows], ignore_index=True)
    if sel.empty:
        return []
    if name == "picks_distinct":
        return reliability(*_distinct(sel))
    return reliability(sel["agent_p_beat"], sel["agent_beat"])


def _merge_bins(per_window: list[list[dict]]) -> list[dict]:
    acc: dict[float, dict] = {}
    for rows in per_window:
        for r in rows:
            a = acc.setdefault(r["bin_mid"], {"bin_mid": r["bin_mid"], "sp": 0.0, "sy": 0.0, "n": 0})
            a["sp"] += r["predicted"] * r["n"]
            a["sy"] += r["observed"] * r["n"]
            a["n"] += r["n"]
    return [{"bin_mid": k, "predicted": a["sp"] / a["n"], "observed": a["sy"] / a["n"], "n": a["n"]} for k, a in sorted(acc.items())]


def pooled_coverage(windows: list[WindowResult], key: str = "pool") -> float:
    hits = sum(w.coverage[f"{key}_hits"] for w in windows) if key == "pool" else None
    n = sum(w.coverage[f"{key}_n"] for w in windows)
    if key != "pool":
        hits = sum((w.coverage[key] or 0) * w.coverage[f"{key}_n"] for w in windows if w.coverage[f"{key}_n"])
    return float(hits / n) if n else np.nan


# ---------------------------------------------------------------- entry points


def run_window(
    con: duckdb.DuckDBPyConnection,
    as_of: date,
    *,
    future_con: duckdb.DuckDBPyConnection | None = None,
    limit: int | None = None,
    squad_limit: int | None = None,
    agent_min_minutes: int = POOL_MIN_MINUTES,
    horizon_days: int = GROWTH_HORIZON_DAYS,
    source: QuestionSource = "movers",
) -> WindowResult:
    """Decide with `con` (reads before as_of), then evaluate with `future_con` (default `con`).

    `future_con` carries the two reads dated on or after as_of: the question (real signings) and the
    outcomes. `limit` keeps the first n sign_one questions and `squad_limit` the first n club-windows
    (by club id), for tests. `agent_min_minutes` and `horizon_days` are the sweep's variants (see
    `decide_window`); the defaults are the backtest. `source` picks the question set (windows.py).
    """
    t0 = time.perf_counter()
    fcon = future_con if future_con is not None else con
    signings = real_signings(fcon, as_of, source)
    # squad_fill is posed by the fee-paid signings whatever the sign_one question set
    squad = None if source == "fee_paid" else real_signings(fcon, as_of, "fee_paid")
    dec = decide_window(con, as_of, signings, limit=limit, squad_limit=squad_limit,
                        agent_min_minutes=agent_min_minutes, horizon_days=horizon_days, squad_signings=squad)
    return evaluate_window(fcon, dec, seconds=time.perf_counter() - t0, horizon_days=horizon_days)


def checkpoint_source() -> str:
    """Hash of the code a window result depends on: data and models, the harness, the solver, and the Spec
    contract (its defaults, such as the objective weights, decide every pick)."""
    return _source_hash() + hashlib.sha256(
        b"".join((settings.root / "backend" / "backtest" / f).read_bytes() for f in ("run.py", "windows.py", "baselines.py"))
        + (settings.root / "backend" / "solver" / "milp.py").read_bytes()
        + (settings.root / "backend" / "agent" / "spec.py").read_bytes()
    ).hexdigest()[:8]


def checkpoint_path(con: duckdb.DuckDBPyConnection, as_of: date, source: QuestionSource = "movers") -> Path:
    """The default backtest's window checkpoint, per price model and question source. Sweep variants never
    use it (see sweep.py)."""
    suffix = "" if source == "movers" else f"-{source}"
    return settings.state_dir / "backtest" / checkpoint_tag(con) / f"{as_of.isoformat()}{suffix}.joblib"


def checkpoint_tag(con: duckdb.DuckDBPyConnection) -> str:
    """Data version, window code hash and `price.PRICE_MODEL`: a window decided under one price model is
    never loaded as the other's."""
    return f"{data_version(con)}-{checkpoint_source()}-{price_model.PRICE_MODEL}"


def dump_atomic(obj, path: Path) -> None:
    """joblib.dump through a per-process temp file, so parallel processes never read a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    joblib.dump(obj, tmp)
    os.replace(tmp, path)


def run_backtest(
    years=DEFAULT_YEARS,
    *,
    con: duckdb.DuckDBPyConnection | None = None,
    resume: bool = True,
    log=print,
    source: QuestionSource = "movers",
) -> BacktestReport:
    """Every window in `years`, each checkpointed to state/backtest/ so a stopped run resumes.

    The fee-paid run feeds only the report's sign_one table, so it skips squad_fill (the movers run poses
    the same club-windows)."""
    from backend.data.duck import open_duck

    own = con is None
    con = con or open_duck()
    t0 = time.perf_counter()
    try:
        results = []
        for y in years:
            as_of = window_as_of(y)
            path = checkpoint_path(con, as_of, source)
            if resume and path.exists():
                # joblib unpickles: these checkpoints are written by this function only (state/backtest/), never downloaded
                w = joblib.load(path)
                log(f"{as_of}: checkpoint {path.relative_to(settings.root)}")
            else:
                w = run_window(con, as_of, source=source, squad_limit=0 if source == "fee_paid" else None)
                dump_atomic(w, path)
                log(f"{as_of}: {w.counts['optimal']} sign_one, {len(w.squads)} squad_fill, {w.seconds:.0f}s, checkpoint {path.relative_to(settings.root)}")
            results.append(w)
        return BacktestReport(windows=results, data_version=data_version(con), seconds=time.perf_counter() - t0)
    finally:
        if own:
            con.close()


__all__ = [
    "BacktestReport",
    "FLOOR_THETAS",
    "LEFT_KEY", "LEFT_CELL_YEARS",
    "WEIGHT_CELLS",
    "WindowResult",
    "cell_key",
    "floor_key",
    "bundle_for",
    "decide_window",
    "evaluate_window",
    "pooled",
    "real_signings",
    "run_backtest",
    "run_window",
]
