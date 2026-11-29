"""Builders shared by the training suites. Not a `test_*.py` file, so never collected."""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from healthee.core.tenancy import SENTINEL_TZ
from healthee.training.models import PlannedBlock, PlannedSession, SessionType, TrainingPlanRequest

MON = date(2020, 1, 6)  # a Monday; every seeded day sits in January 2020


def session(day: date, type_: SessionType = "run", **kw) -> PlannedSession:  # noqa: ANN003
    return PlannedSession(day=day, type=type_, **kw)


def plan_of(*sessions: PlannedSession, goal: str = "first 10k") -> TrainingPlanRequest:
    return TrainingPlanRequest(goal=goal, sessions=list(sessions))


def easy_run(day: date) -> PlannedSession:
    blocks = [PlannedBlock(kind="warm_up", minutes=5), PlannedBlock(kind="steady", minutes=30)]
    return session(day, "run", blocks=blocks, hr_cap_bpm=150)


def seed_workout(cur, user_id, day: date, sport: int, minutes: int = 40) -> None:  # noqa: ANN001
    """A workout starting at 07:00 LOCAL on ``day``."""
    start = datetime.combine(day, time(7), tzinfo=ZoneInfo(SENTINEL_TZ))
    cur.execute(
        "INSERT INTO workout (user_id, start_ts, sport, duration_s, avg_hr, max_hr) "
        "VALUES (%s, %s, %s, %s, 140, 165)",
        (user_id, start, sport, minutes * 60),
    )
