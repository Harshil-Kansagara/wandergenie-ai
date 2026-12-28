import pytest

from app.enums.failure_reason import FailureReason
from app.llm.errors import ModelCallError
from tests.helpers.llm_data import make_record


@pytest.mark.parametrize(
    ("retry_after", "expected"),
    [
        (None, "The limit is reached."),
        (30, "The limit is reached."),
        (61, "The limit is reached. You can continue in about 2 minutes."),
        (840, "The limit is reached. You can continue in about 14 minutes."),
        (7201, "The limit is reached. You can continue in about 3 hours."),
    ],
)
def test_user_message_says_how_long_to_wait(retry_after: float | None, expected: str) -> None:
    error = ModelCallError(
        "The limit is reached.", FailureReason.RATE_LIMIT, make_record(), retry_after
    )
    assert error.user_message == expected
