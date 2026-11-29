"""Change one planned session, keeping what it said before.

Every statement carries ``AND user_id = %s``; RLS is the backstop, not the filter.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from healthee.derive._common import Cur
from healthee.training.models import SessionUpdate

# Request field -> column, in the order the UPDATE below binds them. The statement is
# STATIC: every column is written as `COALESCE(%s, column)`, so a field the request did
# not name passes NULL and keeps what was there.
#
# It was an f-string assembling only the named columns, which is the shape this repo's
# own guard refuses: `tests/db/test_tenant_read_scoping.py` walks every string literal,
# and in an f-string the fragment before the first interpolation is a literal of its own
# — `"UPDATE training_session SET "`, a tenant-table statement carrying no `user_id`.
# The guard was right to fail it. The real fix is not a louder comment, it is SQL with
# nothing interpolated into it: one literal, holding the table and its owner predicate
# together where the guard (and a reader) can see both.
#
# COALESCE matches `SessionUpdate`'s documented semantics exactly — None means "not
# given", never "clear this" — so nothing is lost by making the statement static.
_COLUMNS: tuple[str, ...] = ("status", "session_type", "blocks", "hr_cap_bpm", "notes")

# Each placeholder carries its column's type. A bare `%s` inside COALESCE arrives with an
# unknown OID and leaves Postgres to infer it from the other branch; the cast says it
# outright, so a NULL for "not given" cannot become an ambiguous-type error at runtime.
_UPDATE_SQL = (
    "UPDATE training_session SET status = COALESCE(%s::text, status), "
    "session_type = COALESCE(%s::text, session_type), "
    "blocks = COALESCE(%s::jsonb, blocks), "
    "hr_cap_bpm = COALESCE(%s::integer, hr_cap_bpm), "
    "notes = COALESCE(%s::text, notes), "
    "updated_at = now() WHERE user_id = %s AND id = %s"
)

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
    cur.execute("SELECT id FROM training_plan WHERE user_id = %s AND status = 'active'", (user_id,))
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
    cur.execute(
        _UPDATE_SQL,
        (*(changes.get(field) for field in _COLUMNS), user_id, session_id),
    )
    return {
        "ok": True,
        "day": req.day.isoformat(),
        "status": str(changes.get("status") or status),
        "changed": [field for field in _COLUMNS if field in changes],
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
