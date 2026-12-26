import asyncio
from datetime import date
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.core.application import WanderGenieApplication
from app.core.cache import Cache
from app.core.config import Settings
from app.models.daily_weather import DailyWeather
from app.travel.weather_source import WEATHER_LIST
from tests.test_place_source import SMALL_CITY


def test_cache_is_closed_when_the_app_stops(settings: Settings) -> None:
    cache = AsyncMock(spec=Cache)
    with TestClient(WanderGenieApplication(settings, cache).build()):
        cache.close.assert_not_awaited()
    cache.close.assert_awaited_once()


def test_http_client_is_closed_when_the_app_stops(settings: Settings) -> None:
    application = WanderGenieApplication(settings, AsyncMock(spec=Cache))
    with TestClient(application.build()):
        assert not application._http_client.is_closed
    assert application._http_client.is_closed


def test_sources_use_the_cache_of_the_app(settings: Settings) -> None:
    cache = AsyncMock(spec=Cache)
    application = WanderGenieApplication(settings, cache)

    cache.get.return_value = SMALL_CITY.model_dump_json()
    assert asyncio.run(application.place_source.find_location("Small City")) == SMALL_CITY

    today = date(2026, 12, 26)
    sunny = DailyWeather(date=today, min_celsius=22, max_celsius=32, rain_mm=0)
    cache.get.return_value = WEATHER_LIST.dump_json([sunny]).decode()
    forecast = asyncio.run(application.weather_source.get_forecast(SMALL_CITY, today, days=1))
    assert forecast == {today: sunny}
