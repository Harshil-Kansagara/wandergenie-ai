"""What the terminal shows about a trip."""

import math
from datetime import UTC, datetime

from app.agent.failure_text import write_failure
from app.agent.prompts import write_date
from app.agent.state import TripState
from app.agent.trip_agent import TripStep
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.plan_context import PlanContext
from app.models.daily_weather import DailyWeather
from app.models.plan import Problem


def write_problem(problem: Problem) -> str:
    return f"Day {problem.day}: {problem.message}" if problem.day else problem.message


def write_step(step: TripStep) -> str | None:
    """Say what one step did, or return None if the user does not need to know."""
    changes = step.changes
    if changes.get("failure"):
        return None  # shown with the plan
    match step.node:
        case "understand":
            return "Read your request"
        case "find_location" if changes["location"]:
            return f"Found {changes['location'].full_name}"
        case "get_travel_data" if "places" in changes:
            return (
                f"Found {len(changes['places'])} places, "
                f"and the weather for {len(changes['forecast'])} days"
            )
        case "draft_day":
            return f"Planned day {len(changes['days'])}"
        case "check":
            return write_check(changes["problems"])
        case "repair":
            return "Repaired the plan" if changes["last_repair_helped"] else "No better plan found"
        case "read_edit" if changes["edit"]:
            return "Read your change"
        case "plan_edit_day" if changes["edit"].last_problem:
            return "The new day was not good enough, so we try once more"
        case "plan_edit_day":
            return "Planned a day"
        case "check_edit":
            return write_check(changes["edit"].plan.problems)
        case "repair_edit":
            return "Tried to repair a day"
        case "finish_edit" if "days" in changes:
            return "Changed your plan"
    return None


def write_check(problems: list[Problem]) -> str:
    errors = [problem for problem in problems if problem.severity == "error"]
    noun = "error" if len(errors) == 1 else "errors"
    lines = [f"Checked the plan: {len(errors) or 'no'} {noun}", *map(write_problem, errors)]
    return "\n    ".join(lines)


def write_weather(weather: DailyWeather | None) -> str:
    if weather is None:
        return "no forecast yet"
    return (
        f"{weather.min_celsius:.0f} to {weather.max_celsius:.0f} °C, "
        f"{weather.rain_mm:.0f} mm of rain"
    )


def write_trip_cost(state: TripState) -> str | None:
    """Return the estimate, or None if there is no plan or a price or the group size is unknown."""
    request, location = state["request"], state["location"]
    if not state["days"] or location is None:
        return None
    context = PlanContext(request, location, state["days"], state["places"], weather={})
    total = CostEstimator(COSTS).total(context)
    if total is None:
        return None
    total, budget = math.ceil(total), request.budget_inr
    is_over = budget is not None and total > budget
    share = f" of your ₹{budget:,}" if budget and not is_over else ""
    text = (
        f"Estimated cost: about ₹{total:,}{share} for food, entry fees and local travel, "
        "without flights and hotels."
    )
    if is_over:
        text += f" That is ₹{total - budget:,} over your budget of ₹{budget:,}."
    return text


def write_stop(state: TripState, is_saved: bool) -> str | None:
    """Say why a plan or a change stopped halfway, or return None."""
    if state["failure"] is None:
        return None
    reason = write_failure(state["failure"], datetime.now(UTC), is_saved)
    if state["edit"]:
        return f"The change stopped halfway, and your plan is still the same: {reason}"
    return f"Planning stopped early: {reason}"


def write_plan(state: TripState) -> str:
    """Return the days, and what the user should know about them."""
    lines: list[str] = []
    forecast = {weather.date: weather for weather in state["forecast"]}
    for number, day in enumerate(state["days"], start=1):
        weather = write_weather(forecast.get(day.date))
        lines.append(f"\nDay {number}, {write_date(day.date)} ({weather})")
        for stop in day.stops:
            place = state["places"].get(stop.place_id)
            name = f"{place.name} ({place.kind.replace('_', ' ')})" if place else "Unknown place"
            lines.append(
                f"  {stop.start:%H:%M}-{stop.end:%H:%M}  {name}\n               {stop.reason}"
            )

    for title, severity in (("Not solved", "error"), ("Please note", "warning")):
        found = [write_problem(p) for p in state["problems"] if p.severity == severity]
        if found:
            lines.append(f"\n{title}:\n" + "\n".join(f"- {text}" for text in found))

    if cost := write_trip_cost(state):
        lines.append(f"\n{cost}")
    return "\n".join(lines)


def write_cost(state: TripState) -> str:
    """Add up every call, also the failed ones."""
    calls = state["calls"]
    tokens = [
        [count for count in counts if count is not None]
        for counts in ([c.input_tokens for c in calls], [c.output_tokens for c in calls])
    ]
    known = f"{sum(tokens[0]):,} in, {sum(tokens[1]):,} out" if any(tokens) else "not reported"
    return "\n".join(
        [
            f"Requests: {sum(call.requests for call in calls)}",
            f"Tokens: {known}",
            f"Model time: {sum(call.seconds for call in calls):.1f} s, "
            f"and {sum(call.waited_seconds for call in calls):.1f} s waiting to try again",
            f"Errors in the first check: {len(state['first_errors'] or [])}",
            f"Repair rounds: {state['repairs']}",
        ]
    )
