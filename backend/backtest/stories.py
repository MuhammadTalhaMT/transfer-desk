"""Replay stories: one real signing from the backtest beside the agent's pick at the same budget.

Every story is one sign_one row of reports/backtest_cases.parquet (written by run.py). The row holds the
question (window, buying club, position, the real signing's proxied price as the budget, the real fee as a
check when one was recorded), the agent's decision and both outcomes. This module adds the value path each player took, read from
real `player_valuations` rows through the data layer (`asof.player_history`), so the page can draw it.

Two kinds of read, kept apart as in the backtest:
- Decision side: the start value is the latest valuation strictly before `as_of`, the same row the pool and
  the price proxy priced with. The agent's pick itself was made by run.py on rows dated before `as_of`;
  tests/backtest/test_backtest.py::test_window_uses_asof_only checks that.
- Outcome side (hindsight, shown only after the jump): valuations dated on or after `as_of`, up to the end of
  the backtest's 24-month window (`cohorts.growth_window`). The end value is the latest valuation before that
  window closes, valid only when dated on or after it opens; none means the player left the covered leagues.
  That is `cohorts._growth`'s rule, so `log_growth` here equals the parquet's `*_log_growth`.

Featured stories follow one stated rule that never reads an outcome: the most expensive real signing (by the
real fee, `fee_check`) in each summer window, ties broken by the lowest player_id, then to_club_id.
"""

from __future__ import annotations

import math
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from backend.data.asof import player_history
from backend.data.duck import data_version_of
from backend.models.cohorts import growth_window

CASES_NAME = "backtest_cases.parquet"
SEARCH_LIMIT = 30
HISTORY_DAYS = 365  # the chart shows the year of valuations the agent could see before as_of
LEAK_TEST = "tests/backtest/test_backtest.py::test_window_uses_asof_only"

_cases_cache: dict[tuple[str, float], pd.DataFrame] = {}
_path_cache: dict[tuple[str, int, date], dict] = {}


# ---------------------------------------------------------------- cases


def story_key(row: Any) -> str:
    """"2020-07-01-170527-631": window as_of, the real signing's player_id, the buying club's id."""
    return f"{str(row['as_of'])[:10]}-{int(row['player_id'])}-{int(row['to_club_id'])}"


def parse_key(key: str) -> tuple[date, int, int]:
    parts = str(key).split("-")
    if len(parts) != 5:
        raise ValueError(f"not a story key: {key!r}")
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2])), int(parts[3]), int(parts[4])
    except ValueError:
        raise ValueError(f"not a story key: {key!r}") from None


def _fold(s: Any) -> str:
    """Lower case without accents, so "mbappe" finds "Mbappé"."""
    t = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def load_cases(path: Path) -> pd.DataFrame:
    """The sign_one rows of backtest_cases.parquet with a `key` column. Cached per file and mtime.

    Raises FileNotFoundError when the file is missing (the page then shows its empty state).
    """
    path = Path(path)
    stamp = (str(path), path.stat().st_mtime)
    if stamp not in _cases_cache:
        raw = pd.read_parquet(path)
        df = raw[raw["problem_type"] == "sign_one"].copy()
        df = df[df["player_id"].notna()]
        df["key"] = [story_key(r) for r in df[["as_of", "player_id", "to_club_id"]].to_dict("records")]
        df["_q"] = [_fold(f"{a} {b} {c}") for a, b, c in zip(df["name"], df["agent_name"].fillna(""), df["to_club_name"])]
        df["_club"] = df["to_club_name"].map(_fold)
        df["_player"] = [_fold(f"{a} {b}") for a, b in zip(df["name"], df["agent_name"].fillna(""))]
        _cases_cache.clear()
        _cases_cache[stamp] = df.reset_index(drop=True)
    return _cases_cache[stamp]


def _flag(v: Any, default: bool) -> bool:
    """A 0/1 or bool cell; `default` when missing (rows from before the column existed)."""
    return default if _num(v) is None else bool(_num(v))


def _fee(v: Any) -> float | None:
    """The real fee, or None when none was recorded (free, loan, undisclosed or no transfers row: NaN or 0)."""
    f = _num(v)
    return f if f is not None and f > 0 else None


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _result(row: Any) -> str:
    """same, agent, club, tie or none: who grew more over 24 months. A pick that left counts as a loss, as in
    the backtest's leavers-lost view."""
    if _num(row.get("agent_id")) is None:
        return "none"
    if int(row["agent_id"]) == int(row["player_id"]):
        return "same"
    a, c = _num(row.get("agent_log_growth")), _num(row.get("actual_log_growth"))
    if a is None and c is None:
        return "none"
    if a is None:
        return "club"
    if c is None:
        return "agent"
    if abs(a - c) < 1e-12:
        return "tie"
    return "agent" if a > c else "club"


def _growth_pct(lg: Any) -> float | None:
    v = _num(lg)
    return None if v is None else math.expm1(v)


def _summary(row: Any) -> dict:
    return {
        "key": row["key"],
        "as_of": str(row["as_of"])[:10],
        "year": int(str(row["as_of"])[:4]),
        "name": row["name"],
        "to_club_name": row["to_club_name"],
        "sub_position": row["sub_position"],
        "fee_check": _fee(row["fee_check"]),
        "budget_eur": int(row["budget_eur"]),
        "agent_name": row["agent_name"] if isinstance(row["agent_name"], str) else None,
        "club_growth": _growth_pct(row["actual_log_growth"]),
        "agent_growth": _growth_pct(row["agent_log_growth"]),
        "club_left": bool(_num(row["actual_left"]) == 1.0),
        "agent_left": bool(_num(row["agent_left"]) == 1.0),
        "result": _result(row),
    }


def featured(cases: pd.DataFrame) -> list[dict]:
    """One story per window: the most expensive real signing by fee_check, whatever happened afterwards.
    Ties: lowest player_id, then lowest to_club_id. Sorted by window."""
    out = []
    for as_of, win in cases.groupby("as_of", sort=True):
        top = win.sort_values(["fee_check", "player_id", "to_club_id"], ascending=[False, True, True]).iloc[0]
        out.append(_summary(top))
    return out


def search(
    cases: pd.DataFrame,
    club: str | None = None,
    player: str | None = None,
    window: int | None = None,
    position: str | None = None,
    limit: int = SEARCH_LIMIT,
) -> tuple[list[dict], int]:
    """Questions the agent answered (status optimal), filtered; picks that left the covered leagues stay in.

    `player` matches the real signing or the agent's pick, `club` the buying club; both ignore case and
    accents. Sorted by real fee, highest first, then key. Returns (first `limit` rows, total matches).
    """
    df = cases[cases["status"] == "optimal"]
    if club and club.strip():
        df = df[df["_club"].str.contains(_fold(club.strip()), regex=False)]
    if player and player.strip():
        df = df[df["_player"].str.contains(_fold(player.strip()), regex=False)]
    if window:
        df = df[df["as_of"] == f"{int(window)}-07-01"]
    if position:
        df = df[df["sub_position"] == position]
    df = df.sort_values(["fee_check", "key"], ascending=[False, True])
    return [_summary(r) for _, r in df.head(max(0, int(limit))).iterrows()], int(len(df))


def windows(cases: pd.DataFrame) -> list[int]:
    return sorted({int(str(a)[:4]) for a in cases["as_of"]})


def positions(cases: pd.DataFrame) -> list[str]:
    return sorted(str(p) for p in cases["sub_position"].dropna().unique())


# ---------------------------------------------------------------- value path


def value_path(con: duckdb.DuckDBPyConnection, player_id: int, as_of: date) -> dict:
    """The player's market value from `as_of` to the end of the 24-month window, from dated rows only.

    Keys: start ({date, value, club_name}: the latest valuation before as_of, the decision's value), before (the
    valuations dated in the HISTORY_DAYS before as_of: what the agent could see), after (the
    valuations dated in [as_of, window close), in date order: outcome rows), end (the 24-month value, or None
    when he left the covered leagues), left, log_growth (ln(end / start), None when left), window_lo,
    window_hi (the dates the 24-month value may carry: [lo, hi)).
    """
    dv = data_version_of(con)
    ck = (dv, int(player_id), as_of)
    if ck in _path_cache:
        return _path_cache[ck]
    lo, hi_excl, _ = growth_window(as_of, None)
    # Outcome read: rows dated before the window closes. Rows on or after as_of are hindsight.
    vals = player_history(con, int(player_id), hi_excl)["valuations"]

    def pt(v: dict) -> dict:
        return {"date": v["date"], "value": float(v["mv_eur"]), "club_name": v.get("club_name")}

    before = [v for v in vals if v["date"] < as_of and v["mv_eur"] is not None]
    seen = [pt(v) for v in before if v["date"] >= as_of - timedelta(days=HISTORY_DAYS)]
    after = [pt(v) for v in vals if as_of <= v["date"] < hi_excl and v["mv_eur"] is not None]
    start = pt(before[-1]) if before else None
    last = pt(vals[-1]) if vals and vals[-1]["mv_eur"] is not None else None
    end = last if last and last["value"] > 0 and last["date"] >= lo else None
    log_growth = math.log(end["value"] / start["value"]) if end and start and start["value"] > 0 else None
    out = {
        "start": start,
        "before": seen,
        "after": after,
        "end": end,
        "left": end is None,
        "log_growth": log_growth,
        "window_lo": lo,
        "window_hi": hi_excl,
    }
    _path_cache[ck] = out
    return out


# ---------------------------------------------------------------- one story


def _season(as_of: date) -> str:
    return f"{as_of.year}/{(as_of.year + 1) % 100:02d}"


def _side(con, row: Any, side: str, as_of: date) -> dict | None:
    pid_col, name_col = ("player_id", "name") if side == "club" else ("agent_id", "agent_name")
    pid = _num(row.get(pid_col))
    if pid is None:
        return None
    pfx = "actual" if side == "club" else "agent"
    path = value_path(con, int(pid), as_of)
    d = {
        "player_id": int(pid),
        "name": row[name_col],
        "price_eur": _num(row["actual_price_eur"] if side == "club" else row["agent_price_eur"]),
        "path": path,
        "log_growth": _num(row.get(f"{pfx}_log_growth")),
        "growth": _growth_pct(row.get(f"{pfx}_log_growth")),
        "left": bool(_num(row.get(f"{pfx}_left")) == 1.0),
        "minutes_share": _num(row.get(f"{pfx}_minutes_share")),
        "club_then": path["start"]["club_name"] if path["start"] else None,
        "club_after": path["end"]["club_name"] if path["end"] else None,
    }
    if side == "agent":
        d |= {
            "p_beat": _num(row.get("agent_p_beat")),
            "q10": _growth_pct(row.get("agent_q10")),
            "q50": _growth_pct(row.get("agent_q50")),
            "q90": _growth_pct(row.get("agent_q90")),
        }
    else:
        d["in_pool"] = bool(_num(row.get("actual_in_pool")) == 1.0)
    return d


def story(con: duckdb.DuckDBPyConnection, cases: pd.DataFrame, key: str) -> dict:
    """Everything one replay shows. KeyError when no sign_one row has that key."""
    hit = cases[cases["key"] == key]
    if hit.empty:
        raise KeyError(key)
    row = hit.iloc[0].to_dict()
    as_of = date.fromisoformat(str(row["as_of"])[:10])
    club, agent = _side(con, row, "club", as_of), _side(con, row, "agent", as_of)
    lo, hi_excl, _ = growth_window(as_of, None)
    return {
        "key": key,
        "as_of": as_of,
        "year": as_of.year,
        "season": _season(as_of),
        "transfer_date": str(row["transfer_date"])[:10],
        "to_club_id": int(row["to_club_id"]),
        "to_club_name": row["to_club_name"],
        "buyer_league": row["buyer_league"] if isinstance(row["buyer_league"], str) else None,
        "sub_position": row["sub_position"],
        "budget_eur": int(row["budget_eur"]),
        "fee_eur": _fee(row["fee_check"]),
        # how the move was found: a `transfers` row, or only a first league appearance (appearances table)
        "has_transfer_row": _flag(row.get("has_transfer_row"), default=True),
        "detected_by": row.get("detected_by") if isinstance(row.get("detected_by"), str) else None,
        "n_affordable": int(row["n_affordable"]) if _num(row.get("n_affordable")) is not None else None,
        "status": row["status"],
        "same_player": bool(agent and agent["player_id"] == club["player_id"]),
        "winner": _result(row),
        "club": club,
        "agent": agent,
        "window_lo": lo,
        "window_hi": hi_excl,
        "data_version": data_version_of(con),
        "case_data_version": row.get("data_version"),
        "leak_test": LEAK_TEST,
    }


def chart_data(s: dict) -> dict:
    """The story's value paths as JSON-safe data for the page's chart (dates as ISO strings, no NaN)."""

    def pts(side: dict | None) -> dict | None:
        if not side:
            return None
        p = side["path"]
        start = p["start"]
        return {
            "name": side["name"],
            "start": {"d": start["date"].isoformat(), "v": start["value"]} if start else None,
            "before": [{"d": x["date"].isoformat(), "v": x["value"]} for x in p["before"]],
            "after": [{"d": x["date"].isoformat(), "v": x["value"]} for x in p["after"]],
            "end": {"d": p["end"]["date"].isoformat(), "v": p["end"]["value"]} if p["end"] else None,
            "left": p["left"],
        }

    return {
        "as_of": s["as_of"].isoformat(),
        "window_lo": s["window_lo"].isoformat(),
        "window_hi": s["window_hi"].isoformat(),
        "same": s["same_player"],
        "club": pts(s["club"]),
        "agent": pts(s["agent"]),
    }


# ---------------------------------------------------------------- headline


def headline(raw: dict) -> dict | None:
    """The sign_one headline from reports/backtest.json: agent against the clubs' real signings. None when the
    report lacks it."""
    try:
        so = raw["headline"]["sign_one"]
        comp = raw["panel"]["comparison"]
        avs = comp["agent_vs_actual"]
        return {
            "agent_growth": so["agent"]["growth"],
            "actual_growth": so["actual"]["growth"],
            "agent_beat": so["agent"]["beat_rate"],
            "actual_beat": so["actual"]["beat_rate"],
            "agent_valued": so["agent"].get("valued"),
            "actual_valued": so["actual"].get("valued"),
            "growth_diff": avs["growth"],
            "beat_diff": avs["beat_rate"],
            "years": comp["headline_years"],
            "questions": comp["questions"],
            "clusters": comp.get("clusters"),
            "method": comp["method"],
            "source": comp.get("source"),
            "data_version": raw.get("data_version"),
            "generated": (raw.get("report") or {}).get("generated"),
        }
    except (KeyError, TypeError):
        return None
