"""The Ask pick card's new keys and controls: the run line (latency and AI cost from the runs row), the Edit club
rules budget slider and "Try a budget" (budget_eur on POST /runs/{id}/resolve), the money curve's numeric step
budgets, the deals chart's "worth more than they cost" flag, the player modal data, and the photo credit lines
branching on the photo's source. The LLM is faked; data, models and solver are real (2022-07-01)."""

from __future__ import annotations

import re

import pytest

from backend.agent.orchestrator import MAX_RESOLVE_BUDGET_EUR, MIN_RESOLVE_BUDGET_EUR
from backend.api import context as cx
from backend.data.photos import api_football_ids
from backend.data.photos.api_football_ids import ApiImage
from backend.store import repo

from tests.api.routes_common import HX, REPORT, env, no_key  # noqa: F401  (pytest fixtures)


def newest(con) -> int:
    return repo.list_runs(con)[0].id


def spec_of(con, run_id: int):
    return repo.get_spec(con, repo.get_run(con, run_id).spec_id)


# ---------------------------------------------------------------- the run line


@pytest.mark.parametrize(("ms", "text"), [(None, None), (850, "850 ms"), (16_499, "16.5 s"), (125_400, "2 min 05 s")])
def test_latency_text(ms, text):
    assert cx.latency_text(ms) == text


@pytest.mark.parametrize(("usd", "text"), [(None, None), (0, "no AI cost"), (0.0042, "under $0.01"), (0.069693, "$0.07")])
def test_cost_text(usd, text):
    assert cx.cost_text(usd) == text


def test_run_line_reads_the_runs_row(env):
    con, run = env["con"], env["run"]
    row = repo.get_run(con, run.id)
    ctx = cx.ask_context(con, run.id, report_path=REPORT)
    assert ctx["run_latency_ms"] == row.latency_ms and ctx["run_cost_usd"] == row.cost_usd
    assert ctx["run_cost_text"] == cx.cost_text(row.cost_usd) and ctx["run_latency_text"] == cx.latency_text(row.latency_ms)
    html = env["client"].get(f"/?run_id={run.id}").text
    line = html.split('id="runSummary"', 1)[1].split("</div>", 1)[0]
    assert f"Run R-{run.id:04d}" in line
    if row.latency_ms is not None:
        assert f"answered in {cx.latency_text(row.latency_ms)}" in line
    assert f"{cx.cost_text(row.cost_usd)}" in line and "AI cost" in line
    assert "Source for Run time and AI cost" in line  # the two figures cite the runs row


# ---------------------------------------------------------------- the budget slider and "Try a budget"


def test_budget_slider_spans_a_third_to_double_the_asked_budget():
    b = cx.budget_slider(3_000_000, 3_000_000)
    assert b["step"] == 500_000 and b["min"] == 1_000_000 and b["max"] == 6_000_000 and b["value"] == 3_000_000
    assert [t["eur"] for t in b["ticks"]] == [1_000_000, 3_000_000, 6_000_000]
    assert (b["max"] - b["min"]) % b["step"] == 0
    # after a re-solve outside the asked range the scale widens to hold the current budget
    b = cx.budget_slider(9_000_000, 3_000_000)
    assert b["max"] >= 9_000_000 and b["asked"] == 3_000_000 and b["value"] == 9_000_000
    # small budgets never go under what the resolve route accepts
    b = cx.budget_slider(20_000, 20_000)
    assert b["min"] >= MIN_RESOLVE_BUDGET_EUR and b["step"] == 10_000
    assert cx.budget_slider(0, 0) is None and cx.budget_slider(None, None) is None


def test_rules_carry_the_budget_slider_and_the_page_posts_it(env):
    con, run = env["con"], env["run"]
    ctx = cx.ask_context(con, run.id, report_path=REPORT)
    b = ctx["rules"]["budget"]
    assert b["value"] == spec_of(con, run.id).constraints.budget_eur and b["min"] <= b["value"] <= b["max"]
    html = env["client"].get(f"/?run_id={run.id}").text
    form = html.split('id="budgetForm"', 1)[1].split("</form>", 1)[0]
    assert f'hx-post="/runs/{run.id}/resolve"' in form and 'name="budget_eur"' in form
    assert f'min="{b["min"]}" max="{b["max"]}" step="{b["step"]}" value="{b["value"]}"' in form
    # js/ask.js fires "commit" once: on release after a drag, or when arrow keys stop (or Enter, or blur)
    assert 'hx-trigger="commit"' in form
    assert f"R-{run.id:04d}" in html.split('id="rulesPanel"', 1)[1].split('id="w3"', 1)[0]  # the stored run it re-solves


def test_resolve_with_a_budget_keeps_the_other_rules(env):
    client, con, run = env["client"], env["con"], env["run"]
    r = client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "1"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    capped = newest(con)
    assert spec_of(con, capped).constraints.max_non_eu == 1
    # a budget-only post (the slider's) changes the budget and leaves the non-EU cap as it was
    r = client.post(f"/runs/{capped}/resolve", data={"budget_eur": "4500000"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    new = newest(con)
    c = spec_of(con, new).constraints
    assert c.budget_eur == 4_500_000 and c.max_non_eu == 1
    sol = repo.latest_solution_for_spec(con, repo.get_run(con, new).spec_id)
    assert sol.payload.get("source_run_id") == capped
    assert "budget: " in (cx.resolve_change(sol.payload.get("overrides"), c) or "")
    assert f'Re-solved from <a href="/?run_id={capped}">R-{capped:04d}</a>' in r.text
    # "Back to your request" goes to the run this one re-solved
    assert f'href="/?run_id={capped}">Back to your request' in r.text
    # the slider's scale stays anchored on the asked budget, and the rules panel opens on a re-solve
    b = cx.ask_context(con, new, report_path=REPORT)["rules"]["budget"]
    assert b["asked"] == spec_of(con, run.id).constraints.budget_eur and b["value"] == 4_500_000
    panel = r.text.split('id="rulesPanel"', 1)[1].split(">", 1)[0]
    assert "hidden" not in panel


@pytest.mark.parametrize("bad", ["5000", "abc", "4500000.5", str(MAX_RESOLVE_BUDGET_EUR + 1), "-1"])
def test_resolve_refuses_a_bad_budget(env, bad):
    client, con, run = env["client"], env["con"], env["run"]
    before = newest(con)
    r = client.post(f"/runs/{run.id}/resolve", data={"budget_eur": bad}, headers=HX)
    assert r.status_code == 400 and "Not re-solved" in r.text and "Nothing changed" in r.text
    assert newest(con) == before


def test_money_curve_steps_carry_the_budget_in_euros(env):
    ctx = cx.ask_context(env["con"], env["run"].id, report_path=REPORT)
    steps = ctx["money_curve"]["steps"]
    assert steps and all(isinstance(s["eur"], float) and s["eur"] > 0 for s in steps)
    assert [s["eur"] for s in steps] == sorted(s["eur"] for s in steps)
    assert all(s["budget"] == cx.money(s["eur"]) for s in steps)
    html = env["client"].get(f"/?run_id={env['run'].id}").text
    tb = html.split('id="tryBudget"', 1)[1].split("</form>", 1)[0]
    assert 'name="budget_eur"' in tb and 'hx-trigger="commit"' in tb and f'hx-post="/runs/{env["run"].id}/resolve"' in tb


# ---------------------------------------------------------------- the deals segments


def test_deal_dots_flag_who_is_worth_more_than_he_costs(env):
    con, run = env["con"], env["run"]
    ctx = cx.ask_context(con, run.id, report_path=REPORT)
    srow = repo.latest_solution_for_spec(con, repo.get_run(con, run.id).spec_id)
    pts = srow.payload["view"]["pool_points"]
    pn = ctx["deals"]["panels"][0]
    rows = [p for p in pts if (p.get("price_eur") or 0) > 0]
    for lay in ("in", "all"):
        for d in pn["layouts"][lay]["w"]["dots"]:
            p = rows[d["i"]]
            assert d["g"] is (p["ev_eur"] is not None and p["ev_eur"] > p["price_eur"])
    html = env["client"].get(f"/?run_id={run.id}").text
    deals = html.split('id="deals"', 1)[1].split("</section>", 1)[0]
    for label in ("All", "Within budget", "Worth more than they cost"):
        assert f"> {label}</label>" in deals or f">{label}</span>" in deals, label
    assert 'class="ovr"' in deals and 'class="dl-gain"' in deals
    assert re.search(r'<circle class="[^"]*\bgain\b', deals)


# ---------------------------------------------------------------- the player modal


def test_every_shortlist_player_has_modal_data(env):
    con, run = env["con"], env["run"]
    ctx = cx.ask_context(con, run.id, report_path=REPORT)
    hs = ctx["rails"][0]["hangers"]
    html = env["client"].get(f"/?run_id={run.id}").text
    pick = hs[0]
    for k, h in enumerate(hs):
        tpl = html.split(f'<template class="pm-data" data-pid="{h["player_id"]}">', 1)[1].split("</template>", 1)[0]
        assert f'href="/players/{h["player_id"]}?run_id={run.id}"' in tpl and "See his full player report" in tpl
        for label in (f"Price of {h['name']}", f"Value in 2 years of {h['name']}", f"Plays regularly, {h['name']}"):
            assert f"Source for {label}" in tpl
        if k == 0:
            assert "Why not him?" not in tpl
            continue
        mine, theirs = h["ev_eur"] - h["price_eur"], pick["ev_eur"] - pick["price_eur"]
        text = html_unescape(tpl)
        made = f"He creates {cx.money(mine)} of value" if mine >= 0 else f"He would lose {cx.money(-mine)} of value"
        assert "Why not him?" in text and made in text
        if mine != theirs:
            word = "less than" if mine < theirs else "more than"
            assert f"{cx.money(abs(theirs - mine))} {word} {pick['name']}" in text
    # each row and the pick open it
    assert html.count('class="pm-open"') >= len(hs)


def html_unescape(s: str) -> str:
    import html as h

    return h.unescape(s)


# ---------------------------------------------------------------- photo credits by source


def test_api_football_photos_are_credited_and_never_print_none(env, monkeypatch):
    con, run = env["con"], env["run"]
    ctx = cx.ask_context(con, run.id, report_path=REPORT)
    hs = ctx["rails"][0]["hangers"]
    rows = [ApiImage("player", int(h["player_id"]), 1000 + k, "name") for k, h in enumerate(hs[:2])]
    monkeypatch.setattr(api_football_ids, "_pinned", lambda: {(r.kind, r.tm_id): r for r in rows})
    html = env["client"].get(f"/?run_id={run.id}").text
    card = html.split('class="hanger pick"', 1)[1].split("</article>", 1)[0]
    assert "Photo: API-Football" in card
    line = html.split('<p class="ph-credits">', 1)[1].split("</p>", 1)[0]
    assert "Photos from API-Football: " in line and "Wikimedia" not in line.split("No photo:")[0].replace("Photos from Wikimedia Commons", "")
    # every credit the page prints for a photo: the pick's caption, the rail line, each player summary's head
    fig = card.split('<figure class="pc-photo">', 1)[1].split("</figure>", 1)[0]
    heads = [t.split('<div class="pm-tiles">', 1)[0] for t in html.split('<template class="pm-data"')[1:]]
    assert heads and sum("Photo: API-Football" in h for h in heads) == 2
    for part in (fig, line, *heads):
        assert "None" not in part
    # an API headshot has no author or licence link
    assert 'rel="license' not in card
