"""Evidence behind "Will he settle in?": the range on the adaptation rate, the same rate from every other
source league into the target, and named past movers. Read-only over backend/data/adaptation.py.

- Range. The shown rate is the shrunk rate (k + 20 p0) / (n + 20). That is the mean of the Beta posterior
  Beta(k + 20 p0, n - k + 20 (1 - p0)) from a Beta(20 p0, 20 (1 - p0)) prior and k of n movers, so the range
  is that posterior's 10th to 90th percentile (80%, the same level as the value range on the pick card). It
  needs only the stored rate and n: a = rate (n + 20), b = (1 - rate) (n + 20). A Wilson interval on k / n
  was not used: it is centred on the raw share, so for small n it can exclude the shrunk figure shown beside
  it (3 of 3 gives a Wilson 80% lower bound near 65% against a shown 52%).
- Comparison. `adaptation_table` for the target as of the run, one row per source league with n >= 20
  (COMPARE_MIN_N, equal to the prior strength, so the data outweighs the prior), plus the player's own
  source at any n.
- Examples. The three most recent movers (latest transfer_date, then player_id) from each source, with their
  target-league minutes in that first season. Names from `players.name`, clubs from the transfer row.

Everything is computed from `adaptation_movers(con, target, as_of)`, so only moves whose season finished
before as_of count, and it is cached per (data version, target league, as_of). The caller shows the comparison
and the names only when that data version is the run's own.
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from datetime import date

import pandas as pd

from backend.data.adaptation import MIN_MINUTES, NONE_LEAGUE, PRIOR_STRENGTH, adaptation_movers
from backend.data.duck import data_version_of
from backend.tools import registry

RANGE_LEVEL = 0.80
COMPARE_MIN_N = PRIOR_STRENGTH
EXAMPLES = 3


def rate_range(rate: float | None, n: int | None, level: float = RANGE_LEVEL) -> tuple[float, float] | None:
    """The central `level` interval of the Beta posterior whose mean is the shrunk `rate` over `n` movers."""
    if rate is None or n is None or not isinstance(rate, (int, float)) or not isinstance(n, (int, float)):
        return None
    if not (math.isfinite(rate) and math.isfinite(n)) or n <= 0 or not 0 < rate < 1:
        return None
    from scipy.special import betaincinv  # scipy ships with scikit-learn

    w = float(n) + PRIOR_STRENGTH
    a, b = rate * w, (1 - rate) * w
    tail = (1 - level) / 2
    return float(betaincinv(a, b, tail)), float(betaincinv(a, b, 1 - tail))


def _examples(con, top: pd.DataFrame, as_of: date) -> dict[str, list[dict]]:
    if top.empty:
        return {}
    keys = top[["player_id", "transfer_date", "to_club_id", "from_club_id"]].copy()
    con.register("settle_keys", keys)
    names = con.execute(
        """
        select k.player_id, k.transfer_date, p.name,
               coalesce(t.from_club_name, cf.name) as from_club, coalesce(t.to_club_name, ct.name) as to_club
        from settle_keys k
        left join players p on p.player_id = k.player_id
        left join (select player_id, transfer_date, to_club_id, any_value(from_club_name) as from_club_name,
                          any_value(to_club_name) as to_club_name
                   from transfers where transfer_date < $as_of group by all) t
          on t.player_id = k.player_id and t.transfer_date = k.transfer_date and t.to_club_id = k.to_club_id
        left join clubs cf on cf.club_id = k.from_club_id
        left join clubs ct on ct.club_id = k.to_club_id
        """,
        {"as_of": as_of},
    ).df()
    con.unregister("settle_keys")
    names["transfer_date"] = pd.to_datetime(names["transfer_date"]).dt.date
    look = {(int(r.player_id), r.transfer_date): r for r in names.itertuples()}
    out: dict[str, list[dict]] = {}
    for r in top.itertuples():
        td = pd.Timestamp(r.transfer_date).date()
        nm = look.get((int(r.player_id), td))
        out.setdefault(r.source_league, []).append({
            "player_id": int(r.player_id), "name": (nm.name if nm is not None else None) or f"Player {int(r.player_id)}",
            "transfer_date": td, "season": int(r.season),
            "from_club": nm.from_club if nm is not None and isinstance(nm.from_club, str) else None,
            "to_club": nm.to_club if nm is not None and isinstance(nm.to_club, str) else None,
            "minutes": int(r.minutes), "reached": bool(r.minutes >= MIN_MINUTES),
        })  # fmt: skip
    return out


_CACHE_MAX = 64
_cache: OrderedDict[tuple[str, str, date], dict] = OrderedDict()
_cache_lock = threading.Lock()
cache_stats = {"hits": 0, "misses": 0}


def _compute(con, target: str, as_of: date) -> dict:
    m = adaptation_movers(con, target, as_of)
    if m.empty:
        return {"p0": None, "n": 0, "rows": [], "examples": {}}
    p0 = float(m["reached_900"].mean())
    t = m.groupby("source_league")["reached_900"].agg(n="size", k="sum").reset_index()
    rows = [{"source": r.source_league, "n": int(r.n), "k": int(r.k),
             "rate": (int(r.k) + PRIOR_STRENGTH * p0) / (int(r.n) + PRIOR_STRENGTH)} for r in t.itertuples()]  # fmt: skip
    m = m.sort_values(["transfer_date", "player_id"], ascending=False)
    top = m.groupby("source_league", sort=False).head(EXAMPLES)
    return {"p0": p0, "n": len(m), "rows": rows, "examples": _examples(con, top, as_of)}


def move_history(target: str, as_of: date) -> dict:
    """{version, p0, n, rows [{source, n, k, rate}], examples {source: [mover, ...]}} for movers into `target`
    before as_of. The data version and the data are read through one cursor, so `version` names the snapshot
    the figures came from even if the active snapshot is switched mid-call."""
    con = registry.duck()
    try:
        version = data_version_of(con)
        key = (version, target, as_of)
        with _cache_lock:
            hit = _cache.get(key)
            if hit is not None:
                _cache.move_to_end(key)
                cache_stats["hits"] += 1
                return hit
        out = {"version": version, **_compute(con, target, as_of)}
    finally:
        con.close()
    with _cache_lock:
        cache_stats["misses"] += 1
        _cache[key] = out
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return out


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def source_key(league_id: str | None) -> str:
    return league_id or NONE_LEAGUE
