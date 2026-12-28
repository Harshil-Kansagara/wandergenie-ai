from datetime import date

import pytest

from app.checks.stop_count_check import StopCountCheck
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
) -> list[Problem]:
    context = make_context(*days, places=places, pace=pace, weather=weather)
    return StopCountCheck().find_problems(context)


@pytest.mark.parametrize(
    ("pace", "minimum"), [(Pace.RELAXED, 4), (Pace.NORMAL, 5), (Pace.PACKED, 6)]
)
def test_minimum_depends_on_the_pace(pace: Pace, minimum: int) -> None:
    enough = [sight.id for sight in SIGHTS[:minimum]]
    places = SIGHTS + RESTAURANTS
    assert check(stops(*enough), places=places, pace=pace) == []

    [problem] = check(stops(*enough[1:]), places=places, pace=pace)
    assert problem.severity == "error"
    assert problem.check == "stop_count"
    assert problem.day == 1
    assert f"at least {minimum}" in problem.message


def test_empty_day_is_an_error() -> None:
    [problem] = check([], places=SIGHTS + RESTAURANTS)
    assert problem.severity == "error"


def test_same_place_twice_counts_once() -> None:
    day = stops("sight1", "sight2", "sight3", "sight4", "sight4")
    [problem] = check(day, places=SIGHTS + RESTAURANTS)
    assert problem.severity == "error"


def test_invented_place_is_left_to_the_known_places_check() -> None:
    day = stops("sight1", "sight2", "sight3", "sight4", "node/99")
    assert check(day, places=SIGHTS + RESTAURANTS) == []


def test_short_day_is_a_warning_when_every_suitable_place_is_used() -> None:
    day = stops("sight1", "sight2", "food1", "food2")
    [problem] = check(day, places=SIGHTS[:2] + RESTAURANTS)
    assert problem.severity == "warning"
    assert problem.check == "stop_count"
    assert problem.day == 1
    assert "4 stops" in problem.message


def test_day_must_use_the_few_places_there_are() -> None:
    [problem] = check(stops("sight1", "food1"), places=SIGHTS[:2] + RESTAURANTS)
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
    [problem] = check(first, second, places=SIGHTS[:6] + RESTAURANTS[:2])
    assert (problem.day, problem.severity) == (2, "error")


@pytest.mark.parametrize(
    ("other_day", "severity"),
    [
        pytest.param(0.0, "warning", id="outdoor places wait for the dry day"),
        pytest.param(35.0, "error", id="every day is wet"),
    ],
)
def test_outdoor_places_on_a_wet_day(other_day: float, severity: str) -> None:
    enough = stops("sight3", "sight4", "sight5", "sight6", "sight7")
    problems = check(
        stops("sight1", "sight2", "food1", "food2"),
        enough,
        places=SIGHTS[:7] + BEACHES + RESTAURANTS,
        weather=make_weather(35.0, other_day),
    )
    assert [(p.day, p.severity) for p in problems] == [(1, severity)]


def test_day_without_any_places_is_a_warning() -> None:
    [problem] = check([], places=[])
    assert problem.severity == "warning"
