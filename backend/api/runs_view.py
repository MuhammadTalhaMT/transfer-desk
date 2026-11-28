"""View functions for the desk pages: Approvals (`/queue`), Activity (`/runs`) and run detail (`/runs/{id}`).

They wrap `context.run_view`, `context.proposal_view` (through `proactive.with_noticed`) and `context.ask_context`,
and add what those pages show and the wrapped views do not hold: player photos per proposal, the counters,
each run's pick names and answer check, and the run detail's summary of the answer and its approval status.
Every figure is read from stored rows (proposals, decisions, runs, solutions); nothing here re-solves, rescores or
calls a model. Templates read the keys documented on each function (frontend/CONTEXT.md, Approvals, Activity,
Run detail).
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from backend.api import context as cx
from backend.store import repo

log = logging.getLogger(__name__)

AVATARS_MAX = 5  # avatars drawn per proposal; the names line still names every pick
ALTERNATIVES_MAX = 4  # alternatives listed on run detail
_NUM_WORDS = {2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten"}
HISTORY = ("sent", "rejected")  # decided for good; the rest still wants a person (approve, send or reject)


def _as_date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def avatar(player_id: Any, name: str, as_of: date | None) -> dict:
    """`context.photo_view` for one player: `src` when a photo is shown, else the `initials`; `source` and
    `credit` as photo_view sets them ("Photo: API-Football", or the Wikimedia author and licence). A template
    prints `credit` only when `shown` is true, so a missing photo never prints a credit."""
    return cx.photo_view(player_id, name or "", as_of or date.today())


# ---------------------------------------------------------------- Approvals


def _positions_phrase(positions: list[str]) -> str | None:
    """"Two centre-backs", "Left-back", "A centre-back and a striker": the picks' positions in plain words."""
    pos = [p for p in positions if p]
    if not pos:
        return None
    if len(set(pos)) == 1:
        noun = cx.pos_noun(pos[0], plural=len(pos) > 1)
        if len(pos) == 1:
            return noun[:1].upper() + noun[1:]
        return f"{_NUM_WORDS.get(len(pos), str(len(pos)))} {noun}"
    counts = Counter(pos)  # first-seen order
    words = []
    for p, n in counts.items():
        if n > 1:
            words.append(f"{_NUM_WORDS.get(n, str(n)).lower()} {cx.pos_noun(p, plural=True)}")
        else:
            noun = cx.pos_noun(p)
            words.append(f"{'an' if noun[:1].lower() in 'aeiou' else 'a'} {noun}")
    text = ", ".join(words[:-1]) + " and " + words[-1]
    return text[:1].upper() + text[1:]


def _payload_picks(pl: dict) -> list[dict]:
    """The proposal's picks as {player_id, name, sub_position, price_eur}; a single-player payload with no `picks`
    list reads as one pick. Payloads written by hand (tests, older drafts) may lack any of these keys."""
    picks = pl.get("picks") if isinstance(pl.get("picks"), list) else []
    out = [k for k in picks if isinstance(k, dict) and (k.get("name") or k.get("player_id") is not None)]
    if not out and (pl.get("player_name") or pl.get("player_id") is not None):
        out = [{"player_id": pl.get("player_id"), "name": pl.get("player_name") or "", "price_eur": pl.get("price_eur")}]
    return out


def _spec_of(con, pl: dict, run_id: int | None):
    """The Spec the proposal answers: the payload's `spec_id`, else its run's. None when neither is stored."""
    spec_id = pl.get("spec_id")
    if not isinstance(spec_id, int) and run_id:
        run = repo.get_run(con, run_id)
        spec_id = run.spec_id if run is not None else None
    if not isinstance(spec_id, int):
        return None
    try:
        return repo.get_spec(con, spec_id)
    except Exception:  # noqa: BLE001 - the card still renders without the budget
        log.exception("proposal card: cannot read spec %s", spec_id)
        return None


def proposal_card(con, view: dict, p: repo.ProposalRow | None = None) -> dict:
    """One proposal for the Approvals card (partials/proposal_row.html): the `view` (proposal_view plus `noticed`
    and `lead`) and

    - `avatars`: one `avatar` per pick, up to AVATARS_MAX, each with `name` and `pos` (sub_position) added;
    - `avatars_before`: on a proposal a watch filed, the earlier picks' avatars (payload `previous_pick_ids`,
      named from `noticed.before.names`), else [];
    - `names_line`: the picks' names joined with " + " (None without picks);
    - `pos_phrase`: their positions in words ("Two centre-backs"), None when the payload names none;
    - `total_eur`: the picks' summed proxied price (payload `total_price_eur`, else `price_eur`, else the sum);
    - `budget_eur`: the budget of the Spec the proposal answers (None when no Spec is stored);
    - `request`: that Spec's question, the first line only (None without one);
    - `photo_as_of`: the date the photos' credits are stated against (the payload's as_of)."""
    pl = view.get("payload") if isinstance(view.get("payload"), dict) else {}
    as_of = _as_date(pl.get("as_of")) or _as_date(view.get("created_at"))
    picks = _payload_picks(pl)
    avatars = [avatar(k.get("player_id"), k.get("name") or "", as_of) | {"name": k.get("name") or "", "pos": k.get("sub_position")}
               for k in picks[:AVATARS_MAX]]  # fmt: skip
    before: list[dict] = []
    nt = view.get("noticed")
    if isinstance(nt, dict):
        ids = pl.get("previous_pick_ids") if isinstance(pl.get("previous_pick_ids"), list) else []
        names = (nt.get("before") or {}).get("names") or []
        before = [avatar(pid, nm, as_of) | {"name": nm, "pos": None} for pid, nm in zip(ids, names)][:AVATARS_MAX]
    prices = [float(k["price_eur"]) for k in picks if isinstance(k.get("price_eur"), (int, float))]
    total = pl.get("total_price_eur", pl.get("price_eur"))
    if not isinstance(total, (int, float)):
        total = sum(prices) if prices and len(prices) == len(picks) else None
    spec = _spec_of(con, pl, view.get("run_id"))
    request = None
    if spec is not None and spec.source_text:
        request = cx.question_parts(spec.source_text)[0] or None
    names = [k.get("name") for k in picks if k.get("name")]
    return view | {
        "avatars": avatars,
        "avatars_before": before,
        "names_line": " + ".join(names) if names else None,
        "pos_phrase": _positions_phrase([k.get("sub_position") for k in picks]),
        "total_eur": total,
        "budget_eur": spec.constraints.budget_eur if spec is not None else None,
        "request": request,
        "photo_as_of": as_of.isoformat() if as_of else None,
    }


def counts(con) -> dict:
    """The Approvals counters: `waiting` (pending), `approved` (approved or sent), `rejected`, `stale`, `total`."""
    rows = repo.list_proposals(con)
    st = [p.status for p in rows]
    return {"waiting": st.count("pending"), "approved": st.count("approved") + st.count("sent"),
            "rejected": st.count("rejected"), "stale": st.count("stale"), "total": len(st)}  # fmt: skip


def approvals_view(con) -> dict:
    """`proposals` (every `proposal_card`, the order of proactive.proposal_views) and `counts`."""
    from backend.api import proactive

    cards = []
    for p in repo.list_proposals(con):
        cards.append(proposal_card(con, proactive.with_noticed(con, p, cx.proposal_view(con, p)), p))
    return {"proposals": cards, "counts": counts(con)}


# ---------------------------------------------------------------- Activity


def answer_check(payload: Any) -> str:
    """The stored answer's explanation check, as `context.explanation_view` reads it: "passed", "failed",
    "pending", "running", "unavailable" or "skipped"."""
    return cx.explanation_view(payload if isinstance(payload, dict) else {})["explanation_check"]


def run_row(con, r: repo.RunRow) -> dict:
    """`context.run_view` plus `pick_names` (the stored answer's picks, [] when the run stored none) and
    `explanation_check` (None when the run stored no answer)."""
    srow = None
    if r.spec_id:
        try:
            srow = repo.latest_solution_for_spec(con, r.spec_id)
        except Exception:  # noqa: BLE001 - the row still renders with its question and cost
            log.exception("activity: cannot read the answer of run %s", r.id)
    d = cx.run_view(r, con, srow=srow)  # one read of the stored answer per run
    d["pick_names"] = []
    d["explanation_check"] = None
    if r.spec_id:
        if srow is not None:
            d["pick_names"] = [k.name for k in srow.solution.picks]
            if srow.solution.picks:
                d["explanation_check"] = answer_check(srow.payload)
    return d


def activity_view(con, limit: int = 200) -> dict:
    """`runs` (one `run_row` per run, newest first) and `totals`:

    - `requests`: runs listed; `asked`: those a person asked (trigger "user");
    - `cost_usd`: their summed estimated cost; `avg_s`: mean latency in seconds over runs with a latency (None
      when none has one);
    - `checked`: answers whose explanation was checked against the solver output (check "passed" or "failed");
      `passed`: of those, the ones that passed. Runs with no explanation (re-solves, offline skips, failures
      before the answer) are not counted either way."""
    rows = [run_row(con, r) for r in repo.list_runs(con, limit)]
    lat = [r["latency_ms"] for r in rows if isinstance(r.get("latency_ms"), (int, float))]
    checks = [r["explanation_check"] for r in rows if r["explanation_check"] in ("passed", "failed")]
    return {"runs": rows, "totals": {
        "requests": len(rows), "asked": sum(1 for r in rows if r["trigger"] == "user"),
        "cost_usd": sum(float(r.get("cost_usd") or 0) for r in rows),
        "avg_s": (sum(lat) / len(lat) / 1000) if lat else None,
        "checked": len(checks), "passed": checks.count("passed"),
    }}  # fmt: skip


# ---------------------------------------------------------------- Run detail


def approval_status(con, run_id: int) -> list[dict]:
    """The run's proposals with their decisions: [{id, kind, status, created_at, decided_at, decisions:
    [{action, reason, created_at}]}], oldest first. [] when the run filed none."""
    out = []
    for p in sorted(repo.list_proposals(con), key=lambda x: x.id):
        if p.run_id != run_id:
            continue
        decs = [{"action": d.action, "reason": d.reason, "created_at": d.created_at} for d in repo.list_decisions(con, p.id)]
        out.append({"id": p.id, "kind": p.kind, "status": p.status, "created_at": p.created_at,
                    "decided_at": p.decided_at, "decisions": decs})  # fmt: skip
    return out


def read_as(spec: Any, target_short: str | None = None) -> list[str]:
    """"How we read it": the Spec as short phrases, in the order the Ask page's chips use."""
    c = spec.constraints
    out = ["Sign one player" if spec.problem_type == "sign_one" else "Fill positions under one budget"]
    for s in c.slots:
        out.append(f"{s.position} x{s.count}" if getattr(s, "count", 1) > 1 else s.position)
    if c.age_min is not None and c.age_min == c.age_max:
        out.append(f"Age {c.age_min}")
    elif c.age_min is not None and c.age_max is not None:
        out.append(f"Age {c.age_min} to {c.age_max}")
    elif c.age_max is not None:
        out.append(f"Age {c.age_max} or younger")
    elif c.age_min is not None:
        out.append(f"Age {c.age_min} or older")
    if c.budget_eur:
        out.append(f"Budget {cx.millions(c.budget_eur)}{' total' if spec.problem_type == 'squad_fill' else ''}")
    if c.foot:
        out.append(f"{c.foot.capitalize()} foot")
    if c.target_league:
        out.append(f"Joins {target_short or c.target_league}")
    if getattr(c, "max_non_eu", None) is not None:
        out.append(f"Non-EU places: {c.max_non_eu}")
    if getattr(c, "max_over_29", None) is not None:
        out.append(f"At most {c.max_over_29} over 29")
    return out


def _alternatives(sol: dict, as_of: date) -> list[dict]:
    """The runner-up first, then the stored top alternatives, minus the picks, up to ALTERNATIVES_MAX, each with
    its `photo` and `runner` (True for the runner-up)."""
    seen = {k["player_id"] for k in sol.get("picks") or []}
    out = []
    ru = sol.get("runner_up")
    for k, runner in [(ru, True)] + [(a, False) for a in sol.get("top_alternatives") or []]:
        if not k or k["player_id"] in seen:
            continue
        seen.add(k["player_id"])
        out.append(k | {"photo": avatar(k["player_id"], k.get("name") or "", as_of), "runner": runner})
        if len(out) >= ALTERNATIVES_MAX:
            break
    return out


def run_answer(con, run_id: int, report_path: Path | None) -> dict | None:
    """The answer block of run detail, nested under one key so the page's base keys stay as they are. From
    `context.ask_context` (the same stored run the Ask page shows), None when it cannot be built:

    - `spec`, `question` (the first line), `clarified` (clarification answers), `read_as` (phrases),
      `assumptions`, `applied_from_memory`;
    - `solution` (solution_view: picks with value_lo, value_hi, club_name, age, league_name...), `picks` (each
      with `photo`), `alternatives` (`_alternatives`), `verdict`, `sens`, `deciding` (the solver's sentence),
      `pool_by_position`, `pool_n`, `pool_label` (every position in the run, plural: "centre-backs and
      centre-forwards");
    - `explanation_check`, `data_version`, `model_bundle`, `error`, `prov` (the source keys for m.cite)."""
    try:
        ctx = cx.ask_context(con, run_id, report_path=report_path)
    except KeyError:
        return None
    except Exception:  # noqa: BLE001 - run detail still shows the trace and the tool calls
        log.exception("run detail: cannot build the answer of run %s", run_id)
        return None
    spec = ctx.get("spec")
    out: dict[str, Any] = {"spec": spec, "error": ctx.get("error"), "solution": ctx.get("solution"),
                           "explanation_check": ctx.get("explanation_check"), "data_version": ctx.get("data_version"),
                           "model_bundle": ctx.get("model_bundle"), "verdict": ctx.get("verdict"), "sens": ctx.get("sens"),
                           "pool_by_position": ctx.get("pool_by_position") or [], "pool_n": ctx.get("pool_n"),
                           "pool_label": ctx.get("pool_label") or "players", "picks": [], "alternatives": [], "deciding": None, "question": None, "clarified": [],
                           "read_as": [], "assumptions": [], "applied_from_memory": [], "prov": None}  # fmt: skip
    if spec is None:
        return out
    q, answers = cx.question_parts(spec.source_text or "")
    out |= {"question": q or None, "clarified": answers, "read_as": read_as(spec, ctx.get("target_short")),
            "assumptions": list(spec.assumptions or []), "applied_from_memory": list(spec.applied_from_memory or [])}  # fmt: skip
    sol = ctx.get("solution")
    if sol:
        out["picks"] = [k | {"photo": avatar(k["player_id"], k.get("name") or "", spec.as_of)} for k in sol.get("picks") or []]
        out["alternatives"] = _alternatives(sol, spec.as_of)
        out["deciding"] = sol.get("deciding_constraint")
        out["prov"] = {"as_of": spec.as_of, "data_version": ctx.get("data_version"), "model_bundle": ctx.get("model_bundle"),
                       "solver": sol.get("solver")}  # fmt: skip
    return out


def run_detail_view(con, run_id: int, report_path: Path | None) -> dict:
    """Run detail keys beyond `run`, `tool_calls` and `trace`: `approval` (`approval_status`) and `answer`
    (`run_answer`)."""
    return {"approval": approval_status(con, run_id), "answer": run_answer(con, run_id, report_path)}
