import asyncio
import json
from datetime import date
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.agent.request_reader import RequestReader, merge_reading
from app.enums.diet import Diet
from app.enums.failure_reason import FailureReason
from app.enums.pace import Pace
from app.llm.errors import ModelCallError
from app.llm.fake_chat_model import FakeChatModel
from app.llm.structured_model import StructuredModel
from app.models.trip import TripRequest
from app.models.trip_reading import TripReading
from tests.helpers.llm_data import FAKE, make_client

TODAY = date(2027, 1, 4)  # a Monday
WORDS = HumanMessage("3 days in Goa")


def make_model(**answer: Any) -> FakeChatModel:
    """Answer like a real model in strict mode, with null for every other field."""
    everything = dict.fromkeys(TripReading.model_fields) | answer
    return FakeChatModel(answers={"TripReading": [json.dumps(everything)]})


def read(
    model: FakeChatModel,
    *conversation: BaseMessage,
    earlier: TripRequest | None = None,
    today: date = TODAY,
) -> TripRequest:
    reader = RequestReader(StructuredModel(make_client(model), FAKE), today=lambda: today)
    messages = list(conversation) or [WORDS]
    earlier = earlier or TripRequest()
    result = asyncio.run(reader.read(messages, earlier))
    assert result.record.requests == 1
    return merge_reading(earlier, result.value)


def test_words_become_a_request() -> None:
    model = make_model(destination="Goa", days=3)
    assert read(model) == TripRequest(destination="Goa", days=3)


def test_model_gets_the_date_and_the_whole_conversation() -> None:
    model = make_model()
    conversation = [WORDS, AIMessage("When do you start?"), HumanMessage("the 5th")]
    read(model, *conversation)
    [[instructions, *rest]] = model.requests
    assert isinstance(instructions, SystemMessage)
    assert "Monday 4 January 2027" in instructions.text
    assert rest == conversation


@pytest.mark.parametrize(
    ("today", "weekend", "next_week"),
    [
        (date(2027, 1, 4), "Saturday 9 January 2027", "Monday 11 January 2027"),
        (date(2027, 1, 8), "Saturday 9 January 2027", "Monday 11 January 2027"),
        # On a Saturday the weekend has already begun, so the one after it is meant.
        (date(2027, 1, 9), "Saturday 16 January 2027", "Monday 11 January 2027"),
        (date(2026, 12, 27), "Saturday 2 January 2027", "Monday 28 December 2026"),
    ],
)
def test_code_calculates_the_weekend_and_next_week(
    today: date, weekend: str, next_week: str
) -> None:
    model = make_model()
    read(model, today=today)
    instructions = model.requests[0][0].text
    assert f"weekend starts on {weekend}" in instructions
    assert f"next week starts on {next_week}" in instructions


def test_model_is_asked_for_the_name_of_one_place() -> None:
    """The place search cannot read "Ooty and nearby places". It once found a shop."""
    model = make_model()
    read(model)
    assert '"Ooty" for "Ooty and nearby places"' in model.requests[0][0].text


def test_model_gets_the_dates_of_the_coming_days() -> None:
    model = make_model()
    read(model)
    instructions = model.requests[0][0].text
    assert "Tuesday 5 January 2027, Wednesday 6 January 2027" in instructions
    assert "Monday 11 January 2027" in instructions


def test_earlier_details_are_kept() -> None:
    earlier = TripRequest(
        destination="Goa", days=3, interests=["beaches"], pace=Pace.PACKED, diet={Diet.VEGAN}
    )
    result = read(make_model(start_date="2027-01-05"), earlier=earlier)
    assert result == earlier.model_copy(update={"start_date": date(2027, 1, 5)})


def test_new_details_replace_the_earlier_ones() -> None:
    earlier = TripRequest(days=3, pace=Pace.PACKED)
    result = read(make_model(days=5, pace="normal"), earlier=earlier)
    assert result == TripRequest(days=5, pace=Pace.NORMAL)


def test_empty_interests_do_not_remove_the_earlier_ones() -> None:
    earlier = TripRequest(interests=["beaches"])
    assert read(make_model(interests=[]), earlier=earlier).interests == ["beaches"]


NEEDS = TripRequest(diet={Diet.VEGAN}, other_diet=["nut allergy", "no onion"])


@pytest.mark.parametrize(
    ("answer", "diet", "other"),
    [
        ({}, {Diet.VEGAN}, ["nut allergy", "no onion"]),
        ({"add_diet": [], "add_other_diet": []}, {Diet.VEGAN}, ["nut allergy", "no onion"]),
        ({"add_other_diet": ["Jain"]}, {Diet.VEGAN}, ["nut allergy", "no onion", "Jain"]),
        ({"add_diet": ["halal"]}, {Diet.VEGAN, Diet.HALAL}, ["nut allergy", "no onion"]),
        ({"remove_diet": ["vegan"], "remove_other_diet": [2]}, set(), ["nut allergy"]),
        ({"no_restrictions": True}, {Diet.VEGAN}, ["nut allergy", "no onion"]),
    ],
)
def test_only_a_named_food_need_is_removed(
    answer: dict[str, Any], diet: set[Diet], other: list[str]
) -> None:
    result = read(make_model(**answer), earlier=NEEDS)
    assert (result.diet, result.other_diet) == (diet, other)


@pytest.mark.parametrize(
    ("answer", "diet"),
    [
        ({}, None),
        ({"no_restrictions": True}, set()),
        # "No restrictions, except nuts" is not "no restrictions".
        ({"no_restrictions": True, "add_other_diet": ["no nuts"]}, None),
    ],
)
def test_no_restrictions_counts_only_without_food_needs(
    answer: dict[str, Any], diet: set[Diet] | None
) -> None:
    assert read(make_model(**answer)).diet == diet


def test_model_sees_the_food_needs_we_know() -> None:
    model = make_model()
    read(model, earlier=NEEDS)
    instructions = model.requests[0][0].text
    assert "Diet: vegan. Other food needs: 1 nut allergy, 2 no onion." in instructions


def test_earlier_request_is_not_changed() -> None:
    earlier = TripRequest(days=3)
    read(make_model(days=5), earlier=earlier)
    assert earlier.days == 3


def test_failure_reaches_the_caller_with_its_cost() -> None:
    model = FakeChatModel(answers={"TripReading": ["not JSON"]})
    with pytest.raises(ModelCallError) as caught:
        read(model)
    assert caught.value.reason == FailureReason.INVALID_ANSWER
    assert caught.value.record.requests == 2
