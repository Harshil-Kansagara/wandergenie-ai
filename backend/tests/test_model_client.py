import asyncio
from dataclasses import replace

import groq
import httpx
import pytest

from app.enums.failure_reason import FailureReason
from app.llm.errors import ModelCallError
from app.llm.fake_chat_model import FakeChatModel
from app.llm.model_client import ModelAnswer
from app.llm.model_profile import ModelProfile
from app.models.call_record import CallRecord
from app.models.plan import DayPlan
from tests.helpers.llm_data import (
    FAKE,
    QUESTION,
    VALID,
    make_answer,
    make_client,
    make_model,
    make_record,
)


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Remember each wait instead of waiting."""
    seconds: list[float] = []

    async def remember(delay: float) -> None:
        seconds.append(delay)

    monkeypatch.setattr("app.llm.model_client.asyncio.sleep", remember)
    return seconds


def status_error(status: int, retry_after: str | None = None) -> groq.APIStatusError:
    headers = {} if retry_after is None else {"retry-after": retry_after}
    response = httpx.Response(
        status, headers=headers, request=httpx.Request("POST", "https://provider.test")
    )
    return groq.APIStatusError("SECRET PROMPT", response=response, body=None)


def send(
    model: FakeChatModel, record: CallRecord | None = None, profile: ModelProfile = FAKE
) -> ModelAnswer:
    client = make_client(model, profile)
    return asyncio.run(client.send([QUESTION], DayPlan, record or make_record()))


def test_answer_is_returned_unchecked_with_its_cost() -> None:
    record = make_record()
    assert send(make_model(make_answer("not checked", (100, 20))), record) == ModelAnswer(
        "not checked"
    )
    assert (record.input_tokens, record.output_tokens) == (100, 20)
    assert (record.requests, record.answers) == (1, 1)
    assert record.seconds > 0
    assert record.waited_seconds == 0


def test_answer_that_was_cut_off_is_marked() -> None:
    assert send(make_model(make_answer(VALID, finish_reason="length"))).cut_off


def test_tokens_stay_none_when_the_provider_gives_none() -> None:
    record = make_record()
    send(make_model(VALID), record)
    assert (record.input_tokens, record.output_tokens, record.reasoning_tokens) == (None,) * 3


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ConnectionError(), FailureReason.CONNECTION),
        (TimeoutError(), FailureReason.TIMEOUT),
        (status_error(429), FailureReason.RATE_LIMIT),
        (status_error(503), FailureReason.SERVER_ERROR),
    ],
)
def test_passing_problem_is_tried_three_times(
    error: Exception, reason: FailureReason, waits: list[float]
) -> None:
    record = make_record()
    with pytest.raises(ModelCallError) as caught:
        send(make_model(error), record)
    assert caught.value.reason == reason
    assert caught.value.record is record
    assert (record.requests, record.answers) == (3, 0)
    assert waits == [1, 2]


def test_answer_after_a_problem_is_returned(waits: list[float]) -> None:
    record = make_record()
    assert send(make_model(ConnectionError(), VALID), record).text == VALID
    assert (record.requests, record.answers) == (2, 1)


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (400, FailureReason.REJECTED),
        (401, FailureReason.WRONG_KEY),
        (403, FailureReason.WRONG_KEY),
        (404, FailureReason.UNKNOWN_MODEL),
        (413, FailureReason.TOO_LARGE),
    ],
)
def test_lasting_problem_is_not_tried_again(
    status: int, reason: FailureReason, waits: list[float]
) -> None:
    record = make_record()
    with pytest.raises(ModelCallError) as caught:
        send(make_model(status_error(status)), record)
    assert caught.value.reason == reason
    assert record.requests == 1
    assert waits == []


def test_413_has_its_own_message() -> None:
    with pytest.raises(ModelCallError, match="too large.*Send fewer places"):
        send(make_model(status_error(413)))


@pytest.mark.parametrize(
    ("header", "expected"), [("7", [7, 7]), ("60", [60, 60]), ("0", [0, 0]), ("a date", [1, 2])]
)
def test_wait_follows_the_provider(header: str, expected: list[float], waits: list[float]) -> None:
    with pytest.raises(ModelCallError):
        send(make_model(status_error(429, header)))
    assert waits == expected


def test_long_wait_stops_at_once(waits: list[float]) -> None:
    record = make_record()
    with pytest.raises(ModelCallError) as caught:
        send(make_model(status_error(429, "61")), record)
    assert caught.value.reason == FailureReason.RATE_LIMIT
    assert caught.value.retry_after == 61
    assert record.requests == 1
    assert waits == []


def test_retry_after_is_none_when_the_provider_gives_none(waits: list[float]) -> None:
    with pytest.raises(ModelCallError) as caught:
        send(make_model(status_error(429)))
    assert caught.value.retry_after is None


def test_time_spent_waiting_is_counted_apart() -> None:
    record = make_record()
    send(make_model(status_error(429, "0.2"), VALID), record)
    assert record.waited_seconds >= 0.15
    assert record.seconds < record.waited_seconds


def test_timeout_is_not_tried_again_when_the_profile_says_so(waits: list[float]) -> None:
    record = make_record()
    with pytest.raises(ModelCallError) as caught:
        send(make_model(TimeoutError()), record, replace(FAKE, retries_timeouts=False))
    assert caught.value.reason == FailureReason.TIMEOUT
    assert record.requests == 1


def test_request_is_stopped_after_its_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never_answer(*_: object, **__: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(FakeChatModel, "_agenerate", never_answer)
    record = make_record()
    limits = replace(FAKE, request_seconds=0.05, retries_timeouts=False)
    with pytest.raises(ModelCallError) as caught:
        send(make_model(VALID), record, limits)
    assert caught.value.reason == FailureReason.TIMEOUT
    assert record.seconds >= 0.04


@pytest.mark.parametrize("error", [status_error(400), status_error(500), KeyError("SECRET PROMPT")])
def test_text_of_the_provider_is_never_shown(error: Exception, waits: list[float]) -> None:
    with pytest.raises(ModelCallError) as caught:
        send(make_model(error))
    assert "SECRET" not in str(caught.value)
    # A log with a traceback would show these too.
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
