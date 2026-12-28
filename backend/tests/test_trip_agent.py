import asyncio
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.errors import TripNotFoundError, UnexpectedReplyError
from app.agent.serializer import make_serializer
from app.agent.trip_agent import SavedTrip, TripAgent, TripStep
from app.models.conversation import DetailsReply, PlaceReply
from tests.helpers.agent_data import make_state
from tests.helpers.plan_data import GOA
from tests.helpers.trip_data import (
    BROKEN,
    CONFIRM,
    SKIP,
    TripWorld,
    call_types,
    day,
    planned,
    stop_ids,
    understood,
)


def make_agent(world: TripWorld, checkpointer: InMemorySaver | None = None) -> TripAgent:
    return TripAgent(world.graph, checkpointer or InMemorySaver(serde=make_serializer()))


def start(agent: TripAgent, words: str = "2 days in Goa") -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.start(words)]

    return asyncio.run(run())


def reply(agent: TripAgent, trip_id: str, answer: DetailsReply | PlaceReply) -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.reply(trip_id, answer)]

    return asyncio.run(run())


def read(agent: TripAgent, trip_id: str) -> SavedTrip:
    return asyncio.run(agent.read(trip_id))


def nodes(steps: list[TripStep]) -> list[str]:
    return [step.node for step in steps]


def test_start_runs_until_the_first_question() -> None:
    agent = make_agent(TripWorld())
    steps = start(agent)
    assert nodes(steps) == ["understand", "find_location"]
    assert steps[1].changes["location"] == GOA

    trip = read(agent, steps[0].trip_id)
    assert trip.trip_id == steps[0].trip_id
    assert (trip.question.kind, trip.state["location"]) == ("place", GOA)
    assert trip.state["conversation"][0].text == "2 days in Goa"


def test_new_trip_has_every_field() -> None:
    """Also the ones that no node has changed yet."""
    agent = make_agent(TripWorld(understand=[BROKEN]))
    state = read(agent, start(agent)[0].trip_id).state
    assert state.keys() == make_state().keys()
    changed = {"conversation", "calls", "failure"}
    assert {name: state[name] for name in state.keys() - changed} == {
        name: value for name, value in make_state().items() if name not in changed
    }


def test_reply_runs_until_the_end() -> None:
    agent = make_agent(TripWorld())
    trip_id = start(agent)[0].trip_id
    steps = reply(agent, trip_id, CONFIRM)
    assert nodes(steps) == ["confirm", "get_travel_data", "draft_day", "draft_day", "check"]
    assert {step.trip_id for step in steps} == {trip_id}
    assert [len(step.changes["days"]) for step in steps if step.node == "draft_day"] == [1, 2]

    trip = read(agent, trip_id)
    assert planned(trip.state) == [stop_ids(1), stop_ids(2)]
    assert trip.question is None


def test_repairs_are_steps_too() -> None:
    agent = make_agent(TripWorld(drafts=[day(1), day(2, errors=1)], repairs=[day(2)]))
    steps = reply(agent, start(agent)[0].trip_id, CONFIRM)
    assert nodes(steps)[-3:] == ["check", "repair", "check"]


def test_step_arrives_before_the_next_one_starts() -> None:
    world = TripWorld()
    agent = make_agent(world)
    trip_id = start(agent)[0].trip_id

    async def requests_at_each_draft() -> list[int]:
        return [
            len(world.model.requests)
            async for step in agent.reply(trip_id, CONFIRM)
            if step.node == "draft_day"
        ]

    assert asyncio.run(requests_at_each_draft()) == [2, 3]  # the first request was understand


def test_step_without_changes_is_empty() -> None:
    agent = make_agent(TripWorld(understand=[understood(destination="Gooa")]))
    [step] = reply(agent, start(agent)[0].trip_id, CONFIRM)  # nothing to confirm, so ask again
    assert (step.node, step.changes) == ("confirm", {})


def test_every_trip_has_its_own_random_id() -> None:
    agent = make_agent(TripWorld())
    first, second = start(agent, "Goa")[0].trip_id, start(agent, "Goa again")[0].trip_id
    # Version 4 is random, so nobody can guess the ID of another trip.
    assert {UUID(first).version, UUID(second).version} == {4}
    reply(agent, first, CONFIRM)
    assert len(read(agent, first).state["days"]) == 2
    assert read(agent, second).state["days"] == []
    assert read(agent, second).state["conversation"][0].text == "Goa again"


def test_another_agent_can_continue_the_trip(caplog: pytest.LogCaptureFixture) -> None:
    """As after a restart. Only the checkpointer is the same."""
    checkpointer = InMemorySaver(serde=make_serializer())
    trip_id = start(make_agent(TripWorld(), checkpointer))[0].trip_id
    agent = make_agent(TripWorld(), checkpointer)
    reply(agent, trip_id, CONFIRM)
    assert planned(read(agent, trip_id).state) == [stop_ids(1), stop_ids(2)]
    assert "msgpack" not in caplog.text


def test_place_question_takes_a_correction_too() -> None:
    agent = make_agent(TripWorld(understand=[understood(), understood(days=3)]))
    trip_id = start(agent)[0].trip_id
    steps = reply(agent, trip_id, DetailsReply(text="3 days"))
    assert nodes(steps) == ["confirm", "understand", "find_location"]
    assert "3 days" in read(agent, trip_id).question.text


# Replies that cannot be used


def test_unknown_trip() -> None:
    agent = make_agent(TripWorld())
    with pytest.raises(TripNotFoundError):
        read(agent, "unknown")
    with pytest.raises(TripNotFoundError):
        reply(agent, "unknown", CONFIRM)
    with pytest.raises(TripNotFoundError):  # and the failed reply did not create it
        read(agent, "unknown")


@pytest.mark.parametrize("answer", [CONFIRM, SKIP])
def test_finished_trip_takes_no_reply(answer: DetailsReply | PlaceReply) -> None:
    agent = make_agent(TripWorld())
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    before = read(agent, trip_id)
    with pytest.raises(UnexpectedReplyError, match="[a-z]"):  # with a message for the user
        reply(agent, trip_id, answer)
    assert read(agent, trip_id) == before


def test_failed_trip_takes_no_reply() -> None:
    agent = make_agent(TripWorld(understand=[BROKEN]))
    trip_id = start(agent)[0].trip_id
    with pytest.raises(UnexpectedReplyError):
        reply(agent, trip_id, SKIP)


@pytest.mark.parametrize(
    ("budget", "wrong", "right"), [(90_000, SKIP, CONFIRM), (None, CONFIRM, SKIP)]
)
def test_wrong_kind_of_reply_changes_nothing(
    budget: int | None, wrong: DetailsReply | PlaceReply, right: DetailsReply | PlaceReply
) -> None:
    agent = make_agent(TripWorld(understand=[understood(budget_inr=budget)]))
    trip_id = start(agent)[0].trip_id
    before = read(agent, trip_id)
    with pytest.raises(UnexpectedReplyError, match="[a-z]"):
        reply(agent, trip_id, wrong)
    assert read(agent, trip_id) == before
    assert reply(agent, trip_id, right) != []
    assert call_types(read(agent, trip_id).state)[0] == "TripRequest"
