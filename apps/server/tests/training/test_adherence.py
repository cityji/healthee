"""The honest tallies: a workout is evidence beside a status, never a status."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.training._helpers import MON, plan_of, seed_workout, session

from healthee.core.db import tenant_transaction
from healthee.core.tenancy import SENTINEL_TZ, SENTINEL_USER_ID
from healthee.training.adherence import adherence, session_evidence
from healthee.training.models import SessionUpdate
from healthee.training.plan import active_plan, set_plan
from healthee.training.sessions import update_session

pytestmark = pytest.mark.integration

# Device sport codes, from read/common.py's table: 1 Outdoor run, 2 Walking, 50 Jump rope.
_RUN, _WALK, _JUMP_ROPE = 1, 2, 50


def _tally(plan, today, workouts=()):  # noqa: ANN001, ANN202
    """Store ``plan`` and ``workouts`` [(day, sport)], read the payload as of ``today``."""
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_plan(cur, SENTINEL_USER_ID, plan)
        for day, sport in workouts:
            seed_workout(cur, SENTINEL_USER_ID, day, sport)
        sessions = active_plan(cur, SENTINEL_USER_ID, SENTINEL_TZ)["sessions"]
        days = [s.day for s in plan.sessions]
        evidence = session_evidence(cur, SENTINEL_USER_ID, SENTINEL_TZ, days)
    return adherence(sessions, evidence, today), evidence


@pytest.mark.usefixtures("clean")
def test_a_past_planned_day_is_still_planned_not_done_or_missed() -> None:
    plan = plan_of(session(MON), session(MON + timedelta(days=1)))
    got, _ = _tally(plan, MON + timedelta(days=5), workouts=[(MON, _RUN)])
    assert got["elapsed"] == 2
    assert got["still_planned"] == 2
    assert got["marked_done"] == 0  # a recorded run did NOT mark the day done
    assert got["with_a_recorded_workout"] == 1
    assert got["of_the_planned_type"] == 1


@pytest.mark.usefixtures("clean")
def test_a_recorded_workout_never_changes_the_stored_status() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_plan(cur, SENTINEL_USER_ID, plan_of(session(MON)))
        seed_workout(cur, SENTINEL_USER_ID, MON, _RUN)
        shown = active_plan(cur, SENTINEL_USER_ID, SENTINEL_TZ)["sessions"][0]
    assert shown["status"] == "planned"
    assert shown["recorded_workout"]["sport_name"] == "Outdoor run"


@pytest.mark.usefixtures("clean")
def test_a_future_session_is_planned_and_in_no_other_tally() -> None:
    plan = plan_of(session(MON), session(MON + timedelta(days=3)))
    got, _ = _tally(plan, MON + timedelta(days=1))
    assert got["planned"] == 2
    assert got["elapsed"] == 1
    assert got["still_planned"] == 1  # only the elapsed one


@pytest.mark.usefixtures("clean")
def test_a_workout_of_another_type_is_recorded_but_not_the_planned_type() -> None:
    got, _ = _tally(plan_of(session(MON, "run")), MON + timedelta(days=1), [(MON, _WALK)])
    assert got["with_a_recorded_workout"] == 1
    assert got["of_the_planned_type"] == 0


@pytest.mark.usefixtures("clean")
def test_a_workout_on_an_unplanned_day_is_counted_as_such() -> None:
    plan = plan_of(session(MON), session(MON + timedelta(days=2)))
    got, evidence = _tally(plan, MON + timedelta(days=5), [(MON + timedelta(days=1), _RUN)])
    assert got["unplanned_workout_days"] == 1
    assert got["with_a_recorded_workout"] == 0
    assert MON + timedelta(days=1) in evidence


@pytest.mark.usefixtures("clean")
def test_an_unmapped_sport_has_no_type_and_is_not_a_mismatch() -> None:
    plan = plan_of(session(MON, "run"))
    got, evidence = _tally(plan, MON + timedelta(days=1), [(MON, _JUMP_ROPE)])
    assert evidence[MON]["sport_name"] == "Jump rope"
    assert evidence[MON]["recorded_type"] is None
    assert got["with_a_recorded_workout"] == 1
    assert got["of_the_planned_type"] == 0


@pytest.mark.usefixtures("clean")
def test_the_owners_status_is_what_the_tally_reports() -> None:
    days = [MON + timedelta(days=n) for n in range(3)]
    plan = plan_of(*(session(d) for d in days))
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_plan(cur, SENTINEL_USER_ID, plan)
        update_session(cur, SENTINEL_USER_ID, SessionUpdate(day=MON, status="done"))
        update_session(
            cur, SENTINEL_USER_ID, SessionUpdate(day=MON + timedelta(days=1), status="skipped")
        )
        sessions = active_plan(cur, SENTINEL_USER_ID, SENTINEL_TZ)["sessions"]
    got = adherence(sessions, {}, MON + timedelta(days=9))
    assert (got["marked_done"], got["marked_skipped"], got["still_planned"]) == (1, 1, 1)
