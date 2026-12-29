import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from app.core.application import WanderGenieApplication
from app.core.cache import Cache
from app.core.config import Settings
from app.models.daily_weather import DailyWeather
from app.travel.weather_source import WEATHER_LIST
from tests.helpers.api import open_server
from tests.test_place_source import SMALL_CITY


def test_cache_is_closed_when_the_app_stops(settings: Settings) -> None:
    cache = AsyncMock(spec=Cache)
    with open_server(WanderGenieApplication(settings, cache).build()):
        cache.close.assert_not_awaited()
    cache.close.assert_awaited_once()


def test_http_client_is_closed_when_the_app_stops(settings: Settings) -> None:
    application = WanderGenieApplication(settings, AsyncMock(spec=Cache))
    with open_server(application.build()):
        assert not application.agent_factory._http_client.is_closed
    assert application.agent_factory._http_client.is_closed


def test_sources_use_the_cache_of_the_app(settings: Settings) -> None:
    cache = AsyncMock(spec=Cache)
    real = {
        "model": "groq:openai/gpt-oss-120b",
        "groq_api_key": SecretStr("not-a-real-key"),
        "visitor_key": SecretStr("not-a-real-key-but-32-characters"),
    }
    application = WanderGenieApplication(settings.model_copy(update=real), cache)

    cache.get.return_value = SMALL_CITY.model_dump_json()
    assert (
        asyncio.run(application.agent_factory.place_source.find_location("Small City"))
        == SMALL_CITY
    )

    today = date(2026, 12, 26)
    sunny = DailyWeather(date=today, min_celsius=22, max_celsius=32, rain_mm=0)
    cache.get.return_value = WEATHER_LIST.dump_json([sunny]).decode()
    forecast = asyncio.run(
        application.agent_factory.weather_source.get_forecast(SMALL_CITY, today, days=1)
    )
    assert forecast == {today: sunny}


@pytest.mark.parametrize("model", ["unknown:model", "groq:openai/gpt-oss-120b"])
def test_app_does_not_start_with_a_wrong_model_or_no_key(settings: Settings, model: str) -> None:
    key = SecretStr("not-a-real-key-but-32-characters")
    wrong = settings.model_copy(update={"model": model, "visitor_key": key})
    with pytest.raises(ValueError, match="MODEL="):
        WanderGenieApplication(wrong, AsyncMock(spec=Cache))


def test_app_with_a_real_model_does_not_start_without_the_visitor_key(settings: Settings) -> None:
    wrong = settings.model_copy(update={"model": "ollama:qwen3.5:2b"})
    with pytest.raises(ValueError, match="VISITOR_KEY"):
        WanderGenieApplication(wrong, AsyncMock(spec=Cache))
