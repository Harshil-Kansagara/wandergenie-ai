import pytest

from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import CountryCosts
from app.checks.plan_context import PlanContext
from tests.helpers.plan_data import GOA, make_context, make_place, make_stop

PRICES = CountryCosts(
    food_per_person_day=100, car_per_km=10, entry=50, free_kinds=frozenset({"beach"})
)
ESTIMATOR = CostEstimator({"India": PRICES})

MUSEUM = make_place("museum", kind="museum")
# Beaches are free. The two are about 13.3 km apart by road, which costs about 133.
NORTH = make_place("north", kind="beach", latitude=15.2)
SOUTH = make_place("south", kind="beach", latitude=15.1)
CONTEXT = make_context(
    [make_stop("museum")],
    [make_stop("south", "14:00", "15:00"), make_stop("north"), make_stop("node/99")],
    places=[MUSEUM, NORTH, SOUTH],
    travellers=2,
)


def test_food_is_for_every_person_and_day() -> None:
    assert ESTIMATOR.food(CONTEXT) == 400


def test_day_costs_entry_and_travel_without_food() -> None:
    museum_day, beach_day = CONTEXT.days
    assert ESTIMATOR.day_cost(museum_day, CONTEXT) == 100
    assert ESTIMATOR.day_cost(beach_day, CONTEXT) == pytest.approx(133, abs=1)


def test_free_places_depend_on_the_kind() -> None:
    assert ESTIMATOR.is_free(NORTH, CONTEXT)
    assert not ESTIMATOR.is_free(MUSEUM, CONTEXT)


def test_place_is_not_called_free_without_prices() -> None:
    abroad = make_context([], places=[], location=GOA.model_copy(update={"country": "Nepal"}))
    assert not ESTIMATOR.is_free(NORTH, abroad)


def test_total_is_food_and_every_day() -> None:
    assert ESTIMATOR.total(CONTEXT) == pytest.approx(633, abs=1)


@pytest.mark.parametrize(
    "context",
    [
        pytest.param(make_context([], places=[], travellers=None), id="travellers"),
        pytest.param(
            make_context(
                [], places=[], travellers=2, location=GOA.model_copy(update={"country": "Nepal"})
            ),
            id="no prices",
        ),
        pytest.param(
            make_context(
                [], places=[], travellers=2, location=GOA.model_copy(update={"country": None})
            ),
            id="no country",
        ),
    ],
)
def test_cost_is_none_when_something_is_unknown(context: PlanContext) -> None:
    assert ESTIMATOR.food(context) is None
    assert ESTIMATOR.day_cost(context.days[0], context) is None
    assert ESTIMATOR.total(context) is None
