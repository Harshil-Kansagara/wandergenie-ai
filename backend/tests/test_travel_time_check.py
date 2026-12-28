import pytest

from app.checks.travel_time_check import TravelTimeCheck
from app.models.plan import Problem, Stop
from tests.helpers.plan_data import make_context, make_place, make_stop

FORT = make_place("fort", name="Aguada Fort", latitude=15.0)
MUSEUM = make_place("museum", name="Goa State Museum", latitude=15.1)
# About 13 km by road from the fort, which takes about 28 minutes.
BEACH = make_place("beach", name="Baga Beach", latitude=15.1)
# About 80 km by road from the fort, which takes about 1 hour 48 minutes.
TEMPLE = make_place("temple", name="Shiva Temple", latitude=15.6)
# About 160 km by road from the fort, which takes about 3 hours 24 minutes.
FALLS = make_place("falls", name="Dudhsagar Falls", latitude=16.2)


def check(*days: list[Stop]) -> list[Problem]:
    context = make_context(*days, places=[FORT, MUSEUM, BEACH, TEMPLE, FALLS])
    return TravelTimeCheck().find_problems(context)


def test_enough_time_between_stops_is_fine() -> None:
    assert check([make_stop("fort", "10:00", "11:00"), make_stop("beach", "11:30", "13:00")]) == []


@pytest.mark.parametrize("day", [[], [make_stop("fort")]])
def test_day_without_travel_is_fine(day: list[Stop]) -> None:
    assert check(day) == []


@pytest.mark.parametrize(
    "beach_start",
    [
        pytest.param("10:30", id="overlap"),
        pytest.param("11:00", id="no gap"),
        pytest.param("11:25", id="gap is a little too short"),
    ],
)
def test_stop_that_cannot_be_reached_in_time_is_an_error(beach_start: str) -> None:
    [problem] = check(
        [], [make_stop("fort", "10:00", "11:00"), make_stop("beach", beach_start, "13:00")]
    )
    assert problem.severity == "error"
    assert problem.check == "travel_time"
    assert problem.day == 2
    assert problem.place_ids == ["fort", "beach"]
    assert "Aguada Fort" in problem.message
    assert "Baga Beach" in problem.message


def test_stops_at_the_same_place_need_no_gap() -> None:
    assert check([make_stop("fort", "10:00", "11:00"), make_stop("fort", "11:00", "12:00")]) == []


def test_overlap_at_the_same_place_is_an_error() -> None:
    [problem] = check([make_stop("fort", "10:00", "11:00"), make_stop("fort", "10:30", "12:00")])
    assert problem.severity == "error"


def test_stops_are_compared_in_order_of_time() -> None:
    # The model may list them in another order.
    assert check([make_stop("beach", "12:00", "13:00"), make_stop("fort", "10:00", "11:00")]) == []
    [problem] = check([make_stop("beach", "11:10", "13:00"), make_stop("fort", "10:00", "11:00")])
    assert problem.place_ids == ["fort", "beach"]


def test_every_pair_is_checked() -> None:
    problems = check(
        [
            make_stop("fort", "10:00", "11:00"),
            make_stop("beach", "11:10", "12:00"),
            make_stop("fort", "12:10", "13:00"),
        ]
    )
    assert [problem.place_ids for problem in problems] == [["fort", "beach"], ["beach", "fort"]]


def test_every_stop_during_a_long_visit_is_an_error() -> None:
    # The museum does not overlap the beach just before it, but the fort visit is still going on.
    problems = check(
        [
            make_stop("fort", "09:00", "17:00"),
            make_stop("beach", "10:00", "11:00"),
            make_stop("museum", "12:00", "13:00"),
        ]
    )
    assert [problem.severity for problem in problems] == ["error", "error"]
    assert [problem.place_ids for problem in problems] == [["fort", "beach"], ["fort", "museum"]]
    assert all("overlap" in problem.message for problem in problems)


def test_more_than_three_hours_of_travel_is_a_warning() -> None:
    # Each trip takes about 1 hour 48 minutes, and there is enough time for both.
    [problem] = check(
        [],
        [
            make_stop("fort", "08:00", "09:00"),
            make_stop("temple", "12:00", "13:00"),
            make_stop("fort", "16:00", "17:00"),
        ],
    )
    assert problem.severity == "warning"
    assert problem.check == "travel_time"
    assert problem.day == 2
    assert problem.place_ids == []


def test_travel_is_added_up_for_each_day_separately() -> None:
    day = [make_stop("fort", "08:00", "09:00"), make_stop("temple", "12:00", "13:00")]
    assert check(day, day) == []


def test_day_can_have_an_error_and_a_warning() -> None:
    problems = check([make_stop("fort", "08:00", "09:00"), make_stop("falls", "10:00", "11:00")])
    assert sorted(problem.severity for problem in problems) == ["error", "warning"]


def test_unknown_place_is_left_out() -> None:
    [problem] = check(
        [
            make_stop("fort", "10:00", "11:00"),
            make_stop("node/99", "11:05", "11:10"),
            make_stop("beach", "11:15", "13:00"),
        ]
    )
    assert problem.place_ids == ["fort", "beach"]
