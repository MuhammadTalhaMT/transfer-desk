"""Fix round, web side: the re-solve label names what changed (I3), the follow-up box escapes what it prints,
follow-up runs read well on the Runs page (Minor 1), the availability flag on every rail card (agentfix I-4),
every run_id parameter is bounded (agentfix I-6), and Send survives any outbox write error (Minor 8)."""

from __future__ import annotations

import pytest

from backend.agent import followup as fu
from backend.agent import rigor
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import context as cx
from backend.approvals import approvals
from backend.store import repo
from tests.agent.test_followup import FakeClient, block_text, block_tool, response
from tests.api.test_followup import AS_OF, HX, env, no_key  # noqa: F401  (fixtures)

BIG = 2**63


# ---------------------------------------------------------------- I3: what a re-solve changed


def test_resolve_change_names_budget_league_and_weights():
    assert cx.resolve_change({"budget_eur": 5_000_000}) == f"budget: {cx.millions(5_000_000)}"
    assert cx.resolve_change({"target_league": "ES1"}) == f"target league: {cx.league_short('ES1') or 'ES1'}"
    assert cx.resolve_change({"lam": 0.5, "theta": 1.0}) == "weights: lam 0.5, theta 1"
    assert cx.resolve_change({"unknown_key": 1}) is None


def test_a_budget_re_solve_page_says_budget_not_non_eu_cap(env, monkeypatch):
    client, con, run = env["client"], env["con"], env["run"]

    def answer(messages):
        return response([block_text("Re-solved.")])

    fake = FakeClient([response([block_tool("resolve_with", {"budget_eur": 5_000_000})], stop="tool_use"), answer])
    monkeypatch.setattr(fu, "make_client", lambda: fake)
    r = client.post(f"/runs/{run.id}/followup", data={"question": "what if the budget is 5M"}, headers=HX)
    assert r.status_code == 200
    new = repo.list_followups(con, run.id)[-1].steps[0]["run_id"]
    page = client.get(f"/?run_id={new}").text
    line = page.split('class="resolved', 1)[1].split("</p>", 1)[0]
    assert f"budget: {cx.millions(5_000_000)}" in line and "non-EU cap" not in line


# ---------------------------------------------------------------- the box escapes what it prints


def test_question_and_answer_are_escaped(env, monkeypatch):
    client, run = env["client"], env["run"]
    evil = '<script>alert("x")</script>'
    monkeypatch.setattr(fu, "make_client", lambda: FakeClient([response([block_text(f"No tool covers {evil}.")])]))
    r = client.post(f"/runs/{run.id}/followup", data={"question": f"wages {evil}"}, headers=HX)
    assert r.status_code == 200
    assert evil not in r.text and "&lt;script&gt;" in r.text


# ---------------------------------------------------------------- Minor 1: follow-up runs on the Runs page


def test_follow_up_runs_are_labelled_with_their_cost(env, monkeypatch):
    client, con, run = env["client"], env["con"], env["run"]
    monkeypatch.setattr(fu, "make_client", lambda: FakeClient([
        response([block_tool("budget_curve", {})], stop="tool_use"), response([block_text("The curve.")])]))
    client.post(f"/runs/{run.id}/followup", data={"question": "show the curve"}, headers=HX)
    f = repo.list_followups(con, run.id)[-1]
    page = client.get(f"/runs?run_id={f.run_id}").text
    assert f"Follow-up on R-{run.id:04d}: show the curve" in page
    assert "Follow-up model call" in page and "Budget curve" in page
    assert '<span class="small muted">Follow-up</span>' in page
    calls = [cx.tool_call_view(t) for t in repo.list_tool_calls(con, f.run_id)]
    tv = cx.trace_view(calls)
    assert tv["cost"]["followup"] == pytest.approx(repo.get_run(con, f.run_id).cost_usd)
    assert tv["cost"]["other"] == 0
    assert any(b["llm"] for b in tv["bars"] if b["tool"] == "followup_model")
    ask = client.get(f"/?run_id={f.run_id}").text
    assert f"is a follow-up question on R-{run.id:04d}" in ask and "stored no problem" not in ask


# ---------------------------------------------------------------- agentfix I-4: the flag on every rail card


def _spec() -> Spec:
    return Spec(problem_type="sign_one", as_of=AS_OF,
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")]))  # fmt: skip


def test_rails_flag_an_alternative_in_russia():
    def p(i, lg):
        return {"player_id": i, "name": f"Player {i}", "sub_position": "Left-Back", "league_id": lg}

    sol = {"picks": [p(1, "ES1")], "runner_up": p(2, "ES1"), "top_alternatives": [p(2, "ES1"), p(3, "RU1")]}
    hs = cx.rails_view(_spec(), sol)[0]["hangers"]
    flags = {h["player_id"]: h["avail_flag"] for h in hs}
    assert flags[1] is None and flags[2] is None
    assert flags[3]["label"] == rigor.availability_label("RU1")
    assert flags[3]["text"] == rigor.availability_flag("Player 3", "RU1", AS_OF)


def test_a_real_alternative_in_russia_is_flagged_on_the_page(env):
    """No patching: the 2022-07-01 left-back answer lists an RU1 alternative (Dmitriy Skopintsev in the pinned
    data), whose stored league_id must reach his card."""
    client, con, run, sol = env["client"], env["con"], env["run"], env["sol"]
    view = repo.latest_solution_for_spec(con, run.spec_id).payload["view"]["players"]
    shown = {sol.runner_up.player_id} | {a.player_id for a in sol.top_alternatives}
    ru = [a for a in sol.top_alternatives if view.get(str(a.player_id), {}).get("league_id") in rigor.AVAILABILITY_LEAGUES
          and a.player_id != sol.runner_up.player_id]  # fmt: skip
    assert ru and ru[0].player_id in shown
    page = client.get(f"/?run_id={run.id}").text
    lg = view[str(ru[0].player_id)]["league_id"]
    card = page.split(f'data-pid="{ru[0].player_id}"', 1)[1].split("</article>", 1)[0]
    assert rigor.availability_label(lg) in card and "FIFA media release" in card


def test_the_rendered_rail_shows_the_flag_on_an_alternative(env, monkeypatch):
    client, run, sol = env["client"], env["run"], env["sol"]
    alt = next(a for a in sol.top_alternatives if a.player_id != sol.runner_up.player_id)
    monkeypatch.setattr(rigor, "availability_flag",
                        lambda name, lg, as_of: "Flag text for the test." if name == alt.name else None)
    monkeypatch.setattr(rigor, "availability_label", lambda lg: "Test availability label")
    page = client.get(f"/?run_id={run.id}").text
    card = page.split(f'data-pid="{alt.player_id}"', 1)[1].split("</article>", 1)[0]
    assert "Test availability label" in card and "Flag text for the test." in card


# ---------------------------------------------------------------- agentfix I-6: every run_id is bounded


@pytest.mark.parametrize("method,url,data", [
    ("get", f"/?run_id={BIG}", None),
    ("post", f"/explain/{BIG}", None),
    ("post", f"/explain/{BIG}/retry", None),
    ("post", f"/reveal/{BIG}", None),
    ("post", f"/runs/{BIG}/resolve", {"max_non_eu": "1"}),
    ("post", f"/runs/{BIG}/queue", None),
    ("post", "/watches", {"run_id": str(BIG)}),
    ("get", f"/runs?run_id={BIG}", None),
    ("get", f"/runs/{BIG}", None),
    ("get", f"/runs/{BIG}/followup", None),
    ("post", f"/runs/{BIG}/followup", {"question": "why not"}),
])  # fmt: skip
def test_run_ids_past_64_bits_are_refused(env, method, url, data):
    client = env["client"]
    r = getattr(client, method)(url, headers=HX, **({"data": data} if data is not None else {}))
    assert r.status_code in (404, 422), (url, r.status_code)


# ---------------------------------------------------------------- Minor 8: Send and any outbox write error


def test_send_survives_an_encoding_error(env, monkeypatch):
    client, con = env["client"], env["con"]
    p = next(x for x in repo.list_proposals(con, "pending") if x.kind in approvals.OUTBOX_KINDS)
    real = approvals._write_outbox

    def bad(*a, **k):
        raise UnicodeEncodeError("ascii", "é", 0, 1, "ordinal not in range")

    monkeypatch.setattr(approvals, "_write_outbox", bad)
    assert client.post(f"/proposals/{p.id}/approve", data={"note": ""}, headers=HX).status_code == 200
    r = client.post(f"/proposals/{p.id}/send", headers=HX)
    assert r.status_code == 200 and "UnicodeEncodeError" in r.text
    assert repo.get_proposal(con, p.id).status == "approved"
    monkeypatch.setattr(approvals, "_write_outbox", real)
