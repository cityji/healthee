"""The six write tools: a training plan, its sessions, goals, events and the journal.

These are the ONLY tools on this server that write. Each writes the owner's own stated
plan, goal, event or log and nothing interpretive, so nothing here needs a citation; but
nothing here may report back a completion or an adherence verdict the owner did not state
either (a session is `done` because the owner said so, never because a workout was seen).

Every tool resolves its owner from the bearer token through the shared door
(`as_owner_payload`) and never from an argument. SQL lives in `healthee.training` and in
the logs router; this module validates, opens the tenant transaction, and calls the
service.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from healthee.api.routers import logs as logs_router
from healthee.core.db import tenant_transaction
from healthee.core.supabase_auth import RequestUser
from healthee.mcp.tools_common import as_owner_payload, validated
from healthee.read.logs import LogRequest
from healthee.training import events, goals, plan
from healthee.training import sessions as session_service
from healthee.training.models import (
    EventRequest,
    GoalRequest,
    GoalStatus,
    PlannedBlock,
    PlannedSession,
    SessionStatus,
    SessionType,
    SessionUpdate,
    TrainingPlanRequest,
)

LogKind = Literal["note", "rpe", "alcohol", "supplement", "symptom", "nap"]


def _set_plan(user: RequestUser, req: TrainingPlanRequest) -> dict:
    with tenant_transaction(user.id) as cur:
        return plan.set_plan(cur, user.id, req)


def _get_plan(user: RequestUser) -> dict:
    with tenant_transaction(user.id) as cur:
        return plan.active_plan(cur, user.id, user.timezone)


def _update_session(user: RequestUser, req: SessionUpdate) -> dict:
    with tenant_transaction(user.id) as cur:
        return session_service.update_session(cur, user.id, req)


def _set_goal(user: RequestUser, req: GoalRequest) -> dict:
    with tenant_transaction(user.id) as cur:
        return goals.set_goal(cur, user.id, req)


def _add_event(user: RequestUser, req: EventRequest) -> dict:
    with tenant_transaction(user.id) as cur:
        return events.add_event(cur, user.id, req, user.timezone)


def _instant_ms(at: str | None, timezone: str) -> int | None:
    """`at` as epoch milliseconds, a naive value read in the owner's own timezone."""
    if at is None:
        return None
    try:
        moment = datetime.fromisoformat(at)
    except ValueError as exc:
        raise ToolError(
            f"`at` {at!r} is not an ISO-8601 instant (e.g. 2026-03-01T07:30:00 or "
            "2026-03-01T07:30:00+05:30)"
        ) from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(timezone))
    return int(moment.timestamp() * 1000)


def _log_request(user: RequestUser, kind: LogKind, fields: dict[str, Any]) -> LogRequest:
    """The `LogRequest` the app would have sent: a nap is a duration, the rest instants."""
    at = _instant_ms(fields["at"], user.timezone)
    if kind == "nap":
        if fields["value"] is None:
            raise ToolError("a nap log needs `value`: the nap's length in minutes")
        return validated(
            LogRequest,
            type=kind,
            minutes=round(fields["value"]),
            kind=fields["name"],
            at=at,
            notes=fields["notes"],
        )
    return validated(
        LogRequest,
        type=kind,
        amount=fields["value"],
        unit=fields["unit"],
        name=fields["name"],
        at=at,
        notes=fields["notes"],
    )


def _log_add(user: RequestUser, kind: LogKind, fields: dict[str, Any]) -> dict:
    return logs_router.post_log(user, _log_request(user, kind, fields))


def register(server: MCPServer) -> None:
    """Attach the plan, session, goal and event write tools to `server`."""

    @server.tool()
    async def training_plan_set(
        ctx: Context,
        goal: str,
        sessions: list[PlannedSession],
        target_date: str | None = None,
    ) -> dict[str, Any]:
        """Create or replace the owner's active training plan.

        Replacing ARCHIVES the previous plan and never deletes it. Each session is one day
        (YYYY-MM-DD, one session per day) with its planned blocks, an optional heart-rate
        cap and notes; `rest` is a real session type. This records the owner's own plan.
        """
        req = validated(
            TrainingPlanRequest, goal=goal, target_date=target_date, sessions=sessions
        )
        return await as_owner_payload(ctx, lambda user: _set_plan(user, req))

    @server.tool()
    async def training_plan_get(ctx: Context) -> dict[str, Any]:
        """The active training plan with each session and an honest adherence tally.

        A session's `status` is only what the owner recorded. `recorded_workout` is the
        strap's own session on that local day: evidence that something was done, not proof
        the planned session was. A day that has passed while still `planned` is reported as
        such, never as "missed".
        """
        return await as_owner_payload(ctx, _get_plan)

    @server.tool()
    async def training_session_update(
        ctx: Context,
        day: str,
        status: SessionStatus | None = None,
        session_type: SessionType | None = None,
        blocks: list[PlannedBlock] | None = None,
        hr_cap_bpm: int | None = None,
        notes: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Change one planned session of the active plan, found by its date (YYYY-MM-DD).

        The pre-change version is kept in history. A swap (`session_type`, `blocks` or
        `hr_cap_bpm`) with no explicit `status` becomes `modified`; a notes-only edit
        changes no status. The parameter is `session_type` rather than `type` only because
        a top-level `type` parameter would shadow the builtin.
        """
        req = validated(
            SessionUpdate,
            day=day,
            status=status,
            session_type=session_type,
            blocks=blocks,
            hr_cap_bpm=hr_cap_bpm,
            notes=notes,
            reason=reason,
        )
        return await as_owner_payload(ctx, lambda user: _update_session(user, req))

    register_goals_events_logs(server)


def register_goals_events_logs(server: MCPServer) -> None:
    """Attach the goal, event and journal write tools to `server`."""

    @server.tool()
    async def goal_set(
        ctx: Context,
        name: str,
        target_value: float | None = None,
        unit: str | None = None,
        target_date: str | None = None,
        status: GoalStatus = "active",
    ) -> dict[str, Any]:
        """Create or update a goal, matched by `name`.

        A goal with no `target_value` is remembered and shown, never scored.
        """
        req = validated(
            GoalRequest,
            name=name,
            target_value=target_value,
            unit=unit,
            target_date=target_date,
            status=status,
        )
        return await as_owner_payload(ctx, lambda user: _set_goal(user, req))

    @server.tool()
    async def event_add(
        ctx: Context,
        name: str,
        day: str,
        distance_m: float | None = None,
        location: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Add a dated event such as a race (`day` is YYYY-MM-DD).

        `distance_m` is metres (21097 for a half marathon), the same unit
        `workout.distance_m` uses. Adding the same name on the same day updates it.
        """
        req = validated(
            EventRequest,
            name=name,
            day=day,
            distance_m=distance_m,
            location=location,
            notes=notes,
        )
        return await as_owner_payload(ctx, lambda user: _add_event(user, req))

    @server.tool()
    async def log_add(
        ctx: Context,
        kind: LogKind,
        value: float | None = None,
        unit: str | None = None,
        name: str | None = None,
        at: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Add one entry to the owner's journal, the store `recent_logs` reads.

        It goes through the same handler as the app's `POST /api/log`. `at` is an ISO-8601
        instant; with no offset it is read in the OWNER's timezone ("03:00" is 3am where
        the owner is, not UTC), and omitted means now. An unparseable `at` is refused, not
        replaced by now. `nap` is a duration: `value` is minutes and `name` is its label.
        Every other kind is an instant: `value` is the amount, with `unit` and `name`.
        `rpe` carries whatever scale `unit` names (Borg 6-20, session-RPE 0-10). A logged
        nap is the owner's note that they napped, not the strap's detected nap, which the
        sleep page owns. A rule outcome comes back as `{"ok": false, "error": ...}`.
        """
        fields = {"value": value, "unit": unit, "name": name, "at": at, "notes": notes}
        return await as_owner_payload(ctx, lambda user: _log_add(user, kind, fields))
