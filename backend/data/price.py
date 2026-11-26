"""Price proxy: as-of market value times a fee/value ratio fitted on fee-paid transfers before as_of.

The same proxy prices the agent's pick and the real signing it is compared with. Real fees are
only ever reported beside it.

Fee sample: every transfer with `transfer_fee > 0` and `transfer_date < as_of` (no lower bound, so
the proxy works from the first as_of the pool supports; 632 fees are usable at 2013-07-01).
Each fee is divided by the player's latest `player_valuations` value dated before the transfer
(within 365 days), which is the same value basis the proxy multiplies. Transfers with no such
valuation are dropped. The ratio is the median, so a handful of record fees cannot move it.
Fewer than MIN_FEE_SAMPLE usable fees raises ValueError (first reached before 2012-07-01).

Measured on the pinned snapshot (as_of 1 July): 2018 1.071, 2019 1.078, 2020 1.017, 2021 to 2023 1.000.

`PRICE_MODEL` picks the ratio. "flat" is the single median above, for everyone. "fee_model" is a
per-player ratio from `fee_model.fit_fee_model(con, as_of)` (age, value, leagues, club strength,
sub-position, and the buying club's league and strength when a `buyer_club_id` is given), fitted
on the same fee sample. Both the pool (`asof.candidate_pool`) and `proxy_price` go through
`ratio_for`, so the switch moves both sides of a comparison together. The backtest prices every
(buyer, player) pair of a window in one `model_ratio` call (`backtest.run._buyer_prices`).
"""

from __future__ import annotations

from datetime import date
from typing import Literal

import duckdb
import numpy as np
import pandas as pd

PRICE_MODEL: Literal["flat", "fee_model"] = "fee_model"

# How the fee model sets a ratio, for the texts that state the price basis (backtest report, rigor block).
FEE_MODEL_BASIS = "HistGradientBoosting median on log(fee/value) trained on fee-paid transfers before as_of"


VALUATION_LOOKBACK_DAYS = 365
MIN_FEE_SAMPLE = 100


def fee_sample(con: duckdb.DuckDBPyConnection, as_of: date) -> pd.DataFrame:
    """Fee-paid transfers before `as_of`, each with the as-of value at its own transfer date."""
    return con.execute(
        f"""
        with f as (
            select player_id, transfer_date, transfer_fee, from_club_id, to_club_id
            from transfers
            where transfer_fee > 0 and transfer_date < $as_of
        )
        select f.player_id, f.transfer_date, f.transfer_fee, f.from_club_id, f.to_club_id,
               v.date as valuation_date, v.market_value_in_eur as mv_eur,
               f.transfer_fee / v.market_value_in_eur as ratio
        from f join player_valuations v
          on v.player_id = f.player_id
         and v.date < f.transfer_date
         and v.date >= f.transfer_date - interval {VALUATION_LOOKBACK_DAYS} day
         and v.market_value_in_eur > 0
        qualify row_number() over (
            partition by f.player_id, f.transfer_date, f.from_club_id, f.to_club_id, f.transfer_fee
            order by v.date desc) = 1
        order by f.transfer_date, f.player_id
        """,
        {"as_of": as_of},
    ).df()


def fee_value_ratio(con: duckdb.DuckDBPyConnection, as_of: date) -> float:
    """Median fee / as-of value over fee-paid transfers before `as_of`."""
    s = fee_sample(con, as_of)
    if len(s) < MIN_FEE_SAMPLE:
        raise ValueError(f"only {len(s)} fee-paid transfers with a prior valuation before {as_of}; need {MIN_FEE_SAMPLE}")
    return float(s["ratio"].median())


def price_eur(mv_eur: float, ratio: float) -> float:
    """The price proxy: as-of market value times the fee/value ratio."""
    return mv_eur * ratio


def _seller_features(con: duckdb.DuckDBPyConnection, frame: pd.DataFrame, as_of: date, cache: bool) -> pd.DataFrame:
    """age, mv_eur, seller league and strength, sub_position per row of `frame` at `as_of`.

    `frame` needs player_id, mv_eur, club_id and league_id (the as-of club and its league, as
    `asof.mv_as_of` and the pool give them). age, sub_position and club_strength are read from
    the frame when present (the pool), else looked up at as_of with the pool's definitions.
    """
    from backend.data.fee_model import club_strength, player_bio

    x = frame.reset_index(drop=True)
    if "age" not in x or "sub_position" not in x:
        bio = player_bio(con, x["player_id"]).set_index("player_id")
        pid = x["player_id"].astype(int)
        x = x.assign(
            sub_position=pid.map(bio["sub_position"]),
            age=(pd.Timestamp(as_of) - pd.to_datetime(pid.map(bio["date_of_birth"]))).dt.days / 365.25,
        )
    if "club_strength" not in x:
        cs = club_strength(con, as_of, cache).set_index("club_id")["club_strength"]
        x = x.assign(club_strength=x["club_id"].map(cs))
    return pd.DataFrame(
        {
            "player_id": x["player_id"].astype("int64"),
            "age": x["age"].astype(float),
            "mv_eur": x["mv_eur"].astype(float),
            "seller_league": x["league_id"].astype(object),
            "seller_strength": x["club_strength"].astype(float),
            "sub_position": x["sub_position"].astype(object),
            "contract_years_left": np.nan,
        }
    )


def _with_buyer(con: duckdb.DuckDBPyConnection, feats: pd.DataFrame, buyer, as_of: date, cache: bool) -> pd.DataFrame:
    """Add buyer_league and buyer_strength for a per-row buyer club id (NaN where the id is missing)."""
    from backend.data.fee_model import club_strength

    cs = club_strength(con, as_of, cache).set_index("club_id")
    b = pd.Series(np.asarray(buyer, dtype=float), index=feats.index)
    return feats.assign(
        buyer_league=b.map(cs["league_id"]).astype(object).where(b.notna(), None),
        buyer_strength=b.map(cs["club_strength"]).astype(float),
    )


def model_ratio(
    con: duckdb.DuckDBPyConnection,
    frame: pd.DataFrame,
    as_of: date,
    buyer_club_id=None,
    cache: bool = True,
) -> np.ndarray:
    """Fee model ratio per row of `frame` at `as_of` (see `_seller_features` for the columns needed).

    `buyer_club_id`: one club id for every row, or one per row. The buyer's league and strength
    are read at as_of from `asof.club_strength_as_of`. None (or NaN) leaves both buyer features
    missing, which the model reads like a buyer outside the covered leagues.
    """
    from backend.data.fee_model import fit_fee_model

    if len(frame) == 0:
        return np.array([], dtype=float)
    feats = _seller_features(con, frame, as_of, cache)
    if buyer_club_id is None or np.ndim(buyer_club_id) == 0:
        buyer = np.full(len(feats), np.nan if buyer_club_id is None else float(buyer_club_id))
    else:
        buyer = np.asarray(buyer_club_id, dtype=float)
    feats = _with_buyer(con, feats, buyer, as_of, cache)
    return fit_fee_model(con, as_of, cache=cache).predict_ratio(feats)


def ratio_for(
    con: duckdb.DuckDBPyConnection, frame: pd.DataFrame, as_of: date, buyer_club_id: int | None = None
) -> float | np.ndarray:
    """The fee/value ratio `PRICE_MODEL` selects: one float (flat) or one ratio per row (fee_model)."""
    if PRICE_MODEL == "flat":
        return fee_value_ratio(con, as_of)
    if PRICE_MODEL == "fee_model":
        return model_ratio(con, frame, as_of, buyer_club_id)
    raise ValueError(f"unknown PRICE_MODEL {PRICE_MODEL!r}")


def proxy_price(
    con: duckdb.DuckDBPyConnection, player_ids: list[int], as_of: date, buyer_club_id: int | None = None
) -> pd.DataFrame:
    """Proxy price for given players at `as_of`, bought by `buyer_club_id` (fee model only).

    Columns player_id, valuation_date, mv_eur, club_id, club_name, league_id, ratio, price_eur.
    The flat ratio ignores the buyer.
    """
    from backend.data.asof import mv_as_of

    mv = mv_as_of(con, player_ids, as_of)
    ratio = ratio_for(con, mv, as_of, buyer_club_id)
    mv["ratio"] = ratio
    mv["price_eur"] = price_eur(mv["mv_eur"].astype(float), ratio)
    return mv
