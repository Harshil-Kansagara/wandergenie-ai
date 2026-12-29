"""Changing some days of a finished plan, and going back."""

import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.errors import CannotEditError, CannotResumeError, TripNotFoundError
from app.agent.serializer import make_serializer
from app.agent.trip_agent import SavedTrip, TripAgent
from app.models.call_record import CallRecord
from app.storage.trip_store import InMemoryTripStore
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
)

CHEAPER = edit("days", days=[2], cheaper=True)
FREE_IDS = ["beach", "2a", "2b", "lunch", "dinner"]  # one museum less
OTHER_IDS = ["9a", "9b", "9c", "lunch", "dinner"]  # costs the same
FREE_DAY, OTHER_DAY = day_with(*FREE_IDS), day_with(*OTHER_IDS)


def undo(agent: TripAgent, trip_id: str) -> SavedTrip:
    return asyncio.run(agent.undo(trip_id))


def count_calls(calls: list[CallRecord], answer_type: str) -> int:
    return sum(call.answer_type == answer_type for call in calls)


def test_only_the_named_day_changes() -> None:
    agent = make_agent(TripWorld(edits=[CHEAPER], new_days=[FREE_DAY]))
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    assert nodes(change(agent, trip_id)) == [
        *("read_edit", "prepare_edit", "plan_edit_day", "check_edit", "finish_edit"),
    ]

    trip = read(agent, trip_id)
    assert planned(trip.state) == [stop_ids(1), FREE_IDS]
    assert trip.state["days"][0] == before["days"][0]
    assert (trip.state["edit"], trip.state["edit_notes"]) == (None, [])
    assert trip.state["previous"].days == before["days"]
    assert not trip.is_unfinished


def test_day_that_is_not_good_enough_is_tried_once_more() -> None:
    world = TripWorld(edits=[CHEAPER], new_days=[OTHER_DAY, FREE_DAY])
    agent = make_agent(world)
    trip_id = finish(agent)
    change(agent, trip_id)
    assert planned(read(agent, trip_id).state)[1] == FREE_IDS
    first, second = [str(request) for request in world.model.requests[-2:]]
    assert "Your last answer did not work" not in first
    assert "Your last answer did not work: The new day costs about ₹300" in second


def test_old_day_stays_when_no_better_one_is_found() -> None:
    agent = make_agent(TripWorld(edits=[CHEAPER], new_days=[OTHER_DAY]))
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    change(agent, trip_id)
    state = read(agent, trip_id).state
    assert count_calls(state["calls"], "DayEdit") == 2
    [note] = state["edit_notes"]
    assert note.startswith("We kept the old day 2. The new day costs about ₹300")
    changed = {name for name in before if state[name] != before[name]}
    assert changed == {"calls", "edit_notes", "start_at"}  # so there is nothing new to undo


def test_one_edit_gets_at_most_three_second_tries() -> None:
    world = TripWorld(
        understand=[understood(days=5)],
        drafts=[day(number) for number in range(1, 6)],
        edits=[edit("days", days=[1, 2, 3, 4, 5], cheaper=True)],
        new_days=[day(9)],
    )
    agent = make_agent(world)
    trip_id = finish(agent)
    change(agent, trip_id)
    state = read(agent, trip_id).state
    assert count_calls(state["calls"], "DayEdit") == 5 + 3
    assert len(state["edit_notes"]) == 5


def test_one_day_can_change_while_another_stays() -> None:
    world = TripWorld(
        edits=[edit("days", days=[1, 2], cheaper=True)],
        new_days=[day(9), day(9), FREE_DAY],
    )
    agent = make_agent(world)
    trip_id = finish(agent)
    change(agent, trip_id)
    state = read(agent, trip_id).state
    assert planned(state) == [stop_ids(1), FREE_IDS]
    assert len(state["edit_notes"]) == 1


def test_wish_that_code_cannot_check_is_left_to_the_user() -> None:
    world = TripWorld(edits=[edit("days", days=[2], wish="more romantic")], new_days=[OTHER_DAY])
    agent = make_agent(world)
    trip_id = finish(agent)
    change(agent, trip_id, "make day 2 more romantic")
    state = read(agent, trip_id).state
    assert planned(state)[1] == OTHER_IDS
    assert "Please look at it" in state["edit_notes"][0]


def test_wish_that_cannot_be_met_costs_no_planning() -> None:
    world = TripWorld(edits=[edit("days", days=[2], more_of=["churches"])])
    agent = make_agent(world)
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    change(agent, trip_id, "more churches on day 2")
    state = read(agent, trip_id).state
    assert count_calls(state["calls"], "DayEdit") == 0
    assert state["edit_notes"] == ["We found no more churches for day 2."]
    assert (state["days"], state["previous"]) == (before["days"], None)


def test_saved_problems_are_about_the_new_plan() -> None:
    """The repair did not help, so the finished plan has an error. The edit solves it."""
    drafts, no_help = [day(1), day(2, errors=1)], [day(2, errors=1)]
    wish = edit("days", days=[2], wish="other places")
    agent = make_agent(TripWorld(drafts=drafts, repairs=no_help, edits=[wish], new_days=[FREE_DAY]))
    trip_id = finish(agent)
    assert [problem.day for problem in read(agent, trip_id).state["problems"]] == [2]
    change(agent, trip_id)
    state = read(agent, trip_id).state
    assert state["problems"] == []
    assert [problem.day for problem in state["previous"].problems] == [2]
    assert len(state["first_errors"]) == 1  # still about the first plan


# Places the user does not want


def test_unwanted_place_is_remembered_and_never_offered_again() -> None:
    # The numbers of the stops are 1 to 5 on day 1, and 6 to 8 are 2a to 2c.
    not_2a = edit("days", days=[2], avoid_stops=[6])
    new = day_with("9a", "2b", "2c", "lunch", "dinner")
    world = TripWorld(edits=[not_2a, CHEAPER], new_days=[new, FREE_DAY])
    agent = make_agent(world)
    trip_id = finish(agent)
    change(agent, trip_id, "not 2a")
    assert read(agent, trip_id).state["unwanted"] == {"2a"}
    assert "Place 2a (not in the list)" in str(world.model.requests[-1])

    # Now the model brings it back, two times.
    change(agent, trip_id)
    state = read(agent, trip_id).state
    assert planned(state)[1] == ["9a", "2b", "2c", "lunch", "dinner"]
    assert "does not want" in state["edit_notes"][0]
    assert "| Place 2a |" not in str(world.model.requests[-1])

    undone = undo(agent, trip_id).state
    assert undone["unwanted"] == set()
    assert planned(undone)[1] == stop_ids(2)


# An edit that stops halfway


def test_failed_edit_keeps_the_plan_and_the_days_that_are_done() -> None:
    both = edit("days", days=[1, 2], cheaper=True)
    free_1 = ["beach", "1a", "1b", "lunch", "dinner"]
    free_2 = ["2a", "2b", "lunch", "dinner"]
    world = TripWorld(
        understand=[understood(pace="relaxed")],
        edits=[both],
        new_days=[day_with(*free_1), BROKEN, BROKEN, day_with(*free_2)],
    )
    store = InMemoryTripStore()
    agent = make_agent(world, store=store)
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    change(agent, trip_id)
    stopped = read(agent, trip_id)
    assert (stopped.is_unfinished, stopped.state["days"]) == (True, before["days"])
    assert stopped.state["failure"].step == "plan_edit_day"
    assert find(store, trip_id)[1] == "unfinished"

    assert nodes(resume(agent, trip_id)) == ["plan_edit_day", "check_edit", "finish_edit"]
    assert planned(read(agent, trip_id).state) == [free_1, free_2]
    assert find(store, trip_id)[1] == "finished"


@pytest.mark.parametrize("node", ["read_edit", "prepare_edit", "plan_edit_day", "check_edit"])
def test_edit_continues_after_a_lost_connection(node: str) -> None:
    world = TripWorld(edits=[CHEAPER], new_days=[FREE_DAY])
    saver = InMemorySaver(serde=make_serializer())
    trip_id = finish(make_agent(world, saver))
    before = read(make_agent(world, saver), trip_id).state
    lose_connection(make_agent(world, saver), trip_id, node)

    agent = make_agent(world, saver)
    stopped = read(agent, trip_id)
    assert (stopped.is_unfinished, stopped.state["days"]) == (True, before["days"])
    resume(agent, trip_id)
    state = read(agent, trip_id).state
    assert planned(state) == [stop_ids(1), FREE_IDS]
    assert call_types(state).count("DayEdit") == 1  # nothing is paid for again


def lose_connection(agent: TripAgent, trip_id: str, node: str) -> None:
    async def run() -> None:
        steps = await agent.edit(trip_id, "make day 2 cheaper")
        async for step in steps:
            if step.node == node:
                await steps.aclose()

    asyncio.run(run())


# Undo


def test_undo_goes_back_and_a_second_undo_returns_the_change() -> None:
    world = TripWorld(edits=[CHEAPER], new_days=[FREE_DAY])
    agent = make_agent(world)
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    change(agent, trip_id)
    changed = read(agent, trip_id).state
    requests = len(world.model.requests)

    undone = undo(agent, trip_id)
    names = ("request", "forecast", "days", "problems", "unwanted")
    assert [undone.state[name] for name in names] == [before[name] for name in names]
    assert not undone.is_unfinished
    assert undo(agent, trip_id).state["days"] == changed["days"]
    assert len(world.model.requests) == requests


def test_plan_can_be_edited_after_undo() -> None:
    agent = make_agent(TripWorld(edits=[CHEAPER], new_days=[FREE_DAY]))
    trip_id = finish(agent)
    change(agent, trip_id)
    undo(agent, trip_id)
    change(agent, trip_id)
    assert planned(read(agent, trip_id).state)[1] == FREE_IDS


@pytest.mark.parametrize("is_failure", [True, False])
def test_undo_only_cancels_an_edit_that_stopped_halfway(is_failure: bool) -> None:
    """The earlier change is finished, so the user keeps it."""
    new_days = [FREE_DAY, BROKEN if is_failure else OTHER_DAY]
    store = InMemoryTripStore()
    agent = make_agent(TripWorld(edits=[CHEAPER], new_days=new_days), store=store)
    trip_id = finish(agent)
    change(agent, trip_id)
    if is_failure:
        change(agent, trip_id)
    else:
        lose_connection(agent, trip_id, "plan_edit_day")
    assert read(agent, trip_id).is_unfinished

    trip = undo(agent, trip_id)
    assert planned(trip.state)[1] == FREE_IDS
    assert (trip.is_unfinished, trip.state["edit"], trip.state["failure"]) == (False, None, None)
    assert "cancelled" in trip.state["edit_notes"][0]
    assert find(store, trip_id)[1] == "finished"
    with pytest.raises(CannotResumeError):
        resume(agent, trip_id)
    assert planned(undo(agent, trip_id).state)[1] == stop_ids(2)


def test_undo_needs_a_finished_plan_and_a_change() -> None:
    agent = make_agent(TripWorld(drafts=[day(1), BROKEN, BROKEN, day(2)]))
    with pytest.raises(TripNotFoundError):
        undo(agent, "unknown")
    trip_id = start(agent)[0].trip_id
    with pytest.raises(CannotEditError, match="answer it first"):
        undo(agent, trip_id)
    reply(agent, trip_id, CONFIRM)  # fails on day 2
    with pytest.raises(CannotEditError, match="continue it first"):
        undo(agent, trip_id)
    resume(agent, trip_id)
    before = read(agent, trip_id)
    with pytest.raises(CannotEditError, match="no change to undo"):
        undo(agent, trip_id)
    assert read(agent, trip_id) == before
