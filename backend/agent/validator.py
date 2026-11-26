"""Checks a parsed Spec against what the data can answer. Deterministic: the LLM never decides validity.

`validate` only ever moves status toward more caution (ok -> needs_clarification). It never turns an
`unsupported` Spec into a clarification, because the unsupported reason is the more useful answer.

Style reference (`similar_to_name`, `similar_to`): `validate` resolves the name to one Transfermarkt player
known before as_of (`resolve_reference`) and checks that he has an EA FC row dated before as_of. No EA row, or
an ambiguous EA match, makes the Spec `unsupported` (style is measured on EA attributes only), which wins over
any clarification. A name that matches nobody is `unsupported` too (a player outside the data has no EA row),
offering the minutes proxy. So is a reference with an EA row but no usable style vector (no position group, or
more than half his group's attributes missing): every candidate would fail the filter. A name that matches
several players always asks which one is meant: the list
(up to 5, the highest-valued match always included) is ordered by the Spec's position group and as-of market
value, and nothing is dropped from it. The answer picks one by full name, or by the birth date shown when two
share a name. A resolved reference's `similar_to_name` becomes his full name, so every screen names the player
actually used. A goalkeeper reference with any outfield slot (or the reverse) is `unsupported`: the two are
rated on different attributes. A Spec built in code with `similar_to` and no name is accepted as given and gets
his name filled in. These checks read the
database (`con`, else the active snapshot through `backend.tools.registry`); a Spec without a style reference
never does.

`club_id` is not checked here: `validate` runs after memory has filled it from the club profile, so it cannot
tell a parser's value from memory's. The parse boundary drops a parser-set club_id (`llm.check_parsed`, and the
orchestrator before memory is applied); the orchestrator asks which club when the squad rule is on without one.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

import duckdb
import pandas as pd

from backend.agent.spec import Spec
from backend.config import settings
from backend.data.ea import MATCHED, ea_as_of, name_tokens
from backend.models.style import (
    GOALKEEPER,
    MIN_PRESENT_SHARE,
    POSITION_GROUPS,
    STYLE_THRESHOLD,
    group_columns,
)

AGE_FLOOR, AGE_CEIL = 15, 45
ADAPTATION_PROXY = (
    "P(900+ league minutes next season), estimated from the history of players who moved into the "
    "target league, alongside expected value created against price"
)
ACTIVE_DAYS = 365  # Reference.active: valued in the 365 days before as_of; shown, never used to choose a match
MAX_LISTED = 5
MAX_SQUAD_PLACES = 25  # LaLiga first-team numbers 1 to 25; Premier League 25-man list


@dataclass(frozen=True)
class Vocab:
    competitions: set[str]
    data_start: date
    data_end: date
    league_labels: dict[str, str] = field(default_factory=dict)  # id -> "ES1 (Spain, laliga)"


@lru_cache(maxsize=1)
def load_vocab() -> Vocab:
    """Domestic league ids from the pinned snapshot; data_end is the last market-value date in it."""
    raw = settings.raw_dir
    con = duckdb.connect(":memory:")
    try:
        rows = con.execute(
            "select competition_id, country_name, name from read_csv_auto(?) "
            "where type = 'domestic_league' order by competition_id",
            [str(raw / "competitions.csv.gz")],
        ).fetchall()
        (data_end,) = con.execute(
            "select max(date)::date from read_csv_auto(?)", [str(raw / "player_valuations.csv.gz")]
        ).fetchone()
    finally:
        con.close()
    labels = {cid: f"{cid} ({country}, {name})" for cid, country, name in rows}
    return Vocab(
        competitions=set(labels),
        data_start=date.fromisoformat(settings.data_start),
        data_end=data_end,
        league_labels=labels,
    )


def _issues(spec: Spec, vocab: Vocab) -> list[str]:
    c = spec.constraints
    out: list[str] = []

    supported = f"{vocab.data_start.isoformat()} to {vocab.data_end.isoformat()}"
    if spec.as_of < vocab.data_start:
        out.append(
            f"Decisions can be dated {supported}, the span of the data snapshot. "
            f"{spec.as_of.isoformat()} is before it. Which date in that range should I use?"
        )
    elif spec.as_of > vocab.data_end:
        out.append(
            f"Decisions can be dated {supported}, the span of the data snapshot; there are no market values after "
            f"{vocab.data_end.isoformat()}. Should I decide as of {vocab.data_end.isoformat()} instead of {spec.as_of.isoformat()}?"
        )

    if c.budget_eur <= 0:
        out.append("What is the transfer budget in euros (fees only)?")

    ids = ", ".join(sorted(vocab.competitions))
    if c.target_league is not None and c.target_league not in vocab.competitions:
        out.append(f"League id {c.target_league!r} is not in the data. Which of these leagues: {ids}?")
    unknown_src = [s for s in c.source_leagues if s not in vocab.competitions]
    if unknown_src:
        named = ", ".join(repr(s) for s in unknown_src)
        out.append(f"Current-league id(s) {named} are not in the data. Which of these leagues: {ids}?")
    if c.target_league is None:
        # fit and adaptation are estimated into the club's own league, so an ok Spec must carry it
        out.append("Which league does your club play in?")

    total = sum(s.count for s in c.slots)
    if not c.slots:
        out.append("Which position should I fill (e.g. Left-Back, Centre-Back, Centre-Forward)?")
    elif spec.problem_type == "sign_one" and total != 1:
        out.append(
            f"A single signing was requested but {total} players were described. "
            "Is this one signing, or a squad fill across several positions with a shared budget?"
        )
    elif spec.problem_type == "squad_fill" and total < 2:
        out.append("A squad fill needs at least two players. Is this a single signing instead?")

    for name, value in (("minimum age", c.age_min), ("maximum age", c.age_max)):
        if value is not None and not AGE_FLOOR <= value <= AGE_CEIL:
            out.append(f"A {name} of {value} is outside the playing range {AGE_FLOOR} to {AGE_CEIL}. What did you mean?")
    if c.age_min is not None and c.age_max is not None and c.age_min > c.age_max:
        out.append(f"The age range {c.age_min} to {c.age_max} is empty. Which bounds did you mean?")

    if c.max_over_29 is not None and c.max_over_29 < 0:
        out.append("The limit on players over 29 cannot be negative. What limit did you mean?")
    if c.max_non_eu is not None and c.max_non_eu < 0:
        out.append("The number of non-EU places cannot be negative. How many non-EU places are free?")
    if c.squad_places_free is not None and c.squad_places_free > MAX_SQUAD_PLACES:
        out.append(f"{c.squad_places_free} free squad places is more than a whole {MAX_SQUAD_PLACES}-player squad list. "
                   "How many registration places are free for these signings?")  # fmt: skip
    if c.min_prev_minutes < 0:
        out.append("The minimum previous-season minutes cannot be negative. What threshold did you mean?")
    return out


def validate(spec: Spec, vocab: Vocab, con: duckdb.DuckDBPyConnection | None = None) -> Spec:
    """Return a copy of `spec`, downgraded to needs_clarification with questions appended when a check fails,
    or to unsupported when its style reference has no EA FC row (module docstring). Idempotent."""
    existing = spec.clarification_question or ""
    issues = [q for q in _issues(spec, vocab) if q not in existing]  # idempotent on re-validation
    if issues and spec.status != "unsupported":
        question = " ".join(([existing] if existing else []) + issues)
        spec = spec.model_copy(deep=True, update={"status": "needs_clarification", "clarification_question": question})
    else:
        spec = spec.model_copy(deep=True)
    c = spec.constraints
    if spec.status == "unsupported" or (c.similar_to is None and not (c.similar_to_name or "").strip()):
        return spec
    if con is not None:
        return _style(spec, con)
    from backend.tools import registry  # lazy: registry imports this module

    cur = registry.duck()
    try:
        return _style(spec, cur)
    finally:
        cur.close()


# ---------------------------------------------------------------- name folding

# Letters NFKD does not split into a base letter and an accent, folded by hand. Mirrors backend/data/ea.py
# _FOLD (which name_tokens applies) plus the capitals, so the SQL pre-filter and the Python token check agree
# (review I1: "Ødegaard", "Kadıoğlu", "Błaszczykowski"). tests/agent/test_agentfix.py pins the two tables.
NAME_FOLDS: dict[str, str] = {
    "ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ß": "ss", "ẞ": "ss", "ł": "l", "Ł": "l",
    "đ": "d", "Đ": "d", "ð": "d", "Ð": "d", "þ": "th", "Þ": "th", "ı": "i",
}  # fmt: skip
_NAME_FOLD_TABLE = str.maketrans(NAME_FOLDS)


def fold_name(name: str | None) -> str:
    """A name for comparison: the hand folds above, lower case, accents stripped (NFKD, combining marks dropped).
    "Martin Ødegaard" -> "martin odegaard", "Ferdi Kadıoğlu" -> "ferdi kadioglu". None gives ""."""
    if not isinstance(name, str):
        return ""
    s = unicodedata.normalize("NFKD", name.translate(_NAME_FOLD_TABLE).lower().translate(_NAME_FOLD_TABLE))
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def fold_sql(expr: str) -> str:
    """The DuckDB expression that folds `expr` as `fold_name` does: the same hand folds as chained replace()
    calls, then lower() and strip_accents(). Built from NAME_FOLDS so the two cannot drift apart. A chain of
    replace() rather than a macro: the pre-filter runs on whatever cursor the caller passes, and a macro would
    have to be created on each one."""
    out = f"coalesce({expr}, '')"
    for a, b in NAME_FOLDS.items():
        out = f"replace({out}, '{a}', '{b}')"
    return f"strip_accents(lower({out}))"


# ---------------------------------------------------------------- style reference


@dataclass(frozen=True)
class Reference:
    player_id: int
    name: str
    date_of_birth: date | None
    sub_position: str | None
    active: bool  # valued in the ACTIVE_DAYS before as_of
    market_value_eur: int | None = None  # latest valuation before as_of


_REFERENCE_SQL = """
with known as (
    select player_id, max(date) as last_valued, arg_max(market_value_in_eur, date) as market_value
    from player_valuations where date < $as_of group by player_id
    union all
    select player_id, null as last_valued, null as market_value from appearances where date < $as_of group by player_id
)
select p.player_id, p.name, p.first_name, p.last_name, p.date_of_birth, p.sub_position,
       max(k.last_valued) as last_valued, max(k.market_value) as market_value
from players p join known k using (player_id)
where {like}
group by all
"""


def resolve_reference(con: duckdb.DuckDBPyConnection, name: str, as_of: date,
                      positions: set[str] | frozenset[str] = frozenset()) -> list[Reference]:  # fmt: skip
    """Every Transfermarkt player known before as_of (a valuation or an appearance dated before it) whose name
    tokens (`ea.name_tokens`: lower case, accents folded, 3+ letters, particles dropped, over name, first and
    last name) include every token of `name`. Nothing is dropped: the order only ranks them, those whose
    position group (`style.POSITION_GROUPS`) matches one of `positions` (the Spec's slots) first, then highest
    as-of market value, then player_id. The caller resolves only a single match; several are asked about."""
    q = name_tokens(name)
    if not q:
        return []
    key = max(q, key=len)  # already folded: name_tokens folds as fold_name does
    like = " or ".join(f"{fold_sql(f'p.{c}')} like $pat" for c in ("name", "first_name", "last_name"))
    df = con.execute(_REFERENCE_SQL.format(like=like), {"as_of": as_of, "pat": f"%{key}%"}).df()
    if df.empty:
        return []
    toks = [name_tokens(a, b, c) for a, b, c in zip(df["name"], df["first_name"], df["last_name"])]
    df = df[[q <= t for t in toks]].copy()
    lv = pd.to_datetime(df["last_valued"])
    groups = {POSITION_GROUPS.get(p) for p in positions} - {None}
    df = df.assign(
        active=lv.notna() & (lv >= pd.Timestamp(as_of - timedelta(days=ACTIVE_DAYS))),
        _other=~df["sub_position"].map(POSITION_GROUPS).isin(groups),
        _v=-pd.to_numeric(df["market_value"], errors="coerce").fillna(-1),
    ).sort_values(["_other", "_v", "player_id"])
    return [
        Reference(int(r.player_id), str(r.name), pd.Timestamp(r.date_of_birth).date() if pd.notna(r.date_of_birth) else None,
                  r.sub_position if isinstance(r.sub_position, str) else None, bool(r.active),
                  int(r.market_value) if pd.notna(r.market_value) else None)
        for r in df.itertuples(index=False)
    ]  # fmt: skip


def shortlist(found: list[Reference], n: int = MAX_LISTED) -> list[Reference]:
    """The first `n` of `found` in its order, with the highest-valued match always among them."""
    top = list(found[:n])
    valued = [r for r in found if r.market_value_eur is not None]
    best = max(valued, key=lambda r: r.market_value_eur) if valued else None
    if best is not None and best not in top:
        top = top[: n - 1] + [best]
    return top


_ISO_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def _by_birth_date(found: list[Reference], text: str) -> Reference | None:
    """The one match whose birth date (as listed in the question, YYYY-MM-DD) appears in the request text: how
    the user picks between players with the same name. None when no date, or more than one match, fits."""
    dates = set(_ISO_DATE.findall(text or ""))
    hits = [r for r in found if r.date_of_birth is not None and r.date_of_birth.isoformat() in dates]
    return hits[0] if len(hits) == 1 else None


def _describe(r: Reference) -> str:
    born = f"born {r.date_of_birth.isoformat()}" if r.date_of_birth else "birth date unknown"
    return f"{r.name} ({born}, {r.sub_position or 'position unknown'})"


def _ask(spec: Spec, question: str) -> Spec:
    existing = spec.clarification_question or ""
    if question in existing:
        return spec
    q = " ".join(x for x in (existing, question) if x)
    return spec.model_copy(deep=True, update={"status": "needs_clarification", "clarification_question": q})


def style_assumption(name: str, sub_position: str | None, update: date) -> str:
    pos = f", {sub_position}" if sub_position else ""
    return (f"Style reference: {name}{pos}, EA FC ratings from the edition dated {update.isoformat()}. Candidates are "
            f"kept when their EA attribute profile has cosine similarity {STYLE_THRESHOLD} or more to his, measured "
            f"within position group; he is not a candidate himself. Similarity describes a profile: it was not shown "
            f"to predict playing time (reports/style.md).")  # fmt: skip


def _style(spec: Spec, con: duckdb.DuckDBPyConnection) -> Spec:
    c = spec.constraints
    asked = (c.similar_to_name or "").strip()
    if c.similar_to is None:
        found = resolve_reference(con, asked, spec.as_of, {s.position for s in c.slots})
        if not found:
            return spec.model_copy(deep=True, update={"status": "unsupported", "unsupported_reason": (
                f"I could not find a player called {asked} with a market value or an appearance in the data before "
                f"{spec.as_of.isoformat()}, so there are no EA FC ratings to compare with. I can rank candidates by "
                f"{ADAPTATION_PROXY} instead.")})  # fmt: skip
        ref = found[0] if len(found) == 1 else _by_birth_date(found, spec.source_text)
        if ref is None:
            shown = shortlist(found)
            listed = "; ".join(_describe(r) for r in shown)
            more = f" and {len(found) - len(shown)} more" if len(found) > len(shown) else ""
            return _ask(spec, f"{asked!r} matches several players: {listed}{more}. Which one should the signing play "
                              "like? Answer with his full name, or with the birth date shown when two share a name.")  # fmt: skip
    else:
        row = con.execute("select player_id, name, date_of_birth, sub_position from players where player_id = ?",
                          [int(c.similar_to)]).fetchone()  # fmt: skip
        if row is None:
            return spec.model_copy(deep=True, update={"status": "unsupported", "unsupported_reason": (
                f"The style reference (player id {c.similar_to}) is not in the data, so there is no profile to compare "
                f"with. I can rank candidates by {ADAPTATION_PROXY} instead.")})  # fmt: skip
        ref = Reference(int(row[0]), str(row[1]), row[2], row[3], True)
    cons = c.model_copy(update={"similar_to": ref.player_id, "similar_to_name": ref.name})  # the player used, in full
    ea = ea_as_of(con, [ref.player_id], spec.as_of).iloc[0]
    if ea["ea_match"] != MATCHED:
        why = "the EA match for him is ambiguous" if ea["ea_match"] == "ambiguous" else "no EA FC row matches him"
        reason = (f"Style is measured on EA FC attribute ratings, and there are none for {ref.name} dated before "
                  f"{spec.as_of.isoformat()} ({why}). The public data has no event-level style statistics to fall "
                  f"back on. I can rank candidates by {ADAPTATION_PROXY} instead.")  # fmt: skip
        return spec.model_copy(deep=True, update={"constraints": cons, "status": "unsupported", "unsupported_reason": reason})
    if not _has_style_vector(ea, ref.sub_position):
        reason = (f"Style is measured on EA FC attribute ratings, and {ref.name}'s cannot be compared: "
                  f"{_no_vector_why(ea, ref.sub_position)}. I can rank candidates by {ADAPTATION_PROXY} instead.")  # fmt: skip
        return spec.model_copy(deep=True, update={"constraints": cons, "status": "unsupported", "unsupported_reason": reason})
    ref_gk = ref.sub_position == GOALKEEPER
    if ref.sub_position and any((s.position == GOALKEEPER) != ref_gk for s in c.slots):
        kind, other = ("a goalkeeper", "outfield") if ref_gk else ("an outfield player", "goalkeeper")
        reason = (f"{ref.name} is {kind}, and the request includes {other} positions. Goalkeepers and outfield "
                  f"players are rated on different EA FC attributes, so their styles cannot be compared. I can rank "
                  f"candidates by {ADAPTATION_PROXY} instead.")  # fmt: skip
        return spec.model_copy(deep=True, update={"constraints": cons, "status": "unsupported", "unsupported_reason": reason})
    note = style_assumption(ref.name, ref.sub_position, pd.Timestamp(ea["ea_update_date"]).date())
    assumptions = [a for a in spec.assumptions if not a.startswith("Style reference: ")] + [note]
    return spec.model_copy(deep=True, update={"constraints": cons, "assumptions": assumptions})


def _present_share(ea: pd.Series, sub_position: str | None) -> float | None:
    group = POSITION_GROUPS.get(sub_position) if isinstance(sub_position, str) else None
    if group is None:
        return None
    cols = group_columns(group)
    vals = pd.to_numeric(pd.Series([ea.get(c) for c in cols]), errors="coerce")
    return float(vals.notna().sum()) / len(cols)


def _has_style_vector(ea: pd.Series, sub_position: str | None) -> bool:
    """True when `backend.models.style.style_vectors` gives this EA row a vector: a position group from his
    sub_position and at least MIN_PRESENT_SHARE of the group's attributes present (the model's own rule, read
    from its constants). Checked here without the 13 s population frame (measured on 2022-07-01), which only
    scales a vector and cannot turn one into NaN."""
    share = _present_share(ea, sub_position)
    return share is not None and share >= MIN_PRESENT_SHARE


def _no_vector_why(ea: pd.Series, sub_position: str | None) -> str:
    share = _present_share(ea, sub_position)
    if share is None:
        return "the data records no position for him, so there is no position group to compare within"
    return f"only {share:.0%} of the attributes his position group is rated on are present in his EA FC row"
