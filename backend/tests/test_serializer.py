import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from app.agent.serializer import make_serializer
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.health_status import HealthStatus
from tests.helpers.saved_trips import assert_same_state, make_full_state


def save_and_load[T](value: T) -> T:
    serializer = make_serializer()
    return serializer.loads_typed(serializer.dumps_typed(value))


def test_full_state_is_the_same_after_loading(caplog: pytest.LogCaptureFixture) -> None:
    state = make_full_state()
    assert_same_state(save_and_load(state), state)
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
