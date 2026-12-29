"""On the real PostgreSQL, because the database itself must keep the limits."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta

import psycopg
import pytest
from pydantic import SecretStr

from app.enums.usage_kind import UsageKind
from app.storage.database import Database
from app.storage.usage_store import EVERYONE, UsageStore
from tests.helpers.database import make_schema
from tests.helpers.plan_data import START

TRIP, CHANGE = UsageKind.TRIP, UsageKind.CHANGE
RunWork = Callable[[Callable[[UsageStore], Awaitable[None]]], None]


@pytest.fixture
def run(database_url: SecretStr) -> RunWork:
    with psycopg.connect(database_url.get_secret_value(), autocommit=True) as connection:
        connection.execute("TRUNCATE daily_usage")

    async def with_store(work: Callable[[UsageStore], Awaitable[None]]) -> None:
        async with Database(database_url) as database:
            await work(database.create_usage_store())

    return lambda work: asyncio.run(with_store(work), loop_factory=asyncio.SelectorEventLoop)


def test_counts_until_the_limit_of_the_visitor(run: RunWork) -> None:
    async def work(store: UsageStore) -> None:
        for _ in range(2):
            assert await store.count(START, TRIP, "anna", 2, 10)
        assert not await store.count(START, TRIP, "anna", 2, 10)
        assert await store.count(START, TRIP, "ben", 2, 10)
        assert await store.read(START, TRIP, "anna") == 2

    run(work)


def test_refused_action_is_not_counted_for_anyone(run: RunWork) -> None:
    async def work(store: UsageStore) -> None:
        assert await store.count(START, TRIP, "anna", 1, 2)
        assert not await store.count(START, TRIP, "anna", 1, 2)  # her own limit
        assert await store.read(START, TRIP, EVERYONE) == 1
        assert await store.count(START, TRIP, "ben", 1, 2)
        assert not await store.count(START, TRIP, "cara", 1, 2)  # the limit of everyone
        assert await store.read(START, TRIP, "cara") == 0

    run(work)


def test_two_requests_for_the_last_free_place(run: RunWork) -> None:
    async def work(store: UsageStore) -> None:
        for day in range(10):  # again and again, because luck could hide a mistake
            today = START + timedelta(days=day)
            assert await store.count(today, TRIP, "anna", 5, 2)
            results = await asyncio.gather(
                store.count(today, TRIP, "ben", 5, 2), store.count(today, TRIP, "cara", 5, 2)
            )
            assert sorted(results) == [False, True]
            assert await store.read(today, TRIP, EVERYONE) == 2

    run(work)


def test_two_requests_of_one_visitor_for_their_last_place(run: RunWork) -> None:
    async def work(store: UsageStore) -> None:
        results = await asyncio.gather(
            *(store.count(START, CHANGE, "anna", 1, 9) for _ in range(4))
        )
        assert sorted(results) == [False, False, False, True]
        assert await store.read(START, CHANGE, EVERYONE) == 1

    run(work)


def test_trips_and_changes_are_counted_apart(run: RunWork) -> None:
    async def work(store: UsageStore) -> None:
        assert await store.count(START, TRIP, "anna", 1, 1)
        assert await store.count(START, CHANGE, "anna", 1, 1)

    run(work)


def test_limit_that_was_changed_counts_at_once(run: RunWork) -> None:
    async def work(store: UsageStore) -> None:
        assert await store.count(START, TRIP, "anna", 1, 9)
        assert await store.count(START, TRIP, "anna", 2, 9)
        assert not await store.count(START, TRIP, "ben", 0, 9)

    run(work)


def test_old_days_are_deleted(run: RunWork, database_url: SecretStr) -> None:
    async def work(store: UsageStore) -> None:
        for day in range(3):
            assert await store.count(START + timedelta(days=day), TRIP, "anna", 1, 1)

    run(work)
    with psycopg.connect(database_url.get_secret_value()) as connection:
        rows = set(connection.execute("SELECT day, kind FROM daily_usage"))
    assert rows == {(START + timedelta(days=2), "trip")}


def test_missing_table_is_noticed_before_anything_is_planned(test_database_url: str) -> None:
    """After an update of the app, without running the setup again."""
    from app.agent.serializer import make_serializer
    from app.storage.errors import NOT_SET_UP, DatabaseError
    from scripts.setup_database import set_up

    async def work(url: SecretStr) -> None:
        async with Database(url) as database:
            await database.create_checkpointer(make_serializer())

    with make_schema(test_database_url) as url:
        set_up(url)
        with psycopg.connect(url.get_secret_value(), autocommit=True) as connection:
            connection.execute("DROP TABLE daily_usage")
        with pytest.raises(DatabaseError) as caught:
            asyncio.run(work(url), loop_factory=asyncio.SelectorEventLoop)
    assert str(caught.value) == NOT_SET_UP
