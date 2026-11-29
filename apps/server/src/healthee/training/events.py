"""The owner's calendar events (a race, a trip). Every statement carries ``AND user_id = %s``."""

from __future__ import annotations

from uuid import UUID

from healthee.core.tenancy import user_today
from healthee.derive._common import Cur
from healthee.training.models import EventRequest

_DEFAULT_LIMIT = 20


def _shape(row: tuple) -> dict:
    eid, name, day, distance_m, location, notes = row
    return {
        "id": int(eid),
        "name": name,
        "day": day.isoformat(),
        "distance_m": float(distance_m) if distance_m is not None else None,
        "location": location,
        "notes": notes,
    }


def add_event(cur: Cur, user_id: UUID, req: EventRequest, tz: str) -> dict:
    """Create the event, or update the one on the same day with the same name in place."""
    cur.execute(
        "INSERT INTO calendar_event (user_id, name, day, distance_m, location, notes) "
        "VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (user_id, day, name) DO UPDATE SET distance_m = EXCLUDED.distance_m, "
        "location = EXCLUDED.location, notes = EXCLUDED.notes "
        "RETURNING id, name, day, distance_m, location, notes",
        (user_id, req.name, req.day, req.distance_m, req.location, req.notes),
    )
    row = cur.fetchone()
    if row is None:  # INSERT ... RETURNING always yields the row it just wrote
        raise RuntimeError("calendar_event upsert returned no row")
    return {"ok": True, "event": _shape(row), "upcoming": events(cur, user_id, tz)}


def events(cur: Cur, user_id: UUID, tz: str, limit: int = _DEFAULT_LIMIT) -> list[dict]:
    """Events from today (the owner's local today) onward, soonest first, at most ``limit``."""
    cur.execute(
        "SELECT id, name, day, distance_m, location, notes FROM calendar_event "
        "WHERE user_id = %s AND day >= %s ORDER BY day, name LIMIT %s",
        (user_id, user_today(tz), limit),
    )
    return [_shape(r) for r in cur.fetchall()]
