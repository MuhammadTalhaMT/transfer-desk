"""Golden flat-price window: a plain, exact JSON form of one `WindowResult`, and the saved fixture.

`golden_payload` turns a window into JSON-able data with no loss: floats keep their exact repr, NaN
is the string "nan", and the large numeric parts (the random draw matrices, the ECE frames) are
replaced by a SHA-256 of their bytes or row hashes with their shape and dtype. Two windows are equal
here only if every case, squad, metric, count and random draw is equal.

What it pins: one window (as of 2021-07-01), its first 8 sign_one questions (all optimal) and its
first club-window, under the flat ratio. What it does not pin: the infeasible and empty_pool paths
(no such question in this slice), the sweep's variant pools (`agent_min_minutes`, `horizon_days`),
other windows, and `bundle_info`. Those rest on their own tests in test_backtest.py and test_sweep.py.

Regenerate (only when a change to the flat backtest is intended, and say so in the commit):

    env -u ANTHROPIC_API_KEY uv run python -m tests.backtest.golden
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

FIXTURE = Path(__file__).parent / "fixtures" / "golden_flat_2021.json"
AS_OF = date(2021, 7, 1)
LIMIT = 8
SQUAD_LIMIT = 1
FIELDS = ("as_of", "data_version", "cases", "squads", "metrics", "squad_metrics", "calibration", "coverage",
          "counts", "random", "ece_data", "squad_random", "season_median_log_growth", "random_seed", "weight_grid")
ROW_LIMIT = 200  # frames longer than this are stored as a hash of their rows


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def plain(x):
    """`x` as exact JSON-able data (see the module docstring)."""
    if isinstance(x, pd.DataFrame):
        head = {"columns": [str(c) for c in x.columns], "dtypes": [str(t) for t in x.dtypes], "n": len(x)}
        if len(x) > ROW_LIMIT:
            return head | {"rows_sha256": _sha(pd.util.hash_pandas_object(x, index=True).to_numpy().tobytes())}
        return head | {"index": plain(list(x.index)), "rows": [plain(list(r)) for r in x.itertuples(index=False, name=None)]}
    if isinstance(x, pd.Series):
        return plain(x.to_frame())
    if isinstance(x, np.ndarray):
        if x.dtype.kind in "biuf":
            return {"dtype": str(x.dtype), "shape": list(x.shape), "sha256": _sha(np.ascontiguousarray(x).tobytes())}
        return [plain(v) for v in x.tolist()]
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    if isinstance(x, np.generic):
        return plain(x.item())
    if isinstance(x, bool) or x is None or isinstance(x, (int, str)):
        return x
    if isinstance(x, float):
        return "nan" if math.isnan(x) else x
    if isinstance(x, (pd.Timestamp, datetime, date)):
        return x.isoformat()
    if x is pd.NaT or x is pd.NA:
        return str(x)
    return {"repr": repr(x)}


def golden_payload(window) -> dict:
    """The compared fields of a `WindowResult`, as exact JSON-able data. Excludes `seconds` (wall
    time) and `bundle_info` (training diagnostics, checked by the model tests)."""
    return json.loads(json.dumps({f: plain(getattr(window, f)) for f in FIELDS}))


def main() -> None:
    import backend.data.price as price
    from backend.backtest.run import run_window
    from backend.data.duck import open_duck

    price.PRICE_MODEL = "flat"
    con = open_duck()
    try:
        w = run_window(con, AS_OF, limit=LIMIT, squad_limit=SQUAD_LIMIT)
    finally:
        con.close()
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(golden_payload(w), indent=1, sort_keys=True) + "\n")
    print(f"wrote {FIXTURE} ({FIXTURE.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
