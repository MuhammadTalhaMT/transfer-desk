"""Eval set shape, field scoring and the `tda eval` no-key path. No network."""

import json
import os
import subprocess
import sys
from collections import Counter
from datetime import date

from backend.agent import llm
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.agent.validator import load_vocab
from backend.config import settings
from evals.run_eval import FIELDS, load_cases, score_case

CASES = settings.root / "evals" / "nl_to_spec.jsonl"


def test_eval_set_shape():
    cases = load_cases(CASES)
    assert len(cases) == 33
    tags = Counter(c["tag"] for c in cases)
    assert tags == {"pdf": 1, "sign_one": 6, "squad_fill": 5, "ambiguous": 3, "style": 3, "out_of_scope": 2,
                    "source_league": 3, "memory": 2, "non_eu": 5, "squad": 3}
    vocab = load_vocab()
    for c in cases:
        exp = c["expected"]
        assert set(exp) <= set(FIELDS), c["text"]
        assert set(c) <= {"tag", "text", "expected", "memory"}, c["text"]
        assert "status" in exp
        if exp.get("target_league"):
            assert exp["target_league"] in vocab.competitions, c["text"]
        for s in exp.get("slots", []):
            PositionSlot(**s)
        assert set(exp.get("source_leagues", [])) <= vocab.competitions, c["text"]
        if exp["status"] == "ok":
            assert "source_leagues" in exp, c["text"]  # a spurious source league must cost a field
            assert exp.get("target_league"), c["text"]  # ok needs the club's league, from text or memory
    statuses = Counter(c["expected"]["status"] for c in cases)
    # two style-in-words cases became ok (solved without the unmeasured trait, agentfix item 5)
    assert statuses == {"ok": 27, "needs_clarification": 4, "unsupported": 2}
    assert "\u2014" not in CASES.read_text(encoding="utf-8")


def test_non_eu_cases_score_the_cap_and_include_a_league_only_ask():
    """A cap only when the text states one: "fits LaLiga" alone, or non-EU wording without a number, is null."""
    cases = [c for c in load_cases(CASES) if c["tag"] == "non_eu"]
    assert all("max_non_eu" in c["expected"] for c in cases)
    assert {c["expected"]["max_non_eu"] for c in cases} == {None, 0, 1, 2}
    league_only = [c for c in cases if c["expected"]["max_non_eu"] is None and "LaLiga" in c["text"]
                   and "non-EU" not in c["text"]]
    assert league_only
    vocab = load_vocab()
    for c in cases:
        exp = c["expected"]
        spec = Spec(problem_type=exp["problem_type"], status="ok", as_of=date(2022, 7, 1), source_text=c["text"],
                    constraints=Constraints(slots=[PositionSlot(**s) for s in exp["slots"]], budget_eur=exp["budget_eur"],
                                            target_league=exp["target_league"], max_non_eu=exp["max_non_eu"]))
        assert score_case(exp, spec)["max_non_eu"] is True
        if exp["max_non_eu"] is not None:  # the parse-side check keeps a cap the text states
            assert llm.check_parsed(spec, [], vocab).constraints.max_non_eu == exp["max_non_eu"], c["text"]


def test_pdf_case_expected_values():
    pdf = next(c for c in load_cases(CASES) if c["tag"] == "pdf")
    assert pdf["text"] == "I need a left back under 3M€ who fits LaLiga"
    assert pdf["expected"] == {
        "problem_type": "sign_one",
        "slots": [{"position": "Left-Back", "count": 1}],
        "budget_eur": 3_000_000,
        "age_min": None,
        "age_max": None,
        "foot": None,
        "target_league": "ES1",
        "source_leagues": [],
        "status": "ok",
    }


def _spec(**kw) -> Spec:
    return Spec(
        problem_type=kw.get("problem_type", "squad_fill"),
        as_of=date(2022, 7, 1),
        constraints=Constraints(
            budget_eur=kw.get("budget_eur", 20_000_000),
            slots=kw.get("slots", [PositionSlot(position="Centre-Back"), PositionSlot(position="Left Winger")]),
            age_max=kw.get("age_max"),
        ),
        status=kw.get("status", "ok"),
    )


def test_score_case_partial_and_slot_order():
    expected = {
        "problem_type": "squad_fill",
        "slots": [{"position": "Left Winger", "count": 1}, {"position": "Centre-Back", "count": 1}],
        "budget_eur": 20_000_000,
        "age_max": 25,
        "status": "ok",
    }
    got = score_case(expected, _spec(age_max=26))
    assert got == {"problem_type": True, "slots": True, "budget_eur": True, "age_max": False, "status": True}


def test_score_case_merges_duplicate_slots():
    expected = {"slots": [{"position": "Centre-Back", "count": 2}]}
    spec = _spec(slots=[PositionSlot(position="Centre-Back"), PositionSlot(position="Centre-Back")])
    assert score_case(expected, spec) == {"slots": True}


def test_tda_eval_without_key_exits_nonzero(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    proc = subprocess.run(
        [sys.executable, "-c", "from backend.cli import app; app(['eval'])"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode != 0
    assert "ANTHROPIC_API_KEY" in proc.stdout + proc.stderr


def test_run_survives_a_failing_case(monkeypatch, tmp_path):
    import anthropic
    import httpx2

    from backend.agent.cost import Usage
    from evals import run_eval

    cases = tmp_path / "cases.jsonl"
    rows = [
        {"tag": "pdf", "text": "a", "expected": {"budget_eur": 3_000_000, "status": "ok"}},
        {"tag": "sign_one", "text": "b", "expected": {"budget_eur": 1, "status": "ok"}},
        {"tag": "sign_one", "text": "c", "expected": {"status": "ok"}},
    ]
    cases.write_text("\n".join(json.dumps(r) for r in rows))

    def fake_parse(text, as_of, memory, vocab=None):
        if text == "b":
            raise anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
        spec = _spec(problem_type="sign_one", budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")])
        return spec, Usage(settings.parse_model, 1000, 100, 0, 0)

    monkeypatch.setattr(run_eval, "_client", lambda: None)
    monkeypatch.setattr(run_eval, "parse_request", fake_parse)
    out = run_eval.run(cases, tmp_path / "eval.md")
    report = out.read_text(encoding="utf-8")
    assert "**Field accuracy: 3/5 (60.0%).**" in report
    assert "Cases fully correct: 2/3" in report
    assert "error: Connection error." in report
    assert "Total estimated cost: $0.0120" in report  # 2 x (1000 x $4 + 100 x $20) / 1e6


# ---- fix round 1: style reason scoring, billed failures counted

def test_style_cases_score_the_proxy_offer():
    for c in load_cases(CASES):
        wants = c["tag"] == "style" and c["expected"]["status"] == "unsupported"
        assert ("proxy_offered" in c["expected"]) == wants, c["text"]
        if wants:
            assert c["expected"]["proxy_offered"] is True


def test_score_case_proxy_offered():
    expected = {"status": "unsupported", "proxy_offered": True}
    good = _spec(status="unsupported").model_copy(update={
        "unsupported_reason": "No event-level style stats. I can rank by P(900+ league minutes next season) instead."})
    vague = _spec(status="unsupported").model_copy(update={"unsupported_reason": "Style is not in the data."})
    assert score_case(expected, good) == {"status": True, "proxy_offered": True}
    assert score_case(expected, vague) == {"status": True, "proxy_offered": False}
    assert score_case(expected, _spec(status="unsupported")) == {"status": True, "proxy_offered": False}


def test_run_counts_usage_from_failed_billed_calls(monkeypatch, tmp_path):
    from backend.agent.cost import Usage
    from backend.agent.llm import ParseTruncated
    from evals import run_eval

    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps({"tag": "pdf", "text": "a", "expected": {"status": "ok"}}))

    def fake_parse(text, as_of, memory, vocab=None):
        raise ParseTruncated("hit max_tokens", usage=Usage(settings.parse_model, 1000, 100, 0, 0))

    monkeypatch.setattr(run_eval, "_client", lambda: None)
    monkeypatch.setattr(run_eval, "parse_request", fake_parse)
    report = run_eval.run(cases, tmp_path / "eval.md").read_text(encoding="utf-8")
    assert "**Field accuracy: 0/1 (0.0%).**" in report
    assert "Total estimated cost: $0.0060" in report  # (1000 x $4 + 100 x $20) / 1e6


# ---- source_leagues (controller follow-up)

def test_source_league_dev_cases():
    src = [c for c in load_cases(CASES) if c["tag"] == "source_league"]
    assert any(c["expected"]["status"] == "ok" and c["expected"]["source_leagues"] for c in src)
    assert any(len(c["expected"]["source_leagues"]) > 1 for c in src)
    only_source = [c for c in src if c["expected"]["status"] == "needs_clarification"]
    assert only_source and all(c["expected"]["target_league"] is None and c["expected"]["source_leagues"]
                               for c in only_source)


def test_score_case_source_leagues_is_a_set():
    spec = _spec().model_copy(deep=True)
    spec.constraints.source_leagues = ["PO1", "FR1"]
    assert score_case({"source_leagues": ["FR1", "PO1"]}, spec) == {"source_leagues": True}
    assert score_case({"source_leagues": ["FR1"]}, spec) == {"source_leagues": False}
    assert score_case({"source_leagues": []}, _spec()) == {"source_leagues": True}


def test_report_names_the_actual_cases_file(monkeypatch, tmp_path):
    from backend.agent.cost import Usage
    from evals import run_eval

    cases = tmp_path / "other_cases.jsonl"
    cases.write_text(json.dumps({"tag": "pdf", "text": "a", "expected": {"status": "ok"}}))
    monkeypatch.setattr(run_eval, "_client", lambda: None)
    monkeypatch.setattr(run_eval, "parse_request",
                        lambda t, a, m, vocab=None: (_spec(), Usage(settings.parse_model, 1, 1, 0, 0)))
    report = run_eval.run(cases, tmp_path / "eval.md").read_text(encoding="utf-8")
    assert "other_cases.jsonl" in report
    assert "nl_to_spec.jsonl" not in report


# ---- club-profile memory (controller ruling)

def test_memory_dev_cases():
    mem = [c for c in load_cases(CASES) if c["tag"] == "memory"]
    assert len(mem) == 2 and all(c["memory"] and "applied_from_memory" in c["expected"] for c in mem)
    from_profile = [c for c in mem if c["expected"]["applied_from_memory"]]
    overridden = [c for c in mem if not c["expected"]["applied_from_memory"]]
    assert from_profile and from_profile[0]["expected"]["source_leagues"]  # only a source league in the text
    assert from_profile[0]["expected"]["status"] == "ok"
    assert overridden and overridden[0]["expected"]["target_league"] not in overridden[0]["memory"][0]


def test_score_case_applied_from_memory_only_when_expected():
    spec = _spec().model_copy(update={"applied_from_memory": ["Our club plays in LaLiga (ES1)"]})
    assert "applied_from_memory" not in score_case({"status": "ok"}, spec)
    assert score_case({"applied_from_memory": ["Our club plays in LaLiga (ES1) "]}, spec) == {"applied_from_memory": True}
    assert score_case({"applied_from_memory": []}, spec) == {"applied_from_memory": False}


def test_runner_passes_case_memory_through(monkeypatch, tmp_path):
    from backend.agent.cost import Usage
    from evals import run_eval

    cases = tmp_path / "cases.jsonl"
    cases.write_text("\n".join(json.dumps(r) for r in [
        {"tag": "memory", "memory": ["Our club plays in LaLiga (ES1)"], "text": "a", "expected": {"status": "ok"}},
        {"tag": "pdf", "text": "b", "expected": {"status": "ok"}},
    ]))
    seen = {}

    def fake_parse(text, as_of, memory, vocab=None):
        seen[text] = memory
        seen["vocab"] = vocab
        return _spec(), Usage(settings.parse_model, 1, 1, 0, 0)

    monkeypatch.setattr(run_eval, "_client", lambda: None)
    monkeypatch.setattr(run_eval, "parse_request", fake_parse)
    run_eval.run(cases, tmp_path / "eval.md")
    assert seen.pop("vocab") == load_vocab()  # the pinned snapshot, whatever the app's active one is
    assert seen == {"a": ["Our club plays in LaLiga (ES1)"], "b": []}


def test_source_only_dev_case_uses_belgium():
    src = [c for c in load_cases(CASES) if c["tag"] == "source_league" and c["expected"]["status"] == "needs_clarification"]
    assert [c["expected"]["source_leagues"] for c in src] == [["BE1"]]
    assert src[0]["expected"]["target_league"] is None


def test_run_offline_writes_one_section_per_set(tmp_path):
    """`tda eval --offline` scoring on synthetic case files (never the held-out sets): no client, no cost."""
    from evals import run_eval

    a, b = tmp_path / "set_a.jsonl", tmp_path / "set_b.jsonl"
    a.write_text(json.dumps({"tag": "sign_one", "text": "Need a LB for La Liga, budget 3M",
                             "expected": {"slots": [{"position": "Left-Back", "count": 1}], "budget_eur": 3000000,
                                          "target_league": "ES1", "status": "ok"}}) + "\n", encoding="utf-8")
    b.write_text(json.dumps({"tag": "sign_one", "text": "Need a striker for the Eredivisie, budget 7M",
                             "expected": {"budget_eur": 1, "status": "ok"}}) + "\n", encoding="utf-8")
    out = run_eval.run_offline(paths=(a, b), out_path=tmp_path / "eval_offline.md")
    md = out.read_text(encoding="utf-8")
    assert md.count("\n## `") == 2
    assert "4/4 (100.0%)" in md and "1/1" in md  # set a: every field right, the case fully right
    assert "1/2 (50.0%)" in md and "0/1" in md  # set b: budget wrong on purpose
    assert "budget_eur=7000000" in md  # the miss names the field and what the reader got
    assert "258/258" in md and "developed against `evals/nl_to_spec.jsonl` only" in md
    assert "\u2014" not in md


def test_offline_rescore_appends_and_keeps_the_first_scores(tmp_path):
    """A re-score after review fixes is appended under its own heading; the scored-once section stays as written,
    a second re-score is refused, and a plain run never overwrites an existing report."""
    import pytest

    from evals import run_eval

    a = tmp_path / "set_a.jsonl"
    a.write_text(json.dumps({"tag": "sign_one", "text": "Need a LB for La Liga, budget 3M",
                             "expected": {"budget_eur": 3000000, "status": "ok"}}) + "\n", encoding="utf-8")
    out = tmp_path / "eval_offline.md"
    run_eval.run_offline(paths=(a,), out_path=out)
    first = out.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        run_eval.run_offline(paths=(a,), out_path=out)
    run_eval.run_offline(paths=(a,), out_path=out, rescore=True)
    md = out.read_text(encoding="utf-8")
    assert md.startswith(first.rstrip("\n"))
    assert md.count(run_eval.RESCORE_HEADING) == 1 and "informed by the misses" in md
    with pytest.raises(FileExistsError):
        run_eval.run_offline(paths=(a,), out_path=out, rescore=True)
    assert "\u2014" not in md


def test_offline_rescore_needs_the_first_report(tmp_path):
    import pytest

    from evals import run_eval

    with pytest.raises(FileNotFoundError):
        run_eval.run_offline(paths=(), out_path=tmp_path / "eval_offline.md", rescore=True)
