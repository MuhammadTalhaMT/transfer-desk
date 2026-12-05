"""Approval queue: the only place a proposal is approved, edited, rejected or sent.

Approval exists here and in the UI routes that call it, never over MCP.

States (`proposals.status`): pending -> approved -> sent, pending -> rejected, pending -> stale.
- `decide(id, "approve")` on an outbox kind (`shortlist_to_club`, and the UI's `send_shortlist`) writes
  `outbox/<id>.md` after recording the decision, and ends `sent`: the outbox file is the send. Any other kind moves to
  `approved`, and `send(id)` writes its outbox file later. Nothing leaves the machine either way.
- `decide(id, "edit", edit={...})` records the edit and keeps the proposal pending. The outbox file is
  written from the payload with the latest edit merged over it (`effective_payload`).
- `decide(id, "reject", reason=..., exclude_player_ids=[...])` records the reason and, for a proposal
  that is not stale, excludes the named players from later problems (`memory.record_rejection`; with
  no names, a single-player proposal excludes that player and a multi-pick proposal excludes none).
- An `approved` proposal that goes stale before it is sent is moved to `stale` when sending is refused.

Idempotent and race safe: the status change and the decision row are one conditional write
(`repo.claim_proposal`), so of two simultaneous calls exactly one wins. Repeating the action a
proposal already has (a double click) returns the existing decision row with `repeated=True` and
writes nothing. A different action on a closed proposal raises `ProposalClosed`. The outbox file is
written after the decision is recorded: a failed write leaves the decision recorded and the proposal `approved`
(the failure is logged and returned as `Decision.outbox_error`), and `send(id)` writes the file. Until the
proposal is `sent`, every write renders this proposal's text and replaces whatever sits at
`outbox/<id>.md` (a file left by an earlier state database whose ids restarted, or one written before an
edit by an approve that then failed); once it is `sent`, the file is the record and is never rewritten.

Stale: a proposal is stale when its `data_version` differs from the current snapshot's, whatever its
status says. A watch's newer answer also marks its older pending proposals `stale` (`replay`).
Approving, editing or sending a stale proposal marks it `stale` and raises `StaleProposal`;
rejecting it is allowed. The current data_version is `meta.current_data_version` when the upstream
trigger has recorded one, else the snapshot the tools read (`registry.data_version()`).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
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
log = logging.getLogger(__name__)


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
    outbox_error: str | None = None  # approved, but the outbox file was not written; `send()` retries it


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
    """Mark every pending proposal whose data_version is not `current` as stale. Returns their ids.

    Each write is conditional on the row still being pending, so a proposal approved or rejected between
    the list and the write keeps its decision and is not returned.
    """
    with _conn(db) as con:
        current = current or current_data_version(db=con)
        ids = []
        for p in repo.list_proposals(con, "pending"):
            if p.data_version != current and repo.mark_proposal_stale(con, p.id):  # still pending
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


def _decision(d: repo.DecisionRow, status: str, outbox: Path | None = None, repeated: bool = False,
              outbox_error: str | None = None) -> Decision:  # fmt: skip
    return Decision(d.id, d.proposal_id, d.action, d.edit, d.reason, d.created_at, status, outbox, repeated, outbox_error)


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
    picks = payload.get("picks") if isinstance(payload.get("picks"), list) else []
    if len(picks) > 1:
        # One line per pick: its own price and P(beat pool), never the squad's total standing in for either.
        lines += ["", "## Picks", ""]
        for k in picks:
            if not isinstance(k, dict):
                continue
            beat = k.get("p_beat_pool")
            parts = [f"Price (proxy) {_eur(k['price_eur'])}" if k.get("price_eur") is not None else None,
                     f"P(beat pool) {beat}" if beat is not None else None]  # fmt: skip
            pos = f" ({k['sub_position']})" if k.get("sub_position") else ""
            lines.append(f"- {k.get('name', 'player ' + str(k.get('player_id')))}{pos}: " + ", ".join(x for x in parts if x))
        if payload.get("total_price_eur") is not None:
            lines.append(f"- Total (proxy): {_eur(payload['total_price_eur'])}")
    if len(picks) > 1 or payload.get("p_beat_pool") is not None:
        lines += ["", "Source: P(beat pool) is the run's beat-pool classifier output (isotonic-calibrated, as of the "
                  "decision date); a price is the as-of market value (player_valuations) times the fitted fee/value "
                  "ratio. Each pick's rows are in the run's solve_spec tool call."]  # fmt: skip
    for key, head in (("reason", "Why"), ("note", "Note")):
        if payload.get(key):
            lines += ["", f"## {head}", "", str(payload[key])]
    lines += ["", "Figures come from the run named above; its tool calls carry the citations.",
              "This file is the send: nothing leaves the machine.", ""]  # fmt: skip
    return "\n".join(lines)


def _write_outbox(con: sqlite3.Connection, p: repo.ProposalRow, outbox_dir: Path | None) -> tuple[Path, bool]:
    """Write outbox/<id>.md for `p`. Returns (path, written).

    A `sent` proposal's file is the record of the send: it is created only if missing (`os.link`, so a
    repeat writes nothing). Before the send, the text is rendered from this proposal and its latest edit
    and replaces any file at that name whose content differs (e.g. a file from an earlier state
    database, or one written before an edit). Either way the text goes to a unique temporary file first,
    so concurrent writers never truncate each other.
    """
    path = _outbox_path(outbox_dir, p.id)
    sent = p.status == "sent"
    if sent and path.exists():
        return path, False
    text = outbox_markdown(p, effective_payload(con, p))
    if not sent and path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return path, False
        except (OSError, UnicodeDecodeError):
            pass  # unreadable: replace it
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{p.id}.md.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        if not sent:
            os.replace(tmp, path)
            return path, True
        try:
            os.link(tmp, path)
            return path, True
        except FileExistsError:
            return path, False
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _mark_sent(con: sqlite3.Connection, proposal_id: int) -> bool:
    """`approved` -> `sent` in one conditional UPDATE, so a `stale` (or other) status set meanwhile is never overwritten."""
    cur = con.execute("update proposals set status = 'sent' where id = ? and status = 'approved'", (proposal_id,))
    con.commit()
    return cur.rowcount == 1


def _finish_send(con: sqlite3.Connection, proposal_id: int, outbox_dir: Path | None) -> tuple[Path | None, str | None]:
    """Write the outbox file of an `approved` proposal and move it to `sent`. Returns (path, error).

    Never raises: a failure to write (OSError, ValueError such as an encoding error, sqlite3.Error) is logged and
    returned, and the proposal stays `approved` for a retry. If the proposal stopped being `approved` meanwhile
    (stale), the file just written is removed, since nothing was sent."""
    p = repo.get_proposal(con, proposal_id)
    try:
        path, _ = _write_outbox(con, p, outbox_dir)
        moved = _mark_sent(con, proposal_id)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        log.error("P-%s approved but its outbox file could not be written: %s", proposal_id, exc)
        return None, f"{type(exc).__name__}: {exc}"
    if not moved and repo.get_proposal(con, proposal_id).status != "sent":
        path.unlink(missing_ok=True)
        return None, None
    return path, None


def _refuse_if_stale(con: sqlite3.Connection, p: repo.ProposalRow, verb: str) -> None:
    current = current_data_version(db=con)
    if is_stale(p, current):
        if p.status in ("pending", "approved"):
            repo.mark_proposal_stale(con, p.id, ("pending", "approved"))  # never over a decision made since the read
        raise StaleProposal(
            f"P-{p.id} was proposed on data {p.data_version} and the current data is {current}, or a newer "
            f"answer replaced it: stale, re-solve. It cannot be {verb}."
        )


def _existing(con: sqlite3.Connection, p: repo.ProposalRow, action: str, outbox_dir: Path | None) -> Decision:
    """The final decision already recorded: the same action is a no-op, a different one is closed."""
    final = next((d for d in repo.list_decisions(con, p.id) if d.action in ("approve", "reject")), None)
    if final is None:  # moved by something other than a decision (marked stale meanwhile)
        _refuse_if_stale(con, repo.get_proposal(con, p.id), f"{action}d")
        raise ProposalClosed(f"P-{p.id} is {repo.get_proposal(con, p.id).status}; it cannot be {action}d now.")
    if final.action != action:
        raise ProposalClosed(f"P-{p.id} was already {final.action}d; it cannot be {action}d now.")
    p = repo.get_proposal(con, p.id)
    err = None
    if action == "approve" and p.kind in OUTBOX_KINDS and p.status == "approved":
        # an approve whose file is not written yet (the winner is mid-write, or its write failed): finish it,
        # unless the data went stale since (then it is marked stale and refused, and no file is written)
        _refuse_if_stale(con, p, "approved")
        _, err = _finish_send(con, p.id, outbox_dir)
        p = repo.get_proposal(con, p.id)
    path = _outbox_path(outbox_dir, p.id)
    return _decision(final, p.status, path if path.exists() and p.status == "sent" else None, repeated=True,
                     outbox_error=err)  # fmt: skip


def decide(
    proposal_id: int,
    action: Action,
    edit: Any = None,
    reason: str | None = None,
    *,
    exclude_player_ids: list[int] | None = None,
    remember: bool = True,
    db: sqlite3.Connection | None = None,
    outbox_dir: Path | None = None,
) -> Decision:
    """Record a human decision on a proposal. See the module docstring for states and idempotency.

    `exclude_player_ids` (reject only): the players the user chose to drop from later problems; see
    `memory.record_rejection` for the default. `remember` False (reject only; the public demo's shared memory)
    records the rejection and its reason but excludes no player.
    """
    if action not in ("approve", "edit", "reject"):
        raise ValueError(f"unknown action {action!r}")
    with _conn(db) as con:
        p = repo.get_proposal(con, proposal_id)
        if p is None:
            raise UnknownProposal(proposal_id)
        if any(d.action in ("approve", "reject") for d in repo.list_decisions(con, proposal_id)):
            return _existing(con, p, action, outbox_dir)

        if action == "reject":
            from backend.agent import memory

            memory.players_to_exclude(p.payload, exclude_player_ids)  # refuse a bad id before anything is written
            stale = is_stale(p, current_data_version(db=con))
            did = repo.claim_proposal(con, p.id, "reject", "rejected", ("pending", "stale"), reason=reason)
            if did is None:
                return _existing(con, p, action, outbox_dir)
            if remember and not stale:  # "stale data" is not a reason to drop a player from later problems
                memory.record_rejection(p.id, reason, player_ids=exclude_player_ids, db=con)
            return _decision(_row(con, p.id, did), "rejected")

        if action == "edit":
            _refuse_if_stale(con, p, "edited")
            edits = [d for d in repo.list_decisions(con, p.id) if d.action == "edit"]
            if edits and edits[-1].edit == edit and edits[-1].reason == reason:
                return _decision(edits[-1], p.status, repeated=True)
            did = repo.insert_decision(con, p.id, "edit", edit=edit, reason=reason)
            return _decision(_row(con, p.id, did), p.status)

        # approve: record the decision first (atomic claim), then write the outbox file, then mark it sent. A failed
        # write leaves the decision recorded and the proposal `approved`; `send()` writes the file later.
        _refuse_if_stale(con, p, "approved")
        if p.kind in OUTBOX_KINDS:
            did = repo.claim_proposal(con, p.id, "approve", "approved", reason=reason)
            if did is None:
                return _existing(con, p, action, outbox_dir)
            row = _row(con, p.id, did)
            path, err = _finish_send(con, p.id, outbox_dir)
            return _decision(row, repo.get_proposal(con, p.id).status, path, outbox_error=err)
        did = repo.claim_proposal(con, p.id, "approve", "approved", reason=reason)
        if did is None:
            return _existing(con, p, action, outbox_dir)
        return _decision(_row(con, p.id, did), "approved")


def send(proposal_id: int, *, db: sqlite3.Connection | None = None, outbox_dir: Path | None = None) -> Path:
    """Write the outbox file of an approved proposal and mark it sent. Idempotent; returns the file path."""
    with _conn(db) as con:
        p = repo.get_proposal(con, proposal_id)
        if p is None:
            raise UnknownProposal(proposal_id)
        if p.status == "sent":
            return _write_outbox(con, p, outbox_dir)[0]
        _refuse_if_stale(con, p, "sent")
        if p.status != "approved":
            raise ProposalClosed(f"P-{p.id} is {p.status}; only an approved proposal can be sent.")
        path, _ = _write_outbox(con, p, outbox_dir)
        if not _mark_sent(con, p.id):
            status = repo.get_proposal(con, p.id).status
            if status != "sent":
                path.unlink(missing_ok=True)  # went stale meanwhile: nothing was sent
                raise ProposalClosed(f"P-{p.id} is {status}; it cannot be sent now.")
        return path


def _row(con: sqlite3.Connection, proposal_id: int, decision_id: int) -> repo.DecisionRow:
    return next(d for d in repo.list_decisions(con, proposal_id) if d.id == decision_id)
