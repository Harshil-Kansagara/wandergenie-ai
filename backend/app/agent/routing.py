from typing import Literal

from app.agent.state import TripState
from app.models.trip_failure import StartStep

MAX_REPAIRS = 3  # rounds
MAX_DAY_REPAIRS = 9  # for the whole trip, because each one is a model call


def route_start(state: TripState) -> StartStep:
    """Begin a new trip at the first step, and a trip that stopped at the step that failed."""
    return state["start_at"]


def route_after_understand(state: TripState) -> Literal["ask", "find_location", "finish"]:
    """Finish after a failure. Ask if there is a question. Otherwise look up the destination."""
    if state["failure"] is not None:
        return "finish"
    if state["question"] is not None:
        return "ask"
    return "find_location"


def route_after_travel_data(state: TripState) -> Literal["confirm", "draft_day", "finish"]:
    """Finish after a failure. A question means no places were found, so ask for another place."""
    if state["failure"] is not None:
        return "finish"
    if state["question"] is not None:
        return "confirm"
    return "draft_day"


def route_after_draft(state: TripState) -> Literal["draft_day", "check", "finish"]:
    """Draft until every day is planned.

    After a failure, check the days that are done, or finish if there are none.
    """
    if state["failure"] is not None:
        return "check" if state["days"] else "finish"
    if len(state["days"]) < state["request"].days:
        return "draft_day"
    return "check"


def route_after_check(state: TripState) -> Literal["repair", "finish"]:
    """Decide what happens after a check.

    Only errors are repaired. Finish with errors left if planning failed, the last round did not
    help, or the tries are used up.
    """
    has_errors = any(problem.severity == "error" for problem in state["problems"])

    if not has_errors:
        return "finish"

    if state["failure"] is not None:
        return "finish"

    # None means there was no round yet, so that is not a reason to stop.
    if state["last_repair_helped"] is False:
        return "finish"

    if state["repairs"] >= MAX_REPAIRS:
        return "finish"

    # Failed calls count too, because they also use up the daily limit.
    day_repair_calls = sum(1 for call in state["calls"] if call.answer_type == "DayRepair")

    if day_repair_calls >= MAX_DAY_REPAIRS:
        return "finish"

    return "repair"
