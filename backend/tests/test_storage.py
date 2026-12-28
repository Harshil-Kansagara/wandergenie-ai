"""The real PostgreSQL, in a schema of its own that is removed afterwards."""

import asyncio
import logging
import sys
import traceback
from collections.abc import Coroutine, Iterator
from uuid import uuid4

import psycopg
import pytest
from langgraph.graph import END, START, StateGraph
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from app.agent.serializer import make_serializer
from app.agent.state import TripState
from app.agent.trip_agent import TripAgent
from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.storage.database import Database
from app.storage.errors import NOT_SET_UP, UNREACHABLE, DatabaseError
from scripts.setup_database import set_up
from tests.helpers.saved_trips import assert_same_state, load_old_trip, make_full_state
from tests.helpers.trip_data import (
    BROKEN,
    CONFIRM,
    TripWorld,
    call_types,
    day,
    planned,
    stop_ids,
    understood,
)

# Port 1 has no server.
DOWN = SecretStr("postgresql://secret-user:secret-password@127.0.0.1:1/secret-name")


def run[T](work: Coroutine[None, None, T]) -> T:
    return asyncio.run(work, loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture(scope="module")
def empty_url(test_database_url: str) -> Iterator[SecretStr]:
    """A database without tables."""
    schema = f"test_{uuid4().hex}"
    with psycopg.connect(test_database_url, autocommit=True) as connection:
        connection.execute(f"CREATE SCHEMA {schema}")
        yield SecretStr(make_conninfo(test_database_url, options=f"-c search_path={schema}"))
        connection.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture(scope="module")
def database_url(empty_url: SecretStr) -> SecretStr:
    run(set_up(empty_url))
    return empty_url


def test_missing_tables_say_how_to_create_them(test_database_url: str) -> None:
    """An empty search path, so that no table is found."""
    url = SecretStr(make_conninfo(test_database_url, options="-c search_path=nothing_here"))

    async def work() -> None:
        async with Database(url) as database:
            await database.create_checkpointer(make_serializer())

    with pytest.raises(DatabaseError) as caught:
        run(work())
    assert str(caught.value) == NOT_SET_UP


def test_setup_can_run_again(database_url: SecretStr) -> None:
    run(set_up(database_url))


def test_every_type_is_the_same_after_postgresql(
    database_url: SecretStr, caplog: pytest.LogCaptureFixture
) -> None:
    state, config = make_full_state(), {"configurable": {"thread_id": str(uuid4())}}
    graph = StateGraph(TripState)
    graph.add_node("node", lambda _: {})
    graph.add_edge(START, "node")
    graph.add_edge("node", END)

    async def save() -> None:
        async with Database(database_url) as database:
            saver = await database.create_checkpointer(make_serializer())
            await graph.compile(checkpointer=saver).ainvoke(state, config)

    async def load() -> TripState:
        async with Database(database_url) as database:
            saver = await database.create_checkpointer(make_serializer())
            return (await graph.compile(checkpointer=saver).aget_state(config)).values

    run(save())
    assert_same_state(run(load()), state)
    assert caplog.text == ""  # LangGraph logs a warning for every type that is not listed


def test_trip_continues_after_two_restarts(database_url: SecretStr) -> None:
    """The first restart is at the question, and the second after a failure on day 2."""
    drafts = [day(1), BROKEN, BROKEN, day(2), day(3)]
    world = TripWorld(understand=[understood(days=3)], drafts=drafts)

    async def start() -> str:
        async with Database(database_url) as database:
            agent = TripAgent(world.graph, await database.create_checkpointer(make_serializer()))
            return [step.trip_id async for step in agent.start("3 days in Goa")][0]

    async def confirm(trip_id: str) -> None:
        async with Database(database_url) as database:
            agent = TripAgent(world.graph, await database.create_checkpointer(make_serializer()))
            assert (await agent.read(trip_id)).question.kind == "place"
            _ = [step async for step in agent.reply(trip_id, CONFIRM)]

    async def resume(trip_id: str) -> tuple[list[str], TripState]:
        async with Database(database_url) as database:
            agent = TripAgent(world.graph, await database.create_checkpointer(make_serializer()))
            assert planned((await agent.read(trip_id)).state) == [stop_ids(1)]
            nodes = [step.node async for step in agent.resume(trip_id)]
            return nodes, (await agent.read(trip_id)).state

    trip_id = run(start())
    run(confirm(trip_id))
    nodes, state = run(resume(trip_id))
    assert nodes == ["draft_day", "draft_day", "check"]
    assert planned(state) == [stop_ids(1), stop_ids(2), stop_ids(3)]
    assert call_types(state).count("DayDraft") == 4  # day 1 was not paid for again


def test_trip_of_the_first_version_continues_from_postgresql(database_url: SecretStr) -> None:
    async def work() -> TripState:
        trip_id = str(uuid4())
        async with Database(database_url) as database:
            saver = await database.create_checkpointer(make_serializer())
            await load_old_trip("waiting", saver, trip_id)
            agent = TripAgent(TripWorld().graph, saver)
            _ = [step async for step in agent.reply(trip_id, CONFIRM)]
            return (await agent.read(trip_id)).state

    assert planned(run(work())) == [stop_ids(1), stop_ids(2)]


# When PostgreSQL is down


def test_database_that_is_down_gives_a_clear_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("app.storage.database.SECONDS_TO_CONNECT", 1)
    root = logging.getLogger()
    before = root.handlers[:], root.level
    try:
        LoggingConfigurator(settings).configure()

        async def work() -> None:
            async with Database(DOWN):
                pass

        with pytest.raises(DatabaseError) as caught:
            run(work())
    finally:
        root.handlers[:] = before[0]
        root.setLevel(before[1])
    assert str(caught.value) == UNREACHABLE
    assert "secret" not in "".join(traceback.format_exception(caught.value))
    assert "secret" not in "".join(capfd.readouterr())  # psycopg writes its own warnings too


def test_connection_lost_while_planning_gives_a_clear_error(database_url: SecretStr) -> None:
    """The steps before it are saved, so the trip continues later."""
    world = TripWorld()

    async def lose() -> str:
        async with Database(database_url) as database:
            agent = TripAgent(world.graph, await database.create_checkpointer(make_serializer()))
            trip_id = [step.trip_id async for step in agent.start("2 days in Goa")][0]
            with pytest.raises(DatabaseError, match="cannot be reached"):
                async for step in agent.reply(trip_id, CONFIRM):
                    if step.node == "draft_day":
                        await database.__aexit__()
            return trip_id

    async def resume(trip_id: str) -> list[list[str]]:
        async with Database(database_url) as database:
            agent = TripAgent(world.graph, await database.create_checkpointer(make_serializer()))
            _ = [step async for step in agent.resume(trip_id)]
            return planned((await agent.read(trip_id)).state)

    assert run(resume(run(lose()))) == [stop_ids(1), stop_ids(2)]


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has the other event loop")
def test_wrong_event_loop_does_not_look_like_a_database_that_is_down() -> None:
    async def work() -> None:
        async with Database(DOWN):
            pass

    with pytest.raises(RuntimeError, match="SelectorEventLoop"):
        asyncio.run(work())
