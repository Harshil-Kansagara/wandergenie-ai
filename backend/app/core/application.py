import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.health import HealthController
from app.core.cache import Cache, CacheFactory
from app.core.config import Settings
from app.core.logging import LoggingConfigurator

logger = logging.getLogger("wandergenie")


class WanderGenieApplication:
    def __init__(self, settings: Settings, cache: Cache | None = None) -> None:
        """cache: chosen from the settings if not given. Tests can pass their own."""
        self._settings = settings
        LoggingConfigurator(settings).configure()
        self._cache = cache or CacheFactory(settings).create()
        self._controllers = [HealthController(settings)]

    @asynccontextmanager
    async def _lifespan(self, _: FastAPI):
        s = self._settings
        logger.info(
            "Wandergenie starting",
            extra={"fields": {"env": s.app_env}},
        )
        yield
        await self._cache.close()
        logger.info("Wandergenie stopped")

    def build(self) -> FastAPI:
        app = FastAPI(title="WanderGenie", version="0.1.0", lifespan=self._lifespan)
        for controller in self._controllers:
            app.include_router(controller.router)
        return app
