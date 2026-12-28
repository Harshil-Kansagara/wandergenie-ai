import asyncio
import json
from datetime import time

import pytest

from app.agent.day_planner import DayPlanner, PlannedDay
from app.agent.day_prompt_writer import DayPromptWriter
from app.agent.place_picker import PlacePicker
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_context import PlanContext
from app.enums.diet import Diet
from app.llm.errors import ModelCallError
from app.llm.fake_chat_model import FakeChatModel
from app.llm.structured_model import StructuredModel
from app.models.plan import Problem
from tests.helpers.llm_data import FAKE, make_client
from tests.helpers.plan_data import START, make_context, make_place, make_stop

SIGHTS = [make_place(f"s{number}") for number in range(6)]
FOODS = [make_place(f"f{number}", kind="restaurant") for number in range(3)]
PLACES = SIGHTS + FOODS
PROBLEM = Problem(day=1, check="opening_hours", message="s0 is closed.", severity="error")


def answer(*place_ids: str) -> str:
    """One stop an hour, from 09:00."""
    stops = [
        {"place_id": id_, "start": f"{hour:02}:00", "end": f"{hour:02}:30", "reason": "Quiet"}
        for hour, id_ in enumerate(place_ids, start=9)
    ]
    return json.dumps({"stops": stops})


def make_planner(**answers: str) -> tuple[DayPlanner, FakeChatModel]:
    model = FakeChatModel(answers={name: [text] for name, text in answers.items()})
    estimator = CostEstimator(COSTS)
    planner = DayPlanner(
        StructuredModel(make_client(model), FAKE),
        PlacePicker(OpeningHoursReader(), estimator),
        DayPromptWriter(estimator),
    )
    return planner, model


def ids(planned: PlannedDay) -> list[str]:
    return [stop.place_id for stop in planned.day.stops]


def draft(text: str, context: PlanContext, day: int = 1) -> PlannedDay:
    planner, _ = make_planner(DayDraft=text)
    return asyncio.run(planner.draft(day, context))


def repair(text: str, *before: str) -> PlannedDay:
    context = make_context([make_stop(id_) for id_ in before], places=PLACES)
    planner, _ = make_planner(DayRepair=text)
    return asyncio.run(planner.repair(1, [PROBLEM], context))


def test_code_adds_the_date() -> None:
    planned = draft(answer("s1"), make_context([make_stop("s0")], places=PLACES), day=2)
    assert planned.day.date == START.replace(day=START.day + 1)
    assert planned.day.stops[0].start == time(9)
    assert [call.answer_type for call in planned.calls] == ["DayDraft"]


def test_short_ids_become_real_ones() -> None:
    context = make_context([], places=PLACES)
    estimator = CostEstimator(COSTS)
    offered = PlacePicker(OpeningHoursReader(), estimator).pick(1, context)
    assert ids(draft(answer("2", "1"), context)) == [offered[1].id, offered[0].id]
    assert {"1", "2"}.isdisjoint(ids(repair(answer("1", "2"), "s0", "s1")))


def test_number_outside_the_list_is_an_invented_place() -> None:
    assert ids(draft(answer("1", "99"), make_context([], places=PLACES)))[1] == "99"


def test_stops_are_in_order_of_time() -> None:
    late_first = json.loads(answer("s1", "s2"))
    late_first["stops"].reverse()
    context = make_context([], places=PLACES)
    assert ids(draft(json.dumps(late_first), context)) == ["s1", "s2"]


def test_place_is_used_once_a_day() -> None:
    assert ids(draft(answer("s1", "f1", "s1"), make_context([], places=PLACES))) == ["s1", "f1"]


def test_sight_of_another_day_is_removed_but_a_restaurant_may_repeat() -> None:
    context = make_context([make_stop("s0"), make_stop("f0")], places=PLACES)
    assert ids(draft(answer("s0", "s1", "f0"), context, day=2)) == ["s1", "f0"]


def test_reason_for_a_meal_comes_from_code() -> None:
    """The model once wrote that a cafe suits vegetarians, and the map did not say so."""
    context = make_context([], places=PLACES, diet={Diet.VEGETARIAN})
    planned = draft(answer("s1", "f1"), context)
    assert [stop.reason for stop in planned.day.stops] == [
        "Quiet",
        "Vegetarian: not stated, so ask before you go.",
    ]


def test_reason_for_a_meal_comes_from_code_after_a_repair_too() -> None:
    assert [stop.reason for stop in repair(answer("s1", "f1"), "s0").day.stops] == [
        "Quiet",
        "A place to eat.",
    ]


def test_invented_place_stays_for_the_checks() -> None:
    assert ids(draft(answer("node/99"), make_context([], places=PLACES))) == ["node/99"]


def test_day_without_places_needs_no_model() -> None:
    planner, model = make_planner()
    planned = asyncio.run(planner.draft(1, make_context([], places=[])))
    assert (planned.day.date, planned.day.stops, planned.calls) == (START, [], [])
    assert model.requests == []


def test_repair_returns_the_new_day() -> None:
    planned = repair(answer("s1", "s2"), "s0", "s2")
    assert ids(planned) == ["s1", "s2"]
    assert [call.answer_type for call in planned.calls] == ["DayRepair"]


def test_repair_that_only_removes_stops_is_not_used() -> None:
    planned = repair(answer("s2"), "s0", "s2")
    assert ids(planned) == ["s0", "s2"]
    assert len(planned.calls) == 1  # it is paid for all the same


def test_invented_stop_of_the_old_day_may_be_removed() -> None:
    """A real repair with one stop less was thrown away, because the old day had a wrong ID."""
    assert ids(repair(answer("s1", "s2"), "s1", "s2", "node/99")) == ["s1", "s2"]


def test_invented_stop_does_not_hide_a_removed_one() -> None:
    assert ids(repair(answer("s1", "node/99"), "s1", "s2")) == ["s1", "s2"]


def test_repeated_stop_does_not_hide_a_removed_one() -> None:
    assert ids(repair(answer("s2", "s2"), "s0", "s2")) == ["s0", "s2"]


def test_failure_reaches_the_caller() -> None:
    with pytest.raises(ModelCallError):
        draft("not JSON", make_context([], places=PLACES))
