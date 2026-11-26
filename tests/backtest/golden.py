"""Golden windows: a plain, exact JSON form of one `WindowResult`, and the saved fixtures (flat price and fee model).

`golden_payload` turns a window into JSON-able data with no loss: floats keep their exact repr, NaN
is the string "nan", and the large numeric parts (the random draw matrices, the ECE frames) are
replaced by a SHA-256 of their bytes or row hashes with their shape and dtype. Two windows are equal
here only if every case, squad, metric, count and random draw is equal.

What it pins: one window (as of 2021-07-01), its first 8 sign_one questions (all optimal) and its
first club-window, under the flat ratio (`FIXTURE`, `run_window`) and under the default per-buyer fee model
(`FEE_FIXTURE`, `fee_model_window`: the same decide and evaluate calls as tests/backtest/test_fee_pricing.py,
so `_buyer_prices`, `_priced` and the per-buyer columns are pinned). What it does not pin: the infeasible and
empty_pool paths (no such question in this slice), the sweep's variant pools (`agent_min_minutes`,
`horizon_days`), other windows, `bundle_info`, and the price_left cell (`run.LEFT_KEY` columns): that cell's
outcomes are not read on any window before its pre-registered test
(docs/superpowers/specs/2026-11-26-left-and-calibration-design.md), so they are left out of the payload and of
the fixtures. Those rest on their own tests in test_backtest.py, test_fee_pricing.py and test_sweep.py.

Both fixtures depend on the model code (backend/models, backend/data): a change there that moves the bundles
moves them, and they are regenerated with it.

Regenerate (only when a change to the backtest is intended, and say so in the commit):

    env -u ANTHROPIC_API_KEY uv run python -m tests.backtest.golden            # flat
    env -u ANTHROPIC_API_KEY uv run python -m tests.backtest.golden fee_model  # fee model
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
FEE_FIXTURE = Path(__file__).parent / "fixtures" / "golden_fee_model_2021.json"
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


def _without_left_cell(cases):
    """The cases frame without the price_left cell's columns (see the module docstring)."""
    from backend.backtest.run import LEFT_KEY

    if not isinstance(cases, pd.DataFrame):
        return cases
    return cases[[c for c in cases.columns if not str(c).startswith(f"{LEFT_KEY}_")]]


def golden_payload(window) -> dict:
    """The compared fields of a `WindowResult`, as exact JSON-able data. Excludes `seconds` (wall
    time), `bundle_info` (training diagnostics, checked by the model tests) and the price_left cell's
    case columns."""
    fields = {f: getattr(window, f) for f in FIELDS}
    fields["cases"] = _without_left_cell(fields["cases"])
    return json.loads(json.dumps({f: plain(v) for f, v in fields.items()}))


def fee_model_window(con):
    """(Decisions, WindowResult) of the golden slice under the fee model, decided and evaluated as
    tests/backtest/test_fee_pricing.py does. Sets `price.PRICE_MODEL` only for the run."""
    import backend.data.price as price
    from backend.backtest import run as bt_run
    from backend.backtest.windows import real_signings

    default = price.PRICE_MODEL
    price.PRICE_MODEL = "fee_model"
    try:
        dec = bt_run.decide_window(con, AS_OF, real_signings(con, AS_OF), limit=LIMIT, squad_limit=SQUAD_LIMIT)
        res = bt_run.evaluate_window(con, dec)
    finally:
        price.PRICE_MODEL = default
    return dec, res


def _write(path: Path, window) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(golden_payload(window), indent=1, sort_keys=True) + "\n")
    print(f"wrote {path} ({path.stat().st_size:,} bytes)")


def main(argv: list[str] | None = None) -> None:
    import sys

    import backend.data.price as price
    from backend.backtest.run import run_window
    from backend.data.duck import open_duck

    which = (argv if argv is not None else sys.argv[1:]) or ["flat"]
    if which[0] not in ("flat", "fee_model"):
        raise SystemExit("usage: python -m tests.backtest.golden [flat | fee_model]")
    con = open_duck()
    try:
        if which[0] == "flat":
            price.PRICE_MODEL = "flat"
            _write(FIXTURE, run_window(con, AS_OF, limit=LIMIT, squad_limit=SQUAD_LIMIT))
        else:
            _write(FEE_FIXTURE, fee_model_window(con)[1])
    finally:
        con.close()


if __name__ == "__main__":
    main()
