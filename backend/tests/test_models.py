from datetime import date, time
from typing import Any

import pytest
from pydantic import ValidationError

from app.models.place import Place
from app.models.plan import DayPlan, Problem, Stop
from app.models.trip import TripRequest

PLACE = {
    "id": "node/123",
    "name": "Fort Aguada",
    "kind": "fort",
    "latitude": 15.49,
    "longitude": 73.77,
}
STOP = {"place_id": "node/123", "start": "09:00", "end": "10:30", "reason": "Sea views"}
PROBLEM = {"day": 2, "check": "budget", "message": "Over budget", "severity": "error"}


def test_empty_trip_request_shows_what_is_missing() -> None:
    trip = TripRequest()
    assert trip.destination is None
    assert trip.start_date is None
    assert trip.days is None
    assert trip.budget_inr is None
    assert trip.diet is None
    assert trip.travellers is None
    assert trip.interests == []
    assert trip.pace == "normal"


def test_full_trip_request() -> None:
    trip = TripRequest(
        destination="Goa",
        start_date="2027-01-10",
        days=3,
        travellers=2,
        budget_inr=30000,
        diet=["vegetarian", "gluten_free"],
        interests=["beaches"],
        pace="relaxed",
    )
    assert trip.destination == "Goa"
    assert trip.start_date == date(2027, 1, 10)
    assert (trip.days, trip.travellers, trip.budget_inr) == (3, 2, 30000)
    assert trip.diet == {"vegetarian", "gluten_free"}
    assert (trip.interests, trip.pace) == (["beaches"], "relaxed")


def test_no_diet_restrictions_differs_from_not_stated() -> None:
    assert TripRequest(diet=[]).diet == set()


def test_longest_trip_is_14_days() -> None:
    assert TripRequest(days=14).days == 14


@pytest.mark.parametrize(
    "bad",
    [
        {"days": 0},
        {"days": 15},
        {"travellers": 0},
        {"budget_inr": 0},
        {"diet": ["pizza"]},
        {"pace": "frantic"},
        {"start_date": "soon"},
    ],
)
def test_trip_request_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TripRequest(**bad)


def test_place_keeps_unknown_details_as_unknown() -> None:
    place = Place(**PLACE)
    assert (place.id, place.name, place.kind) == ("node/123", "Fort Aguada", "fort")
    assert (place.latitude, place.longitude) == (15.49, 73.77)
    assert place.opening_hours is None
    assert place.indoor is None
    assert place.diet_options == {}


def test_place_diet_can_be_offered_not_offered_or_not_stated() -> None:
    place = Place(**PLACE, diet_options={"vegan": True, "halal": False})
    assert place.diet_options["vegan"] is True
    assert place.diet_options["halal"] is False
    assert "kosher" not in place.diet_options


@pytest.mark.parametrize(
    "bad",
    [
        {"latitude": 91},
        {"longitude": -181},
        {"id": None},
        {"diet_options": {"pizza": True}},
        {"diet_options": {"vegan": None}},
        {"diet_options": None},
    ],
)
def test_place_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Place(**{**PLACE, **bad})


def test_day_plan_holds_stops() -> None:
    day = DayPlan(date="2027-01-10", stops=[STOP])
    assert day.date == date(2027, 1, 10)
    assert day.stops[0].place_id == "node/123"
    assert (day.stops[0].start, day.stops[0].end) == (time(9, 0), time(10, 30))
    assert day.stops[0].reason == "Sea views"


def test_stop_times_are_always_local() -> None:
    stop = Stop(**{**STOP, "start": "09:00:00Z", "end": "10:30"})
    assert (stop.start, stop.end) == (time(9, 0), time(10, 30))


def test_stop_drops_timezone_from_both_times() -> None:
    stop = Stop(**{**STOP, "start": "09:00:00Z", "end": "10:30:00+05:30"})
    assert (stop.start, stop.end) == (time(9, 0), time(10, 30))


@pytest.mark.parametrize("bad", [{"end": "09:00"}, {"end": "08:00"}, {"price": 500}])
def test_stop_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Stop(**{**STOP, **bad})


def test_problem_can_concern_one_day_or_the_whole_trip() -> None:
    problem = Problem(**PROBLEM)
    assert (problem.day, problem.check) == (2, "budget")
    assert (problem.message, problem.severity) == ("Over budget", "error")
    assert Problem(**{**PROBLEM, "day": None}).day is None


@pytest.mark.parametrize("bad", [{"day": 0}, {"severity": "fatal"}])
def test_problem_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Problem(**{**PROBLEM, **bad})
