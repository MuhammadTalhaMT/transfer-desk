"""The one builder for a `shortlist_to_club` payload, read from a stored run.

The ask (`backend/api/context.py`), the MCP server (`backend/mcp_server/server.py`) and the watch replay
(`backend/scheduler/replay.py`) all queue the same kind of draft. Each figure comes from the run's stored
solution row, so the three never disagree on a price.

A single pick keeps the flat keys the queue, the outbox file and memory read (`player_id`, `player_name`,
`price_eur`, `p_beat_pool`). A squad has no single price: it lists each pick with its own price and adds
`total_price_eur`, and its reason names every price and the total, because the outbox file prints the
reason but has no row for per-pick prices.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.agent.spec import Spec
from backend.store import repo

KIND = "shortlist_to_club"

# Keys every caller's payload shares for the same stored run (the callers add their own on top).
SHARED_KEYS = (
    "run_id", "solution_id", "spec_id", "data_version", "as_of", "player_ids", "picks", "player_name",
    "player_id", "price_eur", "p_beat_pool", "total_price_eur",
)  # fmt: skip


def positions(spec: Spec) -> str:
    return ", ".join(f"{s.count} x {s.position}" if s.count > 1 else s.position for s in spec.constraints.slots)


def eur(v: float) -> str:
    return f"EUR {v:,.0f}"


def stored_answer(con: sqlite3.Connection, run_id: int) -> tuple[repo.RunRow, Spec, repo.SolutionRow] | None:
    """The run, its spec and its latest solution row, or None when there is no optimal answer with picks."""
    run = repo.get_run(con, run_id)
    if run is None or not run.spec_id:
        return None
    spec = repo.get_spec(con, run.spec_id)
    srow = repo.latest_solution_for_spec(con, run.spec_id)
    if spec is None or srow is None or srow.solution.status != "optimal" or not srow.solution.picks:
        return None
    return run, spec, srow


def shortlist_payload(
    con: sqlite3.Connection,
    run_id: int,
    *,
    source: str | None = None,
    title: str | None = None,
    reason: str | None = None,
) -> dict[str, Any] | None:
    """The `shortlist_to_club` payload for the stored answer of `run_id`, or None when it has no picks.

    `title` and `reason` are the caller's words; a default is used when omitted. For a squad the reason
    always ends with each pick's price and the total.
    """
    found = stored_answer(con, run_id)
    if found is None:
        return None
    run, spec, srow = found
    picks = [
        {
            "player_id": int(p.player_id), "name": p.name, "sub_position": p.sub_position, "price_eur": round(p.price_eur),
            "ev_eur": round(p.ev_eur), "p_fit": round(p.p_fit, 3), "p_beat_pool": round(p.p_beat_pool, 3),
            "citations": [c.model_dump(mode="json") for c in p.citations],
        }
        for p in srow.solution.picks
    ]  # fmt: skip
    names = ", ".join(p["name"] for p in picks)
    lead = reason or f"Answer as of {spec.as_of.isoformat()}, budget {eur(spec.constraints.budget_eur)}."
    payload: dict[str, Any] = {}
    if source:
        payload["source"] = source
    payload |= {
        "run_id": run_id, "solution_id": srow.id, "spec_id": run.spec_id, "data_version": run.data_version,
        "as_of": spec.as_of.isoformat(), "title": title or f"Send the {positions(spec)} shortlist to the club: {names}",
        "player_ids": [p["player_id"] for p in picks], "picks": picks, "player_name": names,
    }  # fmt: skip
    if len(picks) == 1:
        top = picks[0]
        payload |= {"player_id": top["player_id"], "price_eur": top["price_eur"], "p_beat_pool": top["p_beat_pool"],
                    "reason": lead}  # fmt: skip
    else:
        total = sum(p["price_eur"] for p in picks)
        each = "; ".join(f"{p['name']} {eur(p['price_eur'])}" for p in picks)
        payload |= {"total_price_eur": total, "reason": f"{lead} Prices: {each}; total {eur(total)}."}
    return payload
