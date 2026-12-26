from dataclasses import dataclass
from datetime import date

from app.models.daily_weather import DailyWeather
from app.models.location import Location
from app.models.place import Place
from app.models.plan import DayPlan
from app.models.trip import TripRequest


@dataclass(frozen=True)
class PlanContext:
    """Everything the checks may use. They never fetch anything themselves."""

    request: TripRequest
    location: Location
    # The first day is day 1 in a Problem.
    days: list[DayPlan]
    # By ID: the places that were given to the model.
    places: dict[str, Place]
    # None means there is no forecast for that date.
    weather: dict[date, DailyWeather | None]
