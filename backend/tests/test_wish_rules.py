from dataclasses import replace
from typing import Any

import pytest

from app.agent.wish_rules import WishRules
from app.checks.budget_check import BudgetCheck
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.known_places_check import KnownPlacesCheck
from app.checks.plan_checker import PlanChecker
from app.checks.plan_context import PlanContext
from app.models.edit import EditRequest
from app.models.plan import DayPlan
from tests.helpers.plan_data import START, make_context, make_place, make_stop

ESTIMATOR = CostEstimator(COSTS)
RULES = WishRules(PlanChecker([KnownPlacesCheck(), BudgetCheck(ESTIMATOR)]), ESTIMATOR)
PLACES = [
    *(make_place(f"museum{number}") for number in range(1, 5)),
    make_place("beach", kind="beach"),
    make_place("far beach", kind="beach", latitude=15.6),  # about 11 km away
    make_place("cafe", kind="cafe"),
]


def wish(**values: Any) -> EditRequest:
    return EditRequest(kind="days", days=[1], **values)


def context(*days: list[str], unwanted: set[str] = frozenset(), **request: Any) -> PlanContext:
    stops = [[make_stop(id_) for id_ in ids] for ids in days]
    planned = make_context(*stops, places=PLACES, **({"travellers": 2} | request))
    return replace(planned, unwanted=unwanted)


def find_problem(edit: EditRequest, new: list[str], old: PlanContext) -> str | None:
    day = DayPlan(date=START, stops=[make_stop(id_) for id_ in new])
    return RULES.find_problem(day, 1, edit, old)


# Is the new day good enough?


def test_same_day_is_never_good_enough() -> None:
    old = context(["museum1"])
    assert "same as before" in find_problem(wish(wish="more romantic"), ["museum1"], old)
    assert find_problem(wish(wish="more romantic"), ["museum2"], old) is None


def test_new_reason_is_not_a_new_day_but_a_new_time_is() -> None:
    old = context(["museum1"])
    [stop] = old.days[0].stops
    for changes, is_same in (
        ({"reason": "Romantic"}, True),
        ({"end": stop.end.replace(12)}, False),
    ):
        day = DayPlan(date=START, stops=[stop.model_copy(update=changes)])
        assert (RULES.find_problem(day, 1, wish(wish="romantic"), old) is not None) == is_same


@pytest.mark.parametrize(
    ("new", "is_cheaper"),
    [
        (["museum1", "beach"], True),
        (["museum1", "museum3"], False),
        (["far beach", "beach"], False),
    ],
)
def test_cheaper_day_must_cost_less(new: list[str], is_cheaper: bool) -> None:
    old = context(["museum1", "museum2"])  # ₹200 for two visits
    problem = find_problem(wish(cheaper=True), new, old)
    assert (problem is None) == is_cheaper
    if problem:
        assert "the old day costs ₹200" in problem


def test_place_the_user_does_not_want_cannot_come_back() -> None:
    old = context(["museum1", "museum2"], unwanted={"museum1"})
    assert "does not want" in find_problem(wish(avoid_stops=[1]), ["museum1", "beach"], old)
    assert find_problem(wish(avoid_stops=[1]), ["museum2", "beach"], old) is None


def test_more_of_a_kind_must_be_more() -> None:
    old = context(["museum1", "beach"])
    more = wish(more_of=["museums"])
    assert find_problem(more, ["museum2", "beach"], old) == (
        "The new day does not have more museums than before."
    )
    assert find_problem(more, ["museum1", "museum2"], old) is None


def test_new_error_is_refused_but_an_old_one_is_not() -> None:
    old = context(["invented", "museum1"])
    assert find_problem(wish(wish="other"), ["invented", "museum2"], old) is None
    problem = find_problem(wish(wish="other"), ["invented", "invented too"], old)
    assert problem.startswith("The new day has a problem:")


def test_new_error_about_the_budget_of_the_trip_is_refused() -> None:
    old = context(["beach"], budget_inr=1200)  # exactly the food
    problem = find_problem(wish(wish="culture"), ["museum1", "museum2", "museum3"], old)
    assert "budget" in problem


def test_error_on_another_day_does_not_count() -> None:
    old = context(["museum1"], ["invented"])
    assert find_problem(wish(wish="other"), ["museum2"], old) is None


# Can planning again help at all?


@pytest.mark.parametrize(
    ("values", "days", "expected"),
    [
        ({"cheaper": True}, [["beach", "cafe"]], "already has no entry fees"),
        ({"cheaper": True}, [["museum1"]], None),
        ({"cheaper": True, "more_of": ["museums"]}, [["beach"]], None),
        ({"avoid_stops": [2]}, [["museum1"], ["museum4"]], "not on day 1"),
        ({"avoid_stops": [2]}, [["museum4"]], None),
        ({"more_of": ["beaches"]}, [["beach"], ["far beach"]], "found no more beaches"),
        ({"more_of": ["beaches"]}, [["beach"]], None),
        ({"more_of": ["cafes"]}, [["beach"], ["cafe"]], None),  # may be used on two days
        ({"more_of": ["churches"]}, [["beach"]], "found no more churches"),
        ({"more_of": ["romantic places"]}, [["beach"]], None),  # unknown, so the model may try
        ({"wish": "more romantic"}, [["beach"]], None),
    ],
)
def test_no_model_call_when_it_cannot_help(
    values: dict[str, Any], days: list[list[str]], expected: str | None
) -> None:
    obstacle = RULES.find_obstacle(1, wish(**values), context(*days, unwanted={"museum4"}))
    assert obstacle is None if expected is None else expected in obstacle


# Can code check the wish?


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"cheaper": True}, True),
        ({"avoid_stops": [1]}, True),
        ({"more_of": ["museums"]}, True),
        ({"more_of": ["romantic places"]}, False),
        ({"more_of": ["museums", "romantic places"]}, False),
        ({"wish": "more romantic"}, False),
    ],
)
def test_user_must_look_at_what_code_cannot_check(values: dict[str, Any], expected: bool) -> None:
    assert RULES.can_check(wish(**values), context(["museum1"])) == expected


def test_cost_without_prices_is_unknown() -> None:
    unknown = context(["museum1"], travellers=None)
    assert not RULES.can_check(wish(cheaper=True), unknown)
    assert RULES.find_obstacle(1, wish(cheaper=True), unknown) is None
    assert find_problem(wish(cheaper=True), ["museum2"], unknown) is None
