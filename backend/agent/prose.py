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
