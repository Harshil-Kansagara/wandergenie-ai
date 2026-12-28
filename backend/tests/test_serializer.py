from datetime import date, time

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from app.agent.serializer import make_serializer
from app.enums.diet import Diet
from app.enums.failure_reason import FailureReason
from app.enums.pace import Pace
from app.models.call_record import CallRecord
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.health_status import HealthStatus
from app.models.plan import DayPlan
from app.models.trip import TripRequest
from tests.helpers.agent_data import make_failure, make_problem, make_state
from tests.helpers.plan_data import GOA, START, make_place, make_stop, make_weather
from tests.helpers.trip_data import NOW


def save_and_load[T](value: T) -> T:
    serializer = make_serializer()
    return serializer.loads_typed(serializer.dumps_typed(value))


def test_full_state_is_the_same_after_loading(caplog: pytest.LogCaptureFixture) -> None:
    record = CallRecord(
        provider="fake",
        model="fake",
        answer_type="DayDraft",
        failure_reason=FailureReason.RATE_LIMIT,
    )
    state = make_state(
        conversation=[HumanMessage("3 days in Goa"), AIMessage("When?")],
        request=TripRequest(start_date=START, diet={Diet.VEGAN, Diet.HALAL}, pace=Pace.PACKED),
        location=GOA,
        places={"fort": make_place("fort", diet_options={Diet.VEGAN: True})},
        forecast=[weather for weather in make_weather(2).values() if weather],
        days=[DayPlan(date=START, stops=[make_stop("fort", "09:00", "10:30")])],
        problems=[make_problem("error")],
        first_errors=[make_problem("error")],
        calls=[record],
        failure=make_failure(retry_at=NOW),
    )
    loaded = save_and_load(state)

    # Equal text is not enough: the plain text "vegan" is equal to Diet.VEGAN.
    assert loaded == state
    assert type(loaded["request"].start_date) is date
    assert {type(diet) for diet in loaded["request"].diet} == {Diet}
    assert type(loaded["request"].pace) is Pace
    assert type(loaded["days"][0].stops[0].start) is time
    assert type(loaded["calls"][0].failure_reason) is FailureReason
    assert [type(diet) for diet in loaded["places"]["fort"].diet_options] == [Diet]
    assert caplog.text == ""  # LangGraph logs a warning for every type that is not listed


@pytest.mark.parametrize(
    "value",
    [
        Question(kind="place", text="Is this right?"),
        DetailsReply(text="2 days"),
        PlaceReply(new_destination=None),
    ],
)
def test_question_and_replies_are_the_same_after_loading(
    value: object, caplog: pytest.LogCaptureFixture
) -> None:
    assert save_and_load(value) == value
    assert caplog.text == ""


def test_other_types_are_not_allowed() -> None:
    """The checkpoints will be in a database, so not every class may be created from them."""
    # A model of ours that is never part of a trip.
    data = JsonPlusSerializer().dumps_typed(HealthStatus.model_construct())
    assert not isinstance(make_serializer().loads_typed(data), HealthStatus)
