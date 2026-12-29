import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.health import HealthController
from app.core.cache import Cache
from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.core.trip_agent_factory import TripAgentFactory

logger = logging.getLogger("wandergenie")


class WanderGenieApplication:
    def __init__(self, settings: Settings, cache: Cache | None = None) -> None:
        """cache: chosen from the settings if not given. Tests can pass their own."""
        self._settings = settings
        LoggingConfigurator(settings).configure()
        # Fails here, at startup, if MODEL is not allowed or its key is missing.
        self.agent_factory = TripAgentFactory(settings, cache)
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
            await self.agent_factory.close()
        logger.info("Wandergenie stopped")

    def build(self) -> FastAPI:
        app = FastAPI(title="WanderGenie", version="0.1.0", lifespan=self._lifespan)
        for controller in self._controllers:
            app.include_router(controller.router)
        return app
