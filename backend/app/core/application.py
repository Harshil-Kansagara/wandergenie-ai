import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from pydantic import SecretStr

from app.agent.serializer import make_serializer
from app.api.api_app import create_api
from app.api.health import HealthController
from app.api.trips import TripController
from app.api.visitor_reader import VisitorReader
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.core.cache import Cache
from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.core.trip_agent_factory import TripAgentFactory
from app.services.run_slots import RunSlots
from app.services.trip_limits import DailyLimits, NoLimits
from app.services.trip_lock import TripLock
from app.services.trip_runs import TripRuns
from app.services.trip_view_maker import TripViewMaker
from app.services.visitor_address import VisitorAddress
from app.services.visitor_hasher import VisitorHasher
from app.storage.database import Database

logger = logging.getLogger("wandergenie")


def read_clock() -> datetime:
    return datetime.now(UTC)


class WanderGenieApplication:
    """Creates and connects everything that the API needs."""

    def __init__(self, settings: Settings, cache: Cache | None = None) -> None:
        """cache: chosen from the settings if not given. Tests can pass their own.

        Raises ValueError if a setting is missing or not allowed, so that the app does not start.
        """
        self._settings = settings
        self._is_sample = settings.model == "fake"
        LoggingConfigurator(settings).configure()
        self._visitors = VisitorReader(
            VisitorAddress(settings.trusted_proxies),
            VisitorHasher(self._choose_visitor_key(), read_clock),
        )
        self.agent_factory = TripAgentFactory(settings, cache)

    def build(self) -> FastAPI:
        app = create_api(self._settings, self._lifespan)
        app.include_router(HealthController(self._settings).router)
        return app

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        settings = self._settings
        try:
            async with Database(settings.database_url, must_connect=False) as database:
                runs = self._create_runs(database)
                # Only here, because the checkpointer needs the running event loop.
                app.include_router(TripController(runs, self._visitors).router)
                logger.info(
                    "Wandergenie started",
                    extra={"fields": {"env": settings.app_env, "model": settings.model}},
                )
                try:
                    yield
                finally:
                    await runs.close()  # before the database, because it saves the last steps
        finally:
            await self.agent_factory.close()
        logger.info("Wandergenie stopped")

    def _create_runs(self, database: Database) -> TripRuns:
        agent = self.agent_factory.create(
            database.create_checkpointer(make_serializer()), database.create_trip_store()
        )
        if self._is_sample:
            limits, slots = NoLimits(), RunSlots(None)
        else:
            limits = DailyLimits(self._settings, database.create_usage_store(), read_clock)
            slots = RunSlots(self._settings.runs_at_once)
        return TripRuns(agent, TripLock(), TripViewMaker(CostEstimator(COSTS)), limits, slots)

    def _choose_visitor_key(self) -> SecretStr | None:
        """The sample counts nothing, so it does not need the key from the settings."""
        if self._is_sample:
            return SecretStr(secrets.token_hex(32))
        return self._settings.visitor_key
