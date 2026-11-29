"""A clean slate for the sentinel owner's training rows, before and after each test."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from healthee.core.db import tenant_transaction
from healthee.core.tenancy import SENTINEL_USER_ID

# Workouts the training tests seed live in January 2020, far from any seed another suite
# writes, so deleting this window removes only what these tests put there.
_WORKOUT_WINDOW = ("2020-01-01", "2020-02-01")


def _wipe() -> None:
    with tenant_transaction(SENTINEL_USER_ID) as cur:
        # Children first: revisions and sessions reference the plan.
        for table in (
            "training_session_revision",
            "training_session",
            "training_plan",
            "owner_goal",
            "calendar_event",
        ):
            # hardcoded table names above, never input
            cur.execute(f"DELETE FROM {table} WHERE user_id = %s", (SENTINEL_USER_ID,))
        cur.execute(
            "DELETE FROM workout WHERE user_id = %s AND start_ts >= %s AND start_ts < %s",
            (SENTINEL_USER_ID, *_WORKOUT_WINDOW),
        )


@pytest.fixture
def clean(db: None, owner_sweep: None) -> Iterator[None]:  # noqa: ARG001
    _wipe()
    yield
    _wipe()
