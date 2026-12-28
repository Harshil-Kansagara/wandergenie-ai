import asyncio
import logging
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage

from app.enums.failure_reason import FailureReason
from app.llm.answer_schema import parse_answer
from app.llm.errors import ModelCallError
from app.llm.fake_chat_model import FakeChatModel
from app.llm.model_profile import ModelProfile
from app.llm.model_result import ModelResult
from app.llm.structured_model import StructuredModel
from app.models.call_record import CallRecord
from app.models.plan import DayPlan
from tests.helpers.llm_data import (
    FAKE,
    QUESTION,
    VALID,
    WRONG_TIMES,
    make_answer,
    make_client,
    make_model,
)


class OneAnswerModel(StructuredModel):
    """Asks only once, to test ask() without _get_valid_answer()."""

    async def _get_valid_answer(
        self, messages: list[BaseMessage], answer_type: type[DayPlan], record: CallRecord
    ) -> DayPlan:
        answer = await self._client.send(messages, answer_type, record)
        return parse_answer(answer.text, answer_type)


def ask(
    model: FakeChatModel,
    messages: list[BaseMessage] | None = None,
    kind: type[StructuredModel] = StructuredModel,
    profile: ModelProfile = FAKE,
) -> ModelResult[DayPlan]:
    structured = kind(make_client(model, profile), profile)
    return asyncio.run(structured.ask(messages or [QUESTION], DayPlan))


def ask_and_fail(model: FakeChatModel) -> ModelCallError:
    with pytest.raises(ModelCallError) as caught:
        ask(model)
    assert caught.value.record.failure_reason == caught.value.reason
    return caught.value


# ask()


def test_result_has_the_value_and_its_record(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    result = ask(make_model(make_answer(VALID, (100, 20))), kind=OneAnswerModel)
    assert result.value == DayPlan.model_validate_json(VALID)
    assert (result.record.provider, result.record.model) == ("fake", "fake")
    assert (result.record.answer_type, result.record.failure_reason) == ("DayPlan", None)

    [line] = [log for log in caplog.records if log.name == "app.llm.structured_model"]
    assert line.fields["input_tokens"] == 100
    assert "Quiet early" not in str(line.__dict__)
    assert str(QUESTION.content) not in str(line.__dict__)


def test_failed_call_is_logged_with_its_reason(caplog: pytest.LogCaptureFixture) -> None:
    timeout = replace(FAKE, retries_timeouts=False)
    with pytest.raises(ModelCallError) as caught:
        ask(make_model(TimeoutError()), kind=OneAnswerModel, profile=timeout)
    assert caught.value.record.failure_reason == FailureReason.TIMEOUT
    [line] = [log for log in caplog.records if log.name == "app.llm.structured_model"]
    assert line.fields["failure_reason"] == "timeout"


def test_time_limit_includes_the_waiting() -> None:
    with pytest.raises(ModelCallError) as caught:
        # The first wait after a failed connection is 1 second. The limit is not much shorter, so
        # that a busy computer still gets to the wait.
        ask(
            make_model(ConnectionError()),
            kind=OneAnswerModel,
            profile=replace(FAKE, ask_seconds=0.5),
        )
    assert caught.value.reason == FailureReason.TIME_LIMIT
    assert caught.value.record.failure_reason == FailureReason.TIME_LIMIT
    assert caught.value.record.requests == 1
    assert caught.value.record.waited_seconds > 0


# _get_valid_answer()


def test_valid_first_answer_needs_one_request() -> None:
    model = make_model(VALID)
    result = ask(model)
    assert result.value == DayPlan.model_validate_json(VALID)
    assert result.record.answers == 1
    assert model.requests == [[QUESTION]]


def test_valid_second_answer_is_used() -> None:
    model = make_model(WRONG_TIMES, VALID)
    result = ask(model)
    assert result.value == DayPlan.model_validate_json(VALID)
    assert result.record.answers == 2
    assert result.record.failure_reason is None

    question, bad_answer, correction = model.requests[1]
    assert question == QUESTION
    assert (bad_answer.type, bad_answer.text) == ("ai", WRONG_TIMES)
    assert correction.type == "human"
    assert "end time must be after start time" in correction.text
    assert "stops.0" in correction.text  # where the mistake is
    assert "errors.pydantic.dev" not in correction.text


@pytest.mark.parametrize(
    "useless",
    [make_answer(VALID, finish_reason="length"), make_answer(""), make_answer(" \n")],
    ids=["cut off", "empty", "only spaces"],
)
def test_useless_answer_is_not_sent_back(useless: AIMessage) -> None:
    model = make_model(useless, VALID)
    assert ask(model).record.answers == 2
    question, correction = model.requests[1]
    assert question == QUESTION
    assert correction.type == "human"


def test_two_bad_answers_are_the_limit() -> None:
    error = ask_and_fail(make_model(WRONG_TIMES, "Sorry, no.", VALID))
    assert error.reason == FailureReason.INVALID_ANSWER
    assert error.record.answers == 2
    assert "Sorry" not in str(error)


def test_answer_that_was_cut_off_is_bad_even_if_valid() -> None:
    cut_off = make_answer(VALID, finish_reason="length")
    assert ask(make_model(cut_off, VALID)).record.answers == 2

    error = ask_and_fail(make_model(cut_off, cut_off))
    assert error.reason == FailureReason.CUT_OFF
    assert error.record.answers == 2


def test_last_answer_decides_the_reason() -> None:
    cut_off = make_answer(VALID, finish_reason="length")
    assert ask_and_fail(make_model(cut_off, WRONG_TIMES)).reason == FailureReason.INVALID_ANSWER
    assert ask_and_fail(make_model(WRONG_TIMES, cut_off)).reason == FailureReason.CUT_OFF


def test_empty_answer_is_asked_again() -> None:
    assert ask(make_model("", VALID)).record.answers == 2
    assert ask_and_fail(make_model("", "")).reason == FailureReason.INVALID_ANSWER


def test_tokens_of_both_answers_are_added() -> None:
    record = ask(
        make_model(make_answer(WRONG_TIMES, (100, 20)), make_answer(VALID, (150, 30)))
    ).record
    assert (record.input_tokens, record.output_tokens) == (250, 50)


def test_message_list_of_the_caller_is_not_changed() -> None:
    messages: list[BaseMessage] = [SystemMessage("Plan one day."), QUESTION]
    ask(make_model(WRONG_TIMES, VALID), messages)
    assert messages == [SystemMessage("Plan one day."), QUESTION]


def test_network_error_is_not_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.model_client.SECONDS_BEFORE_RETRY", (0, 0))
    error = ask_and_fail(make_model(ConnectionError()))
    assert error.reason == FailureReason.CONNECTION
    # The three tries of ModelClient, and no second round.
    assert (error.record.requests, error.record.answers) == (3, 0)
