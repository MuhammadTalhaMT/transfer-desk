"""View data for the Transfer Agent chat column (partials/followup.html, partials/revision.html): the Before/After of a
re-solve, built from two stored runs, and the column's own context. No tool call and no new storage: every figure
is read from a stored solution and keeps the citations stored with it. Routes in backend/api/chat.py call these.

Before/After: the parent run's pick against the pick of the run that the follow-up's last successful
`resolve_with` step stored (followup.last_resolve_run). The tiles are price, value in two years (with its 80%
range), chance to beat the pool, chance he plays regularly, age and club; a tile is "changed" when its shown text
differs, so a change below the shown precision is not highlighted.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.agent import followup as fu
from backend.api import context as cx
from backend.store import repo


def _side(con, run_id: int) -> dict | None:
    """One stored run as the Before/After reads it, or None when it has no solved answer."""
    run = repo.get_run(con, run_id)
    if run is None or not run.spec_id:
        return None
    spec = repo.get_spec(con, run.spec_id)
    srow = repo.latest_solution_for_spec(con, run.spec_id)
    if spec is None or spec.status != "ok" or srow is None:
        return None
    payload = srow.payload if isinstance(srow.payload, dict) else {}
    view = payload.get("view") or {}
    sol = cx.solution_view(srow.solution, view.get("players"))
    return {"run": run, "spec": spec, "payload": payload, "sol": sol, "picks": sol.get("picks") or [],
            "prov": {"as_of": spec.as_of, "data_version": run.data_version, "model_bundle": view.get("model_bundle"),
                     "solver": None}}  # fmt: skip


def _player(p: dict, as_of: date) -> dict:
    return {
        "player_id": p.get("player_id"), "name": p.get("name") or "", "surname": p.get("surname") or cx.surname(p.get("name") or ""),
        "position": p.get("sub_position"), "club": p.get("club_name"), "league": p.get("league_name"), "age": p.get("age"),
        "price": p.get("price_eur"), "ev": p.get("ev_eur"), "lo": p.get("value_lo"), "hi": p.get("value_hi"),
        "p_beat": p.get("p_beat_pool"), "p_fit": p.get("p_fit"), "citations": p.get("citations") or [],
        "photo": cx.photo_view(p.get("player_id"), p.get("name") or "", as_of),
    }  # fmt: skip


def _tile(key: str, label: str, before: Any, after: Any, shown) -> dict:
    return {"key": key, "label": label, "before": before, "after": after, "changed": shown(before) != shown(after)}


def _total(picks: list[dict], key: str) -> float | None:
    vals = [p.get(key) for p in picks]
    return None if not vals or any(v is None for v in vals) else float(sum(vals))


def revision_view(con, before_run_id: int, after_run_id: int) -> dict | None:
    """Before/After of a re-solve: the pick of `before_run_id` (the conversation's root) against the pick of
    `after_run_id`. None when either run has no solved answer.

    Keys: before_run, after_run, change (what the re-solve changed, context.resolve_change), status (the new
    solution's), kind ("one": one pick each side; "many": several picks, compared as totals; "none": the re-solve
    picked nobody), same (the same players were picked), before and after ({players, names, price, ev, ...}),
    tiles [{key, label, before, after, changed}], prov_before and prov_after (for the source marks),
    after_proposal_id (the draft already filed for the new run, if any), before_proposal_id."""
    b, a = _side(con, before_run_id), _side(con, after_run_id)
    if b is None or a is None:
        return None
    bp, ap = b["picks"], a["picks"]
    before = [_player(p, b["spec"].as_of) for p in bp]
    after = [_player(p, a["spec"].as_of) for p in ap]
    out = {
        "before_run": before_run_id, "after_run": after_run_id,
        "change": cx.resolve_change(a["payload"].get("overrides"), a["spec"].constraints),
        "status": a["sol"].get("status"), "budget_after": a["spec"].constraints.budget_eur,
        "budget_before": b["spec"].constraints.budget_eur,
        "before": {"players": before, "names": cx._and([p["name"] for p in before]) if before else "nobody"},
        "after": {"players": after, "names": cx._and([p["name"] for p in after]) if after else "nobody"},
        "same": [p["player_id"] for p in before] == [p["player_id"] for p in after],
        "prov_before": b["prov"], "prov_after": a["prov"],
        "after_proposal_id": cx.ask_proposal_id(con, after_run_id),
        "before_proposal_id": cx.ask_proposal_id(con, before_run_id),
        "tiles": [],
    }  # fmt: skip
    if not after:
        out["kind"] = "none"
        return out
    money, pct = cx.money, cx.pct
    if len(before) == 1 and len(after) == 1:
        x, y = before[0], after[0]
        out["kind"] = "one"
        out["tiles"] = [
            _tile("price", "Price", x["price"], y["price"], money),
            _tile("ev", "Value in 2 years", x["ev"], y["ev"], money),
            _tile("p_beat", "Chance to beat the pool", x["p_beat"], y["p_beat"], pct),
            _tile("p_fit", "Plays regularly", x["p_fit"], y["p_fit"], pct),
            _tile("age", "Age", x["age"], y["age"], str),
            _tile("club", "Club", x["club"], y["club"], str),
        ]
    else:
        out["kind"] = "many"
        out["tiles"] = [
            _tile("price", "Total price", _total(bp, "price_eur"), _total(ap, "price_eur"), money),
            _tile("ev", "Total value in 2 years", _total(bp, "ev_eur"), _total(ap, "ev_eur"), money),
        ]
    return out


def _date_label(d: Any) -> str | None:
    return cx.day_label(d) if d is not None else None


def chat_view(con, card_run_id: int, *, offline: bool, decision_date: date | None = None,
              root: int | None = None) -> dict:  # fmt: skip
    """The column's context for the conversation that `card_run_id` belongs to (followup.chat_root).

    Keys: root (the run the conversation is keyed to), card_run (the run asked about), items (history_view, each
    with `revision`: revision_view of its last successful re-solve, or None), suggestions
    (followup.followup_suggestions, without the ones already asked), about ({run_id, pick, as_of, as_of_label,
    proposal_id}: the label "About R-0012"), clock_note (a line when the decision date differs from the run's
    as_of), offline. `root` overrides the lookup (a question posted to a run is answered on that run)."""
    root = fu.chat_root(con, card_run_id) if root is None else root
    items = fu.history_view(con, root)
    for it in items:
        rid = it.get("resolve_run_id")
        it["revision"] = revision_view(con, root, rid) if rid else None
    run = repo.get_run(con, root)
    spec = repo.get_spec(con, run.spec_id) if run is not None and run.spec_id else None
    srow = repo.latest_solution_for_spec(con, run.spec_id) if run is not None and run.spec_id else None
    sol = srow.solution if srow is not None else None
    payload = srow.payload if srow is not None and isinstance(srow.payload, dict) else {}
    curve = (payload.get("view") or {}).get("budget_curve")
    ok = spec is not None and spec.status == "ok" and sol is not None
    suggestions = fu.followup_suggestions(spec, sol, curve, offline=offline, asked=[it["question"] for it in items]) if ok else []
    picks = list(sol.picks) if ok else []
    as_of = spec.as_of if spec is not None else None
    clock_note = None
    if as_of is not None and decision_date is not None and decision_date != as_of:
        clock_note = (f"The decision date is now {_date_label(decision_date)}. This run was decided as of "
                      f"{_date_label(as_of)}, and the answers here use that date. Ask again on the Ask page for "
                      f"{_date_label(decision_date)}.")  # fmt: skip
    return {
        "root": root, "card_run": card_run_id, "items": items, "suggestions": suggestions, "offline": offline,
        "about": {"run_id": root, "pick": cx._and([p.name for p in picks]) if picks else None,
                  "as_of": as_of, "as_of_label": _date_label(as_of),
                  "proposal_id": cx.ask_proposal_id(con, root) if ok else None},
        "clock_note": clock_note,
    }  # fmt: skip
