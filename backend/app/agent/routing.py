from typing import Literal

from app.agent.state import TripState

MAX_REPAIRS = 3  # rounds
MAX_DAY_REPAIRS = 9  # for the whole trip, because each one is a model call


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
