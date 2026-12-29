"""Changing the budget, the food needs, the start date or the length of a finished plan."""

import asyncio
from datetime import date
from typing import Any

import pytest

from app.agent.trip_agent import SavedTrip, TripAgent
from app.enums.diet import Diet
from app.models.plan import DayPlan
from app.storage.trip_store import InMemoryTripStore
from tests.helpers.trip_data import (
    BROKEN,
    DRY,
    WET,
    TripWorld,
    call_types,
    day,
    day_with,
    edit,
    planned,
    stop_ids,
    understood,
)
from tests.helpers.trip_runs import change, find, finish, make_agent, nodes, read, resume

# Food is ₹2,400 for 2 days, and the museums of each day are ₹300. An error is more than 20% over.
LOW_BUDGET = edit("budget", budget_inr=2450)
VEGAN = edit("diet", add_diet=["vegan"])
WITH_BEACH = ["beach", "2a", "2b", "lunch", "dinner"]
WITH_GRILL = ["2a", "2b", "2c", "lunch", "grill"]


def run(world: TripWorld) -> tuple[SavedTrip, SavedTrip, TripAgent]:
    """Plan a trip and change it. Return the trip before and after."""
    agent = make_agent(world)
    trip_id = finish(agent)
    before = read(agent, trip_id)
    change(agent, trip_id)
    return before, read(agent, trip_id), agent


def make_world(
    answer: str, *drafts: str, repairs: list[Any] | None = None, **values: Any
) -> TripWorld:
    """drafts: the days of the first plan, and then the days that the edit adds."""
    days = values.pop("days", 2)
    return TripWorld(
        understand=[understood(days=days)],
        drafts=list(drafts) or [day(number) for number in range(1, days + 1)],
        edits=[answer],
        repairs=repairs,
        **values,
    )


def dates(days: list[DayPlan]) -> list[date]:
    return [day.date for day in days]


def new_calls(before: SavedTrip, after: SavedTrip) -> list[str]:
    return call_types(after.state)[len(before.state["calls"]) :]


# Budget


def test_higher_budget_changes_no_day() -> None:
    before, after, _ = run(make_world(edit("budget", budget_inr=200_000)))
    assert after.state["request"].budget_inr == 200_000
    assert after.state["days"] == before.state["days"]
    assert new_calls(before, after) == ["EditRequest"]
    assert after.state["previous"].request.budget_inr == 90_000


def test_lower_budget_makes_a_day_cheaper() -> None:
    repair = day_with("beach", "1a", "1b", "lunch", "dinner")
    before, after, _ = run(make_world(LOW_BUDGET, repairs=[repair]))
    assert planned(after.state) == [["beach", "1a", "1b", "lunch", "dinner"], stop_ids(2)]
    assert after.state["edit_notes"] == ["We also changed day 1 to solve a problem."]
    assert not any(problem.severity == "error" for problem in after.state["problems"])
    assert new_calls(before, after) == ["EditRequest", "DayRepair"]


def test_another_day_is_tried_when_the_first_does_not_get_cheaper() -> None:
    before, after, _ = run(make_world(LOW_BUDGET, repairs=[day(9), day_with(*WITH_BEACH)]))
    assert planned(after.state) == [stop_ids(1), WITH_BEACH]
    assert new_calls(before, after).count("DayRepair") == 2


def test_new_budget_stays_when_the_plan_cannot_follow_it() -> None:
    # Food is ₹4,800 for 4 days, and the museums are ₹1,200.
    world = make_world(edit("budget", budget_inr=4850), repairs=[day(9)], days=4)
    before, after, _ = run(world)
    assert after.state["days"] == before.state["days"]
    assert after.state["request"].budget_inr == 4850
    assert [p.check for p in after.state["problems"] if p.severity == "error"] == ["budget"]
    assert new_calls(before, after).count("DayRepair") == 3  # never more for one edit


# Food needs


def test_new_diet_repairs_only_the_day_that_does_not_suit_it() -> None:
    repair = day_with("2a", "2b", "2c", "lunch", "green")
    world = make_world(VEGAN, day(1), day_with(*WITH_GRILL), repairs=[repair])
    _, after, _ = run(world)
    assert planned(after.state) == [stop_ids(1), ["2a", "2b", "2c", "lunch", "green"]]
    assert world.places.diets == [set(), {Diet.VEGAN}]
    assert "green" in after.state["places"]


def test_reasons_of_all_meals_follow_the_new_diet() -> None:
    before, after, _ = run(make_world(VEGAN))
    for old, new in zip(before.state["days"], after.state["days"], strict=True):
        assert [stop.reason for stop in new.stops[:3]] == [stop.reason for stop in old.stops[:3]]
        assert all(stop.reason.startswith("Vegan: not stated") for stop in new.stops[3:])


def test_failed_search_for_the_new_diet_is_explained() -> None:
    world = make_world(VEGAN)
    agent = make_agent(world)
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    world.places.fail = True
    change(agent, trip_id)
    after = read(agent, trip_id).state
    assert after["request"].diet == {Diet.VEGAN}
    assert after["places"] == before["places"]
    assert "could not search for more restaurants" in after["edit_notes"][-1]


@pytest.mark.parametrize(
    ("values", "left"),
    [
        ({"add_other_diet": ["nut allergy"]}, ["Jain", "nut allergy"]),
        ({"remove_diet": ["vegan"], "remove_other_diet": [1]}, []),
    ],
)
def test_no_new_search_without_a_new_diet(values: dict[str, Any], left: list[str]) -> None:
    """The map does not know other food needs, and fewer needs do not make a restaurant worse."""
    world = TripWorld(
        understand=[understood(add_diet=["vegan"], add_other_diet=["Jain"])],
        edits=[edit("diet", **values)],
    )
    _, after, _ = run(world)
    assert len(world.places.diets) == 1
    assert after.state["request"].other_diet == left


def test_allergy_stays_when_the_model_only_returns_the_new_need() -> None:
    """The user had a nut allergy, and says: "we are Jain too"."""
    world = TripWorld(
        understand=[understood(add_other_diet=["nut allergy"])],
        edits=[edit("diet", add_other_diet=["Jain"])],
    )
    _, after, _ = run(world)
    assert after.state["request"].other_diet == ["nut allergy", "Jain"]
    assert after.state["edit_notes"] == ["Food needs that apply now: nut allergy, Jain."]
    [warning] = [p.message for p in after.state["problems"] if p.check == "diet"]
    assert "nut allergy, Jain" in warning


def test_removed_need_is_named() -> None:
    world = TripWorld(
        understand=[understood(add_diet=["vegan"], add_other_diet=["nut allergy", "Jain"])],
        edits=[edit("diet", remove_diet=["vegan"], remove_other_diet=[2])],
    )
    _, after, _ = run(world)
    assert after.state["edit_notes"] == [
        "Food needs that apply now: nut allergy.",
        "Food needs that no longer apply: vegan, Jain.",
    ]


# Start date


def test_new_start_date_moves_every_day_and_gets_new_weather() -> None:
    world = make_world(edit("start_date", change_by=1), rain=[DRY, DRY, DRY])
    before, after, _ = run(world)
    assert dates(after.state["days"]) == [date(2027, 1, 5), date(2027, 1, 6)]
    assert [weather.date for weather in after.state["forecast"]] == dates(after.state["days"])
    assert planned(after.state) == planned(before.state)
    assert (world.weather.requests, new_calls(before, after)) == (2, ["EditRequest"])


def test_only_the_day_that_gets_rain_is_repaired() -> None:
    world = make_world(
        edit("start_date", change_by=1),
        day(1),
        day_with(*WITH_BEACH),
        repairs=[day(2)],
        rain=[DRY, DRY, WET],
    )
    _, after, _ = run(world)
    assert planned(after.state) == [stop_ids(1), stop_ids(2)]


def test_dates_change_also_without_a_forecast() -> None:
    world = make_world(edit("start_date", change_by=1))
    agent = make_agent(world)
    trip_id = finish(agent)
    world.weather.fail = True
    change(agent, trip_id)
    state = read(agent, trip_id).state
    assert dates(state["days"]) == [date(2027, 1, 5), date(2027, 1, 6)]
    # The old forecast still knows the first of the two days.
    assert any("no weather forecast for day(s) 2" in p.message for p in state["problems"])


# Length


@pytest.mark.parametrize(
    ("values", "left", "first_date", "notes"),
    [
        ({"total_days": 2}, [1, 2], date(2027, 1, 4), []),
        ({"days": [2]}, [1, 3], date(2027, 1, 4), []),
        (
            {"days": [1]},
            [2, 3],
            date(2027, 1, 5),
            ["Without its first day, the trip now starts on Tuesday 5 January 2027."],
        ),
        (
            {"days": [1, 2]},
            [3],
            date(2027, 1, 6),
            ["Without its first 2 days, the trip now starts on Wednesday 6 January 2027."],
        ),
    ],
)
def test_removed_days_need_no_model(
    values: dict[str, Any], left: list[int], first_date: date, notes: list[str]
) -> None:
    world = make_world(edit("length", **values), days=3, rain=[DRY] * 3)
    before, after, _ = run(world)
    assert planned(after.state) == [stop_ids(number) for number in left]
    assert after.state["request"].days == len(left)
    assert dates(after.state["days"])[0] == first_date == after.state["request"].start_date
    assert after.state["edit_notes"] == notes
    assert new_calls(before, after) == ["EditRequest"]
    assert world.weather.requests == 1  # these dates already have a forecast


def test_new_days_come_at_the_end_and_get_weather() -> None:
    drafts = [day(number) for number in range(1, 5)]
    world = make_world(edit("length", change_by=2), *drafts, rain=[DRY] * 4)
    before, after, _ = run(world)
    assert planned(after.state) == [stop_ids(number) for number in range(1, 5)]
    assert after.state["days"][:2] == before.state["days"]
    assert len(after.state["forecast"]) == 4
    assert new_calls(before, after) == ["EditRequest", "DayDraft", "DayDraft"]


def test_only_a_new_day_with_an_error_is_repaired() -> None:
    drafts = [day(1), day(2), day(3, errors=1)]
    world = make_world(edit("length", total_days=3), *drafts, repairs=[day(3)], rain=[DRY] * 3)
    before, after, _ = run(world)
    assert planned(after.state) == [stop_ids(1), stop_ids(2), stop_ids(3)]
    assert new_calls(before, after) == ["EditRequest", "DayDraft", "DayRepair"]


def test_list_shows_the_new_length() -> None:
    store = InMemoryTripStore()
    agent = make_agent(make_world(edit("length", total_days=1)), store=store)
    trip_id = finish(agent)
    change(agent, trip_id)
    assert find(store, trip_id) == ("1 day in Goa", "finished")


# Stopped halfway, and undo


def test_new_day_that_failed_can_be_continued() -> None:
    drafts = [day(1), day(2), day(3), BROKEN, BROKEN, day(4)]
    world = make_world(edit("length", total_days=4), *drafts, rain=[DRY] * 4)
    before, stopped, agent = run(world)
    assert (stopped.is_unfinished, stopped.state["days"]) == (True, before.state["days"])
    assert nodes(resume(agent, stopped.trip_id))[0] == "plan_edit_day"
    after = read(agent, stopped.trip_id)
    assert planned(after.state) == [stop_ids(number) for number in range(1, 5)]
    assert new_calls(before, after).count("DayDraft") == 3  # with the failed one


def test_failed_repair_can_be_continued() -> None:
    repair = day_with("beach", "1a", "1b", "lunch", "dinner")
    before, stopped, agent = run(make_world(LOW_BUDGET, repairs=[BROKEN, BROKEN, repair]))
    assert (stopped.is_unfinished, stopped.state["days"]) == (True, before.state["days"])
    assert stopped.state["request"].budget_inr == 90_000
    assert nodes(resume(agent, stopped.trip_id)) == ["repair_edit", "check_edit", "finish_edit"]
    assert read(agent, stopped.trip_id).state["request"].budget_inr == 2450


@pytest.mark.parametrize(
    "answer",
    [
        LOW_BUDGET,
        VEGAN,
        edit("start_date", change_by=1),
        edit("length", total_days=1),
        edit("length", days=[1]),
    ],
)
def test_undo_brings_everything_back(answer: str) -> None:
    before, after, agent = run(make_world(answer, repairs=[day(9)]))
    names = ("request", "forecast", "days", "problems", "unwanted")
    assert [after.state[name] for name in names] != [before.state[name] for name in names]
    undone = asyncio.run(agent.undo(after.trip_id)).state
    assert [undone[name] for name in names] == [before.state[name] for name in names]
