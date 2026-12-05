"""The offline reader: a rule-based parse and a figure-only summary, used when no Anthropic key is set.

Without `ANTHROPIC_API_KEY` (or with `TDA_PARSER=offline`) the Ask page still answers. Two steps change:

- `parse_offline` reads the request with regular expressions and synonym tables into the same `ParsedRequest` the
  model fills, then goes through `llm.to_spec`, `llm.check_parsed` and `validator.validate` exactly as the live
  parse does, so the orchestrator gets a Spec shaped and checked identically. It follows the rules of the live parse
  prompt (`llm.build_system_prompt`): "under 23" is 22, "U23" is 23, "full back" with no side is asked about,
  "Bundesliga" is L1 unless Austria qualifies it (asked when Austria is named apart from it), "Superliga" and
  "Premier Liga" are asked about, a non-euro budget is asked about, a style described only in words is left out
  of the solve with an assumption line saying so (`llm.check_parsed` adds it, for both readers), wages and injuries
  are unsupported, and a club-profile memory line fills the
  club's league when the request does not state it. It asks about an ambiguous position or league, a second fee
  figure it cannot place, a who/that/which/with clause it cannot read, a figure it did not use, a place no league
  pattern matches, a league the request rules out ("not from ..."), a stated total ("the three") that disagrees with
  the positions read and a "like <Name>" it did not take as the style model. Other unknown words are dropped without
  a question ("homegrown", "lefty"), so an `ok` Spec can still miss a stated constraint: the page asks the reader to
  check the parsed chips. It understands fewer phrasings than Claude (reports/eval_offline.md has its scores).
- `explain_offline` writes a short paragraph from the solution payload's own numbers (the pick, price, expected
  value, beat probability, runner-up), so `llm.ungrounded_in_shown` passes by construction.

Both return a `Usage` for the model "offline-rules" with zero tokens, priced at zero in `backend/agent/cost.py`
(`NO_CALL_PRICES`, kept out of `backend/config.py`, which feeds the cohort and model cache keys), so the
orchestrator logs a `parse_request` (and `explain`) row at no cost and the Runs trace names the reader.

Selection (`use_offline`) reads the environment at call time: offline when `ANTHROPIC_API_KEY` is unset or
blank, when `TDA_PARSER=offline`, or when today's spend has reached `TDA_DAILY_CAP_USD`
(`backend/agent/spend_cap.py`; `reason` says "cap"). With a key set, no `TDA_PARSER` and the cap not reached
nothing changes: a live parse that fails
(a rejected key, an API error) keeps its error card and never falls back to this reader.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping

from backend.agent import llm, spend_cap
from backend.agent.cost import Usage
from backend.agent.spec import PositionSlot, Spec
from backend.agent.validator import Vocab, validate
from backend.data.ea import name_tokens

OFFLINE_MODEL = "offline-rules"
# The Ask page joins a clarification answer to the question with this marker (backend/api/context.py,
# CLARIFY_MARKER; a test keeps the two equal). The agent layer does not import the API layer.
CLARIFY_MARKER = "\n\nAnswer to your question:"
READER_NOTE = "Read by the offline reader (pattern matching, no Claude call)."


# ---------------------------------------------------------------- selection


def _no_key(env: Mapping[str, str]) -> bool:
    return not (env.get("ANTHROPIC_API_KEY") or "").strip()


def _forced(env: Mapping[str, str]) -> bool:
    return (env.get("TDA_PARSER") or "").strip().lower() == "offline"


def use_offline(env: Mapping[str, str] | None = None) -> bool:
    """True when the offline reader should run: no (or a blank) ANTHROPIC_API_KEY, TDA_PARSER=offline, or today's
    Claude spend has reached the daily cap (`spend_cap.cap_reached`; the cap is only read with a key set)."""
    env = os.environ if env is None else env
    if _no_key(env) or _forced(env):
        return True
    return spend_cap.cap_reached(env)


def reason(env: Mapping[str, str] | None = None) -> str:
    """Why the offline reader runs: "no_key" when the key is missing (whatever TDA_PARSER says, since the full
    reader would need one), "forced" for TDA_PARSER=offline with a key set, "cap" when the daily spend cap is
    reached with a key set. Callers ask only when the offline reader runs; otherwise it says "forced". A call the
    cap refuses after this check is labelled by its refusal ("cap" or "busy", spend_cap.CapReached or CapBusy) by
    the caller, never by asking here again: an in-flight call may have settled in between."""
    env = os.environ if env is None else env
    if _no_key(env):
        return "no_key"
    if not _forced(env) and spend_cap.cap_reached(env):
        return "cap"
    return "forced"


def default_parse(env: Mapping[str, str] | None = None):
    return parse_offline if use_offline(env) else llm.parse_request


def default_explain(env: Mapping[str, str] | None = None):
    return explain_offline if use_offline(env) else llm.explain


def is_offline(usage: Usage | None) -> bool:
    return usage is not None and usage.model == OFFLINE_MODEL


def _usage() -> Usage:
    return Usage(OFFLINE_MODEL)


# ---------------------------------------------------------------- small helpers

_WORD_COUNT = {"zero": 0, "no": 0, "none": 0, "a": 1, "an": 1, "one": 1, "single": 1, "two": 2, "pair": 2,
               "couple": 2, "both": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
               "nine": 9, "ten": 10}  # fmt: skip


def _count(word: str) -> int | None:
    w = word.lower().strip()
    if w.isdigit():
        return int(w)
    return _WORD_COUNT.get(w)


def _mask(s: str, a: int, b: int) -> str:
    return s[:a] + " " * (b - a) + s[b:]


def _quote(s: str) -> str:
    return " ".join(s.split()).strip(" ,.;:")


# ---------------------------------------------------------------- leagues

AMBIGUOUS = "?"
NOT_COVERED = "-"
# Ordered: a more specific name is matched (and masked) before a shorter one inside it, so "2. Bundesliga" never
# reads as L1, "Brazilian Serie A" never as IT1 and "Russian Premier Liga" never as GB1. Matched in lower case.
_LEAGUE_PATTERNS: list[tuple[str, str]] = [
    (r"\b(?:uefa\s+)?(?:champions|europa|conference)\s+league\b", ""),  # competitions, not a club's league
    (r"\b2\.?\s*bundesliga\b|\bzweite\s+bundesliga\b|\bbundesliga\s*2\b|\b3\.?\s*liga\b", NOT_COVERED),
    (r"\bs[eé]rie\s+[bc]\b", NOT_COVERED),
    (r"\bla\s?liga\s*2\b|\blaliga\s+hypermotion\b|\bsegunda(?:\s+divisi[oó]n)?\b|\bliga\s+adelante\b", NOT_COVERED),
    (r"\bligue\s*(?:2|deux)\b", NOT_COVERED),
    (r"\b(?:efl\s+)?championship\b|\bleague\s+(?:one|two)\b|\bnational\s+league\b", NOT_COVERED),
    (r"\beerste\s+divisie\b|\bkeuken\s+kampioen\s+divisie\b", NOT_COVERED),
    (r"\bliga\s+portugal\s*2\b|\bsegunda\s+liga\b|\bchallenger\s+pro\s+league\b", NOT_COVERED),
    (r"\bscottish\s+championship\b", NOT_COVERED),
    (r"\baustrian\s+bundesliga\b|\baustria'?s\s+bundesliga\b|\bbundesliga\s+(?:\(\s*austria\s*\)|(?:in|of)\s+austria\b)",
     "A1"),
    (r"\bgerman\s+bundesliga\b|\bgermany'?s\s+bundesliga\b|\bbundesliga\s+(?:\(\s*germany\s*\)|(?:in|of)\s+germany\b)",
     "L1"),
    (r"\bbundesliga\b", "L1?"),  # bare: Germany's, unless Austria is named elsewhere (then asked)
    (r"\bla\s?liga(?:\s+(?:ea\s+sports|santander))?\b|\bprimera\s+divisi[oó]n\b|\bspanish\s+(?:top\s+flight|first\s+division)\b",
     "ES1"),
    (r"\bscottish\s+(?:premiership|premier\s+league)\b|\bspfl\b|\bpremiership\b", "SC1"),
    (r"\brussian\s+premier\s+(?:league|liga)\b", "RU1"),
    (r"\bukrainian\s+premier\s+(?:league|liga)\b", "UKR1"),
    (r"\b(?:english\s+)?premier\s+league\b|\bepl\b|\benglish\s+top\s+flight\b", "GB1"),
    (r"\bpremier\s+liga\b", AMBIGUOUS),
    (r"\bbrazilian\s+s[eé]rie\s+a\b|\bbrasileir[aã]o\b|\bcampeonato\s+brasileiro\b", "BRA1"),
    (r"\bitalian\s+s[eé]rie\s+a\b|\bs[eé]rie\s+a\b", "IT1"),
    (r"\bligue\s*(?:1|un|one)\b|\bfrench\s+top\s+flight\b", "FR1"),
    (r"\beredivisie\b|\bdutch\s+top\s+flight\b", "NL1"),
    (r"\bliga\s+portugal\b|\bprimeira\s+liga\b|\bliga\s+nos\b|\bportuguese\s+(?:league|liga|top\s+flight)\b", "PO1"),
    (r"\bsaudi\s+(?:pro\s+)?league\b|\broshn\s+(?:saudi\s+)?league\b", "SA1"),
    (r"\bbelgian\s+(?:pro\s+league|first\s+division(?:\s+a)?|top\s+flight|league)\b|\bjupiler\s+(?:pro\s+)?league\b",
     "BE1"),
    (r"\bpro\s+league\b", AMBIGUOUS),
    (r"\bs[uü]per\s+lig\b|\bturkish\s+(?:league|top\s+flight)\b", "TR1"),
    (r"\bswiss\s+super\s+league\b", "C1"),
    (r"\bgreek\s+super\s+league\b|\bsuper\s+league\s+(?:1\s+)?greece\b", "GR1"),
    (r"\bsuper\s+league\b", AMBIGUOUS),
    (r"\bdanish\s+superliga\b", "DK1"),
    (r"\bromanian\s+(?:superliga|liga\s*(?:1|i))\b", "RO1"),
    (r"\bserbian\s+super\s*liga\b|\bsuper\s+liga\s+srbije\b", "SER1"),
    (r"\bsuperliga\b|\bsuper\s+liga\b", AMBIGUOUS),
    (r"\bmajor\s+league\s+soccer\b|\bmls\b", "MLS1"),
    (r"\bekstraklasa\b", "PL1"),
    (r"\ballsvenskan\b", "SE1"),
    (r"\beliteserien\b", "NO1"),
    (r"\bczech\s+(?:first\s+)?league\b|\bchance\s+liga\b|\bfortuna\s+liga\b", "TS1"),
    (r"\b(?:supersport\s+)?hnl\b|\bcroatian\s+(?:first\s+)?league\b", "KR1"),
    (r"\bk[\s-]?league(?:\s*1)?\b", "RSK1"),
    (r"\bj1\s+league\b|\bj[\s.-]?league\b", "JAP1"),
    (r"\bliga\s+mx\b", "MEX1"),
    (r"\bargentin\w*\s+(?:primera(?:\s+divisi[oó]n)?|league|liga)\b|\bliga\s+profesional\b", "ARG1"),
    (r"\ba[\s-]league(?:\s+men)?\b", "AUS1"),
]
_LEAGUE_RES = [(re.compile(p), lid) for p, lid in _LEAGUE_PATTERNS]
_EXPLICIT_ID = re.compile(r"\(\s*([A-Z]{1,4}\d)\s*\)")
_AMBIGUOUS_WHY = {
    "premier liga": "Russia and Ukraine", "pro league": "Belgium and Saudi Arabia",
    "super league": "Switzerland and Greece", "superliga": "Denmark, Romania and Serbia",
    "super liga": "Denmark, Romania and Serbia", "bundesliga": "Germany and Austria",
}  # fmt: skip
# The buying club's own league is named this way; anything else before a league is read as the club's league too
# unless a source cue says where the candidate plays now ("from", "out of", "currently playing in", "based in").
_SOURCE_BEFORE = re.compile(
    r"(?:\bfrom|\bout\s+of|\bcurrently\s+(?:playing\s+|plays\s+|based\s+)?(?:in|at\s+an?)|\bplaying\s+in|\bplays\s+in"
    r"|\bcoming\s+from|\bbased\s+in|\bat\s+an?|\bnow\s+(?:at\s+an?|in))\s+(?:the\s+)?$"
)
_TARGET_BEFORE = re.compile(
    r"\b(?:we|i|our\s+(?:club|team|side)|my\s+(?:club|team|side)|the\s+(?:club|team))\s+(?:currently\s+|now\s+)?"
    r"(?:play|plays|are|is|compete|competes)\s+in\s+(?:the\s+)?$"
    r"|\bwe(?:'re|\s+are)\s+(?:playing\s+)?in\s+(?:the\s+)?$"
)
_CONTINUES = re.compile(r"^\s*(?:,\s*)?(?:or|and|/|,|&)\s*(?:the\s+)?$")
_NEGATED_BEFORE = re.compile(
    r"(?:\bnot|\bno|\bexcept|\bexcluding|\bother\s+than|\bapart\s+from|\boutside(?:\s+of)?)\s+"
    r"(?:(?:from|in|out\s+of|at)\s+)?(?:the\s+|an?\s+)?$"
)
# A place named after a "where" cue that no league pattern matched ("currently at a club in Cyprus", "we play in the
# Cypriot league"): asked about, never dropped. The first alternative is the club's own league.
_PLACE_CUE = re.compile(
    r"\b(?:(?P<t>(?:we|i|our\s+(?:club|team|side)|my\s+(?:club|team|side)|the\s+(?:club|team))\s+(?:currently\s+|now\s+)?"
    r"(?:play|plays|compete|competes|are|is)\s+in|we(?:'re|\s+are)\s+(?:playing\s+)?in)"
    r"|from|out\s+of|currently\s+(?:playing\s+|plays\s+|based\s+)?(?:in|at)|playing\s+in|plays\s+in|based\s+in"
    r"|clubs?\s+in|coming\s+from|now\s+(?:at|in))\b"
)


@dataclass
class _League:
    start: int
    end: int
    lid: str  # a competition id, AMBIGUOUS or NOT_COVERED
    phrase: str
    role: str = "target"
    cued: bool = False  # the role comes from the wording ("we play in", "from"), not the default
    negated: bool = False  # "not from the Eredivisie": ruled out, never used


# ---------------------------------------------------------------- positions

# Each sub-position with the words that name it (lower case, as written). A longer phrase is listed before a
# shorter one it contains. "Full back", "winger", "midfielder", "defender" and "forward" with no side or line
# are ambiguous: the live prompt asks which position, so the reader does too.
_POSITIONS: list[tuple[str, str]] = [
    ("Left-Back", r"left[\s-]?(?:full[\s-]?|wing[\s-]?)?backs?"),
    ("Right-Back", r"right[\s-]?(?:full[\s-]?|wing[\s-]?)?backs?"),
    ("Left Winger", r"left[\s-]?wingers?|left[\s-]?wing\b|wingers?\s+on\s+the\s+left|left[\s-]sided\s+wingers?|left\s+wide\s+forwards?"),
    ("Right Winger", r"right[\s-]?wingers?|right[\s-]?wing\b|wingers?\s+on\s+the\s+right|right[\s-]sided\s+wingers?|right\s+wide\s+forwards?"),
    ("Left Midfield", r"left[\s-]?(?:wide\s+)?midfield(?:ers?)?|left\s+mid\b"),
    ("Right Midfield", r"right[\s-]?(?:wide\s+)?midfield(?:ers?)?|right\s+mid\b"),
    ("Goalkeeper", r"goal[\s-]?keepers?|sweeper[\s-]keepers?|goalies?|keepers?|shot[\s-]?stoppers?"),
    ("Centre-Back", r"cent(?:re|er)[\s-]?backs?|cent(?:re|er)[\s-]?hal(?:ves|fs|f)|cent(?:ral|re|er)\s+defenders?"),
    ("Defensive Midfield", r"defensive[\s-]?midfield(?:ers?)?|defensive\s+mid\b|holding\s+midfield(?:ers?)?|holding\s+mid\b"
                           r"|sitting\s+midfielders?|number\s+(?:6|six)\b|no\.?\s?6\b|anchor(?:man|men)?\b"),
    ("Central Midfield", r"cent(?:ral|re|er)[\s-]?midfield(?:ers?)?|cent(?:ral|re)\s+mid\b|box[\s-]?to[\s-]?box(?:\s+midfield(?:ers?)?)?"
                         r"|number\s+(?:8|eight)\b|no\.?\s?8\b"),
    ("Attacking Midfield", r"attacking[\s-]?midfield(?:ers?)?|attacking\s+mid\b|number\s+(?:10|ten)\b|no\.?\s?10\b"),
    ("Second Striker", r"second\s+strikers?|shadow\s+strikers?|support\s+strikers?"),
    ("Centre-Forward", r"cent(?:re|er)[\s-]?forwards?|strikers?|number\s+(?:9|nine)\b|no\.?\s?9\b|goal[\s-]?scorers?"),
]
_AMBIGUOUS_POSITIONS: list[tuple[str, str, str]] = [
    ("full back", r"full[\s-]?backs?|wing[\s-]?backs?", "Which side: Left-Back or Right-Back?"),
    ("winger", r"wingers?|wide\s+(?:players?|men|man)", "Which side: Left Winger or Right Winger?"),
    ("playmaker", r"playmakers?", "Which position: Central Midfield or Attacking Midfield?"),
    ("midfielder", r"midfielders?|midfield\b",
     "Which position: Defensive Midfield, Central Midfield or Attacking Midfield?"),
    ("defender", r"defenders?", "Which position: Centre-Back, Left-Back or Right-Back?"),
    ("forward", r"(?<!looking\s)(?<!look\s)forwards?(?!\s+to\b)|attackers?",
     "Which position: Centre-Forward, Second Striker, Left Winger or Right Winger?"),
]
_POS_ALT = "|".join(f"(?P<p{i}>{rx})" for i, (_, rx) in enumerate(_POSITIONS))
_AMB_ALT = "|".join(f"(?P<a{i}>{rx})" for i, (_, rx, _) in enumerate(_AMBIGUOUS_POSITIONS))
_POS_RE = re.compile(rf"\b(?:{_POS_ALT}|{_AMB_ALT})")
# "a 6", "an 8", "a 10", "a 9": a shirt number named as a role.
_SHIRT_RE = re.compile(r"\b(?:a|an|the)\s+(6|8|10|9)\b(?!\s*(?:m\b|k\b|million|%|years?|minutes|players?|places?|non))")
_SHIRT = {"6": "Defensive Midfield", "8": "Central Midfield", "10": "Attacking Midfield", "9": "Centre-Forward"}
# Abbreviations, matched as written (upper case) so "am", "st" and "cm" in ordinary words never count.
_ABBREV = {"GK": "Goalkeeper", "CB": "Centre-Back", "LB": "Left-Back", "RB": "Right-Back", "LWB": "Left-Back",
           "RWB": "Right-Back", "DM": "Defensive Midfield", "CDM": "Defensive Midfield", "CM": "Central Midfield",
           "AM": "Attacking Midfield", "CAM": "Attacking Midfield", "LM": "Left Midfield", "RM": "Right Midfield",
           "LW": "Left Winger", "RW": "Right Winger", "ST": "Centre-Forward", "CF": "Centre-Forward"}  # fmt: skip
_ABBREV_RE = re.compile(r"(?<![\w])(" + "|".join(sorted(_ABBREV, key=len, reverse=True)) + r")s?\b")
# A position right after one of these names a player the club has (or had), not a signing: "we sold our
# centre-back", "to replace our left back", "instead of our striker". Next to another position it is context; on
# its own it is the position to fill only when the request speaks of replacing, and is asked about otherwise.
_CONTEXT_BEFORE = re.compile(
    r"\b(?P<cue>sold|lost|selling|losing|sell|lose|replace|replacing|replaces|instead\s+of|our|my)\s+"
    r"(?:(?:our|my|his|their|the)\s+)?(?:(?:first[\s-]choice|starting|regular|current|old|ageing|aging|veteran|best|only"
    r"|injured|suspended|departing|outgoing|retiring"
    r"|experienced|senior|back[\s-]?up|captain|\w+[\s-]footed|left[\s-]sided|right[\s-]sided)\s+){0,2}$"
)
_REPLACING = re.compile(r"\breplac\w*|\bsuccessor\b|\binstead\s+of\b")
_LOSS = {"sold", "lost", "selling", "losing", "sell", "lose"}
NAME_ALL_Q = "Name every position to fill."
POSITION_Q = "Which position should I fill (e.g. Left-Back, Centre-Back, Centre-Forward)?"  # the validator's wording
# "left and right backs", "a left and a right winger": one of each side.
_BOTH_SIDES = re.compile(
    r"\b(left|right)\s+and\s+(?:an?\s+)?(left|right)[\s-]?(full[\s-]?backs?|wing[\s-]?backs?|backs?|wingers?|wings?|midfielders?)\b"
    r"|\bboth\s+(full[\s-]?backs?|wing[\s-]?backs?|wingers?)\b"
)
_ADJ = (r"(?:new|young|younger|quality|experienced|first[\s-]choice|starting|back[\s-]?up|cover|good|top|strong|proper"
        r"|reliable|real|natural|genuine|specialist|senior|tall|another|more|additional|extra|other|cheap|affordable"
        r"|\w+[\s-]footed|left[\s-]sided|right[\s-]sided|\w+-year-old|u\d\d|attacking|defensive"
        r"|\w+(?:ian|ish|ese|an|ch|ic))")  # nationality adjectives: "two Brazilian CBs"  # fmt: skip
_QUALIFIER = re.compile(rf"\b(?P<w>a|an|one|two|three|four|five|six|both|\d|pair\s+of|couple\s+of)\s+(?:{_ADJ}\s+){{0,3}}$")


# ---------------------------------------------------------------- money

_PRE = r"(?P<pre>€|£|\$|\b(?:eur|euros?|gbp|usd|chf)\b\.?)\s*"
_NUMBER = r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
_UNIT_RX = (r"(?P<unit>millions?|millones|milioni?|milh(?:[õo]es|[ãa]o)|mln|mio|mn|m|thousand|k|billion|bn)"
            r"(?![a-zà-ÿ])")  # fmt: skip
_POST = r"(?P<post>€|£|\$|\b(?:eur|euros?|gbp|usd|pounds?|dollars?|sterling|quid|chf|francs?)\b)"
_MONEY_RE = re.compile(rf"(?:{_PRE})?(?<![\w.]){_NUMBER}(?:\s*{_UNIT_RX})?(?:\s*{_POST})?", re.IGNORECASE)
_UNIT_SCALE = {"m": 1e6, "mn": 1e6, "mln": 1e6, "mio": 1e6, "million": 1e6, "millions": 1e6, "millones": 1e6,
               "milione": 1e6, "milioni": 1e6, "milhões": 1e6, "milhoes": 1e6, "milhão": 1e6, "milhao": 1e6,
               "k": 1e3, "thousand": 1e3, "bn": 1e9, "billion": 1e9}  # fmt: skip
_NON_EURO = {"£", "$", "gbp", "usd", "pound", "pounds", "dollar", "dollars", "sterling", "quid", "chf", "franc", "francs"}
_WAGE_AFTER = re.compile(r"^\s*(?:a|an|per|/|every)\s*(?:week|wk|month|year|annum|season)\b|^\s*(?:weekly|monthly|p/?w)\b",
                         re.IGNORECASE)  # fmt: skip
_WAGE_BEFORE = re.compile(r"\b(?:wages?|salary|salaries|earn(?:s|ing)?|bonus(?:es)?)\b[^.;]*$", re.IGNORECASE)
_EACH_AFTER = re.compile(r"^\s*(?:each|apiece|a\s+piece|per\s+(?!week|month|year|annum|season)[a-z-]+|a\s+(?:player|head))\b",
                         re.IGNORECASE)
_BUDGET_CUE = re.compile(r"\b(?:budget|fee|fees|spend|up\s+to|max(?:imum)?|capped|cap|under|below|no\s+more\s+than|at\s+most"
                         r"|total|combined|shared|between\s+them|for\s+both|for\s+the\s+pair|limit|around|about)\b[^.;]{0,25}$",
                         re.IGNORECASE)  # fmt: skip


@dataclass
class _Money:
    start: int
    end: int
    value: float
    euro: bool
    stated_currency: bool
    each: bool
    cue: bool
    text: str


# ---------------------------------------------------------------- caps, ages, foot

_OVER_29 = re.compile(
    r"\b(?:no\s+more\s+than|at\s+most|max(?:imum)?(?:\s+of)?|only|up\s+to|just)\s+(?P<n>\d|one|two|three|zero|a)\s+"
    r"(?:\w+\s+)?(?:players?|signings?)?\s*(?:who\s+(?:is|are)\s+)?(?:aged\s+)?"
    r"(?:over\s+29|older\s+than\s+29|above\s+29|30\s+or\s+(?:older|over|more|above)|30\s*\+)"
    r"|\b(?P<none>no|none|nobody|no\s+one|no\s+players?|no\s+signings?)\s+(?:who\s+(?:is|are)\s+)?(?:aged\s+)?"
    r"(?:over\s+29|older\s+than\s+29|above\s+29|30\s+or\s+(?:older|over)|30\s*\+)"
)
_OVER_OTHER = re.compile(
    r"\b(?:no\s+more\s+than|at\s+most|max(?:imum)?(?:\s+of)?|only|up\s+to)\s+(?:\d|one|two|three|zero|a)\s+(?:\w+\s+)?"
    r"(?:players?|signings?)\s+(?:aged\s+)?(?:over|older\s+than|above)\s+\d\d"
)
# A count quantifier on a subset of the signings followed, in the same sentence, by an age floor: "at most one of
# them may be 30 or older", "only one of the pair can be over 29". This caps how many may be that old; it is never
# a minimum age. Over-29 maps to `max_over_29`; any other age is asked about (the Spec has only that cap).
_CAP_SUBSET = re.compile(
    r"\b(?:no\s+more\s+than|not\s+more\s+than|at\s+most|max(?:imum)?(?:\s+of)?|only|just|up\s+to)\s+"
    r"(?P<n>\d|zero|one|two|three|four|a)\b"
    r"(?P<mid>[^.;!?]*?\b(?:of\s+(?:them|those|these|us|the\s+\w+)|players?|signings?|(?:may|can|could|should|will|is|are)"
    r"(?:\s+(?:be\s+)?allowed\s+to)?\s+be)\b[^.;!?]*?)"
    r"(?:aged\s+)?(?:(?:over|older\s+than|above)\s+(?P<x>\d\d)|(?P<y>\d\d)\s*(?:\+|(?:or|and)\s+(?:older|over|above|more)))"
)
# The same subset wording with an age ceiling ("at most one of them may be under 21"): no Spec field caps how many
# signings may be young, so it is asked about, never read as an age limit on every signing.
_CAP_SUBSET_YOUNG = re.compile(
    r"\b(?:no\s+more\s+than|not\s+more\s+than|at\s+most|max(?:imum)?(?:\s+of)?|only|just|up\s+to)\s+"
    r"(?:\d|zero|one|two|three|four|a)\b"
    r"[^.;!?]*?\b(?:of\s+(?:them|those|these|us|the\s+\w+)|players?|signings?|(?:may|can|could|should|will|is|are)"
    r"(?:\s+(?:be\s+)?allowed\s+to)?\s+be)\b[^.;!?]*?"
    r"(?:aged\s+)?(?:(?:under|younger\s+than|below)\s+\d\d|\d\d\s+(?:or|and)\s+(?:younger|under|below))"
)
_NON_EU_ZERO = re.compile(
    r"\bno\s+(?:more\s+|free\s+|spare\s+)?(?:non[\s-]?eu|non[\s-]european|foreign|overseas)\b"
    r"|\b(?:eu|european)\s+(?:players?\s+|nationals?\s+|citizens?\s+|passport\s+holders?\s+)?only\b|\bonly\s+eu\b"
    r"|\bmust\s+(?:be|hold)\s+(?:an?\s+)?eu\b|\beu\s+passports?\s+(?:holders?\s+)?only\b"
    r"|\bnon[\s-]?eu\s+(?:places?|slots?|spots?|quota|registrations?)\s+(?:are|is)\s+(?:all\s+)?(?:full|used|taken|gone)\b"
)
_NON_EU_COUNT = re.compile(
    r"\b(?P<n>\d+|zero|one|two|three|four|five|a|an|single)\s+(?:free\s+|spare\s+|open\s+|remaining\s+|more\s+)?"
    r"(?:non[\s-]?eu|non[\s-]european|foreign|overseas)\s+(?:registration\s+|squad\s+)?(?:places?|slots?|spots?|registrations?)\b"
    r"|\b(?:at\s+most|max(?:imum)?|only|up\s+to)\s+(?P<m>\d+|one|two|three|four|five)\s+(?:non[\s-]?eu|foreign|overseas)"
    r"\s+(?:players?|signings?)\b"
)
_AGE_RANGE = re.compile(
    r"\b(?:aged|ages?|age\s+range(?:\s+of)?)\s+(?:between\s+|from\s+)?(?P<a>\d\d)\s*(?:-|\u2013|to|and)\s*(?P<b>\d\d)\b"
    r"|\bbetween\s+(?:the\s+ages\s+of\s+)?(?P<c>\d\d)\s+and\s+(?P<d>\d\d)\b(?!\s*(?:m\b|k\b|million|minutes|%))"
    r"|\b(?P<e>\d\d)\s*(?:-|\u2013|to)\s*(?P<f>\d\d)\s*(?:years?(?:\s+old)?|yo|year-olds)\b"
)
_AGE_GROUP = re.compile(r"\bu[\s-]?(?P<n>\d\d)s?\b")
_AGE_UNDER = re.compile(
    r"\b(?:under|younger\s+than|below|less\s+than)[\s-]+(?:the\s+age\s+of\s+)?(?P<n>\d\d)\b"
    r"(?!\s*(?:m\b|k\b|million|%|minutes|mins|games|apps|goals|matches|places?|players|non|eur|euro))"
)
_AGE_MAX = re.compile(
    r"\b(?P<a>\d\d)\s+(?:or|and)\s+(?:younger|under|below)\b|\bno\s+older\s+than\s+(?P<b>\d\d)\b|\bnot\s+older\s+than\s+(?P<c>\d\d)\b"
    r"|\bat\s+most\s+(?P<d>\d\d)\s+years|\baged\s+(?:up\s+to|at\s+most|max(?:imum)?)\s+(?P<e>\d\d)\b"
    r"|\bmax(?:imum)?\s+age\s+(?:of\s+)?(?P<f>\d\d)\b|\bup\s+to\s+(?P<g>\d\d)\s+years|\bage\s+(?P<h>\d\d)\s+(?:max|maximum|at\s+most)\b"
)
_AGE_OVER = re.compile(
    r"\b(?:over|older\s+than|above)\s+(?P<n>\d\d)\b(?!\s*(?:m\b|k\b|million|%|minutes|mins|games|apps|goals|matches|places?|eur|euro))"
)
_AGE_MIN = re.compile(
    r"\b(?P<a>\d\d)\s+(?:or|and)\s+(?:older|over|above)\b|\b(?P<b>\d\d)\s*\+(?!\s*(?:m\b|k\b|million|minutes|mins))"
    r"|\bat\s+least\s+(?P<c>\d\d)\s+years|\baged\s+at\s+least\s+(?P<d>\d\d)\b|\bmin(?:imum)?\s+age\s+(?:of\s+)?(?P<e>\d\d)\b"
)
# A negated bound applies to every signing and flips its side: "nobody over 27" / "none older than 27" / "nobody 28
# or older" is a ceiling of 27 (never a floor of 28), and "nobody under 21" / "nobody 20 or younger" a floor of 21.
# Read before the plain bounds, which would take the same words the other way round. "nobody over 29" is read
# earlier by _OVER_29 as a cap of zero signings in their thirties.
_AGE_NEG = re.compile(
    r"\b(?:nobody|no[\s-]one|none|neither|no\s+(?:players?|signings?)|not|never)\s+"
    r"(?:of\s+(?:them|those|these|the\s+(?:two|three|pair|signings|players))\s+)?"
    r"(?:(?:who\s+(?:is|are)|that\s+is|is|are|aged|should\s+be|can\s+be|may\s+be|must\s+be|to\s+be|be)\s+)*"
    r"(?:(?:over|older\s+than|above)\s+(?P<over>\d\d)\b|(?:under|younger\s+than|below)\s+(?P<under>\d\d)\b"
    r"|(?P<old>\d\d)\s*(?:(?:or|and)\s+(?:older|over|above)\b|\+)|(?P<young>\d\d)\s+(?:or|and)\s+(?:younger|under|below)\b)"
    r"(?!\s*(?:m\b|k\b|million|%|minutes|mins|games|apps|goals|matches|places?|players|non|eur|euro))"
)
# A negation in the same clause before an age bound that _AGE_NEG did not place ("we don't want anyone over 30",
# "nothing over 25", "no old guys over 30", "nobody not over 27"): the bound may be meant the other way round, so it
# is asked about, never read. The default is to decline: any negation word counts, however far back in the clause.
# Exclusion words count as negations ("skip", "rule out", "ban", "steer clear of", "anyone but", "except", "other
# than"): read plainly, "skip anyone over 30" filtered for over-30s.
# The one exemption is a negation consumed by money or a count (_NEG_CONSUMED: "no more than 10M EUR for a striker
# under 25", "we can't spend more than 10M on a striker under 25"), which leaves the bound alone. A clause ends at
# punctuation or a joining word (_CLAUSE_END), so "we have no striker so need one under 25" keeps the bound.
_NEGATION = re.compile(
    r"\b(?:nobody|nothing|none|no[\s-]one|neither|nor|not|never|no|cannot|[a-z]+n't|avoid(?:ing)?|without"
    r"|exclud(?:e|es|ing)|skip(?:s|ped|ping)?|rul(?:e|es|ed|ing)\s+out|ban(?:s|ned|ning)?"
    r"|steer(?:s|ed|ing)?\s+clear\s+of|(?:any|every)(?:one|body)\s+but|except(?:ing)?|other\s+than)\b"
)
_NEG_COMPARE = re.compile(r"\s*(?:more|less|fewer|higher|lower|greater)\s+than\b")
_NEG_MONEY_VERB = re.compile(
    r"\s*(?:[a-z']+\s+){0,2}(?:spend|spending|spent|pay|paying|afford|exceed|exceeding|budget|fee|fees)\b"
)
# A money verb consumes the negation only with an amount after it ("can't spend more than 10M"): "we can't afford
# anyone over 30" has none, so its negation is on the people and the bound is asked about.
_NEG_AMOUNT = re.compile(r"[€£$]\s*\d|\b\d+(?:[.,]\d+)?\s*(?:m|mn|k|million|bn|eur|euros?|gbp|pounds?)\b")
# "and"/"or" are not clause ends: they join the people a negation covers ("no strikers or wingers over 30"). Nor is
# "but" after "anyone"/"anybody"/"everyone"/"everybody": "anyone but players over 30" excludes them.
_CLAUSE_END = re.compile(r"[.;,!?:]|\b(?:so|but|because|since|then|while|though|although)\b")
_ANYONE_BEFORE = re.compile(r"\b(?:any|every)(?:one|body)\s+$")


def _negated_before(text: str, low: str, start: int) -> int | None:
    """Where a negation that reaches the bound at `start` begins (a word start, same clause), else None. `text` is the
    masked reading, so a negation inside a phrase already read ("no non-EU players") is a blank and not seen; `low`
    is the unmasked lower-case text at the same offsets, where the clause ends and the money words are read."""
    ends = [e for e in _CLAUSE_END.finditer(low, 0, start)
            if not (e.group() == "but" and _ANYONE_BEFORE.search(low, 0, e.start()))]  # fmt: skip
    lo = ends[-1].end() if ends else 0
    for m in _NEGATION.finditer(text, lo, start):
        if _NEG_COMPARE.match(low, m.end()):
            continue
        if _NEG_MONEY_VERB.match(low, m.end()) and _NEG_AMOUNT.search(low, m.end(), start):
            continue
        return m.start()
    return None


_YOUNG = re.compile(r"\byoung(?:er)?\b|\byoungsters?\b|\bprospects?\b")
_FOOT = [
    ("both", re.compile(r"\btwo[\s-]?footed\b|\bboth\s+feet\b|\beither\s+foot\b|\bambipedal\b|\bambidextrous\b")),
    ("left", re.compile(r"\bleft[\s-]?foot(?:ed|er)?\b")),
    ("right", re.compile(r"\bright[\s-]?foot(?:ed|er)?\b")),
]


# ---------------------------------------------------------------- style and scope

# Style described in words: the public data has no event-level style statistics (live prompt, Status).
_STYLE_WORDS = re.compile(
    r"\b(?:good|great|strong|excellent|comfortable|dominant|composed)\s+(?:at\s+pressing|in\s+the\s+air|on\s+the\s+ball|with\s+the\s+ball"
    r"|at\s+(?:passing|dribbling|tackling|crossing|finishing|heading|defending|build[\s-]?up))\b"
    r"|\b(?:high[\s-]intensity\s+)?press(?:ing|es|er)\b(?:\s+(?:high|hard|well|aggressively|from\s+the\s+front))?"
    r"|\bpress[\s-]resistan\w*|\bhigh[\s-]press\w*|\bprogressive(?:\s+\w+)?|\bball[\s-]playing\b|\bbreaks?\s+(?:the\s+)?lines\b"
    r"|\baerial(?:ly)?\b|\bdribbl\w+|\bcreativ\w+|\bpasser\b|\bpassing\s+range\b|\bvision\b|\bwork[\s-]?rate\b"
    r"|\btackl(?:er|ing)\b|\bcross(?:er|ing)\b|\bfinish(?:er|ing)\b|\bclinical\b|\bpacy\b|\bwith\s+(?:good\s+|real\s+|lots\s+of\s+"
    r"|great\s+)?pace\b|\b(?:fast|quick)\b(?=(?:\s+and\s+\w+)?\s+(?:left|right|centre|center|full|wing|attacking|defensive"
    r"|central|winger|striker|forward|defender|attacker|player|midfielder|back)\b)|\b(?:is|very|really|super)\s+(?:fast|quick)\b|\bphysical(?:ity|ly)?\b|\bathletic\w*|\bstamina\b|\bleader(?:ship)?\b"
    r"|\bgood\s+feet\b|\binverted\b|\boverlapping\b|\bline[\s-]breaking\b|\bset[\s-]pieces?\b|\bfree[\s-]kicks?\b"
    r"|\bbuild[\s-]?up\s+play\b|\bpositional(?:ly)?\b|\btechnical(?:ly)?\b|\bhard[\s-]working\b|\bwork\s+ethic\b"
    r"|\bheaders?\s+of\s+the\s+ball\b|\breads\s+the\s+game\b|\btarget\s+m[ae]n\b"
)
# The trait each style phrase names, for the assumption line ("presses high" is solved without the trait, not
# refused). A phrase none of these names is quoted as written.
_STYLE_TRAITS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"press"), "Pressing"),
    (re.compile(r"in\s+the\s+air|aerial|heading|headers?\s+of\s+the\s+ball|target\s+m[ae]n"), "Aerial ability"),
    (re.compile(r"leader"), "Leadership"),
    (re.compile(r"work[\s-]?rate|hard[\s-]working|work\s+ethic|stamina"), "Work rate"),
    (re.compile(r"pace|pacy|fast|quick"), "Pace"),
    (re.compile(r"dribbl"), "Dribbling"),
]
# Traits the EA FC file rates (backend/data/duck.py EA_ATTRIBUTES, and ea_players.work_rate), with the columns that
# rate them. Their copy must not say "not measured": the shortlist only does not filter on words.
# Pressing and leadership have no EA column (traits and tags are not loaded), so they are not measured.
EA_RATED_TRAITS: dict[str, tuple[str, ...]] = {
    "Pace": ("movement_acceleration", "movement_sprint_speed"),
    "Dribbling": ("skill_dribbling",),
    "Aerial ability": ("attacking_heading_accuracy", "power_jumping"),
    "Work rate": ("work_rate", "power_stamina"),
}
STYLE_NOT_MEASURED = "{trait} is not measured in this data; the shortlist ignores it."
STYLE_RATED = ("{trait} described in words is not filtered on; the shortlist ignores it. EA FC rates it: 'plays like "
               "<player>' compares candidates on those ratings.")
STYLE_UNMAPPED = "The style trait '{words}' described in words is not filtered on; the shortlist ignores it."
STYLE_HINT = ("To filter on playing style, name a player who plays that way ('plays like ...'): the system then "
              "compares EA FC attribute ratings.")


def style_words(text: str) -> list[str]:
    """Playing-style phrases described in words in `text` (`_STYLE_WORDS`), as written, in order, no repeats."""
    norm = (text or "").replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")
    low = norm.lower()
    return list(dict.fromkeys(_quote(norm[m.start():m.end()]) for m in _STYLE_WORDS.finditer(low)))


def style_notes(text: str) -> list[str]:
    """One assumption line per trait the request describes in words, then STYLE_HINT; empty when it describes none.
    A trait with no EA FC column gets "Pressing is not measured in this data; the shortlist ignores it."; one EA FC
    rates (`EA_RATED_TRAITS`) says the shortlist does not filter on it and that 'plays like <player>' uses the
    ratings; a phrase with no mapped trait is quoted."""
    out: list[str] = []
    for w in style_words(text):
        trait = next((t for rx, t in _STYLE_TRAITS if rx.search(w.lower())), None)
        line = (STYLE_UNMAPPED.format(words=w) if trait is None else
                STYLE_RATED.format(trait=trait) if trait in EA_RATED_TRAITS else STYLE_NOT_MEASURED.format(trait=trait))
        if line not in out:
            out.append(line)
    return out + [STYLE_HINT] if out else []


def unread_items(text: str, vocab: Vocab) -> list[str]:
    """What the reader could not read in the request (its first segment), style words left aside: the clauses and
    names it would ask about. `llm.check_parsed` reads it before solving a refused request without its style words,
    so a style word never hides another criterion."""
    first = (text or "").split(CLARIFY_MARKER)[0]
    return list(dict.fromkeys(_read(first, vocab).unread))


def out_of_scope_items(text: str) -> list[str]:
    """The out-of-scope items the request depends on (wages, contract terms, agent fees, clauses, injuries,
    personal terms), as the reader names them."""
    scope_text = _OWN_INJURY.sub(" ", (text or "").replace("\u2019", "'").lower())
    return [item for rx, item in _OUT_OF_SCOPE if rx.search(scope_text)]


_OUT_OF_SCOPE: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bwages?\b|\bsalar(?:y|ies)\b|\bweekly\s+pay\b|\bpay\s+packet\b"), "wages and salaries"),
    (re.compile(r"\bcontracts?\s+(?:length|years?|duration|expir\w*|runs?|until|till|to\s+\d|through|ending)\b"
                r"|\byears?\s+(?:left\s+)?on\s+(?:his|their|the|a)\s+contract\b|\b(?:\w+[\s-])?years?\s+contract\b"
                r"|\b(?:expiring|short[\s-]term|long[\s-]term|final[\s-]year)\s+contracts?\b|\bout\s+of\s+contract\b"
                r"|\bcontract\s+situation\b"), "contract terms"),
    (re.compile(r"\bagents?(?:'s|s')?\s+fees?\b|\bagent\s+commission\b"), "agent fees"),
    (re.compile(r"\bsell[\s-]?on\b|\bbuy[\s-]?back\b|\brelease\s+clauses?\b"), "sell-on, buy-back and release clauses"),
    (re.compile(r"\binjur(?:y|ies|ed)\b|\binjury[\s-]prone\b|\bfitness\b|\bmedical\b|\bfully\s+fit\b"
                r"|\b(?:is|are|be|stays?|staying|been|always|fully)\s+healthy\b|\bhealthy\s+(?:players?|signings?|record|history)\b"),
     "injury history and fitness"),
    (re.compile(r"\bimage\s+rights\b|\bsigning[\s-]on\s+fee\b|\bloyalty\s+bonus\b"), "personal terms"),
]
_OWN_INJURY = re.compile(r"\b(?:our|my)\b[^.;,]{0,40}?\b(?:is|are|was|were|got|has\s+been|have\s+been)\s+"
                         r"(?:badly\s+|seriously\s+|long[\s-]term\s+)?injured\b"
                         r"|\b(?:our|my)\s+(?:(?:badly|seriously|long[\s-]term)\s+)?injured\b")
COVERED = "The system covers fees, market value, minutes, age, position and league fit."
# The validator's own questions (backend/agent/validator.py). Ending a question with the same words keeps the
# validator from asking the same thing twice.
BUDGET_Q = "What is the transfer budget in euros (fees only)?"
LEAGUE_Q = "Which league does your club play in?"
# Named style model: "plays like X", "a left back like X", "in the mould of X", "similar to X", "the same profile as X".
_STYLE_CUE = re.compile(
    r"\b(?:plays?|playing|player|someone|somebody|profile|style|type|guy|one)\s+(?:a\s+bit\s+|just\s+|exactly\s+|more\s+)?like\s+"
    r"|\bin\s+the\s+(?:mould|mold|style)\s+of\s+|\bsimilar\s+to\s+|\b(?:the\s+)?same\s+(?:profile|type)\s+as\s+|\bthe\s+next\s+",
    re.IGNORECASE,
)
_LIKE = re.compile(r"\blike\s+", re.IGNORECASE)
_PARTICLE = r"(?:de|da|das|do|dos|di|del|della|van|von|der|den|ter|ten|le|la|el|al|bin|ben|mac|st\.?)"
_CAP = r"[A-ZÀ-Þ][\w'\u2019.-]*"
_NAME = re.compile(rf"(?:an?\s+(?:young|younger|new|cheaper)\s+)?(?P<name>{_CAP}(?:\s+(?:{_PARTICLE}\s+)*{_CAP}){{0,3}})")
_TYPE_CUE = re.compile(rf"\b(?P<name>{_CAP}(?:\s+{_CAP})?)[\s-]type\b")

# Words a relative clause may hold once everything the reader understood is masked out. Any other word in a
# "who ..." / "with ..." clause is a qualifier the reader cannot read: it asks instead of dropping it.
_BENIGN = set(
    "who that which whose with is are can could should must will would has have had be been being the a an and or of "
    "in at to for from into onto our us we i you his her their its him them he she it currently now already still "
    "plays play playing played fits fit fitting step steps come comes coming based club clubs side team league top "
    "flight division budget shared total combined between both together spend spending fee fees transfer max maximum "
    "up under over about around available money euros euro million players player signing signings someone somebody "
    "one ready able immediately straight away adapt adapts adapting settle settles also too just only really very well "
    "preferably ideally possibly maybe perhaps not no any all more than least most years year old age aged younger "
    "older young cheap cheaper affordable value good left right foot footed this summer window next season new "
    "need needs want wants looking look find get sign buy replace replacement first choice starter starting "
    "backup cover depth quality experienced experience proven style like same profile type similar mould mold "
    "pair both each per them it's he's who's please thanks thank grateful straightaway eu non place places slot slots "
    "spot spots squad registration room left free full make there here".split()
)
_CAP_ANSWER = re.compile(
    r"^\s*(?:yes\b[,.!]?\s*)?(?:(?:just|only|at\s+most|max(?:imum)?(?:\s+of)?)\s+)?"
    r"(?P<n>\d|zero|one|two|three|four|none|nobody)\b", re.IGNORECASE
)
_NO_CAP_ANSWER = re.compile(r"^\s*(?:no\b|drop|skip|go\s+on|without|leave\s+it)", re.IGNORECASE)
_COUNT_ANSWER = re.compile(r"^\s*(?:just\s+|only\s+)?(?P<n>\d|one|two|three|four|a\s+single|single)\b", re.IGNORECASE)
# A record in past competitions is not a Spec filter; the competition name is read as a league and masked, so it is
# asked about here instead of dropped (e.g. "who is fast and has played in the Champions League").
_PAST_COMPETITION = re.compile(
    r"\b(?:has\s+|have\s+|with\s+)?(?:played|playing|plays|experience)\s+(?:in\s+)?(?:the\s+)?(?:champions\s+league"
    r"|europa(?:\s+conference)?\s+league|conference\s+league|european\s+(?:cups?|competitions?|football)|world\s+cups?"
    r"|internationals?)\b|\b(?:champions\s+league|european|international)\s+experience\b"
)
# Intensifiers that only qualify a style phrase ("a relentless work rate", "a huge engine"): read with it.
_STYLE_FILLER = set(
    "relentless huge real high intense big strong great natural proper tireless genuine true excellent elite top "
    "dominant composed comfortable engine incredible outstanding superb brilliant exceptional serious massive "
    "constant aggressive aggressively carrier runner passer".split()
)
_CLAUSE = re.compile(r"\b(?:who|that|which|whose|with)\b(?P<rest>[^.;!?:,]*)", re.IGNORECASE)


# ---------------------------------------------------------------- one segment


@dataclass
class _Read:
    slots: dict[str, int] = field(default_factory=dict)
    ambiguous: list[tuple[str, int, str]] = field(default_factory=list)  # (word, count, question)
    alternatives: list[tuple[str, str]] = field(default_factory=list)  # "a left back or a right back"
    plural_unknown: list[str] = field(default_factory=list)  # "centre-backs" with no number
    money: list[_Money] = field(default_factory=list)
    age_min: int | None = None
    age_max: int | None = None
    age_conflict: bool = False
    foot: str | None = None
    foot_conflict: bool = False
    leagues: list[_League] = field(default_factory=list)
    max_over_29: int | None = None
    over_other: bool = False
    max_non_eu: int | None = None
    squad_places_free: int | None = None
    similar_to_name: str | None = None
    style_words: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    context_only: list[str] = field(default_factory=list)  # positions named only as the club's own player
    unplaced: list[tuple[str, str]] = field(default_factory=list)  # (role, phrase): a place no league matched
    stated_total: tuple[str, int] | None = None  # ("the three", 3): how many players the request says in all
    like_name: str | None = None  # "like <Name>" not taken as the style model
    young_cap: str | None = None  # "at most one of them may be under 21": no field for it
    young: bool = False
    text: str = ""


def _scan_leagues(text: str, low: str, vocab: Vocab) -> tuple[list[_League], str]:
    """League mentions in order, with their role, and the text with them masked."""
    found: list[_League] = []
    masked = low
    for m in _EXPLICIT_ID.finditer(text):
        lid = m.group(1)
        if lid not in vocab.competitions:
            continue
        # The quick answers and memory lines read "LaLiga (ES1)": mask the label before the id too.
        head = max(text.rfind(ch, 0, m.start()) for ch in ",;:.\n")
        a = head + 1 if head >= 0 else 0
        a = max(a, m.start() - 40)
        found.append(_League(m.start(), m.end(), lid, text[a:m.end()].strip()))
        masked = _mask(masked, a, m.end())
    for rx, lid in _LEAGUE_RES:
        for m in rx.finditer(masked):
            kind = lid
            if lid == "L1?":
                # a bare "Bundesliga": the German one unless Austria is named apart from it, which leaves a doubt
                kind = AMBIGUOUS if "austria" in masked else "L1"
            masked = _mask(masked, m.start(), m.end())
            if not kind:  # a European competition: not a league
                continue
            if kind not in (AMBIGUOUS, NOT_COVERED) and kind not in vocab.competitions:
                kind = NOT_COVERED
            found.append(_League(m.start(), m.end(), kind, text[m.start():m.end()]))
    found.sort(key=lambda x: x.start)
    prev: _League | None = None
    for lg in found:
        head = max(low.rfind(ch, 0, lg.start) for ch in ".;!?\n")
        window = low[max(head + 1, lg.start - 60):lg.start]
        lg.negated = bool(_NEGATED_BEFORE.search(window))
        if prev is not None and _CONTINUES.match(low[prev.end:lg.start]):
            lg.role, lg.cued = prev.role, prev.cued
            lg.negated = lg.negated or prev.negated
        elif _TARGET_BEFORE.search(window):
            lg.role, lg.cued = "target", True
        elif _SOURCE_BEFORE.search(window):
            lg.role, lg.cued = "source", True
        elif _POS_RE.match(re.sub(r"^\s*(?:-based\s+|based\s+)?", "", low[lg.end:lg.end + 40])) and not re.search(
                r"\b(?:for|fits?|fitting|into|our)\s+(?:the\s+)?$", window):  # fmt: skip
            lg.role, lg.cued = "source", True  # "a Serie A left back": where he plays now
        prev = lg
    return found, masked


def _scan_money(text: str, masked: str) -> tuple[list[_Money], str]:
    out: list[_Money] = []
    for m in _MONEY_RE.finditer(masked):
        unit = (m.group("unit") or "").lower()
        pre = (m.group("pre") or "").lower().rstrip(".").strip()
        post = (m.group("post") or "").lower()
        raw = m.group("num")
        if re.fullmatch(r"\d+,\d{1,2}", raw):
            num = float(raw.replace(",", "."))  # "7,5 M" is 7.5 M
        else:
            num = float(raw.replace(",", ""))
        before = masked[max(0, m.start() - 40):m.start()]
        cue = bool(_BUDGET_CUE.search(before))
        if not (unit or pre or post) and not (cue and num >= 100_000):
            continue
        after = masked[m.end():m.end() + 30]
        if _WAGE_AFTER.match(after) or _WAGE_BEFORE.search(masked[max(0, m.start() - 40):m.start()]):
            masked = _mask(masked, m.start(), m.end())
            continue
        scale = _UNIT_SCALE.get(unit, 1.0)
        if not unit and (pre or post) and num < 1000:
            scale = float("nan")  # "EUR 4": thousands or millions? Asked, never guessed
        cur = {pre, post} - {""}
        euro = not (cur & _NON_EURO)
        out.append(_Money(m.start(), m.end(), num * scale, euro, bool(cur), bool(_EACH_AFTER.match(after)), cue,
                          text[m.start():m.end()].strip()))
        masked = _mask(masked, m.start(), m.end())
    return out, masked


def _scan_positions(text: str, low: str, masked: str, r: _Read) -> tuple[str, list[tuple[int, int]]]:
    spans: list[tuple[int, int]] = []
    seen: set[str] = set()

    mentions: list[tuple[int, int, str]] = []  # (start, end, sub-position) of each specific mention
    context: list[tuple[str, int, str]] = []  # (sub-position, count, cue) named as the club's own player

    def is_context(at: int) -> str | None:
        c = _CONTEXT_BEFORE.search(low[max(0, at - 60):at])
        return " ".join(c.group("cue").split()) if c else None

    def add(pos: str, n: int, explicit: bool, span: tuple[int, int] | None = None) -> None:
        if span is not None:
            mentions.append((span[0], span[1], pos))
        if pos in seen and not explicit:
            return  # "a centre-back ... the centre-back should be quick": one slot, not two
        r.slots[pos] = r.slots.get(pos, 0) + n if pos in seen else n
        seen.add(pos)

    def qualifier(at: int) -> tuple[int, bool]:
        q = _QUALIFIER.search(masked[max(0, at - 50):at])
        if not q:
            return 1, False
        w = q.group("w")
        n = 2 if w.startswith(("pair", "couple")) else _count(w)
        return (n or 1), True

    for m in _BOTH_SIDES.finditer(masked):
        kind = (m.group(3) or m.group(4) or "").lower()
        if "wing" in kind and "back" not in kind:
            pair = ("Left Winger", "Right Winger")
        elif "midfield" in kind:
            pair = ("Left Midfield", "Right Midfield")
        else:
            pair = ("Left-Back", "Right-Back")
        for p in pair:
            add(p, 1, True)
        spans.append(m.span())
        masked = _mask(masked, *m.span())
    for m in _SHIRT_RE.finditer(masked):
        add(_SHIRT[m.group(1)], 1, True)
        spans.append(m.span())
        masked = _mask(masked, *m.span())
    for m in _POS_RE.finditer(masked):
        n, explicit = qualifier(m.start())
        plural = masked[m.start():m.end()].rstrip().endswith("s") and not masked[m.start():m.end()].rstrip().endswith(("ss", "us"))
        if plural and not explicit:
            n = 2  # "centre-backs" with no number: at least two, and the reader asks how many
        for key, val in m.groupdict().items():
            if val is None:
                continue
            i = int(key[1:])
            if key[0] == "p" and (cue := is_context(m.start())):
                context.append((_POSITIONS[i][0], n, cue))
            elif key[0] == "p":
                add(_POSITIONS[i][0], n, explicit, m.span())
                if plural and not explicit and _POSITIONS[i][0] not in r.plural_unknown:
                    r.plural_unknown.append(_POSITIONS[i][0])
            else:
                word, _, question = _AMBIGUOUS_POSITIONS[i]
                r.ambiguous.append((word, n, question))
            break
        spans.append(m.span())
        masked = _mask(masked, *m.span())
    orig_masked = "".join(c if masked[i] != " " or c.isspace() else " " for i, c in enumerate(text))
    for m in _ABBREV_RE.finditer(orig_masked):
        if m.start() > 0 and text[max(0, m.start() - 3):m.start()].strip()[-1:].isdigit():
            continue  # "11 AM"
        named = _in_name(orig_masked, m.start(), m.end())
        if named and named[0] == "name":
            continue  # "Getafe CF", "RB Salzburg": part of a club name
        n, explicit = qualifier(m.start())
        if named:  # "Tall CB" opening the sentence: an adjective or a club, so the reader asks
            pos = _ABBREV[m.group(1)]
            phrase = f"{named[1]} {m.group(0)}"
            r.ambiguous.append((phrase, n, f"Is '{phrase}' a {pos} to sign, or part of a club name? {NAME_ALL_Q}"))
        elif (cue := is_context(m.start())):
            context.append((_ABBREV[m.group(1)], n, cue))
        else:
            add(_ABBREV[m.group(1)], n, explicit, m.span())
        spans.append(m.span())
        masked = _mask(masked, *m.span())
    if context and not r.slots and not r.ambiguous:
        if _REPLACING.search(low):
            for p, n, _ in context:
                add(p, n, False)
        else:
            r.context_only = [p for p, _, _ in context]
    elif context:
        # next to a signing: a player sold or lost, or the same position, is context; "replace our left back and
        # sign a striker" may want both, so the reader asks
        for p, n, cue in context:
            if cue in _LOSS or p in r.slots:
                continue
            r.ambiguous.append((f"our {p}", 1, f"The request names the club's own {p} as well as the signings. Is a "
                                               f"{p} to be signed too? {NAME_ALL_Q}"))  # fmt: skip
    # "a left back or a right back": one of two positions, not both. The reader asks which.
    mentions.sort()
    for (_, a_end, a), (b_start, _, b) in zip(mentions, mentions[1:]):
        if a != b and re.fullmatch(r"\s*,?\s*(?:or|/)\s+(?:else\s+)?(?:an?\s+|one\s+)?(?:(?:\w+[\s-]footed|young|new)\s+)?",
                                   low[a_end:b_start]):  # fmt: skip
            r.alternatives.append((a, b))
    return masked, spans


_ADJ_LEAD = re.compile(r"(?:^|\s)(?:a|an|another|two|three|four|both|some|any)\s+$", re.IGNORECASE)


def _in_name(s: str, a: int, b: int) -> tuple[str, str] | None:
    """How the abbreviation at s[a:b] relates to a capitalised word next to it (only a space between) that is not
    an ordinary request word: ("name", word) for a club name such as "Getafe CF" or "RB Salzburg"; ("doubt", word)
    when the word opens the sentence ("Tall CB ..."), which may be an adjective or a club; None otherwise, and for
    an adjective after an article or a count ("a Spanish CB", "two Brazilian CBs")."""
    before = re.search(r"([A-Z\u00c0-\u00de][a-z\u00df-\u00ff][\w'\u2019-]*) $", s[:a])
    after = re.match(r" ([A-Z\u00c0-\u00de][a-z\u00df-\u00ff][\w'\u2019-]*)", s[b:])
    if before and before.group(1).lower().split("'")[0] not in _BENIGN:
        lead = s[:before.start(1)]
        if _ADJ_LEAD.search(lead):
            pass  # "a Spanish CB": an adjective
        elif not lead.strip() or re.search(r"[.!?;:\n]\s*$", lead):
            return "doubt", before.group(1)
        else:
            return "name", before.group(1)
    if after and after.group(1).lower().split("'")[0] not in _BENIGN:
        return "name", after.group(1)
    return None


def _scan_style_ref(text: str, masked_orig: str, pos_spans: list[tuple[int, int]]) -> tuple[str | None, tuple[int, int] | None]:
    """The player named as the style model, as written, and the span of cue plus name."""
    cands: list[re.Match] = list(_STYLE_CUE.finditer(masked_orig))
    for m in _LIKE.finditer(masked_orig):
        if any(abs(m.start() - b) <= 2 for _, b in pos_spans):  # "a left back like Jordi Alba"
            cands.append(m)
    for m in sorted(cands, key=lambda x: x.start()):
        before = text[max(0, m.start() - 12):m.start()].lower()
        if re.search(r"(?:\bnot|\bun|\bdon't|\bnothing)\s*$", before):
            continue
        n = _NAME.match(masked_orig, m.end())
        if not n:
            continue
        name = n.group("name").rstrip(".'\u2019-")
        if _POS_RE.match(name.lower()) or name.lower() in {"a", "an", "the", "our", "we", "i"}:
            continue
        return name, (m.start(), n.end())
    t = _TYPE_CUE.search(masked_orig)
    if t and not _POS_RE.match(t.group("name").lower()):
        return t.group("name"), t.span()
    return None, None


def _read(text: str, vocab: Vocab, *, answer: bool = False) -> _Read:
    r = _Read(text=text)
    norm = text.replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")
    low = norm.lower()
    r.leagues, masked = _scan_leagues(norm, low, vocab)
    r.money, masked = _scan_money(norm, masked)

    for m in _OVER_29.finditer(masked):
        r.max_over_29 = 0 if m.group("none") else (_count(m.group("n")) or 0)
        masked = _mask(masked, *m.span())
    for m in _OVER_OTHER.finditer(masked):
        r.over_other = True
        masked = _mask(masked, *m.span())
    for m in _CAP_SUBSET_YOUNG.finditer(masked):
        r.young_cap = _quote(norm[m.start():m.end()])
        masked = _mask(masked, *m.span())
    for m in _CAP_SUBSET.finditer(masked):
        floor = int(m.group("x")) + 1 if m.group("x") else int(m.group("y"))
        if floor == 30:
            r.max_over_29 = _count(m.group("n")) or 0
        else:
            r.over_other = True
        masked = _mask(masked, *m.span())
    if llm._NON_EU_WORDING.search(norm):
        for m in _NON_EU_ZERO.finditer(masked):
            r.max_non_eu = 0
            masked = _mask(masked, *m.span())
        for m in _NON_EU_COUNT.finditer(masked):
            n = _count(m.group("n") or m.group("m") or "")
            if n is not None and r.max_non_eu is None:
                r.max_non_eu = n
            masked = _mask(masked, *m.span())
    if llm.squad_wording(norm):
        if llm._ZERO_PLACES.search(norm):
            r.squad_places_free = 0
        else:
            counts = {int(v) for v in llm._place_counts_in_text(norm) if float(v).is_integer()}
            if len(counts) == 1:
                r.squad_places_free = counts.pop()
        masked = re.sub(r"\b(?:\d+|one|two|three|four|five|a)\s+(?:free\s+|spare\s+)?(?:squad\s+|registration\s+)?"
                        r"(?:places?|spots?|slots?)\s+(?:left|free|available|remaining)?",
                        lambda m: " " * len(m.group(0)), masked)  # fmt: skip

    def take(lo: int | None = None, hi: int | None = None) -> None:
        for name, v in (("age_min", lo), ("age_max", hi)):
            if v is None:
                continue
            if not 15 <= v <= 45:
                continue
            cur = getattr(r, name)
            if cur is not None and cur != v:
                r.age_conflict = True
            setattr(r, name, v)

    def negated(m: re.Match) -> bool:
        """A negation that reaches this bound (_negated_before, read on the current masked text): the bound is asked
        about, quoted from the negation's first word, and not read either way."""
        at = _negated_before(masked, low, m.start())
        if at is None:
            return False
        r.unread.append(_quote(norm[at:m.end()]))
        return True

    for m in _AGE_NEG.finditer(masked):
        if negated(m):  # a second negation before a negated bound ("nobody not over 27")
            pass
        elif m.group("over"):
            take(hi=int(m.group("over")))
        elif m.group("under"):
            take(lo=int(m.group("under")))
        elif m.group("old"):
            take(hi=int(m.group("old")) - 1)
        else:
            take(lo=int(m.group("young")) + 1)
        masked = _mask(masked, *m.span())
    for m in _AGE_RANGE.finditer(masked):
        a, b = [int(x) for x in m.groups() if x is not None][:2]
        if a <= b:
            take(a, b)
        masked = _mask(masked, *m.span())
    for m in _AGE_GROUP.finditer(masked):
        take(hi=int(m.group("n")))
        masked = _mask(masked, *m.span())

    for m in _AGE_UNDER.finditer(masked):
        if not negated(m):
            take(hi=int(m.group("n")) - 1)
        masked = _mask(masked, *m.span())
    for m in _AGE_MAX.finditer(masked):
        if not negated(m):
            take(hi=int(next(x for x in m.groups() if x is not None)))
        masked = _mask(masked, *m.span())
    for m in _AGE_MIN.finditer(masked):
        if not negated(m):
            take(lo=int(next(x for x in m.groups() if x is not None)))
        masked = _mask(masked, *m.span())
    for m in _AGE_OVER.finditer(masked):
        if not negated(m):
            take(lo=int(m.group("n")) + 1)
        masked = _mask(masked, *m.span())
    if r.age_min is None and r.age_max is None and _YOUNG.search(masked):
        r.young = True

    for foot, rx in _FOOT:
        for m in rx.finditer(masked):
            if r.foot is not None and r.foot != foot:
                r.foot_conflict = True
            r.foot = foot if r.foot is None else r.foot
            masked = _mask(masked, *m.span())

    masked, pos_spans = _scan_positions(norm, low, masked, r)
    masked_orig = "".join(c if masked[i] != " " or c.isspace() else " " for i, c in enumerate(norm))
    r.similar_to_name, span = _scan_style_ref(norm, masked_orig, pos_spans)
    if span:
        masked = _mask(masked, *span)

    for m in _STYLE_WORDS.finditer(low):
        r.style_words.append(_quote(norm[m.start():m.end()]))
        masked = _mask(masked, *m.span())  # read: llm.check_parsed notes it as not measured
    scope_text = _OWN_INJURY.sub(" ", low)  # "our left back is injured": why they buy, not a filter on candidates
    for rx, item in _OUT_OF_SCOPE:
        if rx.search(scope_text) and item not in r.out_of_scope:
            r.out_of_scope.append(item)

    if not answer:
        for m in _PAST_COMPETITION.finditer(low):
            r.unread.append(_quote(norm[m.start():m.end()]))
        for m in _CLAUSE.finditer(masked):
            # the style words are masked already; in a clause that had one, its intensifiers ("a relentless work
            # rate") are read with it, and every other word is still asked about
            styled = bool(_STYLE_WORDS.search(low[m.start():m.end()]))
            words = re.findall(r"[a-z][a-z'-]*", m.group("rest"))
            odd = [w for w in words if w not in _BENIGN and len(w) > 2 and not (styled and w in _STYLE_FILLER)]
            if odd:
                r.unread.append(_quote(norm[m.start():m.end()]))
        masked_orig = "".join(c if masked[i] != " " or c.isspace() else " " for i, c in enumerate(norm))
        _guards(r, norm, low, masked, masked_orig)
    return r


# Squad size ("we have 25 players", "a 25-man squad") is context, not a figure about the signing.
_LEFTOVER = re.compile(
    r"(?<![\w/.:,])(?:\d{2,3}\s*(?:-|to|thru|through|until|till)\s*\d{2,3}|\d{2,3})(?![\w/:]|[.,]\d)"
    r"(?!\s*-?\s*(?:players|man\b|men\b|squad))|\bborn\s+(?:after|before|in|since|from)\s+\d{4}\b", re.IGNORECASE
)
_TOTAL = re.compile(
    r"\b(?:the|all|these|those)\s+(?P<w>two|three|four|five|six)\b(?!\s*(?:m\b|k\b|million|years?|%|places?|spots?|slots?))"
    r"|\b(?P<both>both)\b|\bthe\s+(?P<pair>pair|duo)\b|\bthe\s+(?P<trio>trio)\b"
)
_NOT_A_STYLE_LIKE = re.compile(
    r"(?:\bwould|'d|\bi|\bwe|\byou|\bthey|\breally|\balso|\bdo|\bdon't|\bshould|\bmight|\bmay|\bjust|\bnot|\bnothing)\s*$"
)


def _around(text: str, a: int, b: int) -> str:
    """The words around text[a:b] within its clause, for quoting back in a question."""
    head = re.search(r"(?:[^\s.,;:!?]+\s+){0,2}$", text[:a])
    tail = re.match(r"(?:\s+[^\s.,;:!?]+){0,2}", text[b:])
    return _quote((head.group(0) if head else "") + text[a:b] + (tail.group(0) if tail else "")).strip()


def _guards(r: _Read, norm: str, low: str, masked: str, masked_orig: str) -> None:
    """Things the reader saw but did not use, so it asks instead of dropping them (first request segment only)."""
    # a place named after a "where" cue with no league matched in its clause
    taken_to = -1
    for m in _PLACE_CUE.finditer(low):
        if m.start() < taken_to:
            continue
        stop = re.search(r"[.,;:!?\n]", low[m.end():])
        end = m.end() + min(stop.start() if stop else len(low) - m.end(), 45)
        if any(m.end() <= lg.start < end for lg in r.leagues):
            continue
        names = [w for w in re.findall(r"[A-Z\u00c0-\u00de][\w'\u2019-]+", masked_orig[m.end():end])
                 if w.lower().split("'")[0] not in _BENIGN]
        if names:
            r.unplaced.append(("target" if m.group("t") else "source", _quote(norm[m.start():end].strip())))
            taken_to = end
    # a stated number of players in all ("the three", "both")
    t = _TOTAL.search(masked)
    if t:
        n = 2 if (t.group("both") or t.group("pair")) else 3 if t.group("trio") else _count(t.group("w"))
        if n:
            r.stated_total = (norm[t.start():t.end()], n)
    # "like <Name>" the style scan did not take
    if r.similar_to_name is None:
        for m in _LIKE.finditer(masked_orig):
            if _NOT_A_STYLE_LIKE.search(low[max(0, m.start() - 12):m.start()]):
                continue
            n = re.match(rf"{_CAP}(?:\s+(?:{_PARTICLE}\s+)*{_CAP}){{0,3}}", masked_orig[m.end():])
            if n and n.group(0).lower() not in {"a", "an", "the", "our", "we", "i"}:
                r.like_name = n.group(0).rstrip(".'\u2019-")
                break
    # a figure no scanner used: an age, a count of goals, a range
    for m in _LEFTOVER.finditer(masked):
        r.unread.append(_around(norm, m.start(), m.end()))


# ---------------------------------------------------------------- the whole request


def _profile_league(memory: list[str], vocab: Vocab) -> tuple[str, str] | None:
    """(league id, the line) from a club-profile memory line ("Our club plays in LaLiga (ES1)")."""
    for line in memory:
        m = re.match(r"^\s*our\s+club\b.*\bplays\s+in\b.*\(([A-Z]{1,4}\d)\)\s*\.?\s*$", line, re.IGNORECASE)
        if m and m.group(1) in vocab.competitions:
            return m.group(1), line
    return None


def _league_name(lid: str, vocab: Vocab) -> str:
    from backend.agent.memory import LEAGUE_NAMES

    return f"{LEAGUE_NAMES.get(lid) or vocab.league_labels.get(lid, lid)} ({lid})"


def parse_offline(text: str, as_of: date, memory: list[str], vocab: Vocab | None = None) -> tuple[Spec, Usage]:
    """Read `text` into a validated Spec without a model call. Same shape as `llm.parse_request` (a `ParseFn`)."""
    if vocab is None:
        from backend.tools import registry  # lazy: registry imports the data and model layers

        vocab = registry.vocab()
    first, *answers = (text or "").split(CLARIFY_MARKER)
    base = _read(first, vocab)
    extra = [_read(a, vocab, answer=True) for a in answers if a.strip()]
    parsed = _to_parsed(base, extra, memory, vocab)
    spec = validate(llm.check_parsed(llm.to_spec(parsed, text, as_of), memory, vocab), vocab)
    return spec, _usage()


def _to_parsed(base: _Read, extra: list[_Read], memory: list[str], vocab: Vocab) -> llm.ParsedRequest:
    notes: list[str] = [READER_NOTE]
    questions: list[str] = []
    answered = bool(extra)

    # positions: an answer's positions count only where the position was missing or unclear (an ambiguous word,
    # "X or Y", a plural with no number). They settle the unclear part and keep the positions already clear.
    slots = dict(base.slots)
    ambiguous = list(base.ambiguous)
    alternatives = list(base.alternatives)
    plural_unknown = list(base.plural_unknown)
    for a, b in alternatives:  # neither position is taken until the answer picks one
        for p in (a, b):
            if p in slots:
                slots[p] -= 1
                if slots[p] <= 0:
                    del slots[p]
    n_read = sum(slots.values()) + sum(n for _, n, _ in ambiguous) + len(alternatives)
    mismatch = bool(base.stated_total and not plural_unknown and n_read != base.stated_total[1])
    for x in extra:
        unclear_now = bool(ambiguous or alternatives or plural_unknown or not slots or mismatch)
        if x.slots and mismatch:
            # an answer that lists every position replaces the reading; a partial one adds to it. Either way the
            # result must match the stated total, or the reader asks again.
            ans = {p: max(n, 1) for p, n in x.slots.items()}
            if sum(ans.values()) != base.stated_total[1]:
                ans = slots | {p: max(n, slots.get(p, 0)) for p, n in ans.items()}
            slots = ans
            ambiguous, alternatives, plural_unknown = [], [], []
            mismatch = sum(slots.values()) != base.stated_total[1]
        elif x.slots and unclear_now:
            keep = {p: n for p, n in slots.items() if p not in plural_unknown}
            slots = keep | {p: max(n, 1) for p, n in x.slots.items()}
            ambiguous, alternatives, plural_unknown = [], [], []
        elif plural_unknown and (m := _COUNT_ANSWER.match(x.text)):
            n = _count(m.group("n").split()[-1])
            if n and len(plural_unknown) == 1:
                slots[plural_unknown[0]] = n
                plural_unknown = []
    if ambiguous:
        for word, _, q in ambiguous:
            if q not in questions:
                questions.append(q)
        notes.append(f"'{ambiguous[0][0]}' does not settle the position, so the reader asks.")
    for a, b in alternatives:
        questions.append(f"Which position: {a} or {b}?")
    for p in plural_unknown:
        questions.append(f"How many {p} signings: one or two?")
    if mismatch:
        n_read = sum(slots.values()) + sum(n for _, n, _ in ambiguous) + len(alternatives)
        read = ", ".join(f"{p} ({n})" for p, n in slots.items()) or "none"
        questions.append(f"The request speaks of '{_quote(base.stated_total[0])}' players, but I read {n_read} "
                         f"position{'s' if n_read != 1 else ''}: {read}. Which positions should I fill, and how many of "
                         "each?")  # fmt: skip
    if base.context_only and not slots and not ambiguous and not alternatives:
        own = " and ".join(dict.fromkeys(base.context_only))
        questions.append(f"The request names the club's own {own}, which I read as context, not a signing. {POSITION_Q}")

    # money
    with_money = [x for x in [base, *extra] if x.money]  # the latest segment that states a fee wins
    budget, non_euro, unclear = _budget(with_money[-1].money if with_money else [], slots, ambiguous, notes)
    if non_euro:
        questions.append(f"The budget is not in euros, and the system never converts currencies. {BUDGET_Q}")
    elif unclear:
        questions.append(f"I read more than one fee figure and cannot tell which is the budget. {BUDGET_Q}")

    # ages, foot and caps: an answer that states one wins
    age_min, age_max, foot = base.age_min, base.age_max, base.foot
    over_29, non_eu, places = base.max_over_29, base.max_non_eu, base.squad_places_free
    age_conflict, foot_conflict, over_other = base.age_conflict, base.foot_conflict, base.over_other
    for x in extra:
        if x.age_min is not None or x.age_max is not None:
            age_min, age_max, age_conflict = x.age_min, x.age_max, x.age_conflict
        if x.foot:
            foot, foot_conflict = x.foot, x.foot_conflict
        non_eu = x.max_non_eu if x.max_non_eu is not None else non_eu
        places = x.squad_places_free if x.squad_places_free is not None else places
        if x.max_over_29 is not None:
            over_29, over_other = x.max_over_29, False
        elif over_other and (m := _CAP_ANSWER.match(x.text)):  # "yes, one": the count for the over-29 cap
            over_29, over_other = _count(m.group("n").split()[-1]) or 0, False
        elif over_other and _NO_CAP_ANSWER.match(x.text):
            over_other = False
            notes.append("The age cap the request described is dropped, as the answer says.")
    if age_conflict and not answered:
        questions.append("The request gives more than one age limit. Which age range should the signings fall in?")
        age_min = age_max = None
    if foot_conflict:
        notes.append("Both feet are named, so no foot filter is applied.")
        foot = None
    if over_other:
        # no figure in the wording: llm.check_parsed drops a question that carries a number the request does not
        questions.append("The age limit reads as a cap on how many signings may be that old, and the system can cap "
                         "only how many are in their thirties. Should that cap apply, and for how many players?")
    if base.young_cap and not answered:
        questions.append(f"'{base.young_cap}' caps how many signings may be that young, which the system cannot set. "
                         "Should an age range apply to every signing (say it), or should I drop it?")
    if base.young and age_max is None and age_min is None:
        notes.append("'young' alone sets no age bound.")

    # leagues
    prof = _profile_league(memory, vocab)
    target, source, league_qs = _leagues(base, extra, vocab, notes, profile=prof is not None)
    questions += league_qs
    applied: list[str] = []
    stated_target = any(lg.role == "target" for x in [base, *extra] for lg in x.leagues) or any(
        role == "target" for role, _ in base.unplaced)
    if target is None and not stated_target:
        if prof:
            target, line = prof
            applied.append(line)
            notes.append(f"Club league {target} from the club profile, since the request does not name it.")

    # style reference and out-of-scope items
    ref = base.similar_to_name
    for x in extra:
        cand = " ".join(x.text.split())
        if ref and re.fullmatch(rf"{_CAP}(?:\s+(?:{_PARTICLE}\s+)*{_CAP}){{0,4}}", cand) and name_tokens(ref) <= name_tokens(cand):
            ref = cand  # the answer names the player in full
        elif x.similar_to_name:
            ref = x.similar_to_name
    if ref:
        notes.append(f"Style reference '{ref}' as named in the request; the system compares EA FC attribute ratings.")
        if base.style_words:
            notes.append(f"The trait described in words ('{base.style_words[0]}') is measured only through the named "
                         "player's profile.")  # fmt: skip
    reasons: list[str] = []
    if base.out_of_scope:
        reasons.append(f"The request depends on {', '.join(base.out_of_scope)}, which the public data does not hold. {COVERED}")
    # a style described only in words is solved without it: llm.check_parsed adds the "not measured" lines
    if base.unread and not answered and not reasons:
        quoted = ", ".join(f"'{u}'" for u in dict.fromkeys(base.unread))
        questions.append(f"The offline reader could not read {quoted}. It reads position, fee, age, foot, "
                         "leagues, non-EU places, squad places and 'plays like <player>'. Restate it in those terms, "
                         "or say to go on without it.")  # fmt: skip
    if base.like_name and not ref and not answered and not reasons:
        questions.append(f"Should the signing play like {base.like_name}? If so, answer 'plays like {base.like_name}'; "
                         "if not, I will go on without it.")

    # a position that may be a club name or the club's own player ("Name every position") is not counted as a
    # signing until the answer says so
    n_slots = sum(slots.values()) + sum(n for _, n, q in ambiguous if NAME_ALL_Q not in q) + len(alternatives)
    problem_type = "sign_one" if n_slots <= 1 else "squad_fill"
    status = "unsupported" if reasons else ("needs_clarification" if questions else "ok")
    return llm.ParsedRequest(
        problem_type=problem_type,
        slots=[PositionSlot(position=p, count=n) for p, n in slots.items()],
        budget_eur=budget,
        age_min=age_min,
        age_max=age_max,
        foot=foot,
        target_league=target,
        source_leagues=source,
        max_over_29=over_29,
        max_non_eu=non_eu,
        squad_places_free=places,
        similar_to_name=ref,
        assumptions=notes,
        status=status,
        clarification_question=" ".join(questions) or None,
        unsupported_reason=" ".join(reasons) or None,
        applied_from_memory=applied,
    )


def _budget(money: list[_Money], slots: dict[str, int], ambiguous: list, notes: list[str]) -> tuple[int | None, bool, bool]:
    """(budget in euros or None, a non-euro figure was given, the figures do not settle one budget)."""
    if not money:
        return None, False, False
    if any(not m.euro for m in money):
        return None, True, False
    vals = [m for m in money if m.value == m.value]  # NaN: "EUR 4" with no unit
    if len(vals) < len(money):
        return None, False, True
    distinct = {round(m.value) for m in vals}
    pick: _Money | None = None
    if len(distinct) == 1:
        pick = vals[0]
    else:
        cued = [m for m in vals if m.cue or m.each]
        if len({round(m.value) for m in cued}) == 1:
            pick = cued[0]
    if pick is None:
        return None, False, True
    budget = round(pick.value)
    n = sum(slots.values()) + sum(k for _, k, _ in ambiguous)
    if pick.each and n > 1:
        budget = round(pick.value * n)
        notes.append(f"'{pick.text} each' read as a shared budget of EUR {budget:,} for the {n} players.")
    else:
        notes.append(f"Fee budget EUR {budget:,}, read from '{pick.text}'.")
    if not pick.stated_currency:
        notes.append("No currency is given with the fee; it is read in euros.")
    return budget, False, False


_ANY_LEAGUE = re.compile(r"\bany(?:\s+league)?\b|\bno\s+preference\b|\banywhere\b|\bdoes(?:n't|\s+not)\s+matter\b",
                         re.IGNORECASE)
SOURCE_Q = "Which listed league should the candidates be playing in now, or any league?"


def _leagues(base: _Read, extra: list[_Read], vocab: Vocab, notes: list[str], *, profile: bool = False
             ) -> tuple[str | None, list[str], list[str]]:  # fmt: skip
    """(target league, source leagues, questions). An answer's league replaces an unclear one: a league named in
    an answer with no "we play in" / "from" wording goes to the side that was asked about."""
    questions: list[str] = []
    ruled_out = [lg for lg in base.leagues if lg.negated]
    targets = [lg for lg in base.leagues if lg.role == "target" and not lg.negated]
    sources = [lg for lg in base.leagues if lg.role == "source" and not lg.negated]
    unplaced_t = [p for role, p in base.unplaced if role == "target"]
    unplaced_s = [p for role, p in base.unplaced if role == "source"]
    target_ids = {lg.lid for lg in targets}
    target_known = (len(target_ids) == 1 and not target_ids & {AMBIGUOUS, NOT_COVERED} and not unplaced_t
                    and not any(lg.role == "target" for lg in ruled_out)) or (not targets and profile and not unplaced_t)
    source_pending = bool(unplaced_s or any(lg.role == "source" for lg in ruled_out)
                          or any(lg.lid in (AMBIGUOUS, NOT_COVERED) for lg in sources))
    any_source = False
    answered_t = answered_s = False
    for x in extra:
        mine = [lg for lg in x.leagues if not lg.negated]
        default = "source" if source_pending and target_known else "target"
        t = [lg for lg in mine if (lg.role if lg.cued else default) == "target"]
        s = [lg for lg in mine if (lg.role if lg.cued else default) == "source"]
        if t:
            targets, answered_t = t, True
        if s:
            sources, answered_s = s, True
        elif source_pending and not t and _ANY_LEAGUE.search(x.text):
            sources, any_source, answered_s = [], True, True
    if not answered_t:
        for p in unplaced_t:
            questions.append(f"I could not match '{p}' to a league in the data, which covers top divisions only. "
                             f"{LEAGUE_Q}")  # fmt: skip
        for lg in ruled_out:
            if lg.role == "target":
                questions.append(f"The request rules out '{_quote(lg.phrase)}', and the system can only require a "
                                 f"league, never exclude one. {LEAGUE_Q}")  # fmt: skip
    if not answered_s:
        for p in unplaced_s:
            questions.append(f"I could not match '{p}' to a league in the data, which covers top divisions only. "
                             f"{SOURCE_Q}")  # fmt: skip
        for lg in ruled_out:
            if lg.role == "source":
                questions.append(f"The request rules out '{_quote(lg.phrase)}', and the system can only require a "
                                 f"league, never exclude one. {SOURCE_Q}")  # fmt: skip
    if any_source:
        notes.append("Candidates may be playing in any league, as the answer says.")
    target: str | None = None
    ids = {lg.lid for lg in targets}
    if len(ids) > 1 and not ids & {AMBIGUOUS, NOT_COVERED}:
        names = ", ".join(sorted(ids))
        questions.append(f"The request names more than one league as the club's own ({names}). {LEAGUE_Q}")
    elif targets:
        lg = targets[0]
        if lg.lid == AMBIGUOUS:
            why = _AMBIGUOUS_WHY.get(" ".join(lg.phrase.lower().split()), "more than one country")
            questions.append(f"'{_quote(lg.phrase)}' names more than one league in the data ({why}). {LEAGUE_Q}")
        elif lg.lid == NOT_COVERED:
            questions.append(f"'{_quote(lg.phrase)}' is not a league in the data, which covers top divisions only. "
                             f"{LEAGUE_Q}")  # fmt: skip
        else:
            target = lg.lid
            notes.append(f"'{_quote(lg.phrase)}' read as the buying club's own league, {_league_name(target, vocab)}.")
    source: list[str] = []
    for lg in sources:
        if lg.lid == AMBIGUOUS:
            why = _AMBIGUOUS_WHY.get(" ".join(lg.phrase.lower().split()), "more than one country")
            questions.append(f"'{_quote(lg.phrase)}' names more than one league in the data ({why}). Which league should "
                             "the candidates be playing in now?")  # fmt: skip
        elif lg.lid == NOT_COVERED:
            questions.append(f"'{_quote(lg.phrase)}' is not a league in the data, which covers top divisions only. "
                             f"{SOURCE_Q}")  # fmt: skip
        elif lg.lid not in source:
            source.append(lg.lid)
    if source:
        notes.append(f"Candidates must be playing now in {', '.join(source)}.")
    return target, source, questions


# ---------------------------------------------------------------- the figure-only summary


def _eur(v: Any) -> str | None:
    if v is None or isinstance(v, bool):
        return None
    v = int(round(float(v)))
    return f"EUR -{abs(v):,}" if v < 0 else f"EUR {v:,}"


def _pct(p: Any) -> str | None:
    """A probability as a percentage with one decimal, rounded exactly as the grounding check rounds it."""
    if p is None or isinstance(p, bool):
        return None
    return f"{round(float(p) / 0.01, 1):.1f}%"


def _who(p: dict) -> str:
    bits = [b for b in (p.get("club"), p.get("position")) if b]
    if p.get("age_years") is not None:
        bits.append(f"age {int(p['age_years'])}")
    return f"{p.get('name') or 'The pick'}" + (f" ({', '.join(bits)})" if bits else "")


def _pick_sentences(p: dict, payload: dict) -> list[str]:
    out = []
    price, ev = _eur(p.get("price_eur")), _eur(p.get("expected_value_24m_eur"))
    first = _who(p)
    if price:
        first += f" at a price of {price}"
    out.append(first + ".")
    months = payload.get("horizon_months")
    if ev:
        when = f" in {int(months)} months" if months is not None else ""
        out.append(f"Expected value{when}: {ev}.")
    made = _eur(p.get("value_created_eur"))
    if made:
        out.append(f"Expected value minus price: {made}.")
    rng = p.get("value_range_24m_eur_80pct")
    level = payload.get("interval_level_pct")
    if isinstance(rng, list) and len(rng) == 2 and None not in rng and level is not None:
        out.append(f"The {int(level)}% value range runs from {_eur(rng[0])} to {_eur(rng[1])}.")
    beat = _pct(p.get("p_beat_pool"))
    if beat:
        when = f" in {int(months)} months" if months is not None else ""
        out.append(f"Chance his value beats the median at his position{when}: {beat}.")
    fit = _pct(p.get("p_fit"))
    if fit and payload.get("fit_threshold_minutes") is not None:
        out.append(f"Chance of {int(payload['fit_threshold_minutes'])}+ league minutes next season: {fit}.")
    return out


def explain_offline(spec: Spec, payload: dict) -> tuple[str, Usage]:
    """A short plain summary built only from numbers in `payload` (an `ExplainFn`). No model call, no arithmetic:
    every figure is a payload value quoted in its own unit, so `llm.ungrounded_in_shown` passes by construction."""
    picks = [p for p in (payload.get("picks") or []) if isinstance(p, dict)]
    budget = _eur(payload.get("budget_eur"))
    parts: list[str] = []
    if not picks:
        line = "The solver found no signing that meets every rule"
        parts.append(line + (f" within the budget of {budget}." if budget else "."))
        if payload.get("deciding_constraint"):
            parts.append(f"As the solver states it: {payload['deciding_constraint']}")
        return " ".join(parts), _usage()
    if payload.get("problem_type") == "squad_fill" or len(picks) > 1:
        parts.append("The solver fills the positions with these signings" + (f" under a shared budget of {budget}." if budget else "."))
        for p in picks:
            parts += _pick_sentences(p, payload)
    else:
        first, *rest = _pick_sentences(picks[0], payload)
        parts.append("The solver's pick is " + first)
        if budget:
            parts.append(f"The budget is {budget}.")
        parts += rest
    ru = payload.get("runner_up")
    if isinstance(ru, dict) and ru.get("name"):
        rp = _eur(ru.get("price_eur"))
        parts.append(f"Runner-up: {ru['name']}" + (f" at {rp}." if rp else "."))
    sens = payload.get("sensitivity") or {}
    tested, changed = sens.get("weight_settings_tested"), sens.get("settings_where_pick_changes")
    if tested:
        parts.append(f"The pick changes in {int(changed or 0)} of {int(tested)} weight settings tested.")
    return " ".join(parts), _usage()
