import asyncio
import json
from collections.abc import Callable
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.cache import DiskCache
from app.models.daily_weather import DailyWeather
from app.models.location import Location
from app.travel.errors import TravelDataError
from app.travel.weather_source import CACHE_TIME, InMemoryWeatherSource, OpenMeteoWeatherSource
from tests.test_place_source import SMALL_CITY, FakeServer, reply

# A real forecast for Goa, from 26 December 2026 to 10 January 2027.
# Weather data by Open-Meteo.com (https://open-meteo.com), CC BY 4.0.
FORECAST: dict[str, Any] = json.loads(
    (Path(__file__).parent / "data" / "open_meteo_forecast.json").read_text(encoding="utf-8")
)
FIRST_DAY = date(2026, 12, 26)
LAST_DAY = date(2027, 1, 10)


def weather_server(**changes: Any) -> FakeServer:
    """Always answer with the saved forecast. A change replaces one value of the first day."""
    forecast = deepcopy(FORECAST)
    for name, value in changes.items():
        forecast["daily"][name][0] = value
    return FakeServer(lambda _: reply(**forecast))


def get_forecast(
    server: FakeServer,
    folder: Path,
    start_date: date = FIRST_DAY,
    days: int = 3,
    location: Location = SMALL_CITY,
) -> dict[date, DailyWeather | None]:
    async def run() -> dict[date, DailyWeather | None]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as client:
            source = OpenMeteoWeatherSource(client, DiskCache(folder))
            return await source.get_forecast(location, start_date, days)

    return asyncio.run(run())


# Which days are returned


def test_each_day_of_the_trip_has_its_own_weather(tmp_path: Path) -> None:
    server = weather_server()
    assert get_forecast(server, tmp_path, date(2027, 1, 6), days=2) == {
        date(2027, 1, 6): DailyWeather(
            date=date(2027, 1, 6),
            min_celsius=20.9,
            max_celsius=33.4,
            rain_mm=0,
            rain_probability=2,
        ),
        date(2027, 1, 7): DailyWeather(
            date=date(2027, 1, 7),
            min_celsius=19.9,
            max_celsius=33.0,
            rain_mm=0,
            rain_probability=2,
        ),
    }


def test_rain_is_in_millimetres(tmp_path: Path) -> None:
    server = weather_server(precipitation_sum=12.5, precipitation_probability_max=80)
    first_day = get_forecast(server, tmp_path)[FIRST_DAY]
    assert first_day is not None
    assert first_day.rain_mm == 12.5
    assert first_day.rain_probability == 80


def test_days_after_the_forecast_are_none(tmp_path: Path) -> None:
    forecast = get_forecast(weather_server(), tmp_path, LAST_DAY, days=3)
    assert list(forecast) == [LAST_DAY + timedelta(days=n) for n in range(3)]
    assert [weather is None for weather in forecast.values()] == [False, True, True]


def test_days_in_the_past_are_none(tmp_path: Path) -> None:
    forecast = get_forecast(weather_server(), tmp_path, FIRST_DAY - timedelta(days=1), days=2)
    assert [weather is None for weather in forecast.values()] == [True, False]


@pytest.mark.parametrize("name", ["temperature_2m_min", "temperature_2m_max", "precipitation_sum"])
def test_day_with_a_missing_value_is_none(name: str, tmp_path: Path) -> None:
    forecast = get_forecast(weather_server(**{name: None}), tmp_path, days=2)
    assert [weather is None for weather in forecast.values()] == [True, False]


def test_missing_rain_probability_does_not_hide_the_day(tmp_path: Path) -> None:
    server = weather_server(precipitation_probability_max=None)
    first_day = get_forecast(server, tmp_path)[FIRST_DAY]
    assert first_day is not None
    assert first_day.rain_probability is None


# The request and the cache


def test_request_asks_for_sixteen_local_days(tmp_path: Path) -> None:
    server = weather_server()
    get_forecast(server, tmp_path)
    [request] = server.requests
    params = request.url.params
    assert str(request.url).startswith("https://api.open-meteo.com/v1/forecast?")
    assert (float(params["latitude"]), float(params["longitude"])) == (15.5, 73.8)
    assert params["forecast_days"] == "16"
    assert params["timezone"] == "auto"
    assert set(params["daily"].split(",")) == set(FORECAST["daily"]) - {"time"}


def test_trips_on_other_dates_share_the_saved_forecast(tmp_path: Path) -> None:
    server = weather_server()
    get_forecast(server, tmp_path, FIRST_DAY, days=2)
    get_forecast(server, tmp_path, LAST_DAY, days=5)
    assert len(server.requests) == 1


def test_other_locations_do_not_share_the_saved_forecast(tmp_path: Path) -> None:
    server = weather_server()
    get_forecast(server, tmp_path)
    get_forecast(server, tmp_path, location=SMALL_CITY.model_copy(update={"latitude": 26.9}))
    get_forecast(server, tmp_path, location=SMALL_CITY.model_copy(update={"longitude": 75.8}))
    assert len(server.requests) == 3


def test_forecast_is_saved_for_three_hours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved_for: list[timedelta] = []

    async def remember(cache: DiskCache, key: str, value: str, ttl: timedelta) -> None:
        saved_for.append(ttl)

    monkeypatch.setattr(DiskCache, "set", remember)
    get_forecast(weather_server(), tmp_path)
    assert saved_for == [CACHE_TIME] == [timedelta(hours=3)]


def test_damaged_saved_forecast_is_fetched_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def damaged(cache: DiskCache, key: str) -> str:
        return "[{}]"

    monkeypatch.setattr(DiskCache, "get", damaged)
    assert get_forecast(weather_server(), tmp_path)[FIRST_DAY] is not None


# Errors


def no_connection(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("No connection", request=request)


def timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("No answer", request=request)


@pytest.mark.parametrize(
    "answer",
    [
        # The error replies have a readable forecast, so only the status shows the failure.
        pytest.param(no_connection, id="no connection"),
        pytest.param(timeout, id="timeout"),
        pytest.param(
            lambda _: httpx.Response(429, content=json.dumps(FORECAST)), id="too many requests"
        ),
        pytest.param(
            lambda _: httpx.Response(500, content=json.dumps(FORECAST)), id="server error"
        ),
        pytest.param(lambda _: httpx.Response(200, text="<html>"), id="not JSON"),
        pytest.param(lambda _: reply(), id="no daily weather"),
    ],
)
def test_every_failure_is_a_clear_error_and_is_not_saved(
    answer: Callable[[httpx.Request], httpx.Response], tmp_path: Path
) -> None:
    server = FakeServer(answer)
    with pytest.raises(TravelDataError) as caught:
        get_forecast(server, tmp_path)
    assert str(caught.value)
    assert "http" not in str(caught.value)

    server.answer = weather_server().answer
    assert get_forecast(server, tmp_path)[FIRST_DAY] is not None


# InMemoryWeatherSource


def test_in_memory_source_returns_its_fixed_weather() -> None:
    sunny = DailyWeather(date=FIRST_DAY, min_celsius=22, max_celsius=32, rain_mm=0)
    source = InMemoryWeatherSource([sunny])
    assert asyncio.run(source.get_forecast(SMALL_CITY, FIRST_DAY, 2)) == {
        FIRST_DAY: sunny,
        FIRST_DAY + timedelta(days=1): None,
    }
