from pydantic import BaseModel, Field

from app.models.daily_weather import DailyWeather
from app.models.plan import DayPlan, Problem
from app.models.trip import TripRequest


class PlanVersion(BaseModel):
    """The parts of a trip that an edit can change. The names are the same as in TripState.

    The places are not here, because an edit only adds places. So an old plan still finds its own.
    """

    request: TripRequest
    forecast: list[DailyWeather]
    days: list[DayPlan]
    # Always about these days.
    problems: list[Problem]
    # The IDs of places the user does not want. They are never offered again.
    unwanted: set[str] = Field(default_factory=set)
