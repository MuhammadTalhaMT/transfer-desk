"""Checks a parsed Spec against what the data can answer. Deterministic: the LLM never decides validity.

`validate` only ever moves status toward more caution (ok -> needs_clarification). It never turns an
`unsupported` Spec into a clarification, because the unsupported reason is the more useful answer.

`club_id` is not checked here: `validate` runs after memory has filled it from the club profile, so it cannot
tell a parser's value from memory's. The parse boundary drops a parser-set club_id (`llm.check_parsed`, and the
orchestrator before memory is applied); the orchestrator asks which club when the squad rule is on without one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

import duckdb

from backend.agent.spec import Spec
from backend.config import settings

AGE_FLOOR, AGE_CEIL = 15, 45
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


def validate(spec: Spec, vocab: Vocab) -> Spec:
    """Return a copy of `spec`, downgraded to needs_clarification with questions appended when a check fails."""
    existing = spec.clarification_question or ""
    issues = [q for q in _issues(spec, vocab) if q not in existing]  # idempotent on re-validation
    if not issues or spec.status == "unsupported":
        return spec.model_copy(deep=True)
    question = " ".join(([existing] if existing else []) + issues)
    return spec.model_copy(deep=True, update={"status": "needs_clarification", "clarification_question": question})
