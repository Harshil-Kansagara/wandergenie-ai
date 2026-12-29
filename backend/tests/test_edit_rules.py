from datetime import date
from typing import Any

import pytest

from app.agent.edit_rules import EditRules
from app.enums.diet import Diet
from app.models.edit import EditRequest
from app.models.plan import DayPlan
from app.models.trip import TripRequest
from tests.helpers.plan_data import START, make_stop

RULES = EditRules(today=lambda: START)
TRIP = TripRequest(
    start_date=date(2027, 1, 10),
    days=3,
    budget_inr=5000,
    diet={Diet.VEGETARIAN},
    other_diet="nut allergy",
)
# The numbers of the stops are 1 to 4. The cafe is on two days.
DAYS = [
    DayPlan(date=START, stops=[make_stop(id_) for id_ in ids])
    for ids in (["fort", "cafe"], ["museum", "cafe"], ["beach"])
]


def complete(kind: str, **values: Any) -> EditRequest:
    return RULES.complete(EditRequest(kind=kind, **values), TRIP, DAYS)


def explain(kind: str, **values: Any) -> str | None:
    return RULES.find_problem(complete(kind, **values), TRIP, DAYS)


# What follows from the user's words


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"days": [3, 1, 3]}, [1, 3]),
        ({"avoid_stops": [3]}, [2]),  # "not the museum" also says which day
        ({"avoid_stops": [2]}, [1, 2]),
        ({"avoid_stops": [2], "days": [1]}, [1]),
        ({"wish": "more museums"}, []),
    ],
)
def test_days_to_change(values: dict[str, Any], expected: list[int]) -> None:
    assert complete("days", **values).days == expected


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"change_by": 1}, date(2027, 1, 11)),
        ({"change_by": -2}, date(2027, 1, 8)),
        ({"start_date": date(2027, 2, 1), "change_by": 5}, date(2027, 2, 1)),
        ({}, None),
    ],
)
def test_new_start_date(values: dict[str, Any], expected: date | None) -> None:
    assert complete("start_date", **values).start_date == expected


@pytest.mark.parametrize(
    ("values", "total", "removed"),
    [
        ({"total_days": 2}, 2, [3]),  # the last ones, unless the user names others
        ({"total_days": 1}, 1, [2, 3]),
        ({"change_by": -1}, 2, [3]),
        ({"days": [1]}, 2, [1]),
        ({"days": [1, 2], "change_by": -2}, 1, [1, 2]),
        ({"total_days": 5}, 5, []),
        ({"change_by": 2}, 5, []),
        ({"change_by": 1, "days": [2]}, 4, []),  # "a day after day 2" must not remove day 2
        ({}, None, []),
    ],
)
def test_new_length(values: dict[str, Any], total: int | None, removed: list[int]) -> None:
    edit = complete("length", **values)
    assert (edit.total_days, edit.days) == (total, removed)


@pytest.mark.parametrize(
    ("values", "diet", "other"),
    [
        ({"diet": {Diet.VEGAN}}, {Diet.VEGAN}, "nut allergy"),  # an allergy is never forgotten
        ({"other_diet": "Jain"}, {Diet.VEGETARIAN}, "Jain"),
        ({"other_diet": " "}, {Diet.VEGETARIAN}, None),  # empty means that it is gone
        ({"diet": set(), "other_diet": ""}, set(), None),
    ],
)
def test_new_food_needs(values: dict[str, Any], diet: set[Diet], other: str | None) -> None:
    edit = complete("diet", **values)
    assert (edit.diet, edit.other_diet) == (diet, other)


# What is possible


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("days", {"days": [2], "cheaper": True}),
        ("days", {"days": [1, 3], "wish": "a slow morning"}),
        ("days", {"avoid_stops": [3]}),
        ("days", {"days": [3], "more_of": ["museums"]}),
        ("budget", {"budget_inr": 3000}),
        ("diet", {"diet": {Diet.VEGAN}}),
        ("start_date", {"change_by": 1}),
        ("start_date", {"start_date": START}),  # today
        ("length", {"total_days": 14}),
        ("length", {"days": [2]}),
    ],
)
def test_possible_change_has_no_problem(kind: str, values: dict[str, Any]) -> None:
    assert explain(kind, **values) is None


@pytest.mark.parametrize(
    ("kind", "values", "expected"),
    [
        ("destination", {}, "start a new trip"),
        ("several", {}, "one change at a time"),
        ("none", {}, "make day 2 cheaper"),
        ("days", {"days": [5], "cheaper": True}, "has 3 days, so there is no day 5"),
        ("days", {"days": [0, 4], "cheaper": True}, "no day 0 or 4"),
        ("days", {"wish": "more museums"}, "Which day"),
        ("days", {"days": [2]}, "What should be different"),
        ("days", {"days": [2], "avoid_stops": [9]}, "not in the plan"),
        ("budget", {}, "new total budget"),
        ("budget", {"budget_inr": -5}, "new total budget"),
        ("budget", {"budget_inr": 5000}, "already ₹5,000"),
        ("diet", {}, "already like that"),
        ("diet", {"diet": {Diet.VEGETARIAN}}, "already like that"),
        ("start_date", {}, "such as Monday 11 January 2027"),
        ("start_date", {"change_by": 0}, "such as"),
        ("start_date", {"change_by": -10}, "is in the past"),
        ("start_date", {"start_date": date(2027, 1, 10)}, "already starts on"),
        ("length", {}, "How many days"),
        ("length", {"total_days": 3}, "already has 3 days"),
        ("length", {"total_days": 15}, "1 to 14 days"),
        ("length", {"total_days": 0}, "1 to 14 days"),
        ("length", {"change_by": -5}, "1 to 14 days"),
        ("length", {"days": [1, 2, 3]}, "1 to 14 days"),
        ("length", {"days": [7]}, "no day 7"),
        ("length", {"days": [1], "total_days": 1}, "only the new number"),
    ],
)
def test_impossible_change_is_explained(kind: str, values: dict[str, Any], expected: str) -> None:
    assert expected in explain(kind, **values)


def test_day_of_a_short_trip_is_explained_in_good_english() -> None:
    edit = EditRequest(kind="days", days=[2], cheaper=True)
    problem = RULES.find_problem(edit, TRIP, DAYS[:1])
    assert problem == "This trip has 1 day, so there is no day 2."
