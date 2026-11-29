"""Store and read the owner's training plan.

Every statement here carries ``AND user_id = %s`` (or names ``user_id`` in its INSERT
column list) even where ``plan_id`` alone would be unique: RLS is the backstop, not the
filter. The functions take a cursor and never open a connection; the caller wraps them in
``tenant_transaction``.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from psycopg.types.json import Jsonb

from healthee.core.tenancy import user_today
from healthee.derive._common import Cur
from healthee.training.adherence import adherence, session_evidence
from healthee.training.models import PlannedSession, TrainingPlanRequest

# One sentence, shipped in the payload so a model reading it cannot miss the rule.
ADHERENCE_NOTE = (
    "A session's status is only what the owner said; a recorded workout is shown beside it "
    "and never written into it. A past day still 'planned' means the owner has not said: it "
    "is counted as still_planned, never as missed. Sessions after today are counted only in "
    "`planned`, so tomorrow is never a shortfall."
)

def _no_plan() -> dict:
    """The payload when the owner has no active plan.

    Built fresh each call rather than copied from a module constant: `dict(...)` would
    share the one `sessions` list with every caller, and a payload a caller can mutate
    into another caller's answer is the kind of silent wrongness this repo exists to
    prevent. "No plan" is also a STATED absence here, not an empty plan — `plan` is null
    and `adherence` is null, so nothing reads as nought-out-of-nought adherence.
    """
    return {
        "plan": None,
        "sessions": [],
        "adherence": None,
        "note": "no active training plan",
    }


def set_plan(cur: Cur, user_id: UUID, req: TrainingPlanRequest) -> dict:
    """Make ``req`` the owner's one active plan, archiving whatever was active.

    Archiving, never deleting, is the point: a plan is a record of what was intended, and
    a replaced plan is still true about the week it covered. The old plan and its sessions
    stay readable; only its ``status`` and ``archived_at`` change.
    """
    cur.execute(
        "UPDATE training_plan SET status = 'archived', archived_at = now() "
        "WHERE user_id = %s AND status = 'active' RETURNING id",
        (user_id,),
    )
    archived = [int(r[0]) for r in cur.fetchall()]
    cur.execute(
        "INSERT INTO training_plan (user_id, goal, target_date) VALUES (%s, %s, %s) "
        "RETURNING id",
        (user_id, req.goal, req.target_date),
    )
    row = cur.fetchone()
    if row is None:  # INSERT ... RETURNING always yields the row it just wrote
        raise RuntimeError("training_plan insert returned no id")
    plan_id = int(row[0])
    _insert_sessions(cur, user_id, plan_id, req.sessions)
    return {
        "ok": True,
        "plan_id": plan_id,
        "archived_plan_ids": archived,
        "sessions": len(req.sessions),
    }


def _insert_sessions(
    cur: Cur, user_id: UUID, plan_id: int, sessions: list[PlannedSession]
) -> None:
    """One ``executemany`` round trip for every session of the plan."""
    if not sessions:
        return
    cur.executemany(
        "INSERT INTO training_session "
        "(plan_id, user_id, day, session_type, blocks, hr_cap_bpm, notes) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [
            (
                plan_id,
                user_id,
                s.day,
                s.type,
                Jsonb([b.model_dump(mode="json") for b in s.blocks]),
                s.hr_cap_bpm,
                s.notes,
            )
            for s in sessions
        ],
    )


def _sessions_with_evidence(
    cur: Cur, user_id: UUID, plan_id: int, tz: str
) -> tuple[list[dict], dict[date, dict]]:
    """The plan's sessions (day order) with revision counts and recorded workouts."""
    cur.execute(
        "SELECT id, day, session_type, status, blocks, hr_cap_bpm, notes "
        "FROM training_session WHERE user_id = %s AND plan_id = %s ORDER BY day",
        (user_id, plan_id),
    )
    rows = cur.fetchall()
    ids = [r[0] for r in rows]
    revisions: dict[int, int] = {}
    if ids:
        cur.execute(
            "SELECT session_id, count(*) FROM training_session_revision "
            "WHERE user_id = %s AND session_id = ANY(%s) GROUP BY session_id",
            (user_id, ids),
        )
        revisions = {int(sid): int(n) for sid, n in cur.fetchall()}
    evidence = session_evidence(cur, user_id, tz, [r[1] for r in rows])
    sessions = [
        {
            "day": day.isoformat(),
            "type": stype,
            "status": sstatus,
            "blocks": blocks or [],
            "hr_cap_bpm": hr_cap,
            "notes": notes,
            "revisions": revisions.get(int(sid), 0),
            "recorded_workout": evidence.get(day),
        }
        for sid, day, stype, sstatus, blocks, hr_cap, notes in rows
    ]
    return sessions, evidence


def active_plan(cur: Cur, user_id: UUID, tz: str) -> dict:
    """The active plan, its sessions, per-session revision counts and the honest tally.

    Three queries (plan, sessions, revision counts) plus one workout read inside
    :func:`session_evidence`; nothing runs per session.
    """
    cur.execute(
        "SELECT id, goal, target_date, status, created_at FROM training_plan "
        "WHERE user_id = %s AND status = 'active'",
        (user_id,),
    )
    plan = cur.fetchone()
    if plan is None:
        return _no_plan()
    plan_id, goal, target_date, status, created_at = plan
    sessions, evidence = _sessions_with_evidence(cur, user_id, plan_id, tz)
    return {
        "plan": {
            "id": int(plan_id),
            "goal": goal,
            "target_date": target_date.isoformat() if target_date else None,
            "status": status,
            "created_at": created_at.isoformat(),
        },
        "sessions": sessions,
        "adherence": adherence(sessions, evidence, user_today(tz)),
        "note": ADHERENCE_NOTE,
    }
