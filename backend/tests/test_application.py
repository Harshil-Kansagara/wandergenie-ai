from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.core.application import WanderGenieApplication
from app.core.cache import Cache
from app.core.config import Settings


def test_cache_is_closed_when_the_app_stops(settings: Settings) -> None:
    cache = AsyncMock(spec=Cache)
    with TestClient(WanderGenieApplication(settings, cache).build()):
        cache.close.assert_not_awaited()
    cache.close.assert_awaited_once()
