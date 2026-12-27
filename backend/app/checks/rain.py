"""What counts as a wet day. WeatherCheck and the agent must agree on it."""

from collections.abc import Iterable

from app.models.daily_weather import DailyWeather

WET_DAY_MM = 20  # rain in one day, or more


def is_wet(weather: DailyWeather | None) -> bool:
    """None means there is no forecast, so the day is not known to be wet."""
    return weather is not None and weather.rain_mm >= WET_DAY_MM


def has_dry_day(forecast: Iterable[DailyWeather | None]) -> bool:
    """Say if at least one day is known not to be wet. A day without a forecast does not count."""
    return any(weather is not None and not is_wet(weather) for weather in forecast)
