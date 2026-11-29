"""Change one planned session, keeping what it said before.

Every statement carries ``AND user_id = %s``; RLS is the backstop, not the filter.
"""

from __future__ import annotations

from typing import Any, LiteralString, cast
from uuid import UUID

from psycopg.types.json import Jsonb

from healthee.derive._common import Cur
from healthee.training.models import SessionUpdate

# Request field -> column. The ONLY source of column names in the UPDATE below.
_COLUMNS: dict[str, str] = {
    "status": "status",
    "session_type": "session_type",
    "blocks": "blocks",
    "hr_cap_bpm": "hr_cap_bpm",
    "notes": "notes",
}

# Changing any of these makes the session something other than what was planned.
_SUBSTANTIVE = ("session_type", "blocks", "hr_cap_bpm")


def update_session(cur: Cur, user_id: UUID, req: SessionUpdate) -> dict:
    """Update the owner's session on ``req.day`` in the active plan, snapshotting it first.

    The current row's full field set goes into ``training_session_revision.snapshot``
    BEFORE the UPDATE, so a revision holds the pre-change values, and only the fields the
    request names are written.

    Status rule: when the request gives a ``status``, that is the status. When it changes
    ``session_type``, ``blocks`` or ``hr_cap_bpm`` and gives no status, the status becomes
    ``modified``: a swapped session is not a completed one. When it changes only ``notes``
    the status is untouched: editing a note is not a claim about the session.
    """
    cur.execute(
        "SELECT id FROM training_plan WHERE user_id = %s AND status = 'active'", (user_id,)
    )
    plan = cur.fetchone()
    if plan is None:
        return {"ok": False, "error": "no active training plan"}
    cur.execute(
        "SELECT id, day, session_type, blocks, hr_cap_bpm, notes, status "
        "FROM training_session WHERE user_id = %s AND plan_id = %s AND day = %s",
        (user_id, plan[0], req.day),
    )
    row = cur.fetchone()
    if row is None:
        return {"ok": False, "error": f"no planned session on {req.day} in the active plan"}
    session_id, status = row[0], row[6]
    revision_id = _snapshot(cur, user_id, row, req.reason)
    changes = _changes(req)
    sets = ", ".join(f"{_COLUMNS[f]} = %s" for f in changes)
    # Column names come from the hardcoded _COLUMNS constant, never from input.
    query = cast(
        LiteralString,
        f"UPDATE training_session SET {sets}, updated_at = now() "
        "WHERE user_id = %s AND id = %s",
    )
    cur.execute(query, (*changes.values(), user_id, session_id))
    return {
        "ok": True,
        "day": req.day.isoformat(),
        "status": cast(str, changes.get("status", status)),
        "changed": list(changes),
        "revision_id": revision_id,
    }


def _snapshot(cur: Cur, user_id: UUID, row: tuple, reason: str | None) -> int:
    """Record the session's current full field set; returns the revision id."""
    session_id, day, stype, blocks, hr_cap, notes, status = row
    snapshot = {
        "day": day.isoformat(),
        "session_type": stype,
        "blocks": blocks,
        "hr_cap_bpm": hr_cap,
        "notes": notes,
        "status": status,
    }
    cur.execute(
        "INSERT INTO training_session_revision (session_id, user_id, snapshot, reason) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (session_id, user_id, Jsonb(snapshot), reason),
    )
    revision = cur.fetchone()
    if revision is None:  # INSERT ... RETURNING always yields the row it just wrote
        raise RuntimeError("training_session_revision insert returned no id")
    return int(revision[0])


def _changes(req: SessionUpdate) -> dict[str, Any]:
    """The fields the request names, with the resolved status, as DB-ready values."""
    out: dict[str, Any] = {}
    for field in _COLUMNS:
        value = getattr(req, field)
        if value is None:
            continue
        if field == "blocks":
            value = Jsonb([b.model_dump(mode="json") for b in value])
        out[field] = value
    if "status" not in out and any(f in out for f in _SUBSTANTIVE):
        out["status"] = "modified"
    return out
