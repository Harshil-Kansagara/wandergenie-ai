from dataclasses import replace
from datetime import date

import pytest

from app.checks.stop_count_check import StopCountCheck
from app.enums.diet import Diet
from app.enums.pace import Pace
from app.models.daily_weather import DailyWeather
from app.models.place import Place
from app.models.plan import Problem, Stop
from tests.helpers.plan_data import make_context, make_place, make_stop, make_weather

SIGHTS = [make_place(f"sight{number}") for number in range(1, 9)]
RESTAURANTS = [make_place(f"food{number}", kind="restaurant") for number in range(1, 6)]
BEACHES = [make_place(f"beach{number}", kind="beach", indoor=False) for number in range(1, 9)]


def stops(*place_ids: str) -> list[Stop]:
    return [make_stop(place_id) for place_id in place_ids]


def check(
    *days: list[Stop],
    places: list[Place],
    pace: Pace = Pace.NORMAL,
    weather: dict[date, DailyWeather | None] | None = None,
    diet: set[Diet] | None = None,
) -> list[Problem]:
    context = make_context(*days, places=places, pace=pace, weather=weather, diet=diet)
    return StopCountCheck().find_problems(context)


@pytest.mark.parametrize(
    ("pace", "minimum"), [(Pace.RELAXED, 4), (Pace.NORMAL, 5), (Pace.PACKED, 6)]
)
def test_minimum_depends_on_the_pace(pace: Pace, minimum: int) -> None:
    enough = ["food1", "food2", *(sight.id for sight in SIGHTS[: minimum - 2])]
    places = SIGHTS + RESTAURANTS
    assert check(stops(*enough), places=places, pace=pace) == []

    [problem] = check(stops(*enough[:-1]), places=places, pace=pace)
    assert problem.severity == "error"
    assert problem.check == "stop_count"
    assert problem.day == 1
    assert f"at least {minimum}" in problem.message


def test_empty_day_is_an_error() -> None:
    problems = check([], places=SIGHTS + RESTAURANTS)
    assert [problem.severity for problem in problems] == ["error", "error"]  # stops and meals


def test_same_place_twice_counts_once() -> None:
    day = stops("food1", "food2", "sight1", "sight2", "sight2")
    [problem] = check(day, places=SIGHTS + RESTAURANTS)
    assert problem.severity == "error"


def test_invented_place_is_left_to_the_known_places_check() -> None:
    day = stops("food1", "food2", "sight1", "sight2", "node/99")
    assert check(day, places=SIGHTS + RESTAURANTS) == []


def test_short_day_is_a_warning_when_every_suitable_place_is_used() -> None:
    day = stops("sight1", "sight2", "food1", "food2")
    [problem] = check(day, places=SIGHTS[:2] + RESTAURANTS)
    assert problem.severity == "warning"
    assert problem.check == "stop_count"
    assert problem.day == 1
    assert "4 stops" in problem.message


def test_day_must_use_the_few_places_there_are() -> None:
    [problem] = check(stops("food1", "food2"), places=SIGHTS[:2] + RESTAURANTS)
    assert problem.severity == "error"
    assert "at least 4" in problem.message


def test_sights_of_other_days_cannot_be_used_again() -> None:
    first = stops("sight1", "sight2", "sight3", "food1", "food2")
    second = stops("sight4", "food3", "food4")
    [problem] = check(first, second, places=SIGHTS[:4] + RESTAURANTS)
    assert (problem.day, problem.severity) == (2, "warning")


def test_restaurants_of_other_days_can_be_used_again() -> None:
    first = stops("sight1", "sight2", "sight3", "food1", "food2")
    second = stops("sight4", "sight5", "sight6")
    problems = check(first, second, places=SIGHTS[:6] + RESTAURANTS[:2])
    assert [(p.day, p.severity) for p in problems] == [(2, "error"), (2, "error")]


@pytest.mark.parametrize(
    ("other_day", "severity"),
    [
        pytest.param(0.0, "warning", id="outdoor places wait for the dry day"),
        pytest.param(35.0, "error", id="every day is wet"),
    ],
)
def test_outdoor_places_on_a_wet_day(other_day: float, severity: str) -> None:
    enough = stops("sight3", "sight4", "sight5", "sight6", "sight7", "food1", "food2")
    problems = check(
        stops("sight1", "sight2", "food1", "food2"),
        enough,
        places=SIGHTS[:7] + BEACHES + RESTAURANTS,
        weather=make_weather(35.0, other_day),
    )
    assert [(p.day, p.severity) for p in problems] == [(1, severity)]


def test_day_without_any_places_is_a_warning() -> None:
    assert [problem.severity for problem in check([], places=[])] == ["warning", "warning"]


# Meals. Each day has enough stops, so that is not a problem.

ENOUGH = ("sight1", "sight2", "sight3", "sight4", "sight5")


@pytest.mark.parametrize("meals", [[], ["food1"], ["food1", "food1"]])
def test_day_needs_two_different_places_to_eat(meals: list[str]) -> None:
    [problem] = check(stops(*ENOUGH, *meals), places=SIGHTS + RESTAURANTS)
    assert (problem.day, problem.check, problem.severity) == (1, "stop_count", "error")
    assert f"eat on this day: {len(set(meals))}. Plan at least 2" in problem.message


def test_cafe_is_a_place_to_eat() -> None:
    cafe = make_place("cafe", kind="cafe")
    assert check(stops(*ENOUGH, "food1", "cafe"), places=[*SIGHTS, *RESTAURANTS, cafe]) == []


@pytest.mark.parametrize(("meals", "restaurants"), [([], 0), (["food1"], 1)])
def test_missing_meal_is_a_warning_without_more_restaurants(
    meals: list[str], restaurants: int
) -> None:
    [problem] = check(stops(*ENOUGH, *meals), places=SIGHTS + RESTAURANTS[:restaurants])
    assert problem.severity == "warning"
    assert "too few suitable restaurants" in problem.message


def test_day_must_use_the_only_restaurant() -> None:
    [problem] = check(stops(*ENOUGH), places=SIGHTS + RESTAURANTS[:1])
    assert problem.severity == "error"
    assert "at least 1" in problem.message


@pytest.mark.parametrize(("option", "severity"), [({Diet.VEGAN: False}, "warning"), ({}, "error")])
def test_restaurant_that_states_no_to_the_diet_is_not_available(
    option: dict[Diet, bool], severity: str
) -> None:
    other = make_place("other", kind="restaurant", diet_options=option)
    places = [*SIGHTS, RESTAURANTS[0], other]
    [problem] = check(stops(*ENOUGH, "food1"), places=places, diet={Diet.VEGAN})
    assert problem.severity == severity


def test_planned_restaurant_that_states_no_is_not_a_meal() -> None:
    grill = make_place("grill", kind="restaurant", diet_options={Diet.VEGAN: False})
    day = stops(*ENOUGH, "food1", "grill")
    [problem] = check(day, places=[*SIGHTS, *RESTAURANTS, grill], diet={Diet.VEGAN})
    assert problem.severity == "error"
    assert check(day, places=[*SIGHTS, *RESTAURANTS, grill]) == []  # without a diet it is fine


def test_restaurants_that_state_no_do_not_make_a_short_day_an_error() -> None:
    grill = make_place("grill", kind="restaurant", diet_options={Diet.VEGAN: False})
    day = stops("sight1", "sight2", "food1")
    problems = check(day, places=[*SIGHTS[:2], *RESTAURANTS[:1], grill], diet={Diet.VEGAN})
    assert [problem.severity for problem in problems] == ["warning", "warning"]


def test_unwanted_places_are_not_asked_for() -> None:
    """The planner does not offer them, so it could never repair such an error."""
    day = stops("sight1", "sight2", "food1")
    context = make_context(day, places=SIGHTS[:3] + RESTAURANTS[:2])
    assert len(StopCountCheck().find_problems(context)) == 2
    unwanted = replace(context, unwanted={"sight3", "food2"})
    problems = StopCountCheck().find_problems(unwanted)
    assert [problem.severity for problem in problems] == ["warning", "warning"]


def test_unwanted_place_still_counts_on_a_day_that_has_it() -> None:
    """The user may not want it on another day, and this day is locked."""
    day = stops("sight1", "sight2", "sight3", "food1", "food2")
    context = make_context(day, places=SIGHTS[:3] + RESTAURANTS[:2])
    unwanted = replace(context, unwanted={"sight3", "food2"})
    assert StopCountCheck().find_problems(unwanted) == []
