"""The date picker's lower bound and its restore after a refused date, the default weights in the help text, and
the close-call chip when no sensitivity cell named a player."""

from __future__ import annotations

import html as htmllib
import json
import re
from datetime import date
from pathlib import Path

import pytest

from backend.agent.spec import Weights
from backend.api import context as cx
from backend.api import routes
from backend.config import settings
from tests.api.test_followup import HX, env, no_key  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[2]
SHELL = (ROOT / "frontend" / "static" / "js" / "shell.js").read_text()
RESULT = (ROOT / "frontend" / "templates" / "partials" / "result.html").read_text()


def _date_btn(text: str) -> str:
    m = re.search(r'<button[^>]*id="dateBtn"[^>]*>', text, re.S)
    assert m, "no #dateBtn on the page"
    return m.group(0)


def _js_fn(name: str) -> str:
    """The source of one top-level shell.js function, up to the next function at the same indent."""
    m = re.search(r"\n  function " + name + r"\(.*?(?=\n  function |\n  var |\n  /\*)", SHELL, re.S)
    assert m, f"no function {name} in shell.js"
    return m.group(0)


# ---------------------------------------------------------------- the picker's lower bound


def test_date_button_renders_data_start_when_the_context_has_it(env, monkeypatch):
    real = routes.base_ctx
    start = date.fromisoformat(settings.data_start)
    monkeypatch.setattr(routes, "base_ctx", lambda con, page=None: real(con, page) | {"data_start": start})
    r = env["client"].get("/")
    assert r.status_code == 200
    btn = _date_btn(r.text)
    assert f'data-start="{settings.data_start}"' in btn
    assert "data-end=" in btn and "data-today=" in btn and "data-cur=" in btn


def test_date_button_without_data_start_leaves_it_empty(env, monkeypatch):
    real = routes.base_ctx
    monkeypatch.setattr(routes, "base_ctx", lambda con, page=None: {k: v for k, v in real(con, page).items() if k != "data_start"})
    r = env["client"].get("/")
    assert r.status_code == 200
    assert 'data-start=""' in _date_btn(r.text)


def test_base_ctx_supplies_data_start(env):
    r = env["client"].get("/")
    assert f'data-start="{settings.data_start}"' in _date_btn(r.text)


def test_shell_reads_the_lower_bound():
    bounds = _js_fn("dpBounds")
    assert 'getAttribute("data-start")' in bounds and "min:" in bounds
    assert "d < B.min" in _js_fn("outside")


def test_steps_days_and_prev_stop_at_the_lower_bound():
    step = _js_fn("dpStep")
    assert "outside(to, B) ? null : to" in step  # a step below the start is disabled, as one past the end is
    render = _js_fn("renderDp")
    assert "dt < B.min" in render and "before the data starts" in render  # days before it are disabled
    assert re.search(r'data-dp="prev"\'\s*\+\s*\(firstM !== null && thisM <= firstM \? " disabled"', render)


# ---------------------------------------------------------------- restore after a refused date


def test_pick_date_keeps_the_previous_label_and_value():
    pick = _js_fn("pickDate")
    keep, ease, write = pick.index("clockPrev = {"), pick.index("easeText("), pick.index("inp.value = isoDate")
    assert keep < ease and keep < write  # kept before either is overwritten
    restore = _js_fn("restoreClock")
    assert "inp.value = p.val" in restore and "easeText(lbl, p.lbl)" in restore and "clockChanged = false" in restore


def test_a_failed_clock_request_restores_and_a_body_swap_forgets():
    on_fail = _js_fn("onFail")
    assert 'elt.closest("#clockForm")) restoreClock()' in on_fail
    assert "if (tg === document.body) clockPrev = null;" in SHELL


def test_clock_refuses_a_date_before_data_start(env):
    """The case the bound guards: the server answers 400, which onFail turns into a restore."""
    client = env["client"]
    before = date.fromisoformat(settings.data_start).replace(day=1)
    before = before.replace(year=before.year - 1)
    r = client.post("/clock", data={"date": before.isoformat(), "action": "set"}, headers=HX)
    assert r.status_code == 400 and "Nothing changed" in r.text


# ---------------------------------------------------------------- default weights in the help text


def test_help_text_states_the_real_default_weights(env):
    w = Weights()
    assert (w.lam, w.kappa) == (0.5, 0.0)
    assert "κ 0.5 was chosen" not in RESULT and "κ 0.5 comes from" not in RESULT
    assert '{%- set w_def = "λ 0.5, κ 0" -%}' in RESULT
    page = env["client"].get(f"/?run_id={env['run'].id}").text
    # the help leaf's expert lines travel in data-x as JSON (non-ASCII escaped), so read them back as JSON
    lines = []
    for raw in re.findall(r"data-x='([^']*)'", page):
        for item in json.loads(htmllib.unescape(raw)) or []:
            lines.append(item["f"] if isinstance(item, dict) else item)
    defaults = [s for s in lines if s.startswith("The default ")]
    assert defaults, "no help line states the default weights"
    for s in defaults:
        assert s.startswith(f"The default λ {w.lam:g}, κ {w.kappa:g} "), s


# ---------------------------------------------------------------- the close-call chip


def _force_close(monkeypatch, full: str, name: str):
    real = cx.verdict_view

    def fake(spec, sol):
        out = real(spec, sol)
        if out is None:
            return out
        out = dict(out)
        out.setdefault("sens_total", 12)
        out.setdefault("sens_keep", 7)
        out["close"] = {"n": 5, "changed": 5, "total": out["sens_total"], "name": name, "full": full, "pid": None,
                        "lead": f"The pick changes to {name} in 5 of {out['sens_total']} tested weightings",
                        "split": f"{name} in 5"}
        return out

    monkeypatch.setattr(cx, "verdict_view", fake)


def _chip(text: str) -> str:
    m = re.search(r'<span class="tag warn">(.*?)</span>', text, re.S)
    assert m, "no close-call chip"
    return re.sub(r"<[^>]+>", "", m.group(1)).strip()


def test_close_call_chip_without_a_named_player(env, monkeypatch):
    _force_close(monkeypatch, "another player", "player")
    r = env["client"].get(f"/?run_id={env['run'].id}")
    assert r.status_code == 200
    assert _chip(r.text) == "Close call"
    assert "other settings pick player" not in r.text


def test_close_call_chip_with_a_named_player(env, monkeypatch):
    _force_close(monkeypatch, "Some Otherplayer", "Otherplayer")
    r = env["client"].get(f"/?run_id={env['run'].id}")
    assert r.status_code == 200
    chip = _chip(r.text)
    assert chip.startswith("Close call") and chip.endswith("Otherplayer")
