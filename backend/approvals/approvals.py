"""Approval queue: the only place a proposal is approved, edited, rejected or sent.

Approval exists here and in the UI routes that call it, never over MCP.

States (`proposals.status`): pending -> approved -> sent, pending -> rejected, pending -> stale.
- `decide(id, "approve")` on an outbox kind (`shortlist_to_club`, and the UI's `send_shortlist`) writes
  `outbox/<id>.md` and moves straight to `sent`: the outbox file is the send. Any other kind moves to
  `approved`, and `send(id)` writes its outbox file later. Nothing leaves the machine either way.
- `decide(id, "edit", edit={...})` records the edit and keeps the proposal pending. The outbox file is
  written from the payload with the latest edit merged over it (`effective_payload`).
- `decide(id, "reject", reason=...)` records the reason and, for a proposal that is not stale, remembers
  its players as exclusions (`memory.record_rejection`).

Idempotent: repeating the action a proposal already has returns the existing decision row (with
`repeated=True`) and writes nothing. A different action on a closed proposal raises `ProposalClosed`.

Stale: a proposal is stale when its `data_version` differs from the current snapshot's, whatever its
status says. Approving, editing or sending a stale proposal marks it `stale` and raises `StaleProposal`;
rejecting it is allowed. The current data_version is `meta.current_data_version` when the upstream
trigger has recorded one, else the snapshot the tools read (`registry.data_version()`).
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Literal

from backend.config import settings
from backend.store import repo
from backend.store.db import connect

Action = Literal["approve", "edit", "reject"]
OUTBOX_KINDS = frozenset({"shortlist_to_club", "send_shortlist"})
CURRENT_DATA_VERSION = "current_data_version"


class StaleProposal(RuntimeError):
    """The proposal was made on an older data_version; it must be re-solved, not sent."""


class ProposalClosed(RuntimeError):
    """The proposal already has a different final decision."""


class UnknownProposal(KeyError):
    pass


@dataclass(frozen=True)
class Decision:
    id: int
    proposal_id: int
    action: str
    edit: Any
    reason: str | None
    created_at: str
    status: str  # the proposal's status after this call
    outbox_path: Path | None = None
    repeated: bool = False  # True when this call changed nothing


@contextmanager
def _conn(db: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
    if db is not None:
        yield db
        return
    con = connect()
    try:
        yield con
    finally:
        con.close()


def current_data_version(*, db: sqlite3.Connection | None = None) -> str:
    with _conn(db) as con:
        v = repo.get_meta(con, CURRENT_DATA_VERSION)
    if v:
        return v
    from backend.tools import registry  # late import: registry pulls in the model stack

    return registry.data_version()


def is_stale(p: repo.ProposalRow, current: str) -> bool:
    return p.status == "stale" or p.data_version != current


def mark_stale(current: str | None = None, *, db: sqlite3.Connection | None = None) -> list[int]:
    """Mark every pending proposal whose data_version is not `current` as stale. Returns their ids."""
    with _conn(db) as con:
        current = current or current_data_version(db=con)
        ids = []
        for p in repo.list_proposals(con, "pending"):
            if p.data_version != current:
                repo.set_proposal_status(con, p.id, "stale")
                ids.append(p.id)
        return sorted(ids)


def effective_payload(con: sqlite3.Connection, p: repo.ProposalRow) -> dict:
    """The payload with the latest edit merged over it (an edit that is not a dict is kept under `edit`)."""
    payload = dict(p.payload) if isinstance(p.payload, dict) else {"value": p.payload}
    edits = [d for d in repo.list_decisions(con, p.id) if d.action == "edit"]
    if edits:
        e = edits[-1].edit
        payload |= e if isinstance(e, dict) else {"edit": e}
    return payload


def _decision(d: repo.DecisionRow, status: str, outbox: Path | None = None, repeated: bool = False) -> Decision:
    return Decision(d.id, d.proposal_id, d.action, d.edit, d.reason, d.created_at, status, outbox, repeated)


def _outbox_path(outbox_dir: Path | None, proposal_id: int) -> Path:
    return Path(outbox_dir or settings.outbox_dir) / f"{proposal_id}.md"


def _eur(v: Any) -> str:
    try:
        return f"EUR {float(v):,.0f}"
    except (TypeError, ValueError):
        return str(v)


def outbox_markdown(p: repo.ProposalRow, payload: dict) -> str:
    title = payload.get("title") or p.kind.replace("_", " ").capitalize()
    lines = [f"# {title}", "", f"Proposal P-{p.id} ({p.kind}), approved in the control panel.", ""]
    facts = [
        ("Player", payload.get("player_name")),
        ("Replaces", payload.get("previous_pick")),
        ("Price (proxy)", _eur(payload["price_eur"]) if payload.get("price_eur") is not None else None),
        ("P(beat pool)", payload.get("p_beat_pool")),
        ("Decision date", payload.get("as_of")),
        ("From run", f"R-{p.run_id}" if p.run_id else None),
        ("Data version", p.data_version),
    ]
    lines += [f"- {k}: {v}" for k, v in facts if v not in (None, "")]
    for key, head in (("reason", "Why"), ("note", "Note")):
        if payload.get(key):
            lines += ["", f"## {head}", "", str(payload[key])]
    lines += ["", "Figures come from the run named above; its tool calls carry the citations.",
              "This file is the send: nothing leaves the machine.", ""]  # fmt: skip
    return "\n".join(lines)


def _write_outbox(con: sqlite3.Connection, p: repo.ProposalRow, outbox_dir: Path | None) -> Path:
    """Write outbox/<id>.md once. An existing file is kept, so a repeated send writes nothing."""
    path = _outbox_path(outbox_dir, p.id)
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    tmp.write_text(outbox_markdown(p, effective_payload(con, p)))
    os.replace(tmp, path)
    return path


def _refuse_if_stale(con: sqlite3.Connection, p: repo.ProposalRow, verb: str) -> None:
    current = current_data_version(db=con)
    if is_stale(p, current):
        if p.status == "pending":
            repo.set_proposal_status(con, p.id, "stale")
        raise StaleProposal(
            f"P-{p.id} was proposed on data {p.data_version} and the current data is {current}: "
            f"stale, re-solve. It cannot be {verb}."
        )


def decide(
    proposal_id: int,
    action: Action,
    edit: Any = None,
    reason: str | None = None,
    *,
    db: sqlite3.Connection | None = None,
    outbox_dir: Path | None = None,
) -> Decision:
    """Record a human decision on a proposal. See the module docstring for states and idempotency."""
    if action not in ("approve", "edit", "reject"):
        raise ValueError(f"unknown action {action!r}")
    with _conn(db) as con:
        p = repo.get_proposal(con, proposal_id)
        if p is None:
            raise UnknownProposal(proposal_id)
        prior = repo.list_decisions(con, proposal_id)
        final = next((d for d in prior if d.action in ("approve", "reject")), None)

        if final is not None:
            if final.action == action:
                path = _outbox_path(outbox_dir, p.id)
                return _decision(final, p.status, path if path.exists() else None, repeated=True)
            raise ProposalClosed(f"P-{p.id} was already {final.action}d; it cannot be {action}d now.")

        if action == "reject":
            stale = is_stale(p, current_data_version(db=con))
            did = repo.insert_decision(con, p.id, "reject", reason=reason)
            repo.set_proposal_status(con, p.id, "rejected")
            if not stale:  # "stale data" is not a reason to drop the player from later problems
                from backend.agent import memory

                memory.record_rejection(p.id, reason, db=con)
            return _decision(_row(con, p.id, did), "rejected")

        if action == "edit":
            _refuse_if_stale(con, p, "edited")
            edits = [d for d in prior if d.action == "edit"]
            if edits and edits[-1].edit == edit and edits[-1].reason == reason:
                return _decision(edits[-1], p.status, repeated=True)
            did = repo.insert_decision(con, p.id, "edit", edit=edit, reason=reason)
            return _decision(_row(con, p.id, did), p.status)

        # approve
        _refuse_if_stale(con, p, "approved")
        did = repo.insert_decision(con, p.id, "approve", reason=reason)
        if p.kind in OUTBOX_KINDS:
            path = _write_outbox(con, p, outbox_dir)
            repo.set_proposal_status(con, p.id, "sent")
            return _decision(_row(con, p.id, did), "sent", path)
        repo.set_proposal_status(con, p.id, "approved")
        return _decision(_row(con, p.id, did), "approved")


def send(proposal_id: int, *, db: sqlite3.Connection | None = None, outbox_dir: Path | None = None) -> Path:
    """Write the outbox file of an approved proposal and mark it sent. Idempotent; returns the file path."""
    with _conn(db) as con:
        p = repo.get_proposal(con, proposal_id)
        if p is None:
            raise UnknownProposal(proposal_id)
        if p.status == "sent":
            return _write_outbox(con, p, outbox_dir)
        if p.status != "approved":
            _refuse_if_stale(con, p, "sent")
            raise ProposalClosed(f"P-{p.id} is {p.status}; only an approved proposal can be sent.")
        _refuse_if_stale(con, p, "sent")
        path = _write_outbox(con, p, outbox_dir)
        repo.set_proposal_status(con, p.id, "sent")
        return path


def _row(con: sqlite3.Connection, proposal_id: int, decision_id: int) -> repo.DecisionRow:
    return next(d for d in repo.list_decisions(con, proposal_id) if d.id == decision_id)
