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
from app.agent.trip_agent import MAX_TYPED_ANSWERS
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
    day_with,
    edit,
    planned,
    stop_ids,
    understood,
)
from tests.helpers.trip_runs import (
    change,
    find,
    finish,
    make_agent,
    nodes,
    read,
    reply,
    resume,
    start,
    stop_after,
)


@pytest.fixture
def rate_limit() -> groq.RateLimitError:
    """The daily limit of Groq, which is free again in two hours."""
    request = httpx.Request("POST", "https://example.com")
    response = httpx.Response(429, headers={"retry-after": "7200"}, request=request)
    return groq.RateLimitError("limit", response=response, body=None)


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
    question_id = read(agent, trip_id).question_id

    async def requests_at_each_draft() -> list[int]:
        return [
            len(world.model.requests)
            async for step in await agent.reply(trip_id, question_id, CONFIRM)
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
    assert call_types(read(agent, trip_id).state)[0] == "TripReading"


# The checks come before the first step, so that the API can still answer with an error


def test_actions_that_are_not_possible_fail_before_the_first_step() -> None:
    """Nobody asks for a step here."""
    agent = make_agent(TripWorld())
    trip_id = start(agent)[0].trip_id
    question_id = read(agent, trip_id).question_id
    with pytest.raises(UnexpectedReplyError):
        asyncio.run(agent.reply(trip_id, question_id, SKIP))
    with pytest.raises(CannotEditError):
        asyncio.run(agent.edit(trip_id, "make day 2 cheaper"))
    with pytest.raises(CannotResumeError):
        asyncio.run(agent.resume(trip_id))
    with pytest.raises(TripNotFoundError):
        asyncio.run(agent.resume("unknown"))


def test_nothing_is_saved_or_paid_for_before_the_first_step() -> None:
    store, world = InMemoryTripStore(), TripWorld()
    agent = make_agent(world, store=store)
    asyncio.run(agent.start("new", "2 days in Goa"))
    assert asyncio.run(store.find(["new"])) == []
    assert world.model.requests == []


def test_error_does_not_contain_the_id() -> None:
    """The ID is enough to open a trip, and errors can end up in a log."""
    agent = make_agent(TripWorld())
    for action in (agent.read, agent.delete):
        with pytest.raises(TripNotFoundError) as caught:
            asyncio.run(action("whole-id"))
        assert str(caught.value) == "This trip was not found."


# Answers to an old question


def test_answer_to_an_old_question_is_refused() -> None:
    """The second click of a double click must not answer the next question."""
    world = TripWorld(understand=[understood(budget_inr=None), understood()])
    agent = make_agent(world)
    trip_id = start(agent)[0].trip_id
    old = read(agent, trip_id).question_id
    answer = DetailsReply(text="90000")
    reply(agent, trip_id, answer)

    before = read(agent, trip_id)
    assert before.question_id not in (old, None)
    with pytest.raises(UnexpectedReplyError, match="already answered"):
        asyncio.run(agent.reply(trip_id, old, answer))
    assert read(agent, trip_id) == before
    assert len(world.model.requests) == 2


def test_question_keeps_its_id_after_a_restart() -> None:
    checkpointer = InMemorySaver(serde=make_serializer())
    trip_id = start(make_agent(TripWorld(), checkpointer))[0].trip_id
    ids = {read(make_agent(TripWorld(), checkpointer), trip_id).question_id for _ in range(2)}
    assert len(ids) == 1
    assert None not in ids


def test_same_question_asked_again_has_a_new_id() -> None:
    agent = make_agent(TripWorld(understand=[understood(destination="Gooa")]))
    trip_id = start(agent)[0].trip_id
    first = read(agent, trip_id)
    reply(agent, trip_id, CONFIRM)  # nothing to confirm, so it asks again
    second = read(agent, trip_id)
    assert first.question == second.question
    assert first.question_id != second.question_id


def test_finished_trip_has_no_question_id() -> None:
    agent = make_agent(TripWorld())
    assert read(agent, finish(agent)).question_id is None


# Typed answers are free, so there is a maximum


def test_only_so_many_typed_answers_before_the_plan() -> None:
    world = TripWorld(understand=[understood()])
    agent = make_agent(world)
    trip_id = start(agent)[0].trip_id
    for _ in range(MAX_TYPED_ANSWERS):
        reply(agent, trip_id, DetailsReply(text="2 days"))
    before = read(agent, trip_id)
    for answer in (DetailsReply(text="2 days"), PlaceReply(new_destination="Jaipur")):
        with pytest.raises(UnexpectedReplyError, match="at most 5"):
            reply(agent, trip_id, answer)
    assert read(agent, trip_id) == before
    assert len(world.model.requests) == 1 + MAX_TYPED_ANSWERS

    reply(agent, trip_id, CONFIRM)  # the trip can still be planned
    assert len(read(agent, trip_id).state["days"]) == 2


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
    assert call_types(trip.state) == ["TripReading", *["DayDraft"] * 4]  # with the failed one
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
FREE_IDS = ["beach", "2a", "2b", "lunch", "dinner"]
FREE_DAY = day_with(*FREE_IDS)


def test_impossible_edit_is_explained_and_changes_nothing() -> None:
    store = InMemoryTripStore()
    agent = make_agent(
        TripWorld(edits=[edit("days", days=[5], cheaper=True), CHEAPER], new_days=[FREE_DAY]),
        store=store,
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
    assert "day 5" not in " ".join(read(agent, trip_id).state["edit_notes"])  # the old note is gone


def test_edit_that_failed_can_be_continued() -> None:
    agent = make_agent(TripWorld(edits=[BROKEN, BROKEN, CHEAPER], new_days=[FREE_DAY]))
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    change(agent, trip_id)
    stopped = read(agent, trip_id)
    assert (stopped.is_unfinished, stopped.state["days"]) == (True, before["days"])

    assert nodes(resume(agent, trip_id))[0] == "read_edit"
    trip = read(agent, trip_id)
    assert planned(trip.state)[1] == FREE_IDS
    assert not trip.is_unfinished


def test_new_edit_replaces_one_that_failed() -> None:
    """Otherwise the user would have to wait for a change they no longer want."""
    agent = make_agent(TripWorld(edits=[BROKEN, BROKEN, edit("budget", budget_inr=3000)]))
    trip_id = finish(agent)
    change(agent, trip_id, "make day 2 cheaper")
    change(agent, trip_id, "the budget is 3000")
    trip = read(agent, trip_id)
    assert trip.state["request"].budget_inr == 3000
    assert planned(trip.state) == [stop_ids(1), stop_ids(2)]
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
