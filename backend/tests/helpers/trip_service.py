"""The runs of a small test world, for the tests of the runs and of the API."""

import asyncio
from typing import Any

from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.enums.usage_kind import UsageKind
from app.services.errors import LimitReachedError
from app.services.run_slots import RunSlots
from app.services.trip_limits import TripLimits
from app.services.trip_lock import TripLock
from app.services.trip_runs import TripEvent, TripRun, TripRuns
from app.services.trip_view_maker import TripViewMaker
from app.storage.trip_store import InMemoryTripStore
from tests.helpers.trip_data import CONFIRM, NOW, TripWorld
from tests.helpers.trip_runs import make_agent

ANNA = "anna"


class CountedLimits(TripLimits):
    """Remembers what was counted, and can refuse."""

    def __init__(self) -> None:
        self.counted: list[tuple[str, str]] = []
        self.is_reached = False

    async def count(self, kind: UsageKind, visitor: str) -> None:
        if self.is_reached:
            raise LimitReachedError("At most 3 trips a day.", retry_at=NOW)
        self.counted.append((kind, visitor))


class Service:
    """The runs of a small test world. The test can look inside its parts."""

    def __init__(self, slots: int | None = None, **world: Any) -> None:
        self.world = TripWorld(**world)
        self.store = InMemoryTripStore()
        self.agent = make_agent(self.world, store=self.store)
        self.lock = TripLock()
        self.limits = CountedLimits()
        self.runs = TripRuns(
            self.agent,
            self.lock,
            TripViewMaker(CostEstimator(COSTS)),
            self.limits,
            RunSlots(slots),
        )

    async def start(self) -> str:
        """Run a new trip until its question, and return its ID."""
        return (await listen(await self.runs.start("2 days in Goa", ANNA)))[0].data.trip_id

    async def confirm(self, trip_id: str) -> TripRun:
        question = (await self.runs.read(trip_id)).question
        return await self.runs.reply(trip_id, question.id, CONFIRM, ANNA)

    async def plan(self) -> str:
        """Plan a whole trip, and return its ID."""
        trip_id = await self.start()
        await listen(await self.confirm(trip_id))
        return trip_id

    async def wait_until_free(self, trip_id: str) -> None:
        async with asyncio.timeout(5):
            while self.lock.is_held(trip_id):
                await asyncio.sleep(0.001)

    def drafts(self) -> int:
        """Count the days the model was asked for."""
        return sum(
            "Answer with the stops of this day only" in messages[0].text
            for messages in self.world.model.requests
        )


async def listen(run: TripRun) -> list[TripEvent]:
    with run:
        return [event async for event in run.events()]


def names(events: list[TripEvent]) -> list[str]:
    return [event.name for event in events]
