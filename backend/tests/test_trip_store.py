"""The same tests for both stores."""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import uuid4

import pytest

from app.enums.trip_status import TripStatus
from app.storage.database import Database
from app.storage.trip_store import InMemoryTripStore, TripStore

Work = Callable[[TripStore], Awaitable[None]]
RunWork = Callable[[Work], None]


@pytest.fixture(params=["memory", "postgresql"])
def run(request: pytest.FixtureRequest) -> RunWork:
    """Run a test with one of the stores."""
    if request.param == "memory":
        return lambda work: asyncio.run(work(InMemoryTripStore()))
    url = request.getfixturevalue("database_url")

    async def with_postgresql(work: Work) -> None:
        async with Database(url) as database:
            await work(database.create_trip_store())

    return lambda work: asyncio.run(with_postgresql(work), loop_factory=asyncio.SelectorEventLoop)


def test_new_trip_is_unfinished(run: RunWork) -> None:
    async def work(store: TripStore) -> None:
        trip_id = str(uuid4())
        await store.add(trip_id, "New trip")
        [trip] = await store.find([trip_id])
        assert (trip.id, trip.title, trip.status) == (trip_id, "New trip", TripStatus.UNFINISHED)
        assert trip.created_at == trip.updated_at
        assert trip.created_at.tzinfo is not None

    run(work)


def test_update_changes_one_trip(run: RunWork) -> None:
    async def work(store: TripStore) -> None:
        first, second = str(uuid4()), str(uuid4())
        await store.add(first, "New trip")
        await store.add(second, "New trip")
        await store.update(first, "2 days in पणजी'; --", TripStatus.WAITING)

        trips = await store.find([first, second])
        assert [trip.id for trip in trips] == [first, second]  # the last changed first
        assert (trips[0].title, trips[0].status) == ("2 days in पणजी'; --", TripStatus.WAITING)
        assert trips[0].updated_at > trips[0].created_at
        assert trips[1].status == TripStatus.UNFINISHED

    run(work)


def test_only_the_trips_with_these_ids_are_found(run: RunWork) -> None:
    async def work(store: TripStore) -> None:
        trip_id = str(uuid4())
        await store.add(trip_id, "Mine")
        await store.add(str(uuid4()), "Not mine")
        assert [trip.title for trip in await store.find([trip_id, "unknown"])] == ["Mine"]
        assert await store.find([]) == []

    run(work)


def test_deleted_trip_does_not_come_back(run: RunWork) -> None:
    async def work(store: TripStore) -> None:
        trip_id = str(uuid4())
        await store.add(trip_id, "New trip")
        assert await store.delete(trip_id) is True
        assert await store.delete(trip_id) is False
        await store.update(trip_id, "Late", TripStatus.FINISHED)  # a run that was still busy
        assert await store.find([trip_id]) == []

    run(work)
