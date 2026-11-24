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
"""

from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd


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


def proxy_price(con: duckdb.DuckDBPyConnection, player_ids: list[int], as_of: date) -> pd.DataFrame:
    """Proxy price for given players at `as_of`: columns player_id, mv_eur, valuation_date, ratio, price_eur."""
    from backend.data.asof import mv_as_of

    mv = mv_as_of(con, player_ids, as_of)
    ratio = fee_value_ratio(con, as_of)
    mv["ratio"] = ratio
    mv["price_eur"] = price_eur(mv["mv_eur"].astype(float), ratio)
    return mv
