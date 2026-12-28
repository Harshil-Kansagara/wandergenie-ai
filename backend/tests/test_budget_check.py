from typing import Any

import pytest

from app.checks.budget_check import BudgetCheck
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS, CountryCosts
from app.models.plan import Problem, Stop
from tests.helpers.plan_data import GOA, make_context, make_place, make_stop

# Simple prices, so that a new price in the real table does not change these tests.
PRICES = CountryCosts(
    food_per_person_day=100,
    car_per_km=10,
    entry=50,
    free_kinds=frozenset({"beach", "restaurant"}),
)

MUSEUM = make_place("museum", kind="museum")
RESTAURANT = make_place("restaurant", kind="restaurant")
# Beaches are free. Each is about 13.3 km by road from the one before, which costs about 133.
NORTH = make_place("north", kind="beach", latitude=15.2)
MIDDLE = make_place("middle", kind="beach", latitude=15.1)
SOUTH = make_place("south", kind="beach", latitude=15.0)


def check(*days: list[Stop], budget: int | None, travellers: int | None = 2) -> list[Problem]:
    context = make_context(
        *days,
        places=[MUSEUM, RESTAURANT, NORTH, MIDDLE, SOUTH],
        budget_inr=budget,
        travellers=travellers,
    )
    return BudgetCheck(CostEstimator({"India": PRICES})).find_problems(context)


# How the result depends on the budget. Two people cost 200 for food and 100 for the museum.


@pytest.mark.parametrize("budget", [1000, 300])
def test_cost_within_the_budget_is_fine(budget: int) -> None:
    assert check([make_stop("museum")], budget=budget) == []


@pytest.mark.parametrize(
    ("budget", "severity"),
    [
        pytest.param(299, "warning", id="just over"),
        pytest.param(250, "warning", id="exactly 20% over"),
        pytest.param(249, "error", id="more than 20% over"),
    ],
)
def test_cost_over_the_budget(budget: int, severity: str) -> None:
    [problem] = check([make_stop("museum")], budget=budget)
    assert problem.severity == severity
    assert problem.check == "budget"
    assert problem.day is None
    assert problem.place_ids == []
    assert "300" in problem.message
    assert "estimated, using Indian prices" in problem.message
    assert "not flights or hotels" in problem.message


@pytest.mark.parametrize("budget", [100, 199])
def test_only_one_warning_when_food_alone_is_over_the_budget(budget: int) -> None:
    # The agent cannot make food cheaper, so this is not an error.
    [problem] = check([make_stop("museum")], budget=budget)
    assert problem.severity == "warning"
    assert problem.check == "budget"
    assert problem.day is None
    assert "budget is too small" in problem.message
    assert "200" in problem.message
    assert "estimated, using Indian prices" in problem.message
    assert "not flights or hotels" in problem.message


# What is part of the cost. The budget is just enough, so any other cost would be a problem.


def is_exact_cost(cost: int, *days: list[Stop], travellers: int = 2) -> bool:
    """Say if this budget is enough, and a budget of 1 less is not."""
    enough = check(*days, budget=cost, travellers=travellers)
    too_little = check(*days, budget=cost - 1, travellers=travellers)
    return enough == [] and len(too_little) == 1


def test_food_is_counted_for_every_day_even_without_stops() -> None:
    assert is_exact_cost(600, [], [], [])


def test_every_visit_has_an_entry_fee_for_each_person() -> None:
    assert is_exact_cost(600, [make_stop("museum")], [make_stop("museum")])


def test_restaurants_have_no_entry_fee() -> None:
    assert is_exact_cost(200, [make_stop("restaurant")])


@pytest.mark.parametrize(
    ("travellers", "cost"),
    [
        pytest.param(4, 534, id="one car"),  # 400 for food and 133.4 for the car
        pytest.param(5, 767, id="two cars"),  # 500 for food and 266.9 for the cars
    ],
)
def test_local_travel_is_paid_for_each_car(travellers: int, cost: int) -> None:
    stops = [make_stop("south", "10:00", "11:00"), make_stop("middle", "13:00", "14:00")]
    assert is_exact_cost(cost, stops, travellers=travellers)


def test_local_travel_follows_the_order_of_time() -> None:
    stops = [
        make_stop("south", "10:00", "11:00"),
        make_stop("north", "16:00", "17:00"),
        make_stop("middle", "13:00", "14:00"),
    ]
    assert is_exact_cost(367, stops, travellers=1)  # 100 for food and 266.9 for two trips


def test_travel_between_two_days_is_not_counted() -> None:
    assert is_exact_cost(400, [make_stop("south")], [make_stop("north")])


def test_unknown_place_costs_nothing() -> None:
    assert is_exact_cost(200, [make_stop("node/99")])


# When it cannot be checked


@pytest.mark.parametrize(
    "missing",
    [
        pytest.param({"budget": None}, id="no budget"),
        pytest.param({"budget": 1, "travellers": None}, id="no number of travellers"),
        pytest.param({"budget": None, "travellers": None}, id="both missing"),
    ],
)
def test_missing_information_is_one_warning(missing: dict[str, Any]) -> None:
    [problem] = check([make_stop("museum")], **missing)
    assert problem.severity == "warning"
    assert problem.check == "budget"
    assert problem.day is None
    assert problem.place_ids == []
    assert "not checked" in problem.message


@pytest.mark.parametrize("country", ["Portugal", None])
def test_country_without_costs_is_one_warning(country: str | None) -> None:
    location = GOA.model_copy(update={"country": country})
    context = make_context([], places=[], location=location, budget_inr=1, travellers=2)
    [problem] = BudgetCheck(CostEstimator({"India": PRICES})).find_problems(context)
    assert problem.severity == "warning"
    assert problem.day is None
    assert "not checked" in problem.message


def test_real_table_has_costs_for_india() -> None:
    assert GOA.country in COSTS
