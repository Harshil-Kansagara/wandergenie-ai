"""Small plans for the check tests."""

from datetime import date, time, timedelta
from typing import Any

from app.checks.plan_context import PlanContext
from app.models.daily_weather import DailyWeather
from app.models.location import BoundingBox, Location
from app.models.place import Place
from app.models.plan import DayPlan, Stop
from app.models.trip import TripRequest

START = date(2027, 1, 4)  # a Monday
GOA = Location(
    name="Goa",
    full_name="Goa, India",
    latitude=15.3,
    longitude=74.1,
    box=BoundingBox(west=73.7, south=14.8, east=74.3, north=15.8),
    place_id="goa",
    is_state=True,
    region_code="IN-GA",
    country="India",
)


def make_place(place_id: str, **changes: Any) -> Place:
    values = {"name": f"Place {place_id}", "kind": "museum", "latitude": 15.5, "longitude": 73.8}
    return Place(id=place_id, **(values | changes))


def make_stop(place_id: str, start: str = "10:00", end: str = "11:00") -> Stop:
    return Stop(
        place_id=place_id,
        start=time.fromisoformat(start),
        end=time.fromisoformat(end),
        reason="A good place to visit",
    )


def make_context(
    *days: list[Stop],
    places: list[Place],
    weather: dict[date, DailyWeather | None] | None = None,
    location: Location = GOA,
    **request: Any,
) -> PlanContext:
    """Each list of stops is one day, from START. The other arguments change the request."""
    return PlanContext(
        request=TripRequest(destination="Goa", start_date=START, days=len(days), **request),
        location=location,
        days=[
            DayPlan(date=START + timedelta(days=number), stops=stops)
            for number, stops in enumerate(days)
        ],
        places={place.id: place for place in places},
        weather=weather or {},
    )


def make_weather(*rain: float | None) -> dict[date, DailyWeather | None]:
    """Give the rain in mm for each day, from START. None means there is no forecast."""
    dates = [START + timedelta(days=number) for number in range(len(rain))]
    return {
        day: None
        if rain_mm is None
        else DailyWeather(date=day, min_celsius=22, max_celsius=30, rain_mm=rain_mm)
        for day, rain_mm in zip(dates, rain, strict=True)
    }
