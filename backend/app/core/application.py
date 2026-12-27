import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api.health import HealthController
from app.core.cache import Cache, CacheFactory
from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.llm.chat_model_factory import ChatModelFactory
from app.llm.model_client import ModelClient
from app.llm.structured_model import StructuredModel
from app.travel.place_mapper import PlaceMapper
from app.travel.place_ranker import PlaceRanker
from app.travel.place_source import GeoapifyPlaceSource, PlaceSource
from app.travel.weather_source import OpenMeteoWeatherSource, WeatherSource

HTTP_TIMEOUT_SECONDS = 20  # a search with 500 places can be slow

logger = logging.getLogger("wandergenie")


class WanderGenieApplication:
    def __init__(self, settings: Settings, cache: Cache | None = None) -> None:
        """cache: chosen from the settings if not given. Tests can pass their own."""
        self._settings = settings
        LoggingConfigurator(settings).configure()
        self._cache = cache or CacheFactory(settings).create()

        # One client for all outside services, so that connections are reused.
        self._http_client = httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_SECONDS, headers={"User-Agent": "WanderGenie-AI"}
        )
        self.place_source: PlaceSource = GeoapifyPlaceSource(
            self._http_client,
            self._cache,
            PlaceMapper(),
            PlaceRanker(),
            settings.geoapify_api_key,
        )
        self.weather_source: WeatherSource = OpenMeteoWeatherSource(self._http_client, self._cache)

        # Fails here, at startup, if MODEL is not allowed or its key is missing.
        factory = ChatModelFactory(settings)
        client = ModelClient(factory.create(), factory.profile)
        self.model = StructuredModel(client, factory.profile)

        self._controllers = [HealthController(settings)]

    @asynccontextmanager
    async def _lifespan(self, _: FastAPI):
        s = self._settings
        logger.info(
            "Wandergenie starting",
            extra={"fields": {"env": s.app_env}},
        )
        try:
            yield
        finally:
            await self._http_client.aclose()
            await self._cache.close()
        logger.info("Wandergenie stopped")

    def build(self) -> FastAPI:
        app = FastAPI(title="WanderGenie", version="0.1.0", lifespan=self._lifespan)
        for controller in self._controllers:
            app.include_router(controller.router)
        return app
