"""Plan versus strap: the evidence beside each session and the honest tally.

## The honesty rule

A session's ``status`` is ONLY what the owner said (``planned``, ``done``, ``skipped``,
``modified``). A recorded strap workout is NEVER written into it. The two are reported
side by side, because they answer different questions: the owner's status is a claim
about intent and outcome, the strap is a measurement that something moved the wrist at
that hour. Neither is the other. This app does not know whether a day with no workout was
skipped (the strap may have been charging) or whether a day with one was the planned
session (a commute walk is a Walking workout).

So a past day still ``planned`` is reported as ``still_planned``, never as "missed": the
owner has not said, and we do not know. A session whose day is after ``today`` is counted
in ``planned`` and in NO other tally, so tomorrow is never a failure. A workout whose sport
has no entry in :data:`_RECORDED_TYPE` has ``recorded_type: None``, meaning "recorded, but
not comparable to a plan type": that is not a mismatch and is never counted as one.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from healthee.derive._common import Cur, _day_bounds_utc
from healthee.read.common import sport_name

# Display name (from the public ``sport_name``) -> the plan's session type. Mapped through
# the NAME, never by copying device sport codes: the codes are defined once, in
# ``read/common.py``, and a second copy would be a second definition.
_RECORDED_TYPE: dict[str, str] = {
    "Outdoor run": "run",
    "Treadmill": "run",
    "Walking": "walk",
    "Hiking": "walk",
    "Strength": "strength",
    "HIIT": "strength",
    "Core training": "strength",
    "Yoga": "mobility",
    "Stretching": "mobility",
}


def session_evidence(cur: Cur, user_id: UUID, tz: str, days: list[date]) -> dict[date, dict]:
    """The longest strap workout per LOCAL day across the span of ``days``, one read.

    The span is the earliest to the latest planned day, so a day inside it with a workout
    but no planned session IS returned: the result's keys are every workout day in the span,
    a superset of ``days``, and :func:`adherence` diffs them against the planned days to
    find ``unplanned_workout_days``. A workout outside the span is not seen. Days are
    bucketed by ``AT TIME ZONE`` the owner's tz, the same convention the derive layer uses.
    """
    if not days:
        return {}
    start = _day_bounds_utc(min(days), tz)[0]
    end = _day_bounds_utc(max(days), tz)[1]
    cur.execute(
        "SELECT (start_ts AT TIME ZONE %s)::date AS local_day, start_ts, sport, duration_s, "
        "avg_hr, max_hr FROM workout "
        "WHERE user_id = %s AND start_ts >= %s AND start_ts < %s "
        "ORDER BY local_day, duration_s DESC, start_ts",
        (tz, user_id, start, end),
    )
    out: dict[date, dict] = {}
    for day, start_ts, sport, dur_s, avg_hr, max_hr in cur.fetchall():
        if day in out:  # rows arrive longest-first per day
            continue
        name = sport_name(sport)
        out[day] = {
            "start_iso": start_ts.isoformat(),
            "sport_name": name,
            "duration_min": round(dur_s / 60) if dur_s else None,
            "avg_hr": int(avg_hr) if avg_hr is not None else None,
            "max_hr": int(max_hr) if max_hr is not None else None,
            "recorded_type": _RECORDED_TYPE.get(name),
        }
    return out


def adherence(sessions: list[dict], evidence: dict[date, dict], today: date) -> dict:
    """Tally the plan against ``today`` without ever turning a workout into a status.

    ``sessions`` are the payload dicts (``day`` iso, ``type``, ``status``). Only sessions
    with ``day <= today`` feed any tally but ``planned``.
    """
    days = [date.fromisoformat(s["day"]) for s in sessions]
    elapsed = [(s, d) for s, d in zip(sessions, days, strict=True) if d <= today]
    statuses = [s["status"] for s, _ in elapsed]
    recorded = [(s, evidence[d]) for s, d in elapsed if d in evidence]
    planned_days = set(days)
    return {
        "window": {
            "from": min(days).isoformat() if days else None,
            "to": max(days).isoformat() if days else None,
        },
        "planned": len(sessions),
        "elapsed": len(elapsed),
        "marked_done": statuses.count("done"),
        "marked_skipped": statuses.count("skipped"),
        "marked_modified": statuses.count("modified"),
        "still_planned": statuses.count("planned"),
        "with_a_recorded_workout": len(recorded),
        "of_the_planned_type": sum(1 for s, ev in recorded if ev["recorded_type"] == s["type"]),
        "unplanned_workout_days": sum(1 for d in evidence if d not in planned_days and d <= today),
    }
