"""Goals upsert by name; events upsert by (day, name) and read from today onward."""

from __future__ import annotations

from datetime import timedelta

import pytest

from healthee.core.db import tenant_transaction
from healthee.core.tenancy import SENTINEL_TZ, SENTINEL_USER_ID, user_today
from healthee.training.events import add_event, events
from healthee.training.goals import goals, set_goal
from healthee.training.models import EventRequest, GoalRequest

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("clean")
def test_a_goal_upsert_by_name_updates_in_place() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        first = set_goal(
            cur, SENTINEL_USER_ID, GoalRequest(name="10k", target_value=60.0, unit="min")
        )
        second = set_goal(
            cur, SENTINEL_USER_ID, GoalRequest(name="10k", target_value=55.0, status="achieved")
        )
        everything = goals(cur, SENTINEL_USER_ID)
    assert second["goal"]["id"] == first["goal"]["id"]
    assert len(everything) == 1
    assert everything[0]["target_value"] == 55.0
    assert everything[0]["status"] == "achieved"
    assert second["goals"] == everything


@pytest.mark.usefixtures("clean")
def test_a_goal_without_a_target_value_round_trips() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        out = set_goal(cur, SENTINEL_USER_ID, GoalRequest(name="sleep better"))
    assert out["goal"]["target_value"] is None
    assert out["goal"]["unit"] is None
    assert out["goal"]["target_date"] is None


@pytest.mark.usefixtures("clean")
def test_goals_list_active_first() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_goal(cur, SENTINEL_USER_ID, GoalRequest(name="a", status="abandoned"))
        set_goal(cur, SENTINEL_USER_ID, GoalRequest(name="b"))
        got = goals(cur, SENTINEL_USER_ID)
    assert [g["name"] for g in got] == ["b", "a"]


@pytest.mark.usefixtures("clean")
def test_an_event_upsert_on_day_and_name_updates_in_place() -> None:
    day = user_today(SENTINEL_TZ) + timedelta(days=30)
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        first = add_event(
            cur, SENTINEL_USER_ID, EventRequest(name="race", day=day, distance_m=10000), SENTINEL_TZ
        )
        second = add_event(
            cur, SENTINEL_USER_ID, EventRequest(name="race", day=day, location="park"), SENTINEL_TZ
        )
    assert second["event"]["id"] == first["event"]["id"]
    assert second["event"]["location"] == "park"
    assert second["event"]["distance_m"] is None  # the upsert replaces what it names
    assert len(second["upcoming"]) == 1


@pytest.mark.usefixtures("clean")
def test_events_are_today_onward_soonest_first_and_limited() -> None:
    today = user_today(SENTINEL_TZ)
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        for name, offset in (("late", 9), ("past", -1), ("today", 0), ("soon", 3)):
            add_event(
                cur,
                SENTINEL_USER_ID,
                EventRequest(name=name, day=today + timedelta(days=offset)),
                SENTINEL_TZ,
            )
        got = events(cur, SENTINEL_USER_ID, SENTINEL_TZ)
        limited = events(cur, SENTINEL_USER_ID, SENTINEL_TZ, limit=2)
    assert [e["name"] for e in got] == ["today", "soon", "late"]
    assert [e["name"] for e in limited] == ["today", "soon"]
