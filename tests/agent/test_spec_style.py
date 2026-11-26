"""Style reference on the Spec: parse-side check, validator resolution and refusal, and the eval cases.

The validator reads the pinned snapshot (players, valuations, appearances and the EA FC file) for a Spec with a
style reference. No network: the eval cases are run through the deterministic half of the parse (the model's
fields taken from each case's expected values, the reference name as the request writes it).
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.agent import llm
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.agent.validator import ADAPTATION_PROXY, load_vocab, resolve_reference, shortlist, validate
from backend.config import settings
from backend.data.duck import open_duck
from evals.run_eval import EVAL_AS_OF, FIELDS, load_cases, score_case

AS_OF = date(2022, 7, 1)
ALBA, KVARATSKHELIA = 69751, 502670
EVAL_FILES = ["nl_to_spec.jsonl", "nl_to_spec_blind_v2.jsonl", "nl_to_spec_heldout.jsonl"]
# The reference as each style case's request writes it (what the parse puts in similar_to_name).
NAMES = {69751: "Jordi Alba", 234803: "Andrew Robertson", 65230: "Sergio Busquets", 502670: "Khvicha Kvaratskhelia",
         139208: "Virgil van Dijk", 225083: "N'Golo Kante", 418560: "Haaland"}  # fmt: skip


@pytest.fixture(scope="module")
def con():
    c = open_duck()
    yield c
    c.close()


@pytest.fixture(scope="module")
def vocab():
    return load_vocab()


def lb(**kw) -> Spec:
    slots = kw.pop("slots", [PositionSlot(position="Left-Back")])
    return Spec(problem_type="sign_one" if len(slots) == 1 else "squad_fill", as_of=kw.pop("as_of", AS_OF),
                source_text=kw.pop("text", ""),
                constraints=Constraints(budget_eur=10_000_000, slots=slots, target_league="ES1", **kw))  # fmt: skip


def test_unset_style_fields_stay_out_of_the_dump():
    raw = lb().model_dump(mode="json")["constraints"]
    assert "similar_to" not in raw and "similar_to_name" not in raw
    raw = lb(similar_to=ALBA, similar_to_name="Jordi Alba").model_dump(mode="json")["constraints"]
    assert raw["similar_to"] == ALBA and raw["similar_to_name"] == "Jordi Alba"


def test_named_reference_resolves_and_keeps_status(con, vocab):
    out = validate(lb(similar_to_name="Jordi Alba"), vocab, con)
    assert out.status == "ok"
    assert out.constraints.similar_to == ALBA
    notes = [a for a in out.assumptions if a.startswith("Style reference: Jordi Alba")]
    assert len(notes) == 1 and "not shown to predict playing time" in notes[0]
    assert validate(out, vocab, con) == out  # idempotent: the orchestrator validates again


def test_reference_without_an_ea_row_is_unsupported(con, vocab):
    out = validate(lb(similar_to_name="Khvicha Kvaratskhelia"), vocab, con)
    assert out.status == "unsupported"
    assert out.constraints.similar_to == KVARATSKHELIA
    assert "EA FC" in out.unsupported_reason and ADAPTATION_PROXY in out.unsupported_reason
    # a Spec built in code with the id alone is refused the same way
    bare = validate(lb(similar_to=KVARATSKHELIA), vocab, con)
    assert bare.status == "unsupported" and bare.constraints.similar_to_name == "Khvicha Kvaratskhelia"


def test_unsupported_wins_over_a_clarification(con, vocab):
    spec = lb(similar_to_name="Khvicha Kvaratskhelia").model_copy(deep=True)
    spec.constraints.budget_eur = 0
    out = validate(spec, vocab, con)
    assert out.status == "unsupported"


def test_reference_before_the_ea_file_is_unsupported(con, vocab):
    # FIFA 15, the first edition, is dated 2014-09-18: nothing is rated before it
    out = validate(lb(similar_to_name="Jordi Alba", as_of=date(2014, 7, 1)), vocab, con)
    assert out.status == "unsupported" and out.constraints.similar_to == ALBA


def test_ambiguous_name_asks(con, vocab):
    out = validate(lb(similar_to_name="Busquets"), vocab, con)
    assert out.status == "needs_clarification" and out.constraints.similar_to is None
    assert "Sergio Busquets" in out.clarification_question and "Uri Busquets" in out.clarification_question
    assert validate(out, vocab, con).clarification_question == out.clarification_question


@pytest.mark.parametrize("name", ["Paolo Maldini", "Zzyzx Qwerty"])
def test_unknown_reference_is_refused_with_the_proxy(con, vocab, name):
    """A player outside the data has no EA row: refused like any style ask, never asked again."""
    out = validate(lb(similar_to_name=name), vocab, con)
    assert out.status == "unsupported" and out.constraints.similar_to is None
    assert "could not find a player" in out.unsupported_reason and ADAPTATION_PROXY in out.unsupported_reason
    assert score_case({"status": "unsupported", "proxy_offered": True}, out) == {"status": True, "proxy_offered": True}


def test_several_matches_always_ask_and_list_the_obvious_player(con, vocab):
    """A name that matches several players is asked about every time; the slot's position group and as-of value
    only order the list."""
    cf = resolve_reference(con, "Haaland", AS_OF, {"Centre-Forward"})
    assert [r.name for r in cf] == ["Erling Haaland", "Markus Haaland"]  # Markus is kept, just listed second
    out = validate(lb(similar_to_name="Haaland", slots=[PositionSlot(position="Centre-Forward")]), vocab, con)
    assert out.status == "needs_clarification" and out.constraints.similar_to is None
    assert "Erling Haaland" in out.clarification_question and "Markus Haaland" in out.clarification_question
    ronaldo = resolve_reference(con, "Ronaldo", AS_OF)  # three players named just Ronaldo do not hide Cristiano
    assert ronaldo[0].name == "Cristiano Ronaldo" and sum(r.name == "Ronaldo" for r in ronaldo) >= 3
    values = [r.market_value_eur or -1 for r in ronaldo]
    assert values == sorted(values, reverse=True)


def test_busquets_at_the_default_date_asks_with_both_listed(con, vocab):
    """At 2026-06-12 Sergio Busquets has no valuation in the year before; he is still an option, listed first."""
    spec = lb(similar_to_name="Busquets", as_of=date(2026, 6, 12), slots=[PositionSlot(position="Defensive Midfield")])
    out = validate(spec, vocab, con)
    assert out.status == "needs_clarification" and out.constraints.similar_to is None
    q = out.clarification_question
    assert "Sergio Busquets" in q and "Uri Busquets" in q and q.index("Sergio Busquets") < q.index("Uri Busquets")


def test_xavi_keeps_xavi_in_the_list(con, vocab):
    found = resolve_reference(con, "Xavi", AS_OF, {"Central Midfield"})
    assert 7607 in [r.player_id for r in shortlist(found)] and found[0].player_id == 7607
    out = validate(lb(similar_to_name="Xavi", slots=[PositionSlot(position="Central Midfield")]), vocab, con)
    assert out.status == "needs_clarification" and "Xavi (born 1980-01-25" in out.clarification_question
    assert "more" in out.clarification_question  # 7 matches, 5 listed


def test_shortlist_always_includes_the_highest_valued_match():
    from backend.agent.validator import Reference

    refs = [Reference(i, f"P{i}", None, "Central Midfield", True, 100 - i) for i in range(1, 7)]
    refs.append(Reference(99, "Star", None, "Left-Back", True, 10_000))  # other group: ordered last
    top = shortlist(refs)
    assert len(top) == 5 and top[-1].player_id == 99 and [r.player_id for r in top[:4]] == [1, 2, 3, 4]


def test_same_name_players_are_told_apart_by_the_birth_date(con, vocab):
    """Two attacking midfielders called Kaka: the answer gives the birth date the question listed."""
    spec = lb(similar_to_name="Kaka", slots=[PositionSlot(position="Attacking Midfield")])
    asked = validate(spec, vocab, con)
    assert asked.status == "needs_clarification" and "born 1982-04-22" in asked.clarification_question
    answered = lb(similar_to_name="Kaka", slots=[PositionSlot(position="Attacking Midfield")],
                  text="a 10 who plays like Kaka\n\nAnswer to your question: the one born 1982-04-22")  # fmt: skip
    out = validate(answered, vocab, con)
    assert out.constraints.similar_to == 3366
    assert out.constraints.similar_to_name == "Kaká"  # the resolved player's own name


def test_resolved_name_is_the_players_full_name(con, vocab):
    out = validate(lb(similar_to_name="N'Golo Kante", slots=[PositionSlot(position="Central Midfield")]), vocab, con)
    assert out.constraints.similar_to == 225083 and out.constraints.similar_to_name == "N'Golo Kanté"
    assert validate(out, vocab, con) == out


def test_keeper_reference_for_an_outfield_slot_is_refused(con, vocab):
    out = validate(lb(similar_to_name="Jan Oblak"), vocab, con)
    assert out.status == "unsupported" and "goalkeeper" in out.unsupported_reason
    assert ADAPTATION_PROXY in out.unsupported_reason
    mixed = lb(similar_to_name="Jordi Alba", slots=[PositionSlot(position="Left-Back"), PositionSlot(position="Goalkeeper")])
    out = validate(mixed, vocab, con)
    assert out.status == "unsupported" and "includes goalkeeper positions" in out.unsupported_reason


def test_resolution_folds_accents_and_reads_only_before_as_of(con):
    assert [r.player_id for r in resolve_reference(con, "N'Golo Kante", AS_OF)] == [225083]
    # Pedri's first valuation and appearance are after 2018: unknown on 1 July 2018
    assert resolve_reference(con, "Pedri", date(2018, 7, 1)) == []
    assert [r.player_id for r in resolve_reference(con, "Pedri", AS_OF)] == [683840]


def test_check_parsed_keeps_only_a_name_in_the_request(vocab):
    text = "Find a left back who plays like Jordi Alba for LaLiga, under 10M EUR."
    kept = llm.check_parsed(lb(text=text, similar_to_name="Jordi Alba"), [], vocab)
    assert kept.constraints.similar_to_name == "Jordi Alba" and kept.constraints.similar_to is None
    dropped = llm.check_parsed(lb(text=text, similar_to_name="Marcelo", similar_to=ALBA), [], vocab)
    assert dropped.constraints.similar_to_name is None and dropped.constraints.similar_to is None
    assert llm.STYLE_ASKED_NOTE in dropped.assumptions  # the who question is open (agentfix review minor 9)
    assert dropped.status == "needs_clarification"


def test_prompt_supports_named_players_and_keeps_eval_names_out(vocab):
    prompt = llm.build_system_prompt(vocab)
    assert "similar_to_name" in prompt and "Style reference" in prompt
    for pid, name in NAMES.items():
        if pid != ALBA:  # Jordi Alba is the dev-set case and the prompt's example
            assert name.split()[-1] not in prompt, name


def _style_cases():
    for f in EVAL_FILES:
        for c in load_cases(settings.root / "evals" / f):
            if "similar_to" in c["expected"]:
                yield f, c


def test_new_style_cases_split_across_blind_and_heldout_and_are_marked():
    files = [f for f, c in _style_cases() if c.get("added_with_style")]
    assert files.count("nl_to_spec_blind_v2.jsonl") == 3 and files.count("nl_to_spec_heldout.jsonl") == 2
    assert "similar_to" in FIELDS
    marked = [c for f in EVAL_FILES for c in load_cases(settings.root / "evals" / f) if "added_with_style" in c]
    assert len(marked) == 5 and all(c["added_with_style"] is True for c in marked)
    assert all("similar_to" in c["expected"] for c in marked)
    # the relabelled held-out Haaland case is an existing case, not one written with the feature
    haaland = [c for f, c in _style_cases() if "Haaland" in c["text"]]
    assert len(haaland) == 1 and not haaland[0].get("added_with_style")
    assert haaland[0]["expected"]["status"] == "needs_clarification" and haaland[0]["expected"]["similar_to"] is None


@pytest.mark.parametrize("case", [c for _, c in _style_cases()], ids=lambda c: c["text"][:40])
def test_eval_cases_parse_to_similar_to(case, con, vocab):
    """The deterministic half of `parse_request` at the eval's decision date gives the expected id and status."""
    exp = case["expected"]
    assert set(exp) <= set(FIELDS) and "\u2014" not in case["text"]
    name = next(n for n in NAMES.values() if n.lower() in case["text"].lower())
    slots = [PositionSlot(**s) for s in exp.get("slots", [{"position": "Left-Back", "count": 1}])]
    parsed = llm.ParsedRequest(
        problem_type=exp.get("problem_type", "sign_one"), slots=slots, budget_eur=exp.get("budget_eur", 12_000_000),
        age_min=exp.get("age_min"), age_max=exp.get("age_max"), foot=exp.get("foot"),
        target_league=exp.get("target_league", "IT1"), source_leagues=exp.get("source_leagues", []),
        status="ok", similar_to_name=name, applied_from_memory=exp.get("applied_from_memory", []),
    )  # fmt: skip
    memory = list(case.get("memory", []))
    spec = validate(llm.check_parsed(llm.to_spec(parsed, case["text"], EVAL_AS_OF), memory, vocab), vocab, con)
    assert spec.constraints.similar_to == exp["similar_to"]
    scores = score_case(exp, spec)
    assert scores["status"] and scores["similar_to"], (scores, spec.unsupported_reason, spec.clarification_question)
    if "proxy_offered" in exp:
        assert scores["proxy_offered"]
    if exp["similar_to"] is None:  # a name with several matches: asked about, every match an option
        assert "matches several players" in spec.clarification_question


def test_run_eval_scores_cases_added_with_style_on_their_own_line(monkeypatch, tmp_path):
    import json

    from backend.agent.cost import Usage
    from evals import run_eval

    cases = tmp_path / "cases.jsonl"
    rows = [
        {"tag": "sign_one", "text": "a", "expected": {"budget_eur": 10_000_000, "status": "ok"}},
        {"tag": "similar_to", "text": "b", "expected": {"budget_eur": 1, "status": "ok"}, "added_with_style": True},
    ]
    cases.write_text("\n".join(json.dumps(r) for r in rows))

    def fake_parse(text, as_of, memory, vocab=None):
        return lb(), Usage(settings.parse_model, 1000, 100, 0, 0)

    monkeypatch.setattr(run_eval, "_client", lambda: None)
    monkeypatch.setattr(run_eval, "parse_request", fake_parse)
    report = run_eval.run(cases, tmp_path / "eval.md").read_text(encoding="utf-8")
    assert "**Field accuracy: 2/2 (100.0%).** Cases fully correct: 1/1." in report  # the headline leaves b out
    assert "Cases added with the style feature" in report and "field accuracy 1/2 (50.0%), fully correct 0/1" in report
    assert "similar_to (added with style)" in report  # its miss is listed, marked
    assert "Total estimated cost: $0.0120" in report  # both calls are billed
