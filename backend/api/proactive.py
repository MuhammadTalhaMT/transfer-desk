"""The Queue's view of the agent's proactive moment: what a watch noticed, and what that did to the answer.

A proposal filed by a watch re-solve (`backend/scheduler/replay.py`, payload key `watch_id`) is shown as
"The agent noticed": the pick the watch held before and the pick now, the dated rows that started the
re-solve in plain words (each with its table, key and date), and the score of both picks in both runs.
Every figure is read from stored rows: the two runs' stored solutions (`solutions.json`: the picks'
`objective_contrib`, then `top_alternatives`, `runner_up` and the chart's `view.pool_points.score_eur`)
and, for a valuation, the player's previous `player_valuations` row before the new one. Nothing here
recomputes a score or re-runs the solver.

The rows are what the agent saw between the two dates, not a proven cause: a re-solve at a later date
also moves every player's features (age, minutes window, days since valuation), so the copy says "what the
agent saw", never "because". Routes call `proposal_views`, `with_noticed` and `watch_checks`; the template
contract is the `noticed` key documented on `noticed_view`.
"""

from __future__ import annotations

import logging
from datetime import date

from backend.api import context as cx
from backend.store import repo
from backend.tools import registry

log = logging.getLogger(__name__)

EVENTS_SHOWN = 3  # pool rows written out when none of the picks has a row of its own
POOL_LISTED = 25  # stored pool rows listed under the disclosure (the payload keeps up to 25 events)


def money(v: float | int | None) -> str:
    """EUR 15.00M, EUR 850k: the same reading as macros.eur."""
    if v is None:
        return "n/a"
    a = abs(float(v))
    sign = "minus " if v < 0 else ""
    if a >= 1_000_000:
        return f"{sign}EUR {a / 1_000_000:.2f}M"
    if a >= 1_000:
        return f"{sign}EUR {a / 1_000:.0f}k"
    return f"{sign}EUR {a:.0f}"


def _possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def _cite(table: str, key: str, as_of: date | str, dv: str | None) -> dict:
    return {"table": table, "key": key, "as_of": str(as_of)[:10], "data_version": dv}


def event_view(cur, ev: dict, role: str, dv: str | None, seen_as_of: date | str) -> dict:
    """One stored event as a sentence with its citations. `role`: "old", "new" or "pool".

    A valuation names the player's previous row (the latest one dated before it), so "fell from X to Y" is
    two real rows, both cited. A transfer names its clubs and recorded fee.
    """
    pid, name, d = int(ev["player_id"]), ev.get("player_name") or f"Player {ev['player_id']}", ev["date"]
    who = name
    out = {"player_id": pid, "name": name, "date": d, "table": ev["table"], "role": role}
    if ev["table"] == "player_valuations":
        new = ev.get("market_value_eur")
        prior = cur.execute(
            "select cast(date as date), market_value_in_eur from player_valuations where player_id = ? "
            "and cast(date as date) < cast(? as date) order by date desc limit 1", [pid, d]).fetchone()  # fmt: skip
        cites = [_cite("player_valuations", f"player_id={pid},date={d}", seen_as_of, dv)]
        if prior is None or prior[1] is None:
            text = f"{_possessive(name)} first market value on record, {money(new)}, is dated {d}"
        else:
            pd_, pv = prior[0].isoformat(), float(prior[1])
            cites.insert(0, _cite("player_valuations", f"player_id={pid},date={pd_}", seen_as_of, dv))
            word = "rose" if new is not None and new > pv else "fell" if new is not None and new < pv else "stayed"
            text = (f"{_possessive(name)} market value {word} from {money(pv)} to {money(new)} on {d}" if word != "stayed"
                    else f"{_possessive(name)} market value was confirmed at {money(new)} on {d} (it was {money(pv)} from {pd_})")  # fmt: skip
        out |= {"text": text, "citations": cites, "amount_eur": new}
    else:
        fee, frm, to = ev.get("fee_eur"), ev.get("from_club") or "an unknown club", ev.get("to_club") or "an unknown club"
        tail = " (no fee recorded)" if fee is None else (" (fee recorded as EUR 0)" if fee == 0 else f" for {money(fee)}")
        out |= {"text": f"{who} moved from {frm} to {to} on {d}{tail}",
                "citations": [_cite("transfers", f"player_id={pid},transfer_date={d}", seen_as_of, dv)],
                "amount_eur": fee}  # fmt: skip
    return out


def _run_answer(con, run_id: int | None) -> dict | None:
    """A stored run's answer: as_of, picks [(id, name, contrib)], and every stored score by player id."""
    if not run_id:
        return None
    run = repo.get_run(con, run_id)
    if run is None or not run.spec_id:
        return None
    spec, srow = repo.get_spec(con, run.spec_id), repo.latest_solution_for_spec(con, run.spec_id)
    if spec is None or srow is None:
        return None
    pl = srow.payload if isinstance(srow.payload, dict) else {}
    scores: dict[int, float] = {}
    for p in (pl.get("view") or {}).get("pool_points") or []:  # the chart's points: optional, older runs lack it
        if p.get("player_id") is not None and p.get("score_eur") is not None:
            scores[int(p["player_id"])] = float(p["score_eur"])
    for p in (pl.get("top_alternatives") or []) + ([pl["runner_up"]] if isinstance(pl.get("runner_up"), dict) else []):
        if p.get("player_id") is not None and p.get("objective_contrib") is not None:
            scores[int(p["player_id"])] = float(p["objective_contrib"])
    picks = [(int(p.player_id), p.name, float(p.objective_contrib)) for p in srow.solution.picks]
    for pid, _, c in picks:
        scores[pid] = c
    return {"run_id": run_id, "as_of": spec.as_of.isoformat(), "picks": picks, "scores": scores,
            "data_version": run.data_version, "status": srow.solution.status}  # fmt: skip


def _side(ans: dict | None, names: list[str]) -> dict:
    if ans is None:
        return {"names": names, "shirts": [cx.surname(n) for n in names], "run_id": None, "as_of": None, "score": None,
                "data_version": None}  # fmt: skip
    ns = [n for _, n, _ in ans["picks"]] or names
    return {"names": ns, "shirts": [cx.surname(n) for n in ns], "run_id": ans["run_id"], "as_of": ans["as_of"],
            "score": sum(c for _, _, c in ans["picks"]) if ans["picks"] else None,
            "data_version": ans["data_version"]}  # fmt: skip


def noticed_view(con, p: repo.ProposalRow) -> dict | None:
    """The `noticed` block for a proposal a watch filed, or None for any other proposal.

    {watch_id, trigger ("event" | "schedule"), kind ("changed" | "renew" | "alert"), interval (from, to) or None,
     as_of, before and after: {names, shirts, run_id, as_of, score (sum of the picks' stored objective terms),
     data_version (that run's own)},
     players: [{id, name, role ("old" | "new"), before, after, left (optional)}] (each pick's stored score in each
     run, None when that run stored none for him; `left` is the paid move that took an old pick out of the pool), events: [{text, date, table, player_id, name, role, citations}] (the
     picks' own rows; when none of them has a row, the first EVENTS_SHOWN pool rows), pool_events (the other
     stored rows, same shape, for the disclosure), events_total (every row the replay counted), data_version}.
    """
    pl = p.payload if isinstance(p.payload, dict) else {}
    if pl.get("watch_id") is None or pl.get("source") not in (None, "watch") or "previous_pick" not in pl:
        return None
    try:
        return _noticed(con, p, pl)
    except Exception:  # the Queue never fails on this block; the proposal row still shows
        log.exception("proposal %s: building the noticed view failed", p.id)
        return None


def _noticed(con, p: repo.ProposalRow, pl: dict) -> dict:
    before_ans = _run_answer(con, pl.get("previous_run_id"))
    after_ans = _run_answer(con, p.run_id)
    prev_names = [n.strip() for n in str(pl.get("previous_pick") or "").split(",") if n.strip() and n.strip() != "no pick"]
    kind = "renew" if pl.get("renews") else ("alert" if p.kind == "watch_alert" else "changed")
    before = _side(before_ans, prev_names)
    after = _side(after_ans, []) if kind != "alert" else {"names": [], "shirts": [], "run_id": p.run_id,
                                                           "as_of": pl.get("as_of"), "score": None,
                                                           "data_version": p.data_version}  # fmt: skip
    old_ids = [int(i) for i in pl.get("previous_pick_ids") or []] or ([i for i, _, _ in before_ans["picks"]] if before_ans else [])
    new_ids = [i for i, _, _ in after_ans["picks"]] if after_ans and kind != "alert" else []
    names = {i: n for i, n, _ in (before_ans or {}).get("picks", []) + (after_ans or {}).get("picks", [])}
    players = []
    for pid, role in [(i, "old") for i in old_ids if i not in new_ids] + [(i, "new") for i in new_ids if i not in old_ids]:
        players.append({"id": pid, "name": names.get(pid, f"Player {pid}"), "role": role,
                        "before": (before_ans or {}).get("scores", {}).get(pid),
                        "after": (after_ans or {}).get("scores", {}).get(pid)})  # fmt: skip
    dv = p.data_version
    seen = pl.get("as_of") or (after_ans or {}).get("as_of")
    _mark_left(players, after_ans, dv)
    stored = pl.get("events") or []

    def role(e: dict) -> str:
        pid = int(e["player_id"])
        return "old" if pid in old_ids and pid not in new_ids else "new" if pid in new_ids and pid not in old_ids else (
            "kept" if pid in new_ids else "pool")  # fmt: skip

    mine = [e for e in stored if role(e) != "pool"]  # the picks' own rows lead, written out in full
    pool = [e for e in stored if role(e) == "pool"]
    if not mine:  # none of the picks has a row: the first few pool rows are written out instead
        mine, pool = pool[:EVENTS_SHOWN], pool[EVENTS_SHOWN:]
    events, pool_events = [], []
    if stored:
        cur = registry.duck()
        try:
            events = [event_view(cur, e, role(e), dv, seen) for e in mine]
            pool_events = [event_view(cur, e, role(e), dv, seen) for e in pool[:POOL_LISTED]]
        finally:
            cur.close()
    interval = tuple(pl["interval"]) if isinstance(pl.get("interval"), list) and len(pl["interval"]) == 2 else None
    return {
        "watch_id": int(pl["watch_id"]), "trigger": pl.get("trigger") or "event", "kind": kind, "interval": interval,
        "as_of": pl.get("as_of"), "before": before, "after": after, "players": players, "events": events,
        "pool_events": pool_events, "events_total": int(pl.get("events_total") or len(stored)), "data_version": dv,
    }  # fmt: skip


def _mark_left(players: list[dict], after_ans: dict | None, dv: str | None) -> None:
    """An old pick with no score in the new run, whom the live pool's own 90-day rule took out (a fee-paid move
    in the 90 days before the new date, `registry.RECENT_MOVE_DAYS`), gets `left`: that transfers row with its
    citation, so the cell says why he has no score instead of only "not stored"."""
    gone = [r for r in players if r["role"] == "old" and r["after"] is None]
    if not gone or not after_ans:
        return
    at = date.fromisoformat(after_ans["as_of"])
    cur = registry.duck()
    try:
        moves = {m["player_id"]: m for m in registry._recent_paid_moves(cur, at, [r["id"] for r in gone])}
    finally:
        cur.close()
    for r in gone:
        m = moves.get(r["id"])
        if m:
            r["left"] = {"table": "transfers", "date": m["transfer_date"], "from_club": m["from_club_name"],
                         "to_club": m["to_club_name"], "fee_eur": m["transfer_fee"],
                         "citations": [_cite("transfers", f"player_id={r['id']},transfer_date={m['transfer_date']}", at, dv)]}  # fmt: skip


def with_noticed(con, p: repo.ProposalRow, view: dict) -> dict:
    """`context.proposal_view` plus `noticed` (when a watch filed it) and `lead` (1 sorts it first)."""
    v = noticed_view(con, p)
    if v is not None:
        view = view | {"noticed": v}
    return view | {"lead": 1 if v is not None and p.status == "pending" else 0}


def proposal_views(con) -> list[dict]:
    return [with_noticed(con, p, cx.proposal_view(con, p)) for p in repo.list_proposals(con)]


def watch_checks(con) -> dict[int, dict]:
    """Per watch, its latest re-solve as replay stored it: {as_of, trigger, changed, events_total, interval}.
    Only watches that were actually re-solved have one (a watch with no new rows is skipped, not checked)."""
    from backend.scheduler import replay

    out = {}
    for w in repo.list_watches(con, active_only=False):
        chk = replay.watch_state(w.id, db=con).get("last_check")
        if isinstance(chk, dict) and chk.get("as_of"):
            out[w.id] = chk
    return out
