"""NL-to-Spec eval: parse each request with the live model, validate it, and score field by field.

Scoring is partial: only the keys present in a case's `expected` are scored. Slots compare as a multiset of
(position, count), with repeated positions merged. The Spec is scored after `validate`, as the app sees it.
Writes reports/eval.md with per-field accuracy, per-case misses, tokens and estimated cost.

Run: `uv run tda eval` (needs ANTHROPIC_API_KEY; every run is billed).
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


if __name__ == "__main__":
    run_offline(rescore="--rescore" in sys.argv[1:]) if "--offline" in sys.argv[1:] else run()
