from datetime import timedelta

import pytest

from app.agent.failure_text import write_failure
from tests.helpers.agent_data import make_failure
from tests.helpers.trip_data import NOW


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (-60, "now"),
        (0, "now"),
        (30, "in about 1 minute"),
        (61, "in about 2 minutes"),
        (840, "in about 14 minutes"),
        (7201, "in about 3 hours"),
    ],
)
def test_wait_is_counted_from_now(seconds: int, expected: str) -> None:
    failure = make_failure("The limit is reached.", retry_at=NOW + timedelta(seconds=seconds))
    text = write_failure(failure, NOW, is_saved=True)
    assert text == f"The limit is reached. You can continue {expected}."


def test_unknown_wait_promises_nothing() -> None:
    failure = make_failure("The key is wrong.")
    assert write_failure(failure, NOW, is_saved=True) == "The key is wrong."


def test_trip_that_is_not_saved_cannot_be_continued() -> None:
    failure = make_failure("The limit is reached.", retry_at=NOW + timedelta(hours=2))
    text = write_failure(failure, NOW, is_saved=False)
    assert text == "The limit is reached. You can start again in about 2 hours."
