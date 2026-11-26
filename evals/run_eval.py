"""NL-to-Spec eval: parse each request with the live model, validate it, and score field by field.

Scoring is partial: only the keys present in a case's `expected` are scored. Slots compare as a multiset of
(position, count), with repeated positions merged. The Spec is scored after `validate`, as the app sees it.
Writes reports/eval.md with per-field accuracy, per-case misses, tokens and estimated cost.

Run: `uv run tda eval` (needs ANTHROPIC_API_KEY; every run is billed).
`uv run tda eval --followup [--offline]` scores the follow-up loop on evals/followup.jsonl (`run_followup`).

Case files: tests/agent/test_llm.py reads every evals/*.jsonl and, for a case whose `expected` has `budget_eur`,
reads `case["text"]`. Follow-up cases use `question`, so they must never carry `expected.budget_eur` (a check on a
tool's budget goes in `expected.checks`).
`uv run tda eval --offline` scores the offline reader (`backend/agent/offline_parse.py`) on all three case sets with
no API calls and writes reports/eval_offline.md.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import anthropic

from backend.agent.cost import Usage, cost_usd
from backend.agent.llm import LLMError, _client, parse_request
from backend.agent.spec import Spec
from backend.agent.validator import load_vocab
from backend.config import settings

FIELDS = ("problem_type", "slots", "budget_eur", "age_min", "age_max", "foot", "target_league", "source_leagues", "status",
          "proxy_offered", "applied_from_memory", "max_non_eu", "squad_places_free", "similar_to")
# Style asks must offer the adaptation proxy: P(900+ league minutes next season). Scored on style cases only.
_PROXY = re.compile(r"\bminutes?\b|\b900\b", re.IGNORECASE)
EVAL_AS_OF = date(2022, 7, 1)  # a summer window inside the snapshot, so as_of checks never fire

ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = ROOT / "evals" / "nl_to_spec.jsonl"


def load_cases(path: Path = CASES_PATH) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _slots_key(slots) -> Counter:
    c: Counter = Counter()
    for s in slots:
        pos, n = (s["position"], s.get("count", 1)) if isinstance(s, dict) else (s.position, s.count)
        c[pos] += n
    return c


def _actual(spec: Spec, field: str):
    if field in ("problem_type", "status", "applied_from_memory"):
        return getattr(spec, field)
    if field == "slots":
        return spec.constraints.slots
    if field == "proxy_offered":
        return bool(spec.unsupported_reason and _PROXY.search(spec.unsupported_reason))
    return getattr(spec.constraints, field)


def score_case(expected: dict, spec: Spec) -> dict[str, bool]:
    """Field -> correct, for the fields present in `expected`."""
    out: dict[str, bool] = {}
    for field in FIELDS:
        if field not in expected:
            continue
        got = _actual(spec, field)
        if field == "slots":
            out[field] = _slots_key(got) == _slots_key(expected[field])
        elif field == "source_leagues":
            out[field] = set(got) == set(expected[field])
        elif field == "applied_from_memory":  # verbatim lines, order-insensitive, whitespace-trimmed
            out[field] = {m.strip() for m in got} == {m.strip() for m in expected[field]}
        else:
            out[field] = got == expected[field]
    return out


def run(cases_path: Path = CASES_PATH, out_path: Path | None = None) -> Path:
    """Run the eval live and write the markdown report. Raises MissingAPIKey before any call if no key is set."""
    _client()  # fail fast on a missing key, before reading data or spending anything
    out_path = out_path or settings.reports_dir / "eval.md"
    cases = load_cases(cases_path)
    vocab = load_vocab()

    field_hits: dict[str, list[bool]] = defaultdict(list)
    rows: list[tuple[str, str, list[str], str]] = []
    # Cases marked `added_with_style` were written alongside the style part of the parse prompt, so they are not
    # blind: they are scored on their own line and kept out of the headline figures.
    side_hits: list[bool] = []
    side_rows: list[tuple[str, str, list[str], str]] = []
    usage_by_model: dict[str, Usage] = {}
    for i, case in enumerate(cases, 1):
        print(f"[{i}/{len(cases)}] {case['text']}", file=sys.stderr)
        side = bool(case.get("added_with_style"))
        try:
            spec, usage = parse_request(case["text"], EVAL_AS_OF, list(case.get("memory", [])), vocab=vocab)
        except anthropic.AuthenticationError:
            raise  # a bad key fails every case; stop instead of billing nothing and reporting zeros
        except (LLMError, anthropic.APIError) as exc:  # scored as a miss on every expected field, run continues
            billed = getattr(exc, "usage", None)  # a call that ran and then failed is still billed
            if billed is not None:
                usage_by_model[billed.model] = usage_by_model[billed.model] + billed if billed.model in usage_by_model else billed
            for f in case["expected"]:
                (side_hits if side else field_hits[f]).append(False)
            (side_rows if side else rows).append((case["tag"], case["text"], list(case["expected"]), f"error: {exc}"))
            continue
        usage_by_model[usage.model] = usage_by_model[usage.model] + usage if usage.model in usage_by_model else usage
        scores = score_case(case["expected"], spec)
        for f, ok in scores.items():
            (side_hits if side else field_hits[f]).append(ok)
        misses = [f for f, ok in scores.items() if not ok]
        detail = "; ".join(f"{f}={_fmt(_actual(spec, f))}" for f in misses)
        (side_rows if side else rows).append((case["tag"], case["text"], misses, detail))

    total_cost = sum(cost_usd(u) for u in usage_by_model.values())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_report(field_hits, rows, usage_by_model, total_cost, vocab.data_end, cases_path,
                                side_hits=side_hits, side_rows=side_rows), encoding="utf-8")  # fmt: skip
    print(f"field accuracy {_acc(sum(field_hits.values(), []))}, cost ${total_cost:.4f}; wrote {out_path}")
    return out_path


def _display(path: Path) -> str:
    """Repo-relative path when the cases file lives in the repo, else the absolute path."""
    path = Path(path).resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def _fmt(v) -> str:
    if isinstance(v, list):
        return "[" + ", ".join(x if isinstance(x, str) else f"{x.position} x{x.count}" for x in v) + "]"
    return repr(v)


def _acc(hits: list[bool]) -> str:
    return f"{sum(hits)}/{len(hits)} ({100 * sum(hits) / len(hits):.1f}%)" if hits else "n/a"


def _report(field_hits, rows, usage_by_model, total_cost, data_end, cases_path: Path, *, side_hits=(),
            side_rows=()) -> str:  # fmt: skip
    all_hits = sum(field_hits.values(), [])
    exact = sum(1 for _, _, misses, _ in rows if not misses)
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# NL-to-Spec eval",
        "",
        f"Run {when}. Cases: `{_display(cases_path)}` ({len(rows)} requests), decision date {EVAL_AS_OF.isoformat()}, "
        f"Transfermarkt snapshot ending {data_end.isoformat()}. Specs are scored after the validator.",
        "",
        f"**Field accuracy: {_acc(all_hits)}.** Cases fully correct: {exact}/{len(rows)}.",
        "",
        "| Field | Correct | Accuracy |",
        "|---|---|---|",
    ]
    for f in FIELDS:
        h = field_hits.get(f, [])
        if h:
            lines.append(f"| {f} | {sum(h)}/{len(h)} | {100 * sum(h) / len(h):.1f}% |")
    if side_rows:
        side_exact = sum(1 for _, _, misses, _ in side_rows if not misses)
        lines += ["", f"Cases added with the style feature (written alongside the parse prompt, so not blind; not in "
                      f"the figures above): field accuracy {_acc(list(side_hits))}, fully correct "
                      f"{side_exact}/{len(side_rows)}."]  # fmt: skip
    lines += ["", "## Misses", ""]
    missed = [r for r in rows if r[2]] + [(f"{t} (added with style)", x, m, d) for t, x, m, d in side_rows if m]
    if not missed:
        lines.append("None.")
    else:
        lines += ["| Tag | Request | Wrong fields (got) |", "|---|---|---|"]
        for tag, text, _, detail in missed:
            lines.append(f"| {tag} | {text.replace('|', '/')} | {detail.replace('|', '/')} |")
    lines += ["", "## Tokens and cost", "", "| Model | Input | Output | Cache read | Cache write | Cost (USD) |",
              "|---|---|---|---|---|---|"]
    for m, u in sorted(usage_by_model.items()):
        lines.append(f"| {m} | {u.input_tokens} | {u.output_tokens} | {u.cache_read_tokens} | "
                     f"{u.cache_write_tokens} | {cost_usd(u):.4f} |")
    lines += [
        "",
        f"**Total estimated cost: ${total_cost:.4f}**, at list prices in `backend/config.py` "
        "(Anthropic pricing, Nov 2026). Actual billing may differ.",
        "",
    ]
    return "\n".join(lines)


OFFLINE_SETS = (ROOT / "evals" / "nl_to_spec.jsonl", ROOT / "evals" / "nl_to_spec_heldout.jsonl",
                ROOT / "evals" / "nl_to_spec_blind_v2.jsonl")
_OFFLINE_NOTE = (
    "The offline reader's rules were developed against `evals/nl_to_spec.jsonl` only, so its score on that set is "
    "in-sample and says little about phrasings it has not seen. "
    "`evals/nl_to_spec_heldout.jsonl` and `evals/nl_to_spec_blind_v2.jsonl` were not read while the rules were "
    "written; this report is the first score of the reader on them (a later re-score after changes is appended "
    "under its own heading and never replaces this one). For comparison, the live "
    "Claude reader scores 258/258 fields and 33/33 cases on `evals/nl_to_spec.jsonl` (`reports/eval.md`)."
)


RESCORE_HEADING = "## After review fixes (informed by the misses)"
_RESCORE_NOTE = (
    "A code review read the misses listed above and the reader's rules were changed in response (generic ask-guards "
    "and context rules, checked on `evals/nl_to_spec.jsonl` and invented phrasings only, never on the text of these "
    "sets). The scores below are therefore informed by the misses and are not a clean held-out measure: the scores "
    "above stay the headline. A fresh unseen set is the only clean measure from here."
)


def score_offline(cases: list[dict], vocab) -> dict:
    """Score one case list with the offline reader. A crash in the reader scores as a miss on every expected field."""
    from backend.agent.offline_parse import parse_offline  # local: the live eval never needs it

    field_hits: dict[str, list[bool]] = defaultdict(list)
    rows: list[tuple[str, str, list[str], str]] = []
    side_hits: list[bool] = []
    side_rows: list[tuple[str, str, list[str], str]] = []
    for case in cases:
        side = bool(case.get("added_with_style"))
        try:
            spec, _ = parse_offline(case["text"], EVAL_AS_OF, list(case.get("memory", [])), vocab=vocab)
        except Exception as exc:  # noqa: BLE001 - a reader crash is a scored miss, never a stopped run
            for f in case["expected"]:
                (side_hits if side else field_hits[f]).append(False)
            (side_rows if side else rows).append((case["tag"], case["text"], list(case["expected"]),
                                                  f"error: {type(exc).__name__}: {exc}"))  # fmt: skip
            continue
        scores = score_case(case["expected"], spec)
        for f, ok in scores.items():
            (side_hits if side else field_hits[f]).append(ok)
        misses = [f for f, ok in scores.items() if not ok]
        detail = "; ".join(f"{f}={_fmt(_actual(spec, f))}" for f in misses)
        (side_rows if side else rows).append((case["tag"], case["text"], misses, detail))
    return {"field_hits": field_hits, "rows": rows, "side_hits": side_hits, "side_rows": side_rows}


def run_offline(paths=OFFLINE_SETS, out_path: Path | None = None, *, rescore: bool = False) -> Path:
    """Score the offline reader (no API calls, no cost) on each case set and write one report with a section per set.

    The first report holds the scored-once result, so a plain run never overwrites an existing one
    (FileExistsError). `rescore=True` appends one "after review fixes" section to the existing report and leaves
    everything above it as written; a second re-score is refused the same way."""
    out_path = out_path or settings.reports_dir / "eval_offline.md"
    if rescore:
        return _rescore_offline(paths, out_path)
    if out_path.exists():
        raise FileExistsError(f"{out_path} already holds the scored-once result; use --rescore to append a re-score, "
                              "or move the file away to start over")  # fmt: skip
    vocab = load_vocab()
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# NL-to-Spec eval, offline reader",
        "",
        f"Run {when}. Reader: `backend/agent/offline_parse.py` (pattern matching, model `offline-rules`, no API "
        f"calls, cost $0). Decision date {EVAL_AS_OF.isoformat()}, Transfermarkt snapshot ending "
        f"{vocab.data_end.isoformat()}. Same scoring as `tda eval` (`evals/run_eval.py` `score_case`), after the "
        "validator.",
        "",
        _OFFLINE_NOTE,
        "",
        "| Set | Field accuracy | Cases fully correct |",
        "|---|---|---|",
    ]
    sections: list[str] = []
    for path in paths:
        res = score_offline(load_cases(path), vocab)
        hits = sum(res["field_hits"].values(), [])
        exact = sum(1 for _, _, misses, _ in res["rows"] if not misses)
        lines.append(f"| `{_display(path)}` | {_acc(hits)} | {exact}/{len(res['rows'])} |")
        print(f"{_display(path)}: field accuracy {_acc(hits)}, cases {exact}/{len(res['rows'])}")
        sections += _offline_section(path, res)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines + sections + [""]), encoding="utf-8")
    print(f"wrote {out_path}")
    return out_path


def _sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rescore_offline(paths, out_path: Path) -> Path:
    if not out_path.exists():
        raise FileNotFoundError(f"{out_path} does not exist: a re-score is appended to the scored-once report")
    old = out_path.read_text(encoding="utf-8")
    if RESCORE_HEADING in old:
        raise FileExistsError(f"{out_path} already holds a re-score after review fixes; it is done once")
    vocab = load_vocab()
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = ["", RESCORE_HEADING, "",
             f"Run {when}. Revised reader: `backend/agent/offline_parse.py` sha256 `{_sha256(ROOT / 'backend/agent/offline_parse.py')}`. "
             f"Same decision date and scoring as above. {_RESCORE_NOTE}", "",
             "| Set | Field accuracy | Cases fully correct |", "|---|---|---|"]  # fmt: skip
    sections: list[str] = []
    for path in paths:
        res = score_offline(load_cases(path), vocab)
        hits = sum(res["field_hits"].values(), [])
        exact = sum(1 for _, _, misses, _ in res["rows"] if not misses)
        lines.append(f"| `{_display(path)}` | {_acc(hits)} | {exact}/{len(res['rows'])} |")
        print(f"after review fixes, {_display(path)}: field accuracy {_acc(hits)}, cases {exact}/{len(res['rows'])}")
        # one heading level down, so the re-score sits under its own heading
        sections += [ln.replace("## `", "### `", 1).replace("### Misses", "#### Misses", 1)
                     for ln in _offline_section(path, res)]  # fmt: skip
    out_path.write_text(old.rstrip("\n") + "\n" + "\n".join(lines + sections + [""]), encoding="utf-8")
    print(f"appended to {out_path}")
    return out_path


def _offline_section(path: Path, res: dict) -> list[str]:
    rows, field_hits = res["rows"], res["field_hits"]
    exact = sum(1 for _, _, misses, _ in rows if not misses)
    out = ["", f"## `{_display(path)}`", "",
           f"**Field accuracy: {_acc(sum(field_hits.values(), []))}.** Cases fully correct: {exact}/{len(rows)}.", "",
           "| Field | Correct | Accuracy |", "|---|---|---|"]  # fmt: skip
    for f in FIELDS:
        h = field_hits.get(f, [])
        if h:
            out.append(f"| {f} | {sum(h)}/{len(h)} | {100 * sum(h) / len(h):.1f}% |")
    side_rows = res["side_rows"]
    if side_rows:
        side_exact = sum(1 for _, _, misses, _ in side_rows if not misses)
        out += ["", f"Cases added with the style feature (not in the figures above): field accuracy "
                    f"{_acc(list(res['side_hits']))}, fully correct {side_exact}/{len(side_rows)}."]  # fmt: skip
    out += ["", "### Misses", ""]
    missed = [r for r in rows if r[2]] + [(f"{t} (added with style)", x, m, d) for t, x, m, d in side_rows if m]
    if not missed:
        out.append("None.")
    else:
        out += ["| Tag | Request | Wrong fields (got) |", "|---|---|---|"]
        for tag, text, _, detail in missed:
            out.append(f"| {tag} | {text.replace('|', '/')} | {detail.replace('|', '/')} |")
    return out


# ---------------------------------------------------------------- follow-up eval (tda eval --followup)
#
# Cases in evals/followup.jsonl are questions on one stored demo answer, built in a temporary state database
# with the real pipeline (data, value model, solver) and a fixed parse: a left-back under EUR 3M who fits LaLiga,
# as of 2022-07-01. Placeholders ({pick}, {runner_up}, {blocked}, {other_position} and their *_surname forms)
# are filled from that answer, so the cases survive a data refresh.
#
# Each case: {"tag", "question", "expected": {"tools" or "any_of", "offline_tool", "facts", "checks"?}}.
# Live (needs ANTHROPIC_API_KEY, billed): Claude runs the full loop on every case. Scored per case: tool choice
# (every `tools` used, or one of `any_of`; an empty list means no tool), grounding (the answer passed the figure
# check, status "ok"), facts (each `facts` string appears in the answer, names folded as the validator folds),
# checks (each `checks` {tool, path, equals} holds on that tool's output when it ran) and no laundered figures
# (the answer re-checked against the tool results with the model's own echoes removed; a regression guard that
# equals grounding by construction).
# Offline (no key, no cost): the router alone (`followup.route_offline` through the offline reader). Scored:
# the tool it picks equals `offline_tool`, the summary is grounded, the facts appear and the checks hold. The
# headline counts only the cases with an `offline_tool`; those with null (the router must decline: no tool, the
# "offline reader handles" reply) are scored on their own line, so they cannot pad the headline.
# Each mode writes its own section of reports/eval_followup.md and keeps the other's.

FOLLOWUP_CASES = ROOT / "evals" / "followup.jsonl"
FOLLOWUP_QUERY = "We need a left back under 3M EUR who fits LaLiga"
_FU_MARK = {"live": ("<!-- followup:live -->", "<!-- /followup:live -->"),
            "offline": ("<!-- followup:offline -->", "<!-- /followup:offline -->")}  # fmt: skip


def _fu_spec(as_of: date) -> Spec:
    from backend.agent.spec import Constraints, PositionSlot

    return Spec(problem_type="sign_one", as_of=as_of, status="ok", source_text=FOLLOWUP_QUERY,
                constraints=Constraints(budget_eur=3_000_000, slots=[PositionSlot(position="Left-Back")],
                                        target_league="ES1"))  # fmt: skip


def followup_fixture(db) -> tuple[int, dict]:
    """Store the demo answer in `db` with the real pipeline and a fixed parse; return its run id and the
    placeholder values the cases use."""
    from backend.agent import followup as fu
    from backend.agent.orchestrator import run_request

    model = fu.followup_model()
    res = run_request(FOLLOWUP_QUERY, EVAL_AS_OF, db=db,
                      parse=lambda text, as_of, mem: (_fu_spec(as_of), Usage(model, 0, 0)),
                      explain=lambda spec, payload: ("Fixture answer for the follow-up eval.", Usage(model, 0, 0)))  # fmt: skip
    if res.status != "ok" or not res.solution or not res.solution.picks or res.solution.runner_up is None:
        raise RuntimeError(f"the follow-up fixture did not solve ({res.status}: {res.error})")
    pick, ru = res.solution.picks[0], res.solution.runner_up
    ctx = fu._Context(db, res.run_id, None)
    try:
        df = ctx.pool.df
        score = df.apply(lambda r: ctx.terms(r)["solver_score_eur"], axis=1)
        over = df[(df["price_eur"] > 3_000_000) & (score > pick.objective_contrib)].sort_values("price_eur")
        blocked = str(over.iloc[0]["name"]) if len(over) else ru.name
        cf = ctx.cur.execute("select p.name from players p join player_valuations v using (player_id) "
                             "where p.sub_position = 'Centre-Forward' and v.date < ? order by v.market_value_in_eur "
                             "desc limit 1", [EVAL_AS_OF]).fetchone()  # fmt: skip
    finally:
        ctx.close()
    names = {"pick": pick.name, "runner_up": ru.name, "blocked": blocked, "other_position": cf[0] if cf else ru.name}
    names |= {f"{k}_surname": v.split()[-1] for k, v in list(names.items())}
    return res.run_id, names


def _fill(text: str, names: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: names.get(m.group(1), m.group(0)), text)


def _tool_ok(exp: dict, used: list[str]) -> bool:
    if exp.get("any_of"):
        return any(t in used for t in exp["any_of"])
    want = exp.get("tools") or []
    return not used if not want else all(t in used for t in want)


def _at(obj, path: str):
    """`obj` at a dotted path ("kept_out_by.0.filter"); a missing step is the sentinel _MISSING."""
    for part in path.split("."):
        if isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        elif isinstance(obj, dict) and part in obj:
            obj = obj[part]
        else:
            return _MISSING
    return obj


_MISSING = object()


def _checks(exp: dict, res, names: dict) -> bool | None:
    """`expected.checks` ([{tool, path, equals}]) on the tool outputs: a decision fact the tools must return, such
    as why_not's `kept_out_by.0.filter` being "budget". A check counts only when its tool ran (tool choice is scored
    on its own); None when no check applies."""
    out = None
    for c in exp.get("checks") or []:
        steps = [s for s in res.steps if s.name == c["tool"] and s.ok]
        if not steps:
            if any(s.name == c["tool"] for s in res.steps):
                out = False  # the tool ran and failed
            continue
        want = _fill(c["equals"], names) if isinstance(c["equals"], str) else c["equals"]
        hit = any(_at(s.output, c["path"]) == want for s in steps)
        out = hit if out is None else (out and hit)
    return out


def score_followup(case: dict, res, names: dict, *, live: bool) -> dict:
    """One case. `grounded` is the loop's own status; `clean` (live) re-checks the answer against the tool results
    as grounded (`ToolStep.grounding`, the model-written echoes removed). The loop checks against the same views, so
    `clean` equals `grounded` by construction: it is a regression guard that fails if the loop's corpus ever goes
    back to the raw outputs, not an independent measure;
    `routed` (offline) is False for a case the router must decline, scored apart from the headline."""
    from backend.agent import llm
    from backend.agent.validator import fold_name

    exp = case["expected"]
    used = res.tools_used
    answer = fold_name(res.answer or "")
    if live:
        tool_ok = _tool_ok(exp, used)
        facts = [_fill(f, names) for f in exp.get("facts") or []]
    else:
        tool_ok = (used[0] if used else None) == exp.get("offline_tool")
        facts = [_fill(f, names) for f in exp.get("facts") or []] if exp.get("offline_tool") else []
    facts_ok = all(fold_name(f) in answer for f in facts)  # "Elmali" matches "Elmalı", as names resolve
    clean = None
    if live and res.status == "ok" and res.answer:
        corpus = {"run_context": {k: v for k, v in (res.corpus.get("run_context") or {}).items() if k != "question"},
                  "tool_results": [s.grounding for s in res.steps]}  # fmt: skip
        clean = not llm.ungrounded_in_shown(res.answer, corpus)
    return {"tool": tool_ok, "grounded": res.status == "ok", "facts": facts_ok, "checks": _checks(exp, res, names),
            "clean": clean, "routed": bool(exp.get("offline_tool")) or live, "used": used, "status": res.status,
            "error": res.error, "cost": res.cost_usd, "usage": res.usage}  # fmt: skip


def run_followup(*, live: bool, cases_path: Path = FOLLOWUP_CASES, out_path: Path | None = None,
                 client=None) -> Path:  # fmt: skip
    """Score the follow-up loop (live) or its offline router on the cases; write this mode's section of
    reports/eval_followup.md. Live without a key raises MissingAPIKey before anything runs. `client` (tests)
    replaces the Anthropic client."""
    import os
    import tempfile

    from backend.agent import followup as fu
    from backend.store.db import connect

    if live and client is None:
        client = _client().with_options(max_retries=0)  # fail fast on a missing key
    out_path = out_path or settings.reports_dir / "eval_followup.md"
    cases = [json.loads(line) for line in Path(cases_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    saved = os.environ.get("TDA_PARSER")
    if not live:
        os.environ["TDA_PARSER"] = "offline"  # the router, even with a key set
    rows = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            con = connect(Path(tmp) / "followup_eval.db")
            try:
                run_id, names = followup_fixture(con)
                dv = repo_data_version(con, run_id)
                for i, case in enumerate(cases, 1):
                    q = _fill(case["question"], names)
                    print(f"[{i}/{len(cases)}] {q}", file=sys.stderr)
                    res = fu.answer_followup(run_id, q, db=con, client=client if live else None)
                    if res.error_kind == "auth":  # the loop turns every API error into a status; a bad key stops here
                        raise anthropic.AuthenticationError(res.error or "the API rejected the key",
                                                            response=_auth_response(), body=None)  # fmt: skip
                    rows.append((case, q, score_followup(case, res, names, live=live)))
            finally:
                con.close()
    finally:
        if not live:
            if saved is None:
                os.environ.pop("TDA_PARSER", None)
            else:
                os.environ["TDA_PARSER"] = saved
    section = _followup_section(rows, live=live, cases_path=cases_path, names=names, data_version=dv)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_merge_followup(out_path, "live" if live else "offline", section), encoding="utf-8")
    cost = sum(r["cost"] for _, _, r in rows)
    print(f"follow-up eval ({'live' if live else 'offline router'}): tool choice "
          f"{_acc([r['tool'] for _, _, r in rows if r['routed']])}, grounded "
          f"{_acc([r['grounded'] for _, _, r in rows if r['routed']])}, "
          f"cost ${cost:.4f}; wrote {out_path}")  # fmt: skip
    return out_path


def _auth_response():
    import httpx

    return httpx.Response(401, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


def repo_data_version(con, run_id: int) -> str | None:
    from backend.store import repo

    run = repo.get_run(con, run_id)
    return run.data_version if run else None


def _followup_section(rows, *, live: bool, cases_path: Path, names: dict, data_version: str | None) -> str:
    from backend.agent import followup as fu

    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    head_rows = [r for _, _, r in rows if r["routed"]]  # offline: the cases the router must answer
    declined = [r for _, _, r in rows if not r["routed"]]
    tools = [r["tool"] for r in head_rows]
    grounded = [r["grounded"] for r in head_rows]
    facts = [r["facts"] for r in head_rows]
    checks = [r["checks"] for r in head_rows if r["checks"] is not None]
    clean = [r["clean"] for r in head_rows if r["clean"] is not None]
    cost = sum(r["cost"] for _, _, r in rows)
    usage = [r["usage"] for _, _, r in rows if r["usage"] is not None]
    tin, tout = sum(u.input_tokens for u in usage), sum(u.output_tokens for u in usage)
    head = (f"## Live: Claude chooses the tools ({fu.followup_model()})" if live
            else "## Offline router: one tool from the wording (no model call)")  # fmt: skip
    out = [head, "",
           f"Run {when} on `{_display(cases_path)}` ({len(rows)} cases). Fixture: the real pipeline on a temporary state "
           f"database, \"{FOLLOWUP_QUERY}\" parsed by a fixed Spec, as of {EVAL_AS_OF}, data {data_version}. "
           f"Pick {names['pick']}, runner-up {names['runner_up']}, kept out by the budget {names['blocked']}.", "",
           (f"**Tool choice {_acc(tools)}. Grounded {_acc(grounded)}. Facts {_acc(facts)}. Checks {_acc(checks)}.**"
            + (f" No laundered figures {_acc(clean)}." if live else "")), ""]  # fmt: skip
    if not live:
        out += [f"Headline: the {len(head_rows)} cases the router must answer with a tool. The {len(declined)} cases it "
                f"must decline (it runs no tool and says what it handles) are scored apart: declined "
                f"{_acc([r['tool'] for r in declined])}. Checks: decision facts read from the tool output (`expected.checks`).",
                ""]  # fmt: skip
    else:
        out += ["Checks: decision facts read from the tool output (`expected.checks`), scored when that tool ran. No "
                "laundered figures: the answer re-checked against the tool results with the model's own echoes removed "
                "(`ToolStep.grounding`). The loop checks the same views, so this equals Grounded unless the loop's corpus "
                "regresses to the raw outputs: a guard, not a second measure.", ""]  # fmt: skip
    if live:
        out += [f"Cost: ${cost:.4f} ({tin:,} input and {tout:,} output tokens over every request; prices in "
                "backend/agent/cost.py).", ""]  # fmt: skip
    else:
        out += ["Cost: $0 (no model call). Tool choice here is the router's: `offline_tool` null means the case "
                "needs Claude and the router must answer with what it handles.", ""]  # fmt: skip
    out += ["| Tag | Question | Expected | Used | Tool | Grounded | Facts | Checks | Status |",
            "|---|---|---|---|---|---|---|---|---|"]
    for case, q, r in rows:
        e = case["expected"]
        exp = (" or ".join(e["any_of"]) if e.get("any_of") else ", ".join(e.get("tools") or []) or "none") \
            if live else (e.get("offline_tool") or "none")  # fmt: skip
        status = r["status"] + (f": {r['error']}" if r["error"] and r["status"] != "ok" else "")
        out.append(f"| {case['tag']} | {q.replace('|', '/')} | {exp} | {', '.join(r['used']) or 'none'} | "
                   f"{'yes' if r['tool'] else 'NO'} | {'yes' if r['grounded'] else 'NO'} | {'yes' if r['facts'] else 'NO'} | "
                   f"{'n/a' if r['checks'] is None else 'yes' if r['checks'] else 'NO'} | "
                   f"{status.replace('|', '/')[:160]} |")  # fmt: skip
    return "\n".join(out)


def _merge_followup(path: Path, mode: str, section: str) -> str:
    """Replace this mode's section of the report and keep the other mode's."""
    start, end = _FU_MARK[mode]
    block = f"{start}\n{section}\n{end}"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if start in old and end in old:
        return old[: old.index(start)] + block + old[old.index(end) + len(end):]
    if not old:
        old = ("# Follow-up eval\n\nQuestions on a stored answer: does Claude (or the offline router) pick the right "
               "tools, and does every figure in the answer come from a tool result? Run `uv run tda eval --followup` "
               "(live, billed) or `uv run tda eval --followup --offline` (router, free).\n")  # fmt: skip
    return old.rstrip("\n") + "\n\n" + block + "\n"


if __name__ == "__main__":
    if "--followup" in sys.argv[1:]:
        run_followup(live="--offline" not in sys.argv[1:])
    else:
        run_offline(rescore="--rescore" in sys.argv[1:]) if "--offline" in sys.argv[1:] else run()
