"""What the terminal shows about a trip."""

from datetime import UTC, datetime

from app.agent.failure_text import write_failure
from app.agent.prompts import write_date
from app.agent.state import TripState
from app.agent.trip_agent import TripStep
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.models.daily_weather import DailyWeather
from app.models.plan import Problem
from app.services.trip_view_maker import TripViewMaker


def write_problem(problem: Problem) -> str:
    return f"Day {problem.day}: {problem.message}" if problem.day else problem.message


def write_step(step: TripStep) -> str | None:
    """Say what one step did, or return None if the user does not need to know."""
    view = make_views().make_step(step)
    if view is None:
        return None
    errors = [f"Day {p.day}: {p.text}" if p.day else p.text for p in view.problems]
    return "\n    ".join([view.text, *errors])


def make_views() -> TripViewMaker:
    return TripViewMaker(CostEstimator(COSTS))


def write_weather(weather: DailyWeather | None) -> str:
    if weather is None:
        return "no forecast yet"
    return (
        f"{weather.min_celsius:.0f} to {weather.max_celsius:.0f} °C, "
        f"{weather.rain_mm:.0f} mm of rain"
    )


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

    if cost := make_views().make_cost(state):
        lines.append(f"\n{cost.text}")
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
