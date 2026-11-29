"""A session update keeps the old values, and a status is only ever the owner's word."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from tests.training._helpers import MON, easy_run, plan_of

from healthee.core.db import tenant_transaction
from healthee.core.tenancy import SENTINEL_USER_ID
from healthee.training.models import PlannedBlock, SessionUpdate
from healthee.training.plan import set_plan
from healthee.training.sessions import update_session

pytestmark = pytest.mark.integration


def _revisions(cur) -> list[tuple]:  # noqa: ANN001
    cur.execute(
        "SELECT snapshot, reason FROM training_session_revision WHERE user_id = %s",
        (SENTINEL_USER_ID,),
    )
    return cur.fetchall()


def _status(cur) -> str:  # noqa: ANN001
    cur.execute("SELECT status FROM training_session WHERE user_id = %s", (SENTINEL_USER_ID,))
    return cur.fetchone()[0]


@pytest.mark.usefixtures("clean")
def test_marking_done_sets_status_and_snapshots_the_old_values() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_plan(cur, SENTINEL_USER_ID, plan_of(easy_run(MON)))
        out = update_session(
            cur, SENTINEL_USER_ID, SessionUpdate(day=MON, status="done", reason="felt good")
        )
        revisions = _revisions(cur)
        status = _status(cur)
    assert out["ok"] is True
    assert out["status"] == "done"
    assert out["changed"] == ["status"]
    assert status == "done"
    assert len(revisions) == 1
    snapshot, reason = revisions[0]
    assert reason == "felt good"
    assert snapshot["status"] == "planned"  # the PRE-change value
    assert snapshot["session_type"] == "run"
    assert snapshot["hr_cap_bpm"] == 150
    assert [b["kind"] for b in snapshot["blocks"]] == ["warm_up", "steady"]


@pytest.mark.usefixtures("clean")
def test_a_type_swap_with_no_status_is_modified() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_plan(cur, SENTINEL_USER_ID, plan_of(easy_run(MON)))
        out = update_session(
            cur,
            SENTINEL_USER_ID,
            SessionUpdate(day=MON, session_type="walk", blocks=[PlannedBlock(kind="steady")]),
        )
        status = _status(cur)
    assert out["status"] == "modified"
    assert status == "modified"
    assert set(out["changed"]) == {"session_type", "blocks", "status"}


@pytest.mark.usefixtures("clean")
def test_a_notes_only_edit_leaves_the_status_alone() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_plan(cur, SENTINEL_USER_ID, plan_of(easy_run(MON)))
        out = update_session(cur, SENTINEL_USER_ID, SessionUpdate(day=MON, notes="windy"))
        status = _status(cur)
    assert out["status"] == "planned"
    assert status == "planned"
    assert out["changed"] == ["notes"]


@pytest.mark.usefixtures("clean")
def test_an_unknown_day_is_not_ok_and_writes_no_revision() -> None:
    other = MON.replace(day=20)
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        set_plan(cur, SENTINEL_USER_ID, plan_of(easy_run(MON)))
        out = update_session(cur, SENTINEL_USER_ID, SessionUpdate(day=other, status="done"))
        revisions = _revisions(cur)
    assert out == {"ok": False, "error": f"no planned session on {other} in the active plan"}
    assert revisions == []


@pytest.mark.usefixtures("clean")
def test_no_active_plan_is_not_ok() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        out = update_session(cur, SENTINEL_USER_ID, SessionUpdate(day=MON, status="done"))
    assert out == {"ok": False, "error": "no active training plan"}


def test_an_update_that_changes_nothing_is_refused() -> None:
    with pytest.raises(ValidationError, match="at least one field"):
        SessionUpdate(day=MON, reason="just because")
