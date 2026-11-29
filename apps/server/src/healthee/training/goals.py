"""The owner's named goals. Every statement carries ``AND user_id = %s``."""

from __future__ import annotations

from uuid import UUID

from healthee.derive._common import Cur
from healthee.training.models import GoalRequest


def _shape(row: tuple) -> dict:
    gid, name, target_value, unit, target_date, status, updated_at = row
    return {
        "id": int(gid),
        "name": name,
        "target_value": float(target_value) if target_value is not None else None,
        "unit": unit,
        "target_date": target_date.isoformat() if target_date else None,
        "status": status,
        "updated_at": updated_at.isoformat(),
    }


def set_goal(cur: Cur, user_id: UUID, req: GoalRequest) -> dict:
    """Create the goal, or update the one of the same name in place.

    A goal with no ``target_value`` is remembered and shown, never scored: scoring is
    ``challenge_outcome``'s job, and inventing a number here would invent an attribution.
    Returns the whole set after the write so the caller needs no second tool.
    """
    cur.execute(
        "INSERT INTO owner_goal (user_id, name, target_value, unit, target_date, status) "
        "VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (user_id, name) DO UPDATE SET target_value = EXCLUDED.target_value, "
        "unit = EXCLUDED.unit, target_date = EXCLUDED.target_date, "
        "status = EXCLUDED.status, updated_at = now() "
        "RETURNING id, name, target_value, unit, target_date, status, updated_at",
        (user_id, req.name, req.target_value, req.unit, req.target_date, req.status),
    )
    row = cur.fetchone()
    if row is None:  # INSERT ... RETURNING always yields the row it just wrote
        raise RuntimeError("owner_goal upsert returned no row")
    return {"ok": True, "goal": _shape(row), "goals": goals(cur, user_id)}


def goals(cur: Cur, user_id: UUID) -> list[dict]:
    """Every goal, active first, then by target date (undated last), then name."""
    cur.execute(
        "SELECT id, name, target_value, unit, target_date, status, updated_at "
        "FROM owner_goal WHERE user_id = %s "
        "ORDER BY (status <> 'active'), target_date NULLS LAST, name",
        (user_id,),
    )
    return [_shape(r) for r in cur.fetchall()]
