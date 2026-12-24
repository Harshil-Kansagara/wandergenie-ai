import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.health import HealthController
from app.core.config import Settings
from app.core.logging import LoggingConfigurator

logger = logging.getLogger("wandergenie")


class WanderGenieApplication:
    def __init__(self, settings: Settings):
        self._settings = settings
        LoggingConfigurator(settings).configure()
        self._controllers = [HealthController(settings)]

    @asynccontextmanager
    async def _lifespan(self, _: FastAPI):
        s = self._settings
        logger.info(
            "Wandergenie starting",
            extra={"fields": {"env": s.app_env}},
        )
        yield
        logger.info("Wandergenie stopped")

    def build(self) -> FastAPI:
        app = FastAPI(title="WanderGenie", version="0.1.0", lifespan=self._lifespan)
        for controller in self._controllers:
            app.include_router(controller.router)
        return app
