"""Poisoned-snapshot views shared by the leak tests in tests/data and tests/models."""

from __future__ import annotations

# table: (start column, end column, replacement) for rows that started before as_of and end on or after it.
# A null end counts as open (its days and games were counted to the scrape date). Only the start was knowable:
# an injury still open on as_of gets a far later end and +1000 days, +100 games, so a reader that skips the
# clip at as_of sees the change.
POISON_OPEN = {
    "injuries": (
        "from_date",
        "end_date",
        "end_date + 400 as end_date, days_missed + 1000 as days_missed, games_missed + 100 as games_missed",
    ),
}


def poisoned_view_sql(t: str, d: str, poison: dict, poison_open: dict, mode: str = "rewrite") -> str:
    """The view over `snap.<t>` that rewrites (or, `mode="delete"`, drops) rows dated on or after `d`, and
    rewrites rows still open on `d` (`poison_open`)."""
    if t not in poison:
        return f"create view {t} as select * from snap.{t}"
    col, repl = poison[t]
    parts = []
    if t in poison_open:
        start, end, open_repl = poison_open[t]
        assert start == col
        is_open = f"coalesce({end} >= date '{d}', true)"  # a null end is still open
        parts.append(f"select * from snap.{t} where {col} < date '{d}' and not {is_open}")
        parts.append(f"select * replace ({open_repl}) from snap.{t} where {col} < date '{d}' and {is_open}")
    else:
        parts.append(f"select * from snap.{t} where {col} < date '{d}'")
    if mode != "delete":
        parts.append(f"select * replace ({repl}) from snap.{t} where {col} >= date '{d}'")
    return f"create view {t} as " + " union all ".join(parts)
