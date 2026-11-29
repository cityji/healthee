"""The pydantic boundary for the training plan, goals and events.

⛔ Everything in a ``PlannedBlock`` or ``PlannedSession`` is the OWNER's own plan, typed in
by them (or by an assistant they asked), not a prescription this product derived. No bound
below is a health recommendation: ``MAX_HR_CAP`` is not "a safe heart rate" and
``MAX_SPEED_KMH`` is not "a safe pace". Each bound only keeps an impossible or hostile
value out of storage and out of the prompt, and says so in its own comment.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from healthee.core.bounds import MAX_MAGNITUDE

SessionType = Literal["run", "walk", "strength", "mobility", "rest"]
BlockKind = Literal["warm_up", "intervals", "steady", "cool_down"]
SessionStatus = Literal["planned", "done", "skipped", "modified"]
GoalStatus = Literal["active", "achieved", "paused", "abandoned"]

# ── Bounds, and why each number is HERE ───────────────────────────────────────
#
# The text fields (notes, names, units) are rendered verbatim wherever the plan is later
# shown, including into prompts, so an unbounded paste is a budget problem before it is
# anything else. 2,000 characters is a long paragraph of coaching notes on one session;
# 200 is a long name for a goal or an event; 32 holds any unit ("km/week", "min/km").
NOTES_MAX = 2000
NAME_MAX = 200
UNIT_MAX = 32

# A session of more than twenty blocks is a list of reps typed as blocks (use ``reps``),
# and a plan of more than 200 sessions is over six months of daily sessions: the plan is
# re-read in full on every ``active_plan`` call, so the cap is a payload bound.
MAX_BLOCKS = 20
MAX_SESSIONS = 200

# A block is part of a day, so 1,440 minutes (24 h) is the hard ceiling on any one block;
# anything above it cannot be a block of one day. 200 reps is more than any interval
# session anyone writes down and still catches a minutes-typed-as-reps slip.
MAX_BLOCK_MIN = 1440
MAX_REPS = 200

# 45 km/h is comfortably above any human sustained running speed, so it catches a unit
# mix-up (m/s typed as km/h, or a pace typed as a speed) and nothing real.
MAX_SPEED_KMH = 45.0

# 220 is the Fox ceiling (220 minus age, at age zero): a cap above it caps nothing.
# 60 is a floor for the opposite reason: a cap under a resting heart rate is not a cap.
MIN_HR_CAP = 60
MAX_HR_CAP = 220

# One million metres is 1,000 km: past any single race or event, so it catches metres
# typed where kilometres were meant (or the reverse, in the other direction, by the owner
# noticing the echo) without refusing an ultra.
MAX_DISTANCE_M = 1_000_000


class PlannedBlock(BaseModel):
    """One segment of a planned session."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: BlockKind
    minutes: float | None = Field(default=None, ge=0, le=MAX_BLOCK_MIN)
    speed_kmh: float | None = Field(default=None, ge=0, le=MAX_SPEED_KMH)
    reps: int | None = Field(default=None, ge=1, le=MAX_REPS)
    notes: str | None = Field(default=None, max_length=NOTES_MAX)


class PlannedSession(BaseModel):
    """One planned day: a type, optional blocks, an optional heart-rate cap."""

    day: date
    type: SessionType
    blocks: list[PlannedBlock] = Field(default_factory=list, max_length=MAX_BLOCKS)
    hr_cap_bpm: int | None = Field(default=None, ge=MIN_HR_CAP, le=MAX_HR_CAP)
    notes: str | None = Field(default=None, max_length=NOTES_MAX)


class TrainingPlanRequest(BaseModel):
    """A whole plan: a goal, an optional date, and its sessions."""

    goal: str = Field(min_length=1, max_length=NAME_MAX)
    target_date: date | None = None
    sessions: list[PlannedSession] = Field(default_factory=list, max_length=MAX_SESSIONS)

    @model_validator(mode="after")
    def _one_session_per_day(self) -> TrainingPlanRequest:
        seen: set[date] = set()
        for s in self.sessions:
            if s.day in seen:
                raise ValueError(f"two sessions on {s.day.isoformat()}: one session per day")
            seen.add(s.day)
        return self


class SessionUpdate(BaseModel):
    """A change to one planned day. ``None`` means "not given", never "clear this"."""

    day: date
    status: SessionStatus | None = None
    session_type: SessionType | None = None
    blocks: list[PlannedBlock] | None = Field(default=None, max_length=MAX_BLOCKS)
    hr_cap_bpm: int | None = Field(default=None, ge=MIN_HR_CAP, le=MAX_HR_CAP)
    notes: str | None = Field(default=None, max_length=NOTES_MAX)
    reason: str | None = Field(default=None, max_length=NOTES_MAX)

    @model_validator(mode="after")
    def _changes_something(self) -> SessionUpdate:
        given = (self.status, self.session_type, self.blocks, self.hr_cap_bpm, self.notes)
        if all(v is None for v in given):
            raise ValueError("an update must change at least one field besides the day")
        return self


class GoalRequest(BaseModel):
    """A named goal; ``target_value`` is optional by design."""

    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(min_length=1, max_length=NAME_MAX)
    target_value: float | None = Field(default=None, ge=-MAX_MAGNITUDE, le=MAX_MAGNITUDE)
    unit: str | None = Field(default=None, max_length=UNIT_MAX)
    target_date: date | None = None
    status: GoalStatus = "active"


class EventRequest(BaseModel):
    """A dated event on the owner's calendar (a race, a trip)."""

    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(min_length=1, max_length=NAME_MAX)
    day: date
    distance_m: float | None = Field(default=None, ge=0, le=MAX_DISTANCE_M)
    location: str | None = Field(default=None, max_length=NAME_MAX)
    notes: str | None = Field(default=None, max_length=NOTES_MAX)
