import asyncio
from datetime import timedelta
from uuid import UUID

import groq
import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.errors import (
    CannotEditError,
    CannotResumeError,
    TripNotFoundError,
    UnexpectedReplyError,
)
from app.agent.serializer import make_serializer
from app.agent.trip_agent import SavedTrip, TripAgent, TripStep
from app.enums.edit_kind import EditKind
from app.models.conversation import DetailsReply, PlaceReply
from app.storage.errors import DatabaseError
from app.storage.trip_store import InMemoryTripStore
from tests.helpers.agent_data import make_state
from tests.helpers.plan_data import GOA
from tests.helpers.trip_data import (
    BROKEN,
    CONFIRM,
    NOW,
    SKIP,
    TripWorld,
    call_types,
    day,
    edit,
    planned,
    stop_ids,
    understood,
)


@pytest.fixture
def rate_limit() -> groq.RateLimitError:
    """The daily limit of Groq, which is free again in two hours."""
    request = httpx.Request("POST", "https://example.com")
    response = httpx.Response(429, headers={"retry-after": "7200"}, request=request)
    return groq.RateLimitError("limit", response=response, body=None)


def make_agent(
    world: TripWorld,
    checkpointer: InMemorySaver | None = None,
    store: InMemoryTripStore | None = None,
) -> TripAgent:
    checkpointer = checkpointer or InMemorySaver(serde=make_serializer())
    return TripAgent(world.graph, checkpointer, store or InMemoryTripStore())


def find(store: InMemoryTripStore, trip_id: str) -> tuple[str, str]:
    [trip] = asyncio.run(store.find([trip_id]))
    return trip.title, trip.status


def start(agent: TripAgent, words: str = "2 days in Goa") -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.start(words)]

    return asyncio.run(run())


def reply(agent: TripAgent, trip_id: str, answer: DetailsReply | PlaceReply) -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.reply(trip_id, answer)]

    return asyncio.run(run())


def resume(agent: TripAgent, trip_id: str) -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.resume(trip_id)]

    return asyncio.run(run())


def stop_after(agent: TripAgent, trip_id: str, node: str) -> None:
    """Confirm the trip, and close the connection when this node has finished."""

    async def run() -> None:
        steps = agent.reply(trip_id, CONFIRM)
        async for step in steps:
            if step.node == node:
                await steps.aclose()

    asyncio.run(run())


def change(agent: TripAgent, trip_id: str, words: str = "make day 2 cheaper") -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.edit(trip_id, words)]

    return asyncio.run(run())


def finish(agent: TripAgent) -> str:
    """Plan a trip, and return its ID."""
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    return trip_id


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


# Continuing a trip that stopped halfway

THREE_DAYS = understood(days=3)


def test_trip_that_failed_on_day_2_continues_with_day_2() -> None:
    drafts = [day(1), BROKEN, BROKEN, day(2), day(3)]  # two bad answers are one failed call
    world = TripWorld(understand=[THREE_DAYS], drafts=drafts)
    agent = make_agent(world)
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    stopped = read(agent, trip_id)
    assert (planned(stopped.state), stopped.is_unfinished) == ([stop_ids(1)], True)

    steps = resume(agent, trip_id)
    assert nodes(steps) == ["draft_day", "draft_day", "check"]
    trip = read(agent, trip_id)
    assert planned(trip.state) == [stop_ids(1), stop_ids(2), stop_ids(3)]
    assert (trip.state["failure"], trip.is_unfinished) == (None, False)
    assert call_types(trip.state) == ["TripRequest", *["DayDraft"] * 4]  # with the failed one
    assert world.places.searched == ["Goa"]


def test_first_errors_are_about_the_whole_plan_after_a_failure() -> None:
    """The part of the plan that was done is checked too, but it does not count."""
    drafts = [day(1), BROKEN, BROKEN, day(2, errors=1)]
    agent = make_agent(TripWorld(drafts=drafts, repairs=[day(2)]))
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    resume(agent, trip_id)
    state = read(agent, trip_id).state
    assert [problem.day for problem in state["first_errors"]] == [2]
    assert state["problems"] == []


@pytest.mark.parametrize("node", ["get_travel_data", "draft_day"])
def test_trip_continues_after_a_lost_connection(node: str) -> None:
    world = TripWorld()
    checkpointer = InMemorySaver(serde=make_serializer())
    trip_id = start(make_agent(world, checkpointer))[0].trip_id
    stop_after(make_agent(world, checkpointer), trip_id, node)

    agent = make_agent(world, checkpointer)
    assert read(agent, trip_id).is_unfinished
    resume(agent, trip_id)
    assert planned(read(agent, trip_id).state) == [stop_ids(1), stop_ids(2)]
    assert len(world.places.diets) == 1  # the places are not searched again


def test_failure_to_understand_can_be_tried_again() -> None:
    agent = make_agent(TripWorld(understand=[BROKEN, BROKEN, understood()]))
    trip_id = start(agent)[0].trip_id
    assert nodes(resume(agent, trip_id)) == ["understand", "find_location"]
    trip = read(agent, trip_id)
    assert (trip.question.kind, trip.is_unfinished) == ("place", False)
    assert [message.text for message in trip.state["conversation"]] == ["2 days in Goa"]


def test_failed_place_search_can_be_tried_again() -> None:
    world = TripWorld(places_fail=True)
    agent = make_agent(world)
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    world.places.fail = False
    assert nodes(resume(agent, trip_id))[0] == "get_travel_data"
    assert len(read(agent, trip_id).state["days"]) == 2


def test_failed_repair_can_be_tried_again() -> None:
    drafts = [day(1), day(2, errors=1)]
    agent = make_agent(TripWorld(drafts=drafts, repairs=[BROKEN, BROKEN, day(2)]))
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    assert nodes(resume(agent, trip_id)) == ["check", "repair", "check"]
    assert read(agent, trip_id).state["problems"] == []


def test_trip_can_fail_again() -> None:
    agent = make_agent(TripWorld(drafts=[day(1), BROKEN]))
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    resume(agent, trip_id)
    trip = read(agent, trip_id)
    assert trip.is_unfinished
    assert planned(trip.state) == [stop_ids(1)]


def test_failure_says_when_to_continue(rate_limit: Exception) -> None:
    agent = make_agent(TripWorld(drafts=[day(1), rate_limit]))
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    failure = read(agent, trip_id).state["failure"]
    assert (failure.step, failure.retry_at) == ("draft_day", NOW + timedelta(hours=2))


def test_only_a_trip_that_stopped_halfway_can_be_resumed() -> None:
    agent = make_agent(TripWorld())
    with pytest.raises(TripNotFoundError):
        resume(agent, "unknown")

    trip_id = start(agent)[0].trip_id
    waiting = read(agent, trip_id)
    with pytest.raises(CannotResumeError, match="waiting for your answer"):
        resume(agent, trip_id)
    assert read(agent, trip_id) == waiting

    reply(agent, trip_id, CONFIRM)
    finished = read(agent, trip_id)
    with pytest.raises(CannotResumeError, match="already finished"):
        resume(agent, trip_id)
    assert read(agent, trip_id) == finished


# The list of trips


def test_list_follows_the_trip() -> None:
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(), store=store)
    trip_id = start(agent)[0].trip_id
    assert find(store, trip_id) == ("2 days in Goa", "waiting")
    reply(agent, trip_id, CONFIRM)
    assert find(store, trip_id) == ("2 days in Goa", "finished")


def test_failed_trip_is_unfinished_until_it_is_resumed() -> None:
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(understand=[BROKEN, BROKEN, understood()]), store=store)
    trip_id = start(agent)[0].trip_id
    assert find(store, trip_id) == ("New trip", "unfinished")
    resume(agent, trip_id)
    assert find(store, trip_id) == ("2 days in Goa", "waiting")


def test_trip_with_a_lost_connection_is_unfinished() -> None:
    """Nothing can be saved after a crash, so it must be saved before."""
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(), store=store)
    trip_id = start(agent)[0].trip_id
    stop_after(agent, trip_id, "draft_day")
    assert find(store, trip_id) == ("2 days in Goa", "unfinished")


def test_resume_corrects_a_list_that_is_behind() -> None:
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(), store=store)
    trip_id = start(agent)[0].trip_id
    stop_after(agent, trip_id, "check")  # the last step, so the trip itself is finished
    assert find(store, trip_id)[1] == "unfinished"
    with pytest.raises(CannotResumeError):
        resume(agent, trip_id)
    assert find(store, trip_id)[1] == "finished"


def test_reply_that_cannot_be_used_does_not_change_the_list() -> None:
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(), store=store)
    trip_id = start(agent)[0].trip_id
    with pytest.raises(UnexpectedReplyError):
        reply(agent, trip_id, SKIP)
    assert find(store, trip_id)[1] == "waiting"


def test_deleted_trip_is_gone() -> None:
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(), store=store)
    trip_id, other = start(agent)[0].trip_id, start(agent)[0].trip_id
    asyncio.run(agent.delete(trip_id))
    assert [trip.id for trip in asyncio.run(store.find([trip_id, other]))] == [other]
    for action in (agent.read, agent.delete):
        with pytest.raises(TripNotFoundError):
            asyncio.run(action(trip_id))
    assert read(agent, other).question is not None


def test_delete_that_stopped_halfway_can_be_repeated(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(), store=store)
    trip_id = start(agent)[0].trip_id

    async def fail(_: str) -> bool:
        raise DatabaseError("lost")

    with monkeypatch.context() as patch:
        patch.setattr(store, "delete", fail)
        with pytest.raises(DatabaseError):
            asyncio.run(agent.delete(trip_id))
    asyncio.run(agent.delete(trip_id))
    assert asyncio.run(store.find([trip_id])) == []


# Changing a finished plan

CHEAPER = edit("days", days=[2], cheaper=True)


def test_edit_is_read_and_the_plan_stays() -> None:
    agent = make_agent(TripWorld(edits=[CHEAPER]))
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    assert nodes(change(agent, trip_id, " make day 2 cheaper ")) == ["read_edit"]

    state = read(agent, trip_id).state
    assert state["edit"].words == "make day 2 cheaper"
    assert (state["edit"].request.kind, state["edit"].request.days) == (EditKind.DAYS, [2])
    assert call_types(state) == [*call_types(before), "EditRequest"]
    changed = {"edit", "calls", "start_at"}
    assert {name for name in before if state[name] != before[name]} == changed


def test_impossible_edit_is_explained_and_changes_nothing() -> None:
    store = InMemoryTripStore()
    agent = make_agent(
        TripWorld(edits=[edit("days", days=[5], cheaper=True), CHEAPER]), store=store
    )
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    change(agent, trip_id, "make day 5 cheaper")

    state = read(agent, trip_id).state
    assert (state["days"], state["request"], state["edit"]) == (
        before["days"],
        before["request"],
        None,
    )
    assert state["edit_notes"] == ["This trip has 2 days, so there is no day 5."]
    assert find(store, trip_id)[1] == "finished"

    change(agent, trip_id)
    assert read(agent, trip_id).state["edit_notes"] == []  # the old note is gone


def test_edit_that_failed_can_be_continued() -> None:
    agent = make_agent(TripWorld(edits=[BROKEN, BROKEN, CHEAPER]))
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    change(agent, trip_id)
    stopped = read(agent, trip_id)
    assert (stopped.is_unfinished, stopped.state["days"]) == (True, before["days"])

    assert nodes(resume(agent, trip_id)) == ["read_edit"]
    trip = read(agent, trip_id)
    assert trip.state["edit"].request.days == [2]
    assert not trip.is_unfinished


def test_new_edit_replaces_one_that_failed() -> None:
    """Otherwise the user would have to wait for a change they no longer want."""
    agent = make_agent(TripWorld(edits=[BROKEN, BROKEN, edit("budget", budget_inr=3000)]))
    trip_id = finish(agent)
    change(agent, trip_id, "make day 2 cheaper")
    change(agent, trip_id, "the budget is 3000")
    trip = read(agent, trip_id)
    assert trip.state["edit"].words == "the budget is 3000"
    assert trip.state["failure"] is None


def test_only_a_finished_trip_can_be_edited() -> None:
    world = TripWorld(drafts=[day(1), BROKEN])
    agent = make_agent(world)
    with pytest.raises(TripNotFoundError):
        change(agent, "unknown")

    trip_id = start(agent)[0].trip_id
    waiting = read(agent, trip_id)
    with pytest.raises(CannotEditError, match="answer it first"):
        change(agent, trip_id)
    assert read(agent, trip_id) == waiting

    reply(agent, trip_id, CONFIRM)  # fails on day 2
    unfinished = read(agent, trip_id)
    with pytest.raises(CannotEditError, match="continue it first"):
        change(agent, trip_id)
    assert read(agent, trip_id) == unfinished
    assert "EditRequest" not in call_types(unfinished.state)


def test_empty_edit_costs_no_model_call() -> None:
    agent = make_agent(TripWorld())
    trip_id = finish(agent)
    before = read(agent, trip_id)
    with pytest.raises(CannotEditError, match="what you want to change"):
        change(agent, trip_id, "  ")
    assert read(agent, trip_id) == before


def test_reply_and_resume_do_not_fit_an_edited_trip() -> None:
    agent = make_agent(TripWorld(edits=[edit("several")]))
    trip_id = finish(agent)
    change(agent, trip_id)
    with pytest.raises(UnexpectedReplyError):
        reply(agent, trip_id, CONFIRM)
    with pytest.raises(CannotResumeError):
        resume(agent, trip_id)
