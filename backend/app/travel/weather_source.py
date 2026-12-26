import logging
from abc import ABC, abstractmethod
from datetime import date, timedelta
from typing import Any

import httpx
from pydantic import TypeAdapter, ValidationError

from app.core.cache import Cache, cache_key
from app.models.daily_weather import DailyWeather
from app.models.location import Location
from app.travel.errors import TravelDataError

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_DAYS = 16  # the most Open-Meteo offers
CACHE_TIME = timedelta(hours=3)

DAILY_VALUES = (
    "temperature_2m_min",
    "temperature_2m_max",
    "precipitation_sum",
    "precipitation_probability_max",
)
WEATHER_LIST = TypeAdapter(list[DailyWeather])

logger = logging.getLogger(__name__)


def pick_days(
    forecast: list[DailyWeather], start_date: date, days: int
) -> dict[date, DailyWeather | None]:
    """Return one entry for each day of the trip. A day without a forecast is None."""
    by_date = {weather.date: weather for weather in forecast}
    trip = [start_date + timedelta(days=number) for number in range(days)]
    return {day: by_date.get(day) for day in trip}


class WeatherSource(ABC):
    """Finds the weather for the days of a trip."""

    @abstractmethod
    async def get_forecast(
        self, location: Location, start_date: date, days: int
    ) -> dict[date, DailyWeather | None]:
        """Return one entry for each day of the trip, in order.

        None means there is no forecast for that day, because it is too far ahead or in the past.
        It is never a guess.

        Raises TravelDataError if the forecast cannot be fetched.
        """


class OpenMeteoWeatherSource(WeatherSource):
    """Gets forecasts from Open-Meteo, which needs no key, and saves them in the cache."""

    def __init__(self, client: httpx.AsyncClient, cache: Cache) -> None:
        self._client = client
        self._cache = cache

    async def get_forecast(
        self, location: Location, start_date: date, days: int
    ) -> dict[date, DailyWeather | None]:
        return pick_days(await self._find_forecast(location), start_date, days)

    async def _find_forecast(self, location: Location) -> list[DailyWeather]:
        """Return every day Open-Meteo knows, from the cache or with one request.

        The cache key has no trip dates, so all trips to one location share a forecast.
        """
        key = cache_key("weather", str(location.latitude), str(location.longitude))
        cached = await self._cache.get(key)
        if cached is not None:
            try:
                return WEATHER_LIST.validate_json(cached)
            except ValidationError:
                logger.warning("Invalid weather cache entry; fetching again.")

        forecast = await self._fetch_forecast(location)
        await self._cache.set(key, WEATHER_LIST.dump_json(forecast).decode(), CACHE_TIME)
        return forecast

    async def _fetch_forecast(self, location: Location) -> list[DailyWeather]:
        """Send one request. Every failure becomes a TravelDataError."""
        params: dict[str, str | float] = {
            "latitude": location.latitude,
            "longitude": location.longitude,
            "daily": ",".join(DAILY_VALUES),
            "forecast_days": FORECAST_DAYS,
            "timezone": "auto",  # the dates are local to the destination
        }
        try:
            response = await self._client.get(FORECAST_URL, params=params)
            response.raise_for_status()
            return self._to_forecast(response.json()["daily"])
        except httpx.TimeoutException:
            message = "The weather service took too long. Try again."
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            message = f"The weather service failed with status {status}. Try again later."
        except httpx.HTTPError:
            message = "The weather service could not be reached. Try again later."
        except (KeyError, TypeError, ValueError):  # not JSON, or not the expected fields
            message = "The weather service sent an answer that could not be read. Try again later."
        raise TravelDataError(message)

    def _to_forecast(self, daily: dict[str, list[Any]]) -> list[DailyWeather]:
        """Turn one list per value into one item per day.

        A day without a temperature or rain is left out, so it counts as "no forecast".
        """
        columns = [daily[name] for name in ("time", *DAILY_VALUES)]
        return [
            DailyWeather(
                date=day,
                min_celsius=low,
                max_celsius=high,
                rain_mm=rain,
                rain_probability=probability,
            )
            for day, low, high, rain, probability in zip(*columns, strict=True)
            if None not in (low, high, rain)
        ]


class InMemoryWeatherSource(WeatherSource):
    """Returns fixed weather, for tests and the model comparison. Not a cache."""

    def __init__(self, forecast: list[DailyWeather]) -> None:
        """forecast: used for every location."""
        self._forecast = forecast

    async def get_forecast(
        self, location: Location, start_date: date, days: int
    ) -> dict[date, DailyWeather | None]:
        return pick_days(self._forecast, start_date, days)
