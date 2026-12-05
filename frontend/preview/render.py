"""Render every control-panel template to frontend/preview/out/*.html for design review.

Run from the repo root:  uv run python frontend/preview/render.py

What is real and what is not (the rendered pages say the same in a note under the banner):
- Real, from the pinned snapshot in data/raw (as of 2022-07-01, nothing later is read for the
  decision): player identity, age, club, league, market value, minutes, transfer fees, and the
  24-month outcomes used by the reveal (valuations up to 2024-07-01, 2022/23 minutes).
- From the solver test fixture (tests/solver/fixtures): the Solution for the PDF left-back query,
  and the scored pool. Its score columns (EV, growth quantiles, fit, beat-pool) are a documented
  hand-written stand-in, not the trained model. Extra states (squad_fill, infeasible) are solved
  here with backend.solver.milp.solve on that same fixture pool.
- Synthetic, in the app-state shape: queue proposals, watches, runs and tool calls. Labelled as such
  on each page. backtest-preview.html reads the real reports/backtest.json through the route's adapter.

Templates render under StrictUndefined, once with plain dicts and once with Pydantic objects,
so a key typo fails here rather than in the browser.
"""

from __future__ import annotations

import json
import math
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd
from jinja2 import Environment, FileSystemLoader, StrictUndefined

HERE = Path(__file__).resolve().parent
FRONTEND = HERE.parent
ROOT = FRONTEND.parent
OUT = HERE / "out"
RAW = ROOT / "data" / "raw"
FIX = ROOT / "tests" / "solver" / "fixtures"
SOLUTION_JSON = FIX / "solution_2022_lb.json"
POOL_PARQUET = FIX / "pool_2022_lb.parquet"

sys.path.insert(0, str(ROOT))

AS_OF = date(2022, 7, 1)
OUTCOME = date(2024, 7, 1)
TODAY = date.today()
DATA_VERSION = json.loads((ROOT / "data" / "manifest.json").read_text())["pinned"]
DATASET_URL = "https://github.com/dcaribou/transfermarkt-datasets"

NOTE_FIXTURE = (
    "Preview render. Players, clubs, prices, minutes, fees and revealed outcomes are real rows from the "
    "pinned snapshot. Score fields (EV, intervals, fit, beat-pool) come from the solver test fixture's "
    "hand-written stand-in, not the trained model."
)
NOTE_SYNTHETIC = "Preview render. Proposals, watches, runs and tool calls are synthetic rows in the app-state shape; player names and prices are real."


# ---------------------------------------------------------------- real data

con = duckdb.connect()
for t in ("players", "player_valuations", "appearances", "transfers", "competitions"):
    con.sql(f"CREATE VIEW {t} AS SELECT * FROM read_csv_auto('{RAW / (t + '.csv.gz')}')")


def outcome(player_id: int) -> dict:
    """Real outcome at +24 months: latest valuation on or before OUTCOME, 2022/23 minutes."""
    mv0 = con.execute(
        "SELECT market_value_in_eur FROM player_valuations WHERE player_id = ? AND date < ? ORDER BY date DESC LIMIT 1",
        [player_id, AS_OF],
    ).fetchone()
    mv1 = con.execute(
        "SELECT market_value_in_eur, date FROM player_valuations WHERE player_id = ? AND date <= ? AND date >= ? ORDER BY date DESC LIMIT 1",
        [player_id, OUTCOME, AS_OF],
    ).fetchone()
    mins = con.execute(
        "SELECT coalesce(sum(minutes_played), 0) FROM appearances WHERE player_id = ? AND date >= ? AND date < ?",
        [player_id, AS_OF, date(2023, 7, 1)],
    ).fetchone()[0]
    if not mv0 or not mv1:
        return {}
    return {
        "mv0": float(mv0[0]),
        "actual_mv_eur": float(mv1[0]),
        "outcome_date": mv1[1],
        "realised_growth": math.log(mv1[0] / mv0[0]),
        "minutes_next_season": int(mins),
    }


def reveal_for(pick_id: int, pool_ids: list[int]) -> dict:
    """Reveal dict per the template contract (frontend/CONTEXT.md), from real rows. beat_pool compares with the pool median."""
    o = outcome(pick_id)
    others = [outcome(i).get("realised_growth") for i in pool_ids]
    others = sorted(g for g in others if g is not None)
    median = others[len(others) // 2] if len(others) % 2 else (others[len(others) // 2 - 1] + others[len(others) // 2]) / 2
    return {
        "actual_mv_eur": o["actual_mv_eur"],
        "realised_growth": o["realised_growth"],
        "beat_pool": o["realised_growth"] > median,
        "minutes_next_season": o["minutes_next_season"],
        "as_of_outcome_date": o["outcome_date"],
        "pool_median_growth": median,
    }


def fee_disagreements(ids: list[int], names: dict[int, str]) -> list[str]:
    """Where the price proxy and the last real fee point different ways, as plain sentences."""
    rows = []
    for pid in ids:
        r = con.execute(
            "SELECT transfer_date, transfer_fee, market_value_in_eur, to_club_name FROM transfers "
            "WHERE player_id = ? AND transfer_date < ? AND transfer_fee > 0 ORDER BY transfer_date DESC LIMIT 1",
            [pid, AS_OF],
        ).fetchone()
        if r:
            fee, mv = float(r[1]), (float(r[2]) if r[2] else None)
            gap = f", {fee / mv:.2f} times the market value of EUR {mv / 1e6:.2f}M then" if mv else ""
            rows.append(
                f"{names[pid]}: last fee-paid move EUR {fee / 1e6:.2f}M to {r[3]} on {r[0].isoformat()}{gap}. "
                f"The price proxy uses his market value as of the decision date times the fitted ratio; the old fee is reported beside it, not used."
            )
    return rows


# ---------------------------------------------------------------- fixture solution and pool

from backend.agent.spec import Constraints, PositionSlot, Spec, Weights  # noqa: E402
from backend.solver.solution import Solution  # noqa: E402

pool = pd.read_parquet(POOL_PARQUET)
solution_json = json.loads(SOLUTION_JSON.read_text())
solution_obj = Solution.model_validate(solution_json)

try:
    from backend.solver.milp import solve  # noqa: E402
except Exception as exc:  # the solver is built in parallel; extra states are skipped without it
    print(f"backend.solver.milp unavailable ({exc}); squad and infeasible states skipped")
    solve = None


def with_mv(sol: dict) -> dict:
    """Add club, age and foot (display only) to each pick. No mv_eur: a real Pick has none, and the
    templates derive the as-of value base from ev_eur / exp(growth_q50), so the preview matches wiring."""
    club = dict(zip(pool.player_id.astype(int), pool.club_name))
    age = dict(zip(pool.player_id.astype(int), pool.age.astype(int)))
    foot = dict(zip(pool.player_id.astype(int), pool.foot))
    out = json.loads(json.dumps(sol))
    for key in ("picks", "top_alternatives"):
        for p in out.get(key) or []:
            p.update(club_name=club[p["player_id"]], age=age[p["player_id"]], foot=foot[p["player_id"]])
    if out.get("runner_up"):
        p = out["runner_up"]
        p.update(club_name=club[p["player_id"]], age=age[p["player_id"]], foot=foot[p["player_id"]])
    return out


def pool_points(spec: Spec, sol: dict) -> list[dict]:
    positions = {s.position for s in spec.constraints.slots}
    df = pool[pool.sub_position.isin(positions)]
    c = spec.constraints
    if c.age_max is not None:
        df = df[df.age <= c.age_max]
    if c.age_min is not None:
        df = df[df.age >= c.age_min]
    pick_ids = {p["player_id"] for p in sol.get("picks") or []}
    ru = (sol.get("runner_up") or {}).get("player_id")
    return [
        {
            "player_id": int(r.player_id), "name": r.name, "sub_position": r.sub_position,
            "price_eur": float(r.price_eur), "ev_eur": float(r.ev_eur), "p_beat_pool": float(r.p_beat_pool),
            "is_pick": int(r.player_id) in pick_ids, "is_runner_up": int(r.player_id) == ru,
        }
        for r in df.itertuples()
    ]


SPEC_LB = Spec(
    problem_type="sign_one",
    as_of=AS_OF,
    constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1"),
    source_text="We need a left back under 3M EUR who fits LaLiga",
    assumptions=[
        "“Fits LaLiga” read as P(900+ LaLiga minutes next season), not playing style.",
        "No age or foot limit stated, so none applied.",
        "Price is the as-of market value times the fitted fee/value ratio.",
    ],
)


def rigor_for(spec: Spec, sol: dict, pool_ids: list[int]) -> dict:
    names = dict(zip(pool.player_id.astype(int), pool.name))
    pick = sol["picks"][0]
    ru = sol.get("runner_up")
    changed = [s for s in sol.get("sensitivity", []) if s["changed"]]
    sources = []
    seen = set()
    for p in sol["picks"] + ([ru] if ru else []):
        for c in p["citations"]:
            k = (c["table"], c["key"])
            if k not in seen:
                seen.add(k)
                sources.append(c)
    sources.append({"table": "appearances", "key": f"player_id={pick['player_id']}, 2021-07-01 to 2022-06-30", "as_of": AS_OF.isoformat(), "data_version": DATA_VERSION, "url": DATASET_URL})
    return {
        "formulation": (
            f"sign_one over {len(pool_ids)} Left-Backs with 900+ minutes in 2021/22, as of {AS_OF}. "
            f"Maximise EV minus price plus λ·P(fit)·price minus κ·downside, with λ = {spec.weights.lam}, "
            f"κ = {spec.weights.kappa}, budget EUR {spec.constraints.budget_eur:,}. Solved to optimality by {sol.get('solver', 'HiGHS')}."
        ),
        "sources": sources,
        "disagreements": fee_disagreements([pick["player_id"]] + ([ru["player_id"]] if ru else []), names)
        or ["No fee-paid transfer before the as-of date for the pick or the runner-up, so the proxy price has no fee to check against."],
        "assumptions": [
            f"λ = {spec.weights.lam}, κ = {spec.weights.kappa}. Breaks if the club weights downside more: "
            + (f"the pick changes in {len(changed)} of {len(sol['sensitivity'])} re-solves (see the grid)." if changed else "the pick holds in every re-solve."),
            "Price proxy = market value times fee/value ratio. Breaks for players with release clauses or under a year of contract.",
            "Fit means minutes, not style. A left back who plays but does not suit the coach's system still counts as a fit.",
            "Market value is a crowd estimate, so the target is partly circular. Minutes and paid fees are the outside checks.",
        ],
        "open_questions": [
            "Is the club's resale horizon 24 months, or longer? A 36-month horizon would favour younger candidates.",
            "Does the head coach need a left-footed left back? No foot constraint was stated.",
        ],
        "runner_up": (
            f"{ru['name']}: objective EUR {ru['objective_contrib'] / 1e6:.2f}M against EUR {pick['objective_contrib'] / 1e6:.2f}M for the pick, "
            f"price EUR {ru['price_eur'] / 1e6:.2f}M, {ru['p_beat_pool']:.0%} to beat the pool against {pick['p_beat_pool']:.0%}. "
            "He fits the same constraints, so he loses on the objective, not on a constraint."
        ) if ru else "No runner-up: only one candidate met every constraint.",
    }


EXPLANATION_LB = (
    "Rafa Soares fills the slot at a proxied price of EUR 1.80M, leaving EUR 1.20M of the budget unspent. "
    "Of the eight left backs priced at or under EUR 3M he has the highest objective contribution: expected value at +24 months "
    "above his price, and a 63% chance of beating the affordable pool's median value change.\n"
    "Francisco Moura scores higher but costs EUR 3.60M, EUR 0.60M over the budget, so the budget decides it. "
    "Yuri Berchiche is the runner-up at EUR 2.70M: he is 32 and his chance of beating the pool is 47%."
)


def citation(table: str, key: str) -> dict:
    return {"table": table, "key": key, "as_of": AS_OF.isoformat(), "data_version": DATA_VERSION, "url": DATASET_URL}


# ---------------------------------------------------------------- contexts

def base_ctx(**kw) -> dict:
    ctx = {"sim_clock": AS_OF, "today": TODAY, "data_version": DATA_VERSION, "static_url": "static", "preview_note": NOTE_FIXTURE}
    ctx.update(kw)
    return ctx


def ask_ctx(spec=None, solution=None, explanation=None, rigor=None, reveal=None, error=None, **kw) -> dict:
    return base_ctx(spec=spec, solution=solution, explanation=explanation, rigor=rigor, reveal=reveal, error=error, **kw)


def spec_dict(s: Spec) -> dict:
    return json.loads(s.model_dump_json())


sol_lb = with_mv(solution_json)
lb_pool_ids = [int(i) for i in pool[(pool.sub_position == "Left-Back") & (pool.price_eur <= 3_000_000)].player_id]
pts_lb = pool_points(SPEC_LB, sol_lb)
rigor_lb = rigor_for(SPEC_LB, sol_lb, lb_pool_ids)
reveal_lb = reveal_for(sol_lb["picks"][0]["player_id"], lb_pool_ids)
print(f"reveal {sol_lb['picks'][0]['name']}: growth {reveal_lb['realised_growth']:+.3f} vs pool median {reveal_lb['pool_median_growth']:+.3f}, beat={reveal_lb['beat_pool']}")

pages: dict[str, tuple[str, dict]] = {}
pages["ask.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB), sol_lb, EXPLANATION_LB, rigor_lb, None, run_id=42, pool_points=pts_lb, pending_count=2))
pages["ask-reveal.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB), sol_lb, EXPLANATION_LB, rigor_lb, reveal_lb, run_id=42, pool_points=pts_lb, pending_count=2))
pages["ask-live.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB), sol_lb, EXPLANATION_LB, rigor_lb, None, run_id=42, pool_points=pts_lb, sim_clock=TODAY))
pages["ask-empty.html"] = ("ask.html", ask_ctx())
pages["ask-error.html"] = ("ask.html", ask_ctx(error="ANTHROPIC_API_KEY is not set. The parse step needs it. Export the key in this shell and ask again."))
pages["ask-clarify.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB.model_copy(update={
    "status": "needs_clarification",
    "constraints": Constraints(budget_eur=0, slots=[PositionSlot(position="Left-Back")], target_league="ES1"),
    "source_text": "Find me a cheap left back for Spain",
    "clarification_question": "What is the most you would pay? “Cheap” could mean under EUR 1M or under EUR 5M, and the pool changes a lot between them.",
    "assumptions": ["“For Spain” read as fit for LaLiga (ES1)."],
}))))
pages["ask-unsupported.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB.model_copy(update={
    "status": "unsupported",
    "source_text": "A left back who plays like Jordi Alba, under 3M",
    "unsupported_reason": "“Plays like Jordi Alba” is a style comparison. The dataset has no event or tracking data, so style cannot be measured.",
    "assumptions": [
        "A left back under EUR 3M with high attacking output: goals plus assists per 90 in 2021/22 in the top quarter of left backs.",
        "Or: a left-footed left back under EUR 3M who fits LaLiga, ranked by value created.",
    ],
}))))

if solve is not None:
    # squad_fill on the fixture pool, with a remembered age cap.
    spec_sq = Spec(
        problem_type="squad_fill", as_of=AS_OF,
        constraints=Constraints(budget_eur=8_000_000, slots=[PositionSlot(position="Left-Back"), PositionSlot(position="Centre-Forward")], age_max=30, target_league="ES1"),
        source_text="Fill a left back and a striker with 8M EUR total, both able to play in LaLiga",
        applied_from_memory=["No one over 30 (your note on the rejected proposal P-0003)"],
        assumptions=["“Able to play in LaLiga” read as P(900+ LaLiga minutes next season)."],
    )
    sq = solve(spec_sq, pool)
    sq_d = with_mv(json.loads(sq.model_dump_json()))
    pages["ask-squad.html"] = ("ask.html", ask_ctx(spec_dict(spec_sq), sq_d, None, None, None, run_id=43, pool_points=pool_points(spec_sq, sq_d)))
    # squad_fill reveal: one real outcome per pick, each judged against its own position pool.
    sq_reveals = []
    for p in sq_d["picks"]:
        ids = [int(i) for i in pool[(pool.sub_position == p["sub_position"]) & (pool.price_eur <= spec_sq.constraints.budget_eur)].player_id]
        sq_reveals.append({"player_id": p["player_id"], **reveal_for(p["player_id"], ids)})
    pages["ask-squad-reveal.html"] = ("ask.html", ask_ctx(spec_dict(spec_sq), sq_d, None, None, {"picks": sq_reveals}, run_id=43, pool_points=pool_points(spec_sq, sq_d)))

    spec_inf = SPEC_LB.model_copy(update={"constraints": Constraints(budget_eur=250_000, slots=[PositionSlot(position="Left-Back")], age_max=24, target_league="ES1"),
                                          "source_text": "A left back under 24 for less than 250k who fits LaLiga",
                                          "assumptions": ["\u201cUnder 24\u201d read as age 24 or younger on the as-of date.",
                                                          "\u201cFits LaLiga\u201d read as P(900+ LaLiga minutes next season), not playing style."]})
    inf = solve(spec_inf, pool)
    inf_d = json.loads(inf.model_dump_json())
    pages["ask-infeasible.html"] = ("ask.html", ask_ctx(spec_dict(spec_inf), inf_d, pool_points=pool_points(spec_inf, inf_d)))

    # The beat floor at theta 0.9 on the same left-back question: the formulation block states theta and the row.
    spec_fl = SPEC_LB.model_copy(update={"weights": Weights(lam=SPEC_LB.weights.lam, kappa=SPEC_LB.weights.kappa, theta=0.9)})
    fl = solve(spec_fl, pool)
    fl_d = with_mv(json.loads(fl.model_dump_json()))
    pages["ask-floor.html"] = ("ask.html", ask_ctx(spec_dict(spec_fl), fl_d, None, rigor_for(spec_fl, fl_d, lb_pool_ids), None, run_id=45,
                                                   pool_points=pool_points(spec_fl, fl_d)))

    # The main pick's real outcome lost to its pool, so ask-reveal.html shows a miss. Search a few real
    # problems on the same pool for a pick that beat its pool, to show the hit state honestly.
    for budget, pos, lam, kappa in [(b, pos, l, k) for pos in ("Centre-Forward", "Left-Back") for b in (1_000_000, 2_000_000, 3_000_000, 5_000_000, 10_000_000) for l, k in ((1.0, 0.5), (0.0, 0.0), (2.0, 1.0))]:
        sp = Spec(problem_type="sign_one", as_of=AS_OF, weights=Weights(lam=lam, kappa=kappa),
                  constraints=Constraints(budget_eur=budget, slots=[PositionSlot(position=pos)], target_league="ES1"),
                  source_text=f"A {pos.lower().replace('-', ' ')} under {budget / 1e6:g}M EUR who fits LaLiga" + ("" if (lam, kappa) == (1.0, 0.5) else f", weights \u03bb {lam:g}, \u03ba {kappa:g}"))
        so = solve(sp, pool)
        if so.status != "optimal":
            continue
        ids = [int(i) for i in pool[(pool.sub_position == pos) & (pool.price_eur <= budget)].player_id]
        try:
            rv = reveal_for(so.picks[0].player_id, ids)
        except Exception:
            continue
        if rv["beat_pool"]:
            d = with_mv(json.loads(so.model_dump_json()))
            print(f"hit reveal: {pos} {budget}: {d['picks'][0]['name']} growth {rv['realised_growth']:+.3f} vs median {rv['pool_median_growth']:+.3f}")
            pages["ask-reveal-hit.html"] = ("ask.html", ask_ctx(spec_dict(sp), d, None, rigor_for(sp, d, ids), rv, run_id=44, pool_points=pool_points(sp, d)))
            break

# "Why this pick" states: waiting on POST /explain/{run_id}, the model's markdown printed safely, and the
# failure card (a timeout). The static preview has no server, so the pending page's request goes nowhere.
from backend.agent import prose  # noqa: E402

pages["ask-explain-pending.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB), sol_lb, None, rigor_lb, None, run_id=42, pool_points=pts_lb,
                                                         explanation_check="pending", explanation_issue=None, explanation_blocks=None))
_EXPLANATION_MD = "**Why this pick.** " + EXPLANATION_LB.replace("\n\n", "\n\n- ", 1) + "\n\nAlso, `p_beat_pool` stays a model figure."
pages["ask-explain-markdown.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB), sol_lb, _EXPLANATION_MD, rigor_lb, None, run_id=42, pool_points=pts_lb,
                                                          explanation_check="passed", explanation_issue=None,
                                                          explanation_blocks=prose.blocks(_EXPLANATION_MD)))
pages["ask-explain-failed.html"] = ("ask.html", ask_ctx(spec_dict(SPEC_LB), sol_lb, None, rigor_lb, None, run_id=42, pool_points=pts_lb,
                                                        explanation_check="unavailable", explanation_blocks=None,
                                                        explanation_issue="No explanation: The Anthropic API did not answer in time. The decision above stands; Retry the explanation to try once more."))

# Objects path: the same main page from Pydantic Spec and Solution objects.
pages["ask-objects.html"] = ("ask.html", ask_ctx(SPEC_LB, solution_obj, EXPLANATION_LB, rigor_lb, None, run_id=42, pool_points=pts_lb))


# ---------------------------------------------------------------- synthetic app state (labelled)

def player(pid: int) -> dict:
    r = pool[pool.player_id == pid].iloc[0]
    return {"name": r["name"], "price": float(r.price_eur), "p": float(r.p_beat_pool)}


soares, berchiche, moura, duarte, schettine = (player(i) for i in (198006, 61812, 478365, 598629, 371245))
t0 = datetime(2022, 7, 1, 9, 12)
proposals = [
    {"id": 7, "run_id": 42, "kind": "send_shortlist", "status": "pending", "data_version": DATA_VERSION, "created_at": (t0 + timedelta(minutes=3)).isoformat(), "decided_at": None,
     "payload": {"title": "Send the left-back shortlist to the head coach", "player_name": soares["name"], "price_eur": soares["price"], "p_beat_pool": soares["p"],
                 "reason": "Answer to “We need a left back under 3M EUR who fits LaLiga”. Shortlist of five with the runner-up and the deciding constraint.", "note": ""}},
    {"id": 6, "run_id": 41, "kind": "bid_recommendation", "status": "pending", "data_version": DATA_VERSION, "created_at": (t0 - timedelta(days=2)).isoformat(), "decided_at": None,
     "payload": {"title": "Recommend an opening bid for Guilherme Schettine", "player_name": schettine["name"], "price_eur": schettine["price"], "p_beat_pool": schettine["p"],
                 "reason": "Watch W-0002 re-solved after a valuation update and the pick changed.", "previous_pick": duarte["name"]}},
    {"id": 5, "run_id": 39, "kind": "send_shortlist", "status": "approved", "data_version": DATA_VERSION, "created_at": (t0 - timedelta(days=5)).isoformat(), "decided_at": (t0 - timedelta(days=4)).isoformat(),
     "payload": {"title": "Send the striker shortlist to the scouting department", "player_name": duarte["name"], "price_eur": duarte["price"], "p_beat_pool": duarte["p"]}},
    {"id": 4, "run_id": 35, "kind": "contact_agent", "status": "stale", "data_version": "2026-03-02-1f0b9e44", "created_at": (t0 - timedelta(days=12)).isoformat(), "decided_at": None,
     "payload": {"title": "Draft a first contact with Francisco Moura's agent", "player_name": moura["name"], "price_eur": moura["price"], "p_beat_pool": moura["p"],
                 "reason": "Proposed before the upstream snapshot changed; his valuation has moved since."}},
    {"id": 3, "run_id": 31, "kind": "send_shortlist", "status": "rejected", "data_version": DATA_VERSION, "created_at": (t0 - timedelta(days=20)).isoformat(), "decided_at": (t0 - timedelta(days=19)).isoformat(),
     "reason": "No one over 30 for this squad", "payload": {"title": "Send the left-back shortlist (first draft)", "player_name": berchiche["name"], "price_eur": berchiche["price"], "p_beat_pool": berchiche["p"]}},
    {"id": 2, "run_id": 28, "kind": "send_shortlist", "status": "sent", "data_version": DATA_VERSION, "created_at": (t0 - timedelta(days=26)).isoformat(), "decided_at": (t0 - timedelta(days=25)).isoformat(),
     "payload": {"title": "Send the centre-forward long list to the board", "player_name": duarte["name"], "price_eur": duarte["price"], "p_beat_pool": duarte["p"]}},
]
for _p in proposals:
    _p.setdefault("lead", 0)  # what a watch just noticed leads its status group (backend/api/proactive.py); none here
watches = [
    {"id": 3, "spec_id": 12, "active": 1, "created_at": "2022-07-01", "last_solved_at": "2022-07-01", "query": "We need a left back under 3M EUR who fits LaLiga", "position": "Left-Back", "budget_eur": 3_000_000, "current_pick": soares["name"]},
    {"id": 2, "spec_id": 9, "active": 1, "created_at": "2022-06-14", "last_solved_at": "2022-06-29", "query": "A striker under 1M who can play in LaLiga", "position": "Centre-Forward", "budget_eur": 1_000_000, "current_pick": schettine["name"]},
    {"id": 1, "spec_id": 4, "active": 0, "created_at": "2022-05-30", "last_solved_at": "2022-06-02", "query": "Squad fill: left back and striker, 8M total", "position": "Squad fill", "budget_eur": 8_000_000, "current_pick": f"{soares['name']}, {duarte['name']}"},
]
pages["queue.html"] = ("queue.html", base_ctx(proposals=proposals, watches=watches, preview_note=NOTE_SYNTHETIC, page="queue", pending_count=2))
pages["queue-empty.html"] = ("queue.html", base_ctx(proposals=[], watches=[], preview_note=NOTE_SYNTHETIC, page="queue"))

PRICES = {"claude-opus-5-5": (4.0, 20.0, 0.20, 5.0)}


def cost(i, o, cr, cw, model="claude-opus-5-5"):
    a, b, c, d = PRICES[model]
    return (i * a + o * b + cr * c + cw * d) / 1e6


def run(id, trig, status, i, o, cr, cw, lat, minutes_ago, err=None, model="claude-opus-5-5", spec_id=12):
    return {"id": id, "trigger": trig, "spec_id": spec_id, "model": model if i else None, "input_tokens": i, "output_tokens": o,
            "cache_read_tokens": cr, "cache_write_tokens": cw, "cost_usd": cost(i, o, cr, cw) if i else 0.0, "latency_ms": lat,
            "status": status, "data_version": DATA_VERSION, "error": err, "created_at": (t0 - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds"),
            "question": None if trig != "user" else "We need a left back under 3M EUR who fits LaLiga", "source_run_id": None}


runs = [
    run(44, "user", "ok", 2140, 610, 5820, 0, 8420, 0),
    run(43, "user", "ok", 2310, 702, 5820, 0, 9110, 6),
    run(42, "user", "ok", 2088, 655, 0, 5820, 9870, 14),
    run(41, "event", "ok", 0, 0, 0, 0, 1630, 60 * 49),
    run(40, "schedule", "ok", 0, 0, 0, 0, 1210, 60 * 50),
    run(39, "user", "error", 0, 0, 0, 0, 140, 60 * 24 * 5, err="ANTHROPIC_API_KEY is not set; parse step skipped."),
    run(38, "user", "needs_clarification", 1460, 120, 5820, 0, 2380, 60 * 24 * 5 + 30),
]
pages["runs-empty.html"] = ("runs.html", base_ctx(runs=[], selected=None, trace=None, preview_note=NOTE_SYNTHETIC, page="runs"))

n_lb = int((pool.sub_position == "Left-Back").sum())
tool_calls = [
    {"id": 301, "tool": "parse_request", "args": {"text": "We need a left back under 3M EUR who fits LaLiga", "model": "claude-opus-5-5"}, "args_json": "", "row_count": None, "result_hash": "a91f03c2d4e5", "duration_ms": 3120, "citation_json": None, "result_summary": "Spec: sign_one, Left-Back x1, budget EUR 3,000,000, target ES1, as of 2022-07-01"},
    {"id": 302, "tool": "query_players", "args": {"as_of": "2022-07-01", "sub_position": "Left-Back", "min_prev_minutes": 900}, "args_json": "", "row_count": n_lb, "result_hash": "5c0e9b1f7a22", "duration_ms": 412, "citation_json": None,
     "citation": citation("player_valuations", "sub_position=Left-Back, date<2022-07-01"), "result_summary": f"{n_lb} Left-Backs with a valuation before the as-of date and 900+ minutes in 2021/22"},
    {"id": 303, "tool": "estimate_value", "args": {"as_of": "2022-07-01", "player_ids": f"{n_lb} ids", "horizon_months": 24}, "args_json": "", "row_count": n_lb, "result_hash": "e2d4a9813b70", "duration_ms": 268, "citation_json": None, "result_summary": "q10, q50, q90, EV, P(fit), P(beat pool) per candidate"},
    {"id": 304, "tool": "solve_spec", "args": {"problem_type": "sign_one", "budget_eur": 3_000_000, "lam": 1.0, "kappa": 0.5}, "args_json": "", "row_count": 1, "result_hash": "77ab03fe1c95", "duration_ms": 188, "citation_json": None, "result_summary": "optimal: Rafa Soares; binding: budget; 12 sensitivity re-solves"},
    {"id": 305, "tool": "backtest_spec", "args": {"windows": "2018..2023", "problem_type": "sign_one"}, "args_json": "", "row_count": 6, "result_hash": "0b6f1d2e9c44", "duration_ms": 1940, "citation_json": None, "result_summary": "6 windows scored against 5 baselines"},
    {"id": 306, "tool": "explain", "args": {"model": "claude-opus-5-5", "max_tokens": 700}, "args_json": "", "row_count": None, "result_hash": "c4e8f0a1b2d3", "duration_ms": 3410, "citation_json": None, "result_summary": "Explanation, 4 sentences, no new numbers"},
    {"id": 307, "tool": "propose_action", "args": {"kind": "send_shortlist", "run_id": 42}, "args_json": "", "row_count": 1, "result_hash": "19d2c7e0f8a6", "duration_ms": 22, "citation_json": None, "result_summary": "Proposal P-0007 queued for approval"},
]
from backend.api.context import trace_view  # noqa: E402

trace_42 = trace_view(tool_calls)
pages["runs.html"] = ("runs.html", base_ctx(runs=runs, selected=runs[2], trace=trace_42, preview_note=NOTE_SYNTHETIC, page="runs"))
pages["run_detail.html"] = ("run_detail.html", base_ctx(run=runs[2], tool_calls=tool_calls, trace=trace_42, preview_note=NOTE_SYNTHETIC, page="run"))

# Backtest: the real report when it exists (backend.api.context.backtest_context, the route's own adapter),
# and the empty state from a path that does not exist.
from backend.api.context import backtest_context  # noqa: E402

_REPORT = ROOT / "reports" / "backtest.json"
if _REPORT.exists():
    pages["backtest-preview.html"] = ("backtest.html", base_ctx(**backtest_context(_REPORT, DATA_VERSION), preview_note=None, page="backtest"))
pages["backtest.html"] = ("backtest.html", base_ctx(**backtest_context(HERE / "no-report.json", DATA_VERSION), preview_note=None, page="backtest"))


# Player profile and Replay: the routes' own context builders (backend.api.profile, backend.backtest.stories), so the
# preview renders every page template. Replay is its "cases not built" state; the profile is a real player as of AS_OF.
from backend.api import profile as _profile  # noqa: E402
from backend.backtest import stories as _st  # noqa: E402
from backend.tools import registry as _registry  # noqa: E402

_cur = _registry.duck()
try:
    _pctx = _profile.profile_context(_cur, 126796, AS_OF)
finally:
    _cur.close()
pages["player.html"] = ("player.html", base_ctx(**_pctx, came_from=None, preview_note=None, page="player"))
pages["replay.html"] = ("replay.html", base_ctx(
    available=False, cases_path=str(HERE / "no-cases.parquet"), headline=_st.headline({}), featured=[], story=None,
    story_json=None, not_found=False, results=[], total=0,
    filters={"club": "", "player": "", "window": None, "position": ""}, windows=[], positions=[], part="",
    league_name=None, pitch=None, search_limit=_st.SEARCH_LIMIT, n_answered=0, story_error=False,
    preview_note=None, page="replay"))  # fmt: skip

# ---------------------------------------------------------------- render

def main() -> None:
    env = Environment(loader=FileSystemLoader(FRONTEND / "templates"), autoescape=True, undefined=StrictUndefined,
                      trim_blocks=False, lstrip_blocks=False)
    from backend.api.context import EXAMPLE_QUESTIONS, memory_items

    env.globals["memory_items"] = memory_items  # as backend/api/app.py registers it
    env.globals["example_questions"] = EXAMPLE_QUESTIONS
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT / "static").exists():
        shutil.rmtree(OUT / "static")
    shutil.copytree(FRONTEND / "static", OUT / "static")
    links = []
    for out_name, (tpl, ctx) in pages.items():
        html = env.get_template(tpl).render(**ctx)
        if "\u2014" in html:
            raise SystemExit(f"em dash in {out_name}")
        (OUT / out_name).write_text(html)
        links.append(out_name)
        print(f"wrote {out_name}")
    index = "".join(f'<li><a href="{n}">{n}</a></li>' for n in links)
    (OUT / "index.html").write_text(f"<!doctype html><meta charset=utf-8><title>Preview index</title><ul>{index}</ul>")


if __name__ == "__main__":
    main()
