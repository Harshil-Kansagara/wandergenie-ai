from app.agent.state import TripState
from app.checks.plan_context import PlanContext
from app.models.plan_version import PlanVersion
from app.travel.weather_source import pick_days


def read_version(state: TripState) -> PlanVersion:
    """Return the plan of the trip as it is now."""
    return PlanVersion(**{name: state[name] for name in PlanVersion.model_fields})


def make_context(plan: PlanVersion, state: TripState) -> PlanContext:
    """Return what the planner and the checks need. plan: the trip itself, or the copy of an edit.

    The location and the places are the same for both.
    """
    request = plan.request
    return PlanContext(
        request=request,
        location=state["location"],
        days=plan.days,
        places=state["places"],
        weather=pick_days(plan.forecast, request.start_date, request.days),
        unwanted=plan.unwanted,
    )
