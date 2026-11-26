"""Pages for the agentfix brief: the infeasible status on the Ask and Runs pages, the availability flag on the pick
card, out-of-range ids (review M9), a failing API-Football block (review M8), and the demo database
(`demo/demo_state.db`, `tda serve --demo`).

Data and models are real; the LLM is faked by injected parse/explain callables. No test calls an API or binds a port.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api.app import create_app
from backend.data import api_football
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "demo" / "demo_state.db"
AS_OF = date(2022, 7, 1)
ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
USAGE = Usage("claude-opus-5-5", input_tokens=1000, output_tokens=200)
ALBA = 69751
BIG = [2**63, 10**40]


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")
    monkeypatch.setenv("TDA_NO_WARM", "1")


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    def refuse(url, params, key):
        raise AssertionError(f"unexpected API-Football request to {url}")

    monkeypatch.setattr(api_football, "_http_get", refuse)
    monkeypatch.setattr(api_football, "CACHE_DIR", tmp_path / "api_football")


def spec_of(text: str, **constraints) -> Spec:
    c = {"budget_eur": 3_000_000, "slots": [PositionSlot(position="Left-Back")], "target_league": "ES1"} | constraints
    return Spec(problem_type="sign_one", as_of=AS_OF, constraints=Constraints(**c), status="ok", source_text=text)


def explain_any(spec, payload):
    return f"As of {payload['decision_date']}.", USAGE


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """One store with an infeasible run (R-0001) and a run whose pick plays in Russia (R-0002), and an app on it."""
    tmp = tmp_path_factory.mktemp("agentfix")
    db_path = tmp / "app.db"
    con = connect(db_path)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "BACKTEST_JSON", tmp / "backtest.json")
        broke = run_request("a left back for 1 euro who fits LaLiga", AS_OF, db=con, explain=explain_any,
                            parse=lambda t, a, m: (spec_of(t, budget_eur=1), USAGE))  # fmt: skip
        ru = run_request("a centre-back from the Russian league for LaLiga, 5M euros", AS_OF, db=con, explain=explain_any,
                         parse=lambda t, a, m: (spec_of(t, budget_eur=5_000_000, source_leagues=["RU1"],
                                                        slots=[PositionSlot(position="Centre-Back")]), USAGE))  # fmt: skip
    con.close()
    assert broke.status == "infeasible", broke.error
    assert ru.status == "ok" and ru.solution.picks, ru.error
    app = create_app(db_path, outbox_dir=tmp / "outbox", backtest_path=tmp / "backtest.json", warm=False,
                     scheduler=False)  # fmt: skip
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        yield {"client": client, "broke": broke, "ru": ru}


# ---------------------------------------------------------------- item 2: the infeasible status


def test_runs_page_shows_infeasible_plainly(runs):
    r = runs["client"].get("/runs")
    assert r.status_code == 200
    assert "No selection fits" in r.text
    assert '<span class="pill bad" data-status="infeasible"><i></i>No selection fits</span>' in r.text


def test_ask_page_keeps_the_diagnosis_of_an_infeasible_run(runs):
    run_id = runs["broke"].run_id
    r = runs["client"].get(f"/?run_id={run_id}")
    assert r.status_code == 200
    assert "No player satisfies every rule" in r.text and "budget" in r.text.lower()
    assert runs["broke"].solution_json["deciding_constraint"].split(".")[0][:40] in r.text.replace("&#39;", "'")


# ---------------------------------------------------------------- item 4: the availability flag


def test_pick_card_flags_a_club_in_russia(runs):
    res = runs["ru"]
    flags = res.rigor["flags"]
    picked = {p.player_id for p in res.solution.picks}
    assert flags and picked <= {f["player_id"] for f in flags}
    r = runs["client"].get(f"/?run_id={res.run_id}")
    assert r.status_code == 200
    assert 'data-flag="availability"' in r.text
    assert "Club in Russia after 24 Feb 2022: check availability" in r.text
    assert "FIFA" in r.text and "7 March 2022" in r.text and "Check whether it still applies on 2022-07-01" in r.text
    assert "sanction" not in r.text.lower() and "extended since" not in r.text
    assert any("7 March 2022" in q for q in res.rigor["open_questions"])


# ---------------------------------------------------------------- M9: ids out of range


@pytest.mark.parametrize("big", BIG)
@pytest.mark.parametrize("path", ["/runs/{}", "/players/{}"])
def test_out_of_range_path_ids_are_422(runs, path, big):
    r = runs["client"].get(path.format(big))
    assert r.status_code == 422


@pytest.mark.parametrize("bad", [0, -1])
def test_non_positive_path_ids_are_422(runs, bad):
    assert runs["client"].get(f"/runs/{bad}").status_code == 422


def test_largest_valid_id_is_a_404(runs):
    assert runs["client"].get(f"/runs/{2**63 - 1}").status_code == 404
    assert runs["client"].get(f"/players/{2**63 - 1}").status_code == 404


@pytest.mark.parametrize("big", BIG)
def test_out_of_range_run_id_query_on_the_profile_is_422(runs, big):
    assert runs["client"].get(f"/players/{ALBA}?run_id={big}").status_code == 422


@pytest.mark.parametrize("big", BIG)
@pytest.mark.parametrize("path", ["/proposals/{}/approve", "/proposals/{}/reject", "/preferences/{}/remove"])
def test_out_of_range_action_ids_are_422(runs, path, big):
    """The approval queue's action routes are bounded like the run-id routes (fix-round review N-1)."""
    r = runs["client"].post(path.format(big), headers={"Origin": ORIGIN})
    assert r.status_code == 422


# ---------------------------------------------------------------- M8: the API-Football block never 500s


@pytest.mark.parametrize("exc", [OSError("read-only file system"), TypeError("'bool' object is not subscriptable")])
def test_profile_survives_an_api_football_exception(runs, monkeypatch, exc):
    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(api_football, "player_record", boom)
    r = runs["client"].get(f"/players/{ALBA}")
    assert r.status_code == 200
    assert f"The API-Football lookup failed ({type(exc).__name__})" in r.text


def test_profile_survives_an_errors_field_of_an_odd_shape(runs, monkeypatch):
    """API-Football answering `"errors": true` (not a list or an object) made the block raise TypeError."""
    monkeypatch.setenv("API_FOOTBALL_KEY", "fake-key-for-tests-0000")
    monkeypatch.setattr(api_football, "_http_get", lambda url, params, key: {"errors": True, "response": []})
    r = runs["client"].get(f"/players/{ALBA}")
    assert r.status_code == 200
    assert "fake-key-for-tests-0000" not in r.text


# ---------------------------------------------------------------- item 7: the demo database


def _build_script():
    spec = importlib.util.spec_from_file_location("build_demo_db", ROOT / "scripts" / "build_demo_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tracked_seed_is_small_and_holds_nothing_private():
    """No local file paths, e-mail addresses or key-shaped strings anywhere in the file (free pages included), a
    rollback journal (one file is the whole database), and under 2 MB."""
    b = _build_script()
    assert SEED.is_file()
    assert b.seed_issues(SEED) == []
    assert 300_000 < SEED.stat().st_size < b.SEED_MAX_BYTES


def test_seed_scan_catches_what_it_should(tmp_path):
    import sqlite3

    b = _build_script()
    for bad in ["/Users/someone/x", "C:\\Users\\someone", "someone@example.com", "sk-ant-api03-abcdefghijkl",
                "0123456789abcdef0123456789abcdef"]:  # fmt: skip
        p = tmp_path / f"bad{abs(hash(bad))}.db"
        con = sqlite3.connect(p)
        con.execute("create table t (v text)")
        con.execute("insert into t values (?)", (bad,))
        con.commit()
        con.close()
        assert b.seed_issues(p), bad
    ok = tmp_path / "ok.db"
    con = sqlite3.connect(ok)
    con.execute("create table t (v text)")
    con.execute("insert into t values (?)", ("Send to the sporting director @ the July meeting; hash " + "a" * 64,))
    con.commit()
    con.close()
    assert b.seed_issues(ok) == []


def test_seed_scan_reads_values_split_across_pages(tmp_path):
    """A long value is stored on overflow pages; an e-mail address placed across a page boundary is not in the raw
    bytes in one piece, so the scan also reads every text value back through SQLite."""
    import sqlite3

    b = _build_script()
    p = tmp_path / "split.db"
    con = sqlite3.connect(p)
    con.execute("pragma page_size = 1024")
    con.execute("create table t (v text)")
    con.execute("insert into t values (?)", ("x" * 2000 + "someone@example.com" + "y" * 2000,))
    con.commit()
    con.close()
    raw = p.read_bytes()
    issues = b.seed_issues(p)
    assert any("e-mail" in i for i in issues), (issues, b"someone@example.com" in raw)


def test_export_seed_writes_a_checked_compact_copy(tmp_path):
    b = _build_script()
    out = tmp_path / "seed" / "demo_state.db"
    size = b.export_seed(SEED, out)
    assert size == out.stat().st_size and b.seed_issues(out) == []
    assert not Path(f"{out}-wal").exists()


def test_export_seed_refuses_a_private_database_and_keeps_the_old_seed(tmp_path):
    import sqlite3

    b = _build_script()
    src = tmp_path / "src.db"
    con = sqlite3.connect(src)
    con.execute("create table t (v text)")
    con.execute("insert into t values ('/Users/someone/state/app.db')")
    con.commit()
    con.close()
    seed = tmp_path / "demo_state.db"
    seed.write_bytes(b"old")
    with pytest.raises(b.BuildError, match="local file path"):
        b.export_seed(src, seed)
    assert seed.read_bytes() == b"old" and not seed.with_name(seed.name + ".tmp").exists()


def test_seed_has_three_finished_runs_with_explanations():
    import sqlite3

    con = sqlite3.connect(f"file:{SEED}?mode=ro&immutable=1", uri=True)
    try:
        assert [r[0] for r in con.execute("select status from runs order by id")] == ["ok", "ok", "ok"]
        checks = [r[0] for r in con.execute("select json_extract(json, '$.explanation_check') from solutions")]
    finally:
        con.close()
    assert len(checks) >= 3 and set(checks) == {"passed"}


def _isolate_demo_env(monkeypatch):
    """`demo_scratch` writes TDA_STATE_DB and TDA_OUTBOX_DIR into os.environ. setenv (not delenv, which records
    nothing for an unset variable) makes monkeypatch restore both, so later tests never see the scratch copy."""
    monkeypatch.setenv("TDA_STATE_DB", "")
    monkeypatch.setenv("TDA_OUTBOX_DIR", "")


def test_serve_demo_serves_a_scratch_copy_and_leaves_the_seed_alone(tmp_path, monkeypatch):
    from backend import cli

    before = hashlib.sha256(SEED.read_bytes()).hexdigest()
    _isolate_demo_env(monkeypatch)
    scratch = cli.demo_scratch(parent=tmp_path)
    assert scratch.db.parent.parent == tmp_path and scratch.db != SEED
    assert scratch.db.read_bytes() == SEED.read_bytes()
    from backend.config import settings
    from backend.store.db import state_db_path

    assert state_db_path() == scratch.db and registry.state_db_path() == scratch.db
    assert scratch.db.resolve() != Path(settings.state_db).resolve()
    monkeypatch.setenv("TDA_NO_SCHEDULER", "")  # the default a reviewer's shell has: only demo_app may turn it off
    app = cli.demo_app(scratch)
    assert app.state.cfg.db_path == scratch.db and app.state.cfg.outbox_dir == scratch.outbox
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        # review I-7: no scheduler, so the upstream job never writes the user's own state/ folder
        assert app.state.scheduler is None
        r = client.get("/runs")
        assert r.status_code == 200 and all(f"R-000{i}" in r.text for i in (1, 2, 3))
        con = connect(scratch.db)
        try:
            first = repo.list_runs(con)[-1].id
        finally:
            con.close()
        assert client.get(f"/?run_id={first}").status_code == 200
    assert hashlib.sha256(SEED.read_bytes()).hexdigest() == before


def test_serve_demo_refuses_reload_and_hands_uvicorn_the_app(tmp_path, monkeypatch):
    import uvicorn
    from typer.testing import CliRunner

    from backend import cli

    _isolate_demo_env(monkeypatch)
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append((app, kw)))
    real = cli.demo_scratch
    monkeypatch.setattr(cli, "demo_scratch", lambda: real(parent=tmp_path))
    runner = CliRunner()
    refused = runner.invoke(cli.app, ["serve", "--demo", "--reload"])
    assert refused.exit_code != 0 and calls == []
    ok = runner.invoke(cli.app, ["serve", "--demo", "--port", "8765"])
    assert ok.exit_code == 0, ok.output
    ((app, kw),) = calls
    assert not isinstance(app, str) and kw["port"] == 8765 and kw.get("reload") in (None, False)
    assert Path(app.state.cfg.db_path).parent.parent == tmp_path
    assert not Path(app.state.cfg.db_path).parent.exists()  # review minor 7: the copy goes when the server stops
    assert app.state.cfg.db_path != SEED and SEED.is_file()
    help_text = runner.invoke(cli.app, ["serve", "--help"]).output
    assert "--demo" in help_text and "demo_state.db" in help_text


def test_demo_env_is_restored_after_a_demo_test(tmp_path):
    """Review minor 3: checked inside one test, not by test order. After monkeypatch undoes, neither variable is left
    pointing at the scratch copy."""
    before = {k: os.environ.get(k) for k in ("TDA_STATE_DB", "TDA_OUTBOX_DIR")}
    from backend import cli

    mp = pytest.MonkeyPatch()
    try:
        _isolate_demo_env(mp)
        scratch = cli.demo_scratch(parent=tmp_path)
        assert os.environ["TDA_STATE_DB"] == str(scratch.db)
    finally:
        mp.undo()
    assert {k: os.environ.get(k) for k in before} == before
