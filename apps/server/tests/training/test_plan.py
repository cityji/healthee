"""A plan is stored whole, a replaced plan is archived and never deleted."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError
from tests.training._helpers import MON, easy_run, plan_of, session

from healthee.core.db import tenant_transaction
from healthee.core.tenancy import SENTINEL_TZ, SENTINEL_USER_ID
from healthee.training.plan import active_plan, set_plan

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("clean")
def test_a_plan_is_stored_and_read_back_with_its_blocks() -> None:
    req = plan_of(
        easy_run(MON),
        session(MON + timedelta(days=2), "strength", notes="legs"),
        session(MON + timedelta(days=4), "rest"),
    )
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        out = set_plan(cur, SENTINEL_USER_ID, req)
        got = active_plan(cur, SENTINEL_USER_ID, SENTINEL_TZ)
    assert out["ok"] is True
    assert out["sessions"] == 3
    assert out["archived_plan_ids"] == []
    assert got["plan"]["id"] == out["plan_id"]
    assert got["plan"]["goal"] == "first 10k"
    assert [s["day"] for s in got["sessions"]] == sorted(s["day"] for s in got["sessions"])
    first = got["sessions"][0]
    assert first["type"] == "run"
    assert first["status"] == "planned"
    assert first["hr_cap_bpm"] == 150
    assert [(b["kind"], b["minutes"]) for b in first["blocks"]] == [
        ("warm_up", 5.0),
        ("steady", 30.0),
    ]
    assert first["revisions"] == 0
    assert got["adherence"]["planned"] == 3


@pytest.mark.usefixtures("clean")
def test_a_second_plan_archives_the_first_and_keeps_its_sessions() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        first = set_plan(cur, SENTINEL_USER_ID, plan_of(easy_run(MON), goal="old"))
        second = set_plan(cur, SENTINEL_USER_ID, plan_of(easy_run(MON), goal="new"))
        cur.execute(
            "SELECT id, status, archived_at FROM training_plan WHERE user_id = %s ORDER BY id",
            (SENTINEL_USER_ID,),
        )
        plans = cur.fetchall()
        cur.execute(
            "SELECT count(*) FROM training_session WHERE user_id = %s AND plan_id = %s",
            (SENTINEL_USER_ID, first["plan_id"]),
        )
        counted = cur.fetchone()
        assert counted is not None
        old_sessions = counted[0]
        got = active_plan(cur, SENTINEL_USER_ID, SENTINEL_TZ)
    assert second["archived_plan_ids"] == [first["plan_id"]]
    assert [(p[0], p[1]) for p in plans] == [
        (first["plan_id"], "archived"),
        (second["plan_id"], "active"),
    ]
    assert plans[0][2] is not None
    assert plans[1][2] is None
    assert old_sessions == 1
    assert got["plan"]["goal"] == "new"


@pytest.mark.usefixtures("clean")
def test_no_active_plan_says_so() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        got = active_plan(cur, SENTINEL_USER_ID, SENTINEL_TZ)
    assert got["plan"] is None
    assert got["adherence"] is None
    assert got["note"] == "no active training plan"


def test_two_sessions_on_one_day_are_refused() -> None:
    with pytest.raises(ValidationError, match="2020-01-06"):
        plan_of(session(MON), session(MON, "walk"))
