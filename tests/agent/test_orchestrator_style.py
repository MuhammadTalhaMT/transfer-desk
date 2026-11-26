"""A style reference end to end through the orchestrator. The LLM is faked; the data, models and solver are real."""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent.cost import Usage
from backend.agent.orchestrator import run_request
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.models.style import STYLE_THRESHOLD
from backend.store import repo
from backend.store.db import connect
from backend.tools import registry

AS_OF = date(2022, 7, 1)
USAGE = Usage("claude-opus-5-5", input_tokens=100, output_tokens=50)
TEXT = "a left back who plays like Jordi Alba, up to 10m, for a LaLiga club"


@pytest.fixture(scope="module", autouse=True)
def no_real_backtest_report(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "BACKTEST_JSON", tmp_path_factory.mktemp("reports") / "backtest.json")
        yield


def style_parse(name: str, position: str):
    def parse(text, as_of, memory):
        return Spec(
            problem_type="sign_one",
            as_of=as_of,
            constraints=Constraints(budget_eur=10_000_000, slots=[PositionSlot(position=position)],
                                    target_league="ES1", similar_to_name=name),
            status="ok",
            source_text=text,
        ), USAGE
    return parse


def plain_explain(spec, payload):
    return f"{payload['picks'][0]['name']} is the pick.", USAGE


@pytest.fixture(scope="module")
def alba_db(tmp_path_factory):
    return tmp_path_factory.mktemp("state") / "app.db"


@pytest.fixture(scope="module")
def alba_run(alba_db):
    con = connect(alba_db)
    res = run_request(TEXT, AS_OF, parse=style_parse("Jordi Alba", "Left-Back"), explain=plain_explain, db=con)
    yield con, res
    con.close()


def test_style_reference_filters_the_pick(alba_run):
    con, res = alba_run
    assert res.error is None, res.error
    assert res.status == "ok" and res.solution.status == "optimal"
    assert res.spec.constraints.similar_to == 69751
    pick = res.solution_json["picks"][0]
    assert res.solution.picks[0].player_id != 69751
    assert pick["style_similarity"] >= STYLE_THRESHOLD - 1e-6
    style = res.solution_json["style"]
    assert style["plays_like"] == "Jordi Alba" and style["predicts_playing_time"] is False
    assert style["candidates_meeting_threshold"] > 0
    calls = repo.list_tool_calls(con, res.run_id)
    assert "style_similarity" in {c.tool for c in calls}
    assert all(c.citations for c in calls if c.tool == "style_similarity")
    assert any(a.startswith("Style reference: ") for a in res.spec.assumptions)


def test_style_reference_without_ea_row_is_unsupported(tmp_path):
    con = connect(tmp_path / "app.db")
    try:
        res = run_request("a winger who plays like Khvicha Kvaratskhelia, up to 10m", AS_OF,
                          parse=style_parse("Khvicha Kvaratskhelia", "Left Winger"), explain=plain_explain, db=con)
    finally:
        con.close()
    assert res.status == "unsupported"
    assert res.solution is None


def test_style_block_discloses_candidates_without_an_ea_rating(alba_run):
    """Candidates with no EA FC row cannot be compared and are left out; the payload (the explanation's input)
    says how many, out of how many at the Spec's positions and ages, and which EA dates were read."""
    con, res = alba_run
    style = res.solution_json["style"]
    n, missing = style["candidates_at_positions_and_ages"], style["candidates_without_ea_profile"]
    assert n > 0 and 0 <= missing <= n
    assert style["without_ea_profile_share"] == round(missing / n, 2)
    assert style["reference_ea_ratings_dated"] == "2021-09-23"  # the FIFA 22 edition, the last before 2022-07-01
    assert style["candidate_ea_ratings_dated"] <= AS_OF.isoformat()
    assert style["candidates_meeting_threshold"] <= n - missing
    assert "level removed" in style["measure"]
    # the counts match the stored candidates: left-backs in the pool with no EA row read
    pool = registry.query_players(res.spec).data
    lbs = pool[pool["sub_position"] == "Left-Back"]
    assert n == len(lbs)
    assert llm_numbers_grounded(res)


def llm_numbers_grounded(res) -> bool:
    from backend.agent.llm import ungrounded_numbers
    s = res.solution_json["style"]
    text = (f"The style match uses EA FC ratings dated {s['candidate_ea_ratings_dated']}; "
            f"{s['candidates_without_ea_profile']} of {s['candidates_at_positions_and_ages']} candidates have no "
            f"comparable EA FC profile and were left out.")
    return not ungrounded_numbers(text, res.solution_json)


def test_result_card_shows_the_ea_date_and_the_left_out_count(alba_run, alba_db, tmp_path):
    from fastapi.testclient import TestClient

    from backend.api.app import create_app

    _, res = alba_run
    style = res.solution_json["style"]
    app = create_app(alba_db, outbox_dir=tmp_path / "outbox", backtest_path=tmp_path / "none.json", warm=False,
                     scheduler=False)  # fmt: skip
    with TestClient(app, base_url="http://localhost", headers={"Origin": "http://localhost"}) as client:
        html = client.get(f"/?run_id={res.run_id}").text
    assert f"Style match uses EA FC ratings dated {style['candidate_ea_ratings_dated']}" in html
    assert f"{style['candidates_without_ea_profile']:,} of {style['candidates_at_positions_and_ages']:,} candidates" in html
    assert "Plays like Jordi Alba" in html
    assert "fifa_update_date &lt; " in html or "fifa_update_date < " in html  # the hover source of the note


def test_style_json_counts_every_candidate_that_cannot_be_compared():
    """Left out = NaN similarity: no EA row, and also a matched row too incomplete to give a vector."""
    import math

    import pandas as pd

    from backend.agent.orchestrator import style_json

    spec = style_parse("Jordi Alba", "Left-Back")("", AS_OF, [])[0].model_copy(deep=True)
    spec.constraints.similar_to = 69751
    scored = pd.DataFrame({
        "player_id": [1, 2, 3, 4], "sub_position": ["Left-Back"] * 3 + ["Right-Back"], "age": [24.0] * 4,
        "style_similarity": [0.5, math.nan, math.nan, 0.9],
        "style_ea_update": ["2021-09-23", "2021-09-23", None, "2021-09-23"],  # player 2: rated but incomplete
    })  # fmt: skip
    out = style_json(spec, scored)
    assert out["candidates_at_positions_and_ages"] == 3 and out["candidates_without_ea_profile"] == 2
    assert out["candidates_meeting_threshold"] == 1 and out["without_ea_profile_share"] == 0.67


def test_style_step_shows_in_steps_and_progress(alba_run):
    from backend.api.context import steps_view
    from backend.api.progress import Job, stages

    con, res = alba_run
    steps = steps_view(repo.list_tool_calls(con, res.run_id))["stages"]
    style = next(s for s in steps if s["key"] == "style_similarity")
    assert style["label"] == "Comparing styles"
    assert style["detail"].endswith(f" at or above {STYLE_THRESHOLD}")  # row_count of the logged call
    job = Job(id="j", query="q", created=0.0)
    job.record({"event": "spec", "status": "ok", "squad_rule": False, "style": False})
    assert next(s for s in stages(job) if s["key"] == "style_similarity")["state"] == "skipped"
