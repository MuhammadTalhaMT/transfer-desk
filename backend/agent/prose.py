"""The explanation as the page prints it: a safe subset of markdown, parsed into plain data.

The model is told to write plain prose but sometimes uses markdown (`**bold**`, `- ` bullets). Rather than
render markdown to HTML (and trust it), this module parses the subset below into blocks of text runs; the
template prints every run through Jinja's autoescaping, so no model text is ever emitted as markup.

Subset:
- paragraphs: consecutive lines join with a space, a blank line ends the paragraph;
- `- `, `* ` or `+ ` at line start: a bullet item; `1. ` or `1) `: a numbered item;
- `# ` to `###### ` at line start: a heading, printed as a bold paragraph;
- inline `**bold**`, `__bold__` and `` `code` ``. Anything else (single `*`, links, tables) stays literal.

`shown_text(text)` is the string the page shows, one line per paragraph or list item. The grounding check
(`llm.ungrounded_in_shown`) runs on it as well as on the raw text, because stripping markers can join
digits ("1**2**" shows as "12").
"""

from __future__ import annotations

import re

_BULLET = re.compile(r"^\s*[-*+•]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*(\d{1,2})[.)]\s+(.*)$")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_INLINE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__|`([^`\n]+)`")


def runs(line: str) -> list[dict]:
    """Inline runs of one line: [{"text": str, "style": None | "b" | "code"}, ...], adjacent plain runs merged."""
    out: list[dict] = []

    def add(text: str, style: str | None) -> None:
        if not text:
            return
        if out and out[-1]["style"] == style:
            out[-1]["text"] += text
        else:
            out.append({"text": text, "style": style})

    pos = 0
    for m in _INLINE.finditer(line):
        add(line[pos:m.start()], None)
        if m.group(3) is not None:
            add(m.group(3), "code")
        else:
            add(m.group(1) if m.group(1) is not None else m.group(2), "b")
        pos = m.end()
    add(line[pos:], None)
    return out


def blocks(text: str | None) -> list[dict]:
    """Paragraphs and lists: {"kind": "p", "runs": [...]}, {"kind": "ul", "items": [[...], ...]} or
    {"kind": "ol", "start": int, "items": [...]} (start is the first item's number as written)."""
    out: list[dict] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            out.append({"kind": "p", "runs": runs(" ".join(para))})
            para.clear()

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        heading = _HEADING.match(raw)
        item = None
        kind = None
        if (m := _BULLET.match(raw)) is not None:
            kind, item = "ul", m.group(1)
        elif (m := _NUMBERED.match(raw)) is not None:
            kind, item, start = "ol", m.group(2), int(m.group(1))
        if heading is not None:
            flush()
            out.append({"kind": "p", "runs": [{"text": heading.group(1), "style": "b"}]})
        elif kind is not None:
            flush()
            if out and out[-1]["kind"] == kind:
                out[-1]["items"].append(runs(item.strip()))
            elif kind == "ol":  # keep the model's first number; the browser would restart at 1
                out.append({"kind": kind, "start": start, "items": [runs(item.strip())]})
            else:
                out.append({"kind": kind, "items": [runs(item.strip())]})
        else:
            para.append(line)
    flush()
    return out


# ---------------------------------------------------------------- plain words for the reader
#
# Stored explanations (and the model, now and then) write the way the payload is labelled: source tags such as
# "(S3)", probabilities as "0.655", "fit probability", "the 10th percentile is -65%". `plain` rewrites those into
# words a scout reads at a glance. It runs at render time, after the grounding check, and changes no figure:
# a probability becomes the same number as a percentage (the page's own rounding when the payload holds it), a
# 10th percentile becomes the odds it states: a 1 in 10 chance of that loss when it is negative, else a 9 in 10
# chance of at least that gain (or of no fall, at 0%). The sources stay listed in "Show the working".

_TAG = re.compile(r"\s*\(S\d{1,2}(?:\s*(?:,|to|and|-)\s*S\d{1,2})*\)")
_BARE_TAG = re.compile(r"\bS\d{1,2}\b")
_SENTENCE = re.compile(r"(?<=[.!?:]\*\*)\s+|(?<=[.!?])\s+")
_PREFIX = re.compile(r"^(\s*(?:[-*+•]|\d{1,2}[.)])\s+)")
# A decimal becomes a percentage only when it is the probability itself: a chance word right after it
# ("a 0.70 chance", "a 0.85 fit probability"), or a chance word earlier in its clause ("the probability of
# beating the pool is 0.69") or an earlier converted figure ("0.62 and 0.71") with the number standing alone,
# followed by punctuation or a linking word, not a noun ("0.45 expected goals"). Money never converts,
# ranges included ("EUR 0.50 to 0.65", "0.65 to 0.80 million").
_DECIMAL = re.compile(r"(?<![\d.\-−+])0\.(\d{2,3})(?![\d%])")
_RANGE = r"\s*(?:to|and|or|-|–)\s*"
_MONEY_BEFORE = re.compile(rf"(?:EUR|GBP|USD|€|£|\$)\s?(?:[\d.,]+{_RANGE})?$", re.I)
_MONEY_AFTER = re.compile(
    rf"(?:{_RANGE}[\d.,]+)?\s?(?:[MmKk]|mn|mln|million|millions|thousand|bn|billion|billions)\b", re.I)
_PROB_AFTER = re.compile(r"\s+(?:[A-Za-z-]+\s+){0,2}?(?:chance|probabilit|likelihood|odds)", re.I)
_PROB_BEFORE = re.compile(r"chance|probabilit|likelihood|odds|\bfit\b|\bbeat|\brate\b|adaptation", re.I)
_ALONE = re.compile(
    r"\s*(?:[.,;:!?)\]]|$)|\s+(?:and|or|but|while|whereas|to|for|in|on|at|with|from|of|next|last|this|than|"
    r"versus|vs)\b", re.I)
_CLAUSE_END = re.compile(r"[,;(]|\b(?:and|but|while|whereas)\b", re.I)
_P10 = re.compile(r"\b([Tt])he 10th percentile is (?:a |an )?([-−+])?(\d+(?:\.\d+)?)%( loss| gain)?")
_P10_90 = re.compile(r"\ba 10th to 90th(?: percentile)? range\b")
_FIT_OF = re.compile(r"\b(?:(an?|An?|the|The) )?(?:(higher|lower|highest|lowest) )?[Ff]it probability of (\d+%)")
_FIT = re.compile(r"\b[Ff]it probability\b")
_ARTICLE = re.compile(r"\b([Aa]) (?=(?:8\d?|11|18)(?:\.\d+)?%)")


def _percent(digits: str, probs: list[float]) -> str:
    """0.655 as a whole percentage: the page's rounding of the payload value the text rounded, else half up."""
    written = float("0." + digits)
    for p in probs:
        if round(p, len(digits)) == written:
            return f"{round(p * 100)}%"
    from decimal import ROUND_HALF_UP, Decimal
    return f"{(Decimal('0.' + digits) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)}%"


def _fit_of(m: re.Match) -> str:
    art, adj, x = m.group(1), m.group(2), m.group(3)
    if adj:
        return f"{art + ' ' if art else ''}{adj} chance of regular minutes ({x})"
    if art and art.lower() == "the":
        return f"{art} chance of regular minutes, {x},"
    lead = f"{'A' if art and art[0] == 'A' else 'a'} " if art else ""
    return f"{lead}{x} chance of regular minutes"


def _probabilities(s: str, probs: list[float]) -> str:
    """Each decimal that is a probability (see `_DECIMAL`) as a whole percentage; every other number as written."""
    out: list[str] = []
    pos = 0
    last = None  # end of the previous decimal that converted
    for m in _DECIMAL.finditer(s):
        before, after = s[:m.start()], s[m.end():]
        ends = list(_CLAUSE_END.finditer(before))
        clause = before[ends[-1].end():] if ends else before
        if not clause.strip() and ends and ends[-1].group() in ("(", ","):
            # "fit probability (0.75)", "chance of minutes, 0.66,": the number glosses the clause before the break
            clause = before[ends[-2].end() if len(ends) > 1 else 0:ends[-1].start()]
        gap = s[last:m.start()] if last is not None else None
        if _MONEY_BEFORE.search(before) or _MONEY_AFTER.match(after) or "similarit" in clause.lower():
            convert = False  # money, or a similarity score, which is not a chance
        elif _PROB_AFTER.match(after):
            convert = True
        else:
            joined = gap is not None and not re.search(r"[\d;]", gap)
            convert = (_PROB_BEFORE.search(clause) is not None or joined) and _ALONE.match(after) is not None
        if convert:
            out.append(s[pos:m.start()] + _percent(m.group(1), probs))
            pos = last = m.end()
    out.append(s[pos:])
    return "".join(out)


def _p10(m: re.Match) -> str:
    """The 10th percentile of the value change as odds: a loss when it is negative, else the low case still gains."""
    cap, sign, x, word = m.group(1), m.group(2), m.group(3), m.group(4)
    even = "Even" if cap == "T" else "even"
    if float(x) == 0:
        return f"{even} the low case holds his value: there is a 9 in 10 chance it does not fall"
    if sign in ("-", "−") or word == " loss":
        return f"{cap}here is a 1 in 10 chance he loses {x}% or more of his value"
    return f"{even} the low case is a gain: there is a 9 in 10 chance he gains {x}% or more of his value"


def _sentence(s: str, probs: list[float]) -> str:
    s = _TAG.sub("", s)
    if _BARE_TAG.search(s):
        return ""  # a sentence about the source labels themselves ("Valuations come from S2 and the model from S9.")
    s = _probabilities(s, probs)
    s = _P10.sub(_p10, s)
    s = _P10_90.sub("an 80% range", s)
    s = _FIT_OF.sub(_fit_of, s)
    s = _FIT.sub(lambda m: "Chance of regular minutes" if m.group(0)[0] == "F" else "chance of regular minutes", s)
    s = _ARTICLE.sub(lambda m: m.group(1) + "n ", s)
    return s.replace(",,", ",").replace(", .", ".")


def plain(text: str | None, probs: list[float] | None = None) -> str | None:
    """The explanation in reader's words (see above). `probs` are the payload's probabilities, so "0.655" prints
    as the page prints that value. Lines left empty (a bullet that only named sources) are dropped."""
    if not text:
        return text
    probs = probs or []
    out: list[str] = []
    for raw in text.splitlines():
        if not raw.strip():
            out.append(raw)
            continue
        m = _PREFIX.match(raw)
        prefix, body = (m.group(1), raw[m.end():]) if m else ("", raw)
        kept = [t for t in (_sentence(s, probs) for s in _SENTENCE.split(body)) if t.strip()]
        if kept:
            out.append(prefix + " ".join(kept))
    return "\n".join(out)


def probabilities(payload: object) -> list[float]:
    """Every float in [0, 1] in a stored solution, for `plain`."""
    out: list[float] = []

    def walk(v: object) -> None:
        if isinstance(v, float) and 0.0 <= v <= 1.0:
            out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(payload)
    return out


def _plain(rs: list[dict]) -> str:
    return "".join(r["text"] for r in rs)


def shown_text(text: str | None) -> str:
    """The explanation as printed, without markup: one line per paragraph or list item."""
    lines: list[str] = []
    for b in blocks(text):
        if b["kind"] == "p":
            lines.append(_plain(b["runs"]))
        else:
            lines.extend(_plain(i) for i in b["items"])
    return "\n".join(lines)
