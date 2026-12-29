"""A trip state for the agent tests."""

from typing import Any, Literal

from app.agent.state import TripState
from app.models.call_record import CallRecord
from app.models.plan import Problem
from app.models.trip import TripRequest
from app.models.trip_failure import TripFailure


def make_state(**changes: Any) -> TripState:
    """Return a trip that has just started, with these changes."""
    state: dict[str, Any] = {
        "start_at": "understand",
        "conversation": [],
        "question": None,
        "request": TripRequest(),
        "location": None,
        "places": {},
        "forecast": [],
        "days": [],
        "problems": [],
        "first_errors": None,
        "repairs": 0,
        "last_repair_helped": None,
        "calls": [],
        "failure": None,
        "edit": None,
        "edit_notes": [],
        "unwanted": set(),
        "previous": None,
    }
    unknown = changes.keys() - state.keys()
    assert not unknown, f"not in the state: {unknown}"
    return state | changes


def make_problem(severity: Literal["error", "warning"], day: int | None = 1) -> Problem:
    return Problem(day=day, check="opening_hours", message="Closed.", severity=severity)


def make_failure(message: str = "The model failed.", **values: Any) -> TripFailure:
    return TripFailure(**{"message": message, "step": "draft_day"} | values)


def make_calls(answer_type: str, count: int) -> list[CallRecord]:
    return [CallRecord(provider="fake", model="fake", answer_type=answer_type)] * count
