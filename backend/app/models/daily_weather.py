from datetime import date

from pydantic import BaseModel


class DailyWeather(BaseModel):
    """The forecast for one local date."""

    date: date
    min_celsius: float
    max_celsius: float
    rain_mm: float
    # Percent. None when the service did not give one.
    rain_probability: int | None = None
