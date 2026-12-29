"""The real PostgreSQL, in a schema of its own that is removed afterwards."""

import asyncio
import logging
import sys
import traceback
from collections.abc import Coroutine
from uuid import uuid4

import psycopg
import pytest
from langgraph.graph import END, START, StateGraph
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from app.agent.errors import TripBusyError, TripNotFoundError
from app.agent.serializer import make_serializer
from app.agent.state import TripState
from app.agent.trip_agent import SavedTrip, TripAgent
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.models.plan import DayDraft
from app.services.run_slots import RunSlots
from app.services.trip_limits import NoLimits
from app.services.trip_lock import TripLock
from app.services.trip_runs import TripRuns
from app.services.trip_view_maker import TripViewMaker
from app.storage.database import Database
from app.storage.errors import NOT_SET_UP, UNREACHABLE, DatabaseError
from app.storage.migrator import Migrator
from scripts.plan_trip import open_storage
from scripts.setup_database import set_up
from tests.helpers.database import make_schema
from tests.helpers.gate import Gate
from tests.helpers.saved_trips import assert_same_state, load_old_trip, make_full_state
from tests.helpers.trip_data import (
    BROKEN,
    CONFIRM,
    TripWorld,
    call_types,
    day,
    day_with,
    edit,
    planned,
    stop_ids,
    understood,
)
from tests.helpers.trip_runs import send_reply, start_trip

# Port 1 has no server.
DOWN = SecretStr("postgresql://secret-user:secret-password@127.0.0.1:1/secret-name")


def run[T](work: Coroutine[None, None, T]) -> T:
    return asyncio.run(work, loop_factory=asyncio.SelectorEventLoop)


async def make_agent(world: TripWorld, database: Database) -> TripAgent:
    checkpointer = await database.create_checkpointer(make_serializer())
    return TripAgent(world.graph, checkpointer, database.create_trip_store())


def test_missing_tables_say_how_to_create_them(test_database_url: str) -> None:
    """An empty search path, so that no table is found."""
    url = SecretStr(make_conninfo(test_database_url, options="-c search_path=nothing_here"))

    async def work() -> None:
        async with Database(url) as database:
            await database.create_checkpointer(make_serializer())

    with pytest.raises(DatabaseError) as caught:
        run(work())
    assert str(caught.value) == NOT_SET_UP


def list_tables(url: SecretStr) -> set[str]:
    query = "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
    with psycopg.connect(url.get_secret_value()) as connection:
        return {name for (name,) in connection.execute(query)}


def test_migrations_can_be_undone_and_leave_the_tables_of_langgraph(
    test_database_url: str,
) -> None:
    with make_schema(test_database_url) as url:
        set_up(url)
        checkpoints = {"checkpoints", "checkpoint_blobs", "checkpoint_writes"}
        assert checkpoints | {"trips"} <= list_tables(url)
        Migrator(url).downgrade()
        assert "trips" not in list_tables(url)
        assert checkpoints <= list_tables(url)
        Migrator(url).upgrade()
        assert "trips" in list_tables(url)


def test_migrations_create_exactly_the_tables_in_the_code(database_url: SecretStr) -> None:
    """Fails if tables.py changes without a migration, or if Alembic sees LangGraph's tables."""
    Migrator(database_url).check()


def test_setup_can_run_again(database_url: SecretStr) -> None:
    set_up(database_url)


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
            agent = await make_agent(world, database)
            return await start_trip(agent, "3 days in Goa")

    async def confirm(trip_id: str) -> None:
        async with Database(database_url) as database:
            agent = await make_agent(world, database)
            assert (await agent.read(trip_id)).question.kind == "place"
            await send_reply(agent, trip_id, CONFIRM)

    async def resume(trip_id: str) -> tuple[list[str], TripState]:
        async with Database(database_url) as database:
            agent = await make_agent(world, database)
            assert planned((await agent.read(trip_id)).state) == [stop_ids(1)]
            nodes = [step.node async for step in await agent.resume(trip_id)]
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
            agent = TripAgent(TripWorld().graph, saver, database.create_trip_store())
            await send_reply(agent, trip_id, CONFIRM)
            return (await agent.read(trip_id)).state

    assert planned(run(work())) == [stop_ids(1), stop_ids(2)]


@pytest.mark.parametrize(
    ("node", "left"),
    [
        ("get_travel_data", ["draft_day", "draft_day", "check"]),
        ("draft_day", ["draft_day", "check"]),
    ],
)
def test_step_is_saved_when_the_run_is_closed_after_it(
    database_url: SecretStr, node: str, left: list[str]
) -> None:
    """So that it is not paid for again."""

    async def work() -> list[str]:
        async with Database(database_url) as database:
            agent = await make_agent(TripWorld(), database)
            trip_id = await start_trip(agent)
            question_id = (await agent.read(trip_id)).question_id
            steps = await agent.reply(trip_id, question_id, CONFIRM)
            async for step in steps:
                if step.node == node:
                    break
            await steps.aclose()
            return [step.node async for step in await agent.resume(trip_id)]

    assert run(work()) == left


# Deleting


def find_tables_with(url: SecretStr, text: str) -> set[str]:
    """Return every table that has this text anywhere in a row."""
    with psycopg.connect(url.get_secret_value()) as connection:
        return {
            table
            for table in list_tables(url)
            if connection.execute(
                f"SELECT 1 FROM {table} AS t WHERE t::text LIKE %s LIMIT 1", [f"%{text}%"]
            ).fetchone()
        }


def test_deleted_trip_leaves_nothing_in_any_table(database_url: SecretStr) -> None:
    async def plan() -> str:
        async with Database(database_url) as database:
            agent = await make_agent(TripWorld(), database)
            trip_id = await start_trip(agent)
            await send_reply(agent, trip_id, CONFIRM)
            return trip_id

    async def delete(trip_id: str) -> None:
        async with Database(database_url) as database:
            agent = await make_agent(TripWorld(), database)
            await agent.delete(trip_id)
            with pytest.raises(TripNotFoundError):
                await agent.read(trip_id)

    deleted, other = run(plan()), run(plan())
    everywhere = {"trips", "checkpoints", "checkpoint_blobs", "checkpoint_writes"}
    assert find_tables_with(database_url, deleted) == everywhere
    run(delete(deleted))
    assert find_tables_with(database_url, deleted) == set()
    assert find_tables_with(database_url, other) == everywhere


def test_trip_deleted_after_the_browser_left_leaves_nothing(
    database_url: SecretStr, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Delete is refused during the step, so the step cannot save something afterwards."""

    async def work() -> str:
        gate = Gate(monkeypatch, DayDraft)
        async with Database(database_url) as database:
            agent, lock = await make_agent(TripWorld(), database), TripLock()
            views = TripViewMaker(CostEstimator(COSTS))
            runs = TripRuns(agent, lock, views, NoLimits(), RunSlots(None))
            trip_id = await start_trip(agent)
            question = (await runs.read(trip_id)).question
            with await runs.reply(trip_id, question.id, CONFIRM, "anna"):
                await gate.reached.wait()
            with pytest.raises(TripBusyError):
                await runs.delete(trip_id)
            gate.is_open.set()
            async with asyncio.timeout(10):
                while lock.is_held(trip_id):
                    await asyncio.sleep(0.01)
            await runs.delete(trip_id)
            await runs.close()
            return trip_id

    assert find_tables_with(database_url, run(work())) == set()


# When PostgreSQL is down


def test_setup_without_a_server_gives_a_clear_error() -> None:
    with pytest.raises(DatabaseError) as caught:
        set_up(DOWN)
    assert str(caught.value) == UNREACHABLE
    assert "secret" not in "".join(traceback.format_exception(caught.value))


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
            agent = await make_agent(world, database)
            trip_id = await start_trip(agent)
            question_id = (await agent.read(trip_id)).question_id
            with pytest.raises(DatabaseError, match="cannot be reached"):
                async for step in await agent.reply(trip_id, question_id, CONFIRM):
                    if step.node == "draft_day":
                        await database.__aexit__()
            return trip_id

    async def resume(trip_id: str) -> list[list[str]]:
        async with Database(database_url) as database:
            agent = await make_agent(world, database)
            _ = [step async for step in await agent.resume(trip_id)]
            return planned((await agent.read(trip_id)).state)

    assert run(resume(run(lose()))) == [stop_ids(1), stop_ids(2)]


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has the other event loop")
def test_wrong_event_loop_does_not_look_like_a_database_that_is_down() -> None:
    async def work() -> None:
        async with Database(DOWN):
            pass

    with pytest.raises(RuntimeError, match="SelectorEventLoop"):
        asyncio.run(work())


# Editing, and the script


def test_edit_continues_and_can_be_undone_after_restarts(database_url: SecretStr) -> None:
    """Every action has its own connections, as when the program starts again."""
    free_ids = ["beach", "2a", "2b", "lunch", "dinner"]
    world = TripWorld(
        edits=[edit("days", days=[2], cheaper=True)],
        new_days=[BROKEN, BROKEN, day_with(*free_ids)],
    )

    async def use(action: str, trip_id: str = "") -> SavedTrip:
        async with Database(database_url) as database:
            agent = await make_agent(world, database)
            match action:
                case "plan":
                    trip_id = await start_trip(agent)
                    await send_reply(agent, trip_id, CONFIRM)
                case "edit":
                    _ = [step async for step in await agent.edit(trip_id, "make day 2 cheaper")]
                case "resume":
                    _ = [step async for step in await agent.resume(trip_id)]
                case "undo":
                    await agent.undo(trip_id)
            return await agent.read(trip_id)

    before = run(use("plan"))
    stopped = run(use("edit", before.trip_id))
    assert (stopped.is_unfinished, stopped.state["days"]) == (True, before.state["days"])

    changed = run(use("resume", before.trip_id))
    assert planned(changed.state) == [stop_ids(1), free_ids]
    assert call_types(changed.state).count("EditRequest") == 1  # the words are not read again

    assert run(use("undo", before.trip_id)).state["days"] == before.state["days"]
    assert run(use("undo", before.trip_id)).state["days"] == changed.state["days"]


async def open_and_close(url: SecretStr, is_required: bool) -> bool:
    async with open_storage(url, is_required) as storage:
        return storage.is_saved


def test_script_uses_the_database(database_url: SecretStr) -> None:
    assert run(open_and_close(database_url, is_required=False))


def test_script_works_without_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("app.storage.database.SECONDS_TO_CONNECT", 1)
    assert not run(open_and_close(DOWN, is_required=False))
    output = capsys.readouterr().out
    assert "This trip will not be saved. The database cannot be reached." in output
    assert "secret" not in output
    with pytest.raises(DatabaseError):  # --trip needs the saved trip
        run(open_and_close(DOWN, is_required=True))


def test_missing_list_of_trips_is_found_before_planning(test_database_url: str) -> None:
    """A database that was set up before the trips table existed."""
    with make_schema(test_database_url) as url:
        set_up(url)
        Migrator(url).downgrade()
        with pytest.raises(DatabaseError) as caught:
            run(open_and_close(url, is_required=True))
    assert str(caught.value) == NOT_SET_UP
