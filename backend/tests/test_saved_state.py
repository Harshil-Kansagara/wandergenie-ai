"""Trips that were saved by an older version of the app."""

import asyncio
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.errors import UnreadableTripError
from app.agent.saved_state import check_state
from app.agent.serializer import make_serializer
from app.agent.trip_agent import TripAgent
from app.models.location import Location
from app.models.place import Place
from app.models.plan import DayPlan, Stop
from app.storage.trip_store import InMemoryTripStore
from tests.helpers.agent_data import make_state
from tests.helpers.plan_data import START
from tests.helpers.saved_trips import load_old_trip, make_full_state
from tests.helpers.trip_data import CONFIRM, TripWorld, day, edit, planned, stop_ids
from tests.helpers.trip_runs import send_reply, start_trip

OLD_ID = "0b5c1a52-6f0e-4c39-9d0a-3f1f5a1d2c7e"


def test_finished_trip_of_the_first_version_can_be_read() -> None:
    async def run() -> None:
        saver = InMemorySaver(serde=make_serializer())
        await load_old_trip("finished", saver, OLD_ID)
        trip = await TripAgent(TripWorld().graph, saver, InMemoryTripStore()).read(OLD_ID)
        assert planned(trip.state) == [stop_ids(1), stop_ids(2)]
        assert trip.state.keys() == make_state().keys()  # also the newer fields
        assert (trip.question, trip.is_unfinished) == (None, False)

    asyncio.run(run())


def test_waiting_trip_of_the_first_version_can_be_continued() -> None:
    async def run() -> None:
        saver = InMemorySaver(serde=make_serializer())
        await load_old_trip("waiting", saver, OLD_ID)
        agent = TripAgent(TripWorld().graph, saver, InMemoryTripStore())
        assert (await agent.read(OLD_ID)).question.kind == "place"

        assert [step.node for step in await send_reply(agent, OLD_ID, CONFIRM)][-1] == "check"
        trip = await agent.read(OLD_ID)
        assert planned(trip.state) == [stop_ids(1), stop_ids(2)]
        assert trip.new_fields == {}  # they are saved now

    asyncio.run(run())


def test_finished_trip_of_the_first_version_can_be_edited() -> None:
    async def run() -> None:
        saver = InMemorySaver(serde=make_serializer())
        await load_old_trip("finished", saver, OLD_ID)
        world = TripWorld(
            edits=[edit("days", days=[2], wish="other museums")],
            new_days=[day(9)],
        )
        agent = TripAgent(world.graph, saver, InMemoryTripStore())
        before = (await agent.read(OLD_ID)).state
        steps = [step async for step in await agent.edit(OLD_ID, "other museums")]
        assert steps[-1].node == "finish_edit"
        assert planned((await agent.read(OLD_ID)).state) == [stop_ids(1), stop_ids(9)]
        assert (await agent.undo(OLD_ID)).state["days"] == before["days"]

    asyncio.run(run())


def test_langgraph_itself_does_not_notice_a_missing_field() -> None:
    """This is why check_state exists. If this test fails, it may no longer be needed."""
    serializer = make_serializer()
    old = Place.model_construct(id="fort", kind="fort", latitude=15.5, longitude=73.8)
    loaded = serializer.loads_typed(serializer.dumps_typed(old))
    assert type(loaded) is Place
    with pytest.raises(AttributeError):
        _ = loaded.name


def test_complete_trip_is_not_changed() -> None:
    state = make_full_state()
    assert check_state(state, question=None) is state


OLD_STOP = Stop.model_construct(place_id="fort")
OLD_LOCATION = Location.model_construct(name="Goa")


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"location": OLD_LOCATION}, id="field is missing"),
        pytest.param(
            {"days": [DayPlan.model_construct(date=START, stops=[OLD_STOP])]}, id="deep inside"
        ),
        pytest.param({"request": {"destination": "Secret Beach"}}, id="type was renamed"),
        pytest.param({"repairs": "many"}, id="wrong type"),
    ],
)
def test_trip_that_does_not_fit_gives_a_clear_error(changes: dict[str, Any]) -> None:
    with pytest.raises(UnreadableTripError, match="another version") as caught:
        check_state(make_full_state() | changes, question=None)
    # The error of Pydantic contains the trip, so it is not linked.
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


def test_missing_part_is_an_error_too() -> None:
    state = make_full_state()
    del state["places"]
    with pytest.raises(UnreadableTripError):
        check_state(state, question=None)


def test_question_is_checked_too() -> None:
    with pytest.raises(UnreadableTripError):
        check_state(make_full_state(), question={"text": "Is this right?"})


@pytest.mark.parametrize("action", ["read", "reply", "resume"])
def test_unreadable_trip_is_never_opened_or_changed(action: str) -> None:
    async def run() -> None:
        saver = InMemorySaver(serde=make_serializer())
        world = TripWorld()
        agent = TripAgent(world.graph, saver, InMemoryTripStore())
        trip_id = await start_trip(agent)
        config = {"configurable": {"thread_id": trip_id}}
        graph = world.graph.build(saver)
        await graph.aupdate_state(config, {"location": OLD_LOCATION}, as_node="find_location")
        before = await saver.aget_tuple(config)

        with pytest.raises(UnreadableTripError):
            match action:
                case "read":
                    await agent.read(trip_id)
                case "reply":
                    await agent.reply(trip_id, "any", CONFIRM)
                case "resume":
                    await agent.resume(trip_id)
        assert (await saver.aget_tuple(config)).config == before.config

    asyncio.run(run())
