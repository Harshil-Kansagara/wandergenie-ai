from datetime import date
from typing import Any

import pytest

from app.agent.trip_questions import TripQuestions
from app.enums.diet import Diet
from app.models.trip import TripRequest
from tests.helpers.plan_data import GOA

TODAY = date(2027, 1, 4)
QUESTIONS = TripQuestions(today=lambda: TODAY)

COMPLETE: dict[str, Any] = {
    "destination": "Goa",
    "start_date": date(2027, 1, 10),
    "days": 3,
    "travellers": 2,
    "budget_inr": 20_000,
    "diet": {Diet.VEGETARIAN},
}


def ask(already_asked: bool = False, **changes: Any) -> str | None:
    return QUESTIONS.find_missing(TripRequest(**(COMPLETE | changes)), already_asked)


def test_complete_request_needs_no_question() -> None:
    assert ask() is None


def test_everything_missing_is_one_question() -> None:
    question = QUESTIONS.find_missing(TripRequest(), already_asked=False)
    words = (
        "where",
        "start date",
        "1 to 14",
        "travellers",
        "in rupees for the whole group",
        "food",
    )
    for word in words:
        assert word in question


@pytest.mark.parametrize(
    ("field", "word"), [("destination", "where"), ("start_date", "start date"), ("days", "days")]
)
def test_only_the_missing_detail_is_asked_for(field: str, word: str) -> None:
    question = ask(**{field: None})
    assert word in question
    assert question.count("\n- ") == 1


def test_empty_destination_is_missing() -> None:
    assert "where" in ask(destination="  ")


def test_past_date_must_be_corrected() -> None:
    question = ask(start_date=date(2027, 1, 3))
    assert "3 January 2027 is in the past" in question


def test_trip_can_start_today() -> None:
    assert ask(start_date=TODAY) is None


@pytest.mark.parametrize("field", ["travellers", "budget_inr", "diet"])
def test_optional_detail_is_asked_for_only_once(field: str) -> None:
    assert ask(**{field: None}) is not None
    assert ask(already_asked=True, **{field: None}) is None


def test_required_detail_is_asked_for_again_without_the_optional_ones() -> None:
    question = ask(already_asked=True, days=None, travellers=None)
    assert "days" in question
    assert "travellers" not in question


@pytest.mark.parametrize("food", [{"diet": set()}, {"diet": None, "other_diet": "Jain"}])
def test_known_food_needs_are_not_asked_for(food: dict[str, Any]) -> None:
    assert ask(**food) is None


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"travellers": None, "budget_inr": None, "diet": None}, True),
        ({"days": None}, False),
        ({"start_date": date(2027, 1, 3)}, False),
    ],
)
def test_only_optional_details_can_be_skipped(changes: dict[str, Any], expected: bool) -> None:
    assert QUESTIONS.can_skip(TripRequest(**(COMPLETE | changes))) == expected


@pytest.mark.parametrize(("days", "expected"), [(1, "1 day from"), (3, "3 days from")])
def test_confirmation_shows_the_place_the_days_and_the_weekday(days: int, expected: str) -> None:
    text = QUESTIONS.write_confirmation(TripRequest(**(COMPLETE | {"days": days})), GOA)
    assert text == f"Goa, India, {expected} Sunday 10 January 2027. Is this right?"


def test_confirmation_explains_a_name_the_user_did_not_type() -> None:
    ooty = GOA.model_copy(update={"full_name": "Udhagamandalam, TN, India"})
    text = QUESTIONS.write_confirmation(TripRequest(**(COMPLETE | {"destination": "Ooty"})), ooty)
    assert text.startswith('We found "Ooty" as Udhagamandalam, TN, India. 3 days from')


def test_confirmation_ignores_capitals_in_the_name() -> None:
    text = QUESTIONS.write_confirmation(TripRequest(**(COMPLETE | {"destination": "goa"})), GOA)
    assert text.startswith("Goa, India, 3 days")
