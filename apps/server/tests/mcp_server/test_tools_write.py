"""The six write tools over real MCP, against the seeded owners."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from mcp import Client
from tests.contracts.seed import today_local
from tests.mcp_server.conftest import McpBed, call, call_raw, run_client

pytestmark = pytest.mark.integration


def _day(offset: int) -> str:
    return (today_local() + timedelta(days=offset)).isoformat()


def _plan_args(goal: str = "half marathon", n: int = 2) -> dict[str, Any]:
    sessions = [
        {
            "day": _day(i + 1),
            "type": "run",
            "blocks": [
                {"kind": "warm_up", "minutes": 10},
                {"kind": "intervals", "reps": 4, "minutes": 3, "speed_kmh": 12.5},
            ],
            "hr_cap_bpm": 160,
        }
        for i in range(n)
    ]
    return {"goal": goal, "sessions": sessions, "target_date": _day(60)}


def test_a_plan_set_is_read_back_with_its_blocks(bed: McpBed) -> None:
    result = call(bed.app, bed.token_a, "training_plan_set", **_plan_args())
    assert result["ok"] is True and result["sessions"] == 2
    got = call(bed.app, bed.token_a, "training_plan_get")
    assert got["plan"]["goal"] == "half marathon"
    assert got["adherence"]["planned"] == 2
    first = got["sessions"][0]
    assert [b["kind"] for b in first["blocks"]] == ["warm_up", "intervals"]
    assert first["blocks"][1]["reps"] == 4 and first["hr_cap_bpm"] == 160


def test_replacing_a_plan_archives_the_old_one(bed: McpBed) -> None:
    first = call(bed.app, bed.token_a, "training_plan_set", **_plan_args("first"))
    second = call(bed.app, bed.token_a, "training_plan_set", **_plan_args("second", n=1))
    assert first["plan_id"] in second["archived_plan_ids"]
    got = call(bed.app, bed.token_a, "training_plan_get")
    assert got["plan"]["id"] == second["plan_id"] and got["plan"]["goal"] == "second"
    assert got["adherence"]["planned"] == 1


def test_a_session_marked_done_shows_in_the_plan(bed: McpBed) -> None:
    call(bed.app, bed.token_a, "training_plan_set", **_plan_args())
    done = call(
        bed.app, bed.token_a, "training_session_update", day=_day(1), status="done", notes="felt ok"
    )
    assert done["ok"] is True
    got = call(bed.app, bed.token_a, "training_plan_get")
    by_day = {s["day"]: s for s in got["sessions"]}
    assert by_day[_day(1)]["status"] == "done" and by_day[_day(1)]["notes"] == "felt ok"
    assert by_day[_day(2)]["status"] == "planned"


@pytest.mark.parametrize(
    ("tool", "arguments", "field"),
    [
        ("training_session_update", {"day": _day(1), "hr_cap_bpm": 5}, "hr_cap_bpm"),
        ("training_session_update", {"day": "next tuesday", "status": "done"}, "day"),
        ("event_add", {"name": "race", "day": "soon"}, "day"),
    ],
)
def test_bad_input_is_a_tool_error_naming_the_field(
    bed: McpBed, tool: str, arguments: dict[str, Any], field: str
) -> None:
    result = call_raw(bed.app, bed.token_a, tool, **arguments)
    assert result.is_error
    assert field in result.content[0].text


def test_a_goal_is_upserted_by_name(bed: McpBed) -> None:
    first = call(bed.app, bed.token_a, "goal_set", name="Sub-2h half", target_value=120, unit="min")
    again = call(bed.app, bed.token_a, "goal_set", name="Sub-2h half", status="achieved")
    assert first["ok"] is True and again["ok"] is True
    assert first["goal"]["id"] == again["goal"]["id"]
    assert again["goal"]["status"] == "achieved"


def test_an_event_round_trips(bed: McpBed) -> None:
    args = {"name": "City half", "day": _day(30), "distance_m": 21097, "location": "Pune"}
    first = call(bed.app, bed.token_a, "event_add", **args)
    again = call(bed.app, bed.token_a, "event_add", **args)
    assert first["ok"] is True and again["ok"] is True
    assert first["event"]["id"] == again["event"]["id"]
    assert first["event"]["name"] == "City half"


def _recent(bed: McpBed, token: str) -> list[dict]:
    return call(bed.app, token, "recent_logs", days=30)["entries"]


def test_a_supplement_log_is_what_recent_logs_returns(bed: McpBed) -> None:
    result = call(
        bed.app,
        bed.token_a,
        "log_add",
        kind="supplement",
        name="magnesium",
        value=400,
        unit="mg",
        at=f"{_day(-1)}T21:30:00",
    )
    assert result == {"ok": True}
    row = next(e for e in _recent(bed, bed.token_a) if e["type"] == "supplement")
    assert (row["name"], row["amount"], row["unit"]) == ("magnesium", 400.0, "mg")


def test_a_note_without_a_value_and_a_nap_with_minutes(bed: McpBed) -> None:
    assert call(bed.app, bed.token_a, "log_add", kind="note", notes="knee stiff")["ok"] is True
    assert call(bed.app, bed.token_a, "log_add", kind="nap", value=25.4, name="sofa")["ok"] is True
    entries = {e["type"]: e for e in _recent(bed, bed.token_a)}
    assert entries["note"]["notes"] == "knee stiff" and entries["note"]["amount"] is None
    assert entries["nap"]["amount"] == 25.0 and entries["nap"]["unit"] == "min"


def test_an_unparseable_at_is_refused_not_replaced_by_now(bed: McpBed) -> None:
    result = call_raw(bed.app, bed.token_a, "log_add", kind="note", at="yesterday evening")
    assert result.is_error and "ISO-8601" in result.content[0].text


def test_the_plan_tool_publishes_the_nested_session_schema(bed: McpBed) -> None:
    async def work(client: Client) -> Any:
        tools = (await client.list_tools()).tools
        return next(t for t in tools if t.name == "training_plan_set").input_schema

    schema = run_client(bed.app, bed.token_a, work)
    defs = schema.get("$defs", {})
    session = defs["PlannedSession"]["properties"]
    assert {"day", "type", "blocks"} <= set(session)
    assert "PlannedBlock" in defs and "kind" in defs["PlannedBlock"]["properties"]


def test_plans_are_owner_scoped(bed: McpBed) -> None:
    call(bed.app, bed.token_b, "training_plan_set", **_plan_args("b-goal", n=3))
    a = call(bed.app, bed.token_a, "training_plan_get")
    assert a["plan"] is None or a["plan"]["goal"] != "b-goal"
    call(bed.app, bed.token_a, "training_plan_set", **_plan_args("a-goal", n=1))
    b = call(bed.app, bed.token_b, "training_plan_get")
    assert b["plan"]["goal"] == "b-goal" and b["adherence"]["planned"] == 3
