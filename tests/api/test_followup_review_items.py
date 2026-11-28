"""Checks beside the follow-up pages: one non-EU cap range, the outbox write error on the Queue card, and
the price_left term in the score breakdown."""

from __future__ import annotations

import re
from datetime import date

import pytest

from backend.agent import memory
from backend.agent.spec import Constraints, PositionSlot, Spec, Weights
from backend.api import context as cx
from backend.api import routes
from backend.approvals import approvals
from backend.store import repo
from tests.api.test_followup import HX, env, no_key  # noqa: F401  (fixtures)

AS_OF = date(2022, 7, 1)


# ---------------------------------------------------------------- one non-EU cap range


def test_one_non_eu_cap_range_everywhere():
    assert repo.MAX_NON_EU == 10
    assert memory.NON_EU_MAX == cx.MAX_NON_EU == routes.MAX_NON_EU == repo.MAX_NON_EU


def test_the_card_offers_and_marks_any_profile_cap(env):
    client, con, run = env["client"], env["con"], env["run"]
    r = client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "8"}, headers=HX)
    assert r.status_code == 200, r.text[:300]
    seg = r.text.split('id="euSeg"', 1)[1].split("</div>", 1)[0]
    labels = re.findall(r"<button[^>]*>([^<]+)</button>", seg)
    assert labels == ["No cap"] + [str(i) for i in range(repo.MAX_NON_EU + 1)]
    assert re.search(r'aria-pressed="true"[^>]*>8</button>', seg)
    assert client.post(f"/runs/{run.id}/resolve", data={"max_non_eu": "11"}, headers=HX).status_code == 400


# ---------------------------------------------------------------- the outbox write error on the Queue card


def test_outbox_write_error_is_shown_and_send_retries(env, monkeypatch):
    client, con = env["client"], env["con"]
    p = next(x for x in repo.list_proposals(con, "pending") if x.kind in approvals.OUTBOX_KINDS)
    real = approvals._write_outbox

    def full_disk(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(approvals, "_write_outbox", full_disk)
    r = client.post(f"/proposals/{p.id}/approve", data={"note": ""}, headers=HX)
    assert r.status_code == 200
    assert repo.get_proposal(con, p.id).status == "approved"
    assert "could not be written to the outbox, so nothing was sent" in r.text and "No space left on device" in r.text
    assert f'hx-post="/proposals/{p.id}/send"' in r.text  # the retry
    # Send fails the same way: the card says so instead of a 500
    r = client.post(f"/proposals/{p.id}/send", headers=HX)
    assert r.status_code == 200 and "No space left on device" in r.text
    assert repo.get_proposal(con, p.id).status == "approved"
    # the disk is back: Send writes the file
    monkeypatch.setattr(approvals, "_write_outbox", real)
    r = client.post(f"/proposals/{p.id}/send", headers=HX)
    assert r.status_code == 200 and repo.get_proposal(con, p.id).status == "sent"
    assert "could not be written" not in r.text and "Written to the outbox" in r.text


# ---------------------------------------------------------------- price_left in the score breakdown


def _spec(price_left: bool, lam=0.5, kappa=0.5) -> Spec:
    return Spec(problem_type="sign_one", as_of=AS_OF, weights=Weights(lam=lam, kappa=kappa, price_left=price_left),
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")]))  # fmt: skip


def _pick(price_left: bool, p_left=0.2, with_p_left=True) -> dict:
    ev, price, fit, lo = 4_000_000.0, 2_000_000.0, 0.6, 3_000_000.0
    stay = (1 - p_left) if price_left else 1.0
    contrib = stay * ev - price + 0.5 * fit * price - 0.5 * (ev - lo)
    p = {"ev_eur": ev, "price_eur": price, "p_fit": fit, "value_lo": lo, "objective_contrib": contrib}
    if with_p_left:
        p["p_left"] = p_left
    return p


def test_score_view_with_price_left_scales_ev_and_names_the_leaving_term():
    s = cx.score_view(_spec(True), {"picks": [_pick(True)]})
    assert s["ok"] and s["ev"] == pytest.approx(0.8 * 4_000_000) and s["leaving"] == pytest.approx(0.2 * 4_000_000)
    assert s["full_ev"] == 4_000_000 and s["downside"] == pytest.approx(0.5 * 1_000_000)  # downside on the full ev
    assert s["ev"] + s["leaving"] == pytest.approx(s["full_ev"])


def test_score_view_with_price_left_needs_p_left_on_the_pick():
    assert cx.score_view(_spec(True), {"picks": [_pick(True, with_p_left=False)]}) is None


def test_score_view_off_is_unchanged():
    s = cx.score_view(_spec(False), {"picks": [_pick(False)]})
    assert s["ok"] and s["ev"] == 4_000_000 and s["leaving"] is None
    # a price_left contribution read without the option does not add up, so the split is not claimed
    assert not cx.score_view(_spec(False), {"picks": [_pick(True)]})["ok"]


@pytest.mark.parametrize("price_left", [False, True])
def test_score_plain_parts_add_up_from_the_headline_gain(price_left):
    """The headline quotes value minus fee; the charts plot the score. The plain parts must take one to the other."""
    s = cx.score_view(_spec(price_left), {"picks": [_pick(price_left)]})
    assert s["ok"] and s["gain"] == pytest.approx(s["full_ev"] - s["price"])
    assert s["gain"] + s["minutes"] - s["downside"] - (s["leaving"] or 0) == pytest.approx(s["total"])


def test_score_help_shows_the_pick_sum(env):
    app, con, run = env["client"].app, env["con"], env["run"]
    ctx = cx.ask_context(con, run.id)
    ctx["score"] = cx.score_view(_spec(False), {"picks": [_pick(False)]})
    html = app.state.templates.get_template("partials/result.html").render(**ctx)
    # 2.00M gain, 0.5 x 0.6 x 2.00M = 600k minutes, 0.5 x 1.00M = 500k risk: 2.10M
    assert "EUR 2.00M more than he costs, plus EUR 600k for minutes, minus EUR 500k for risk, makes a score of EUR 2.10M." in html
    assert "Best score" not in html and "worth what you pay" not in html


def test_about_card_says_when_his_route_has_no_past_movers(env):
    """With no movers from his league (n = 0) the stored rate is the league's average for every move in; the card
    shows that as the league's figure in the second half instead of leaving it empty."""
    app, con, run = env["client"].app, env["con"], env["run"]
    ctx = cx.ask_context(con, run.id)
    ctx["settle"] = cx.settle_view({"adaptation_rate": 0.6417, "adaptation_n": 0, "league_id": None}, "Eredivisie", "NL1")
    html = app.state.templates.get_template("partials/result.html").render(**ctx)
    band = re.search(r'<div class="why pc-whyband ab-simple (n\d)" id="why">(.*?)</div>\s*<details', html, re.S)
    assert band and band.group(1) == "n2"
    assert "No record for his route</strong>: our data has no past moves from his league to Eredivisie." in band.group(2)
    assert "On average, about 6 in 10 players who move to Eredivisie become regulars. This is the league&#39;s figure, not his." in band.group(2) \
        or "On average, about 6 in 10 players who move to Eredivisie become regulars. This is the league's figure, not his." in band.group(2)
    ctx["settle"] = cx.settle_view({"adaptation_rate": None, "adaptation_n": 0, "league_id": "NL1"}, "Eredivisie", "NL1")
    html = app.state.templates.get_template("partials/result.html").render(**ctx)
    assert "No record for his route" not in html  # he already plays there: nothing to settle into


def test_agent_words_print_plain_but_the_stored_text_is_unchanged():
    raw = "**Why Musa.** He played 2,559 minutes (S3). His chance of regular minutes is 0.655."
    v = cx.explanation_view({"explanation": raw, "picks": [{"p_fit": 0.6553621881337731}]})
    shown = "".join(r["text"] for b in v["explanation_blocks"] for r in b["runs"])
    assert shown == "Why Musa. He played 2,559 minutes. His chance of regular minutes is 66%."
    assert v["explanation"] == raw  # the checked text as stored


def test_result_card_prints_the_leaving_line(env):
    app, con, run = env["client"].app, env["con"], env["run"]
    ctx = cx.ask_context(con, run.id)
    ctx["score"] = cx.score_view(_spec(True), {"picks": [_pick(True)]})
    html = app.state.templates.get_template("partials/result.html").render(**ctx)
    assert "chance of leaving: p_left &times; value" in html
    assert "p_left) on EV when price_left is on" in html  # the deals chart caption (JSON-escaped in data-x)
    ctx["score"] = cx.score_view(_spec(False), {"picks": [_pick(False)]})
    html = app.state.templates.get_template("partials/result.html").render(**ctx)
    assert "chance of leaving" not in html
