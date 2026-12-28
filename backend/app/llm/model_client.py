import asyncio
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from langchain_core.exceptions import ModelRefusalError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel

from app.enums.failure_reason import FailureReason
from app.llm.answer_schema import make_strict_schema
from app.llm.errors import ModelCallError
from app.llm.model_profile import ModelProfile
from app.llm.provider_errors import Failure, read_failure, read_rejected_answer
from app.models.call_record import CallRecord

MAX_TRIES = 3  # for each answer
SECONDS_BEFORE_RETRY = (1, 2)  # when the provider does not say how long to wait
MAX_WAIT_SECONDS = 60


@dataclass(frozen=True)
class ModelAnswer:
    """The text of an answer, not checked yet."""

    text: str
    # True when it reached the maximum output tokens. It is a bad answer, even if it is valid JSON.
    cut_off: bool = False


class ModelClient:
    """Gets one answer from the model, and tries again when the network or provider fails."""

    def __init__(self, model: BaseChatModel, profile: ModelProfile) -> None:
        self._model = model
        self._profile = profile

    async def send(
        self, messages: list[BaseMessage], answer_type: type[BaseModel], record: CallRecord
    ) -> ModelAnswer:
        """Return the answer, and add its cost to the record.

        An answer that the provider rejected is returned like any other. Its text can be empty.

        Raises ModelCallError if there is no answer.
        """
        for number in range(1, MAX_TRIES + 1):
            result = await self._try_once(messages, answer_type, record)
            if isinstance(result, ModelAnswer):
                record.answers += 1
                return result

            if number == MAX_TRIES or not self._can_retry(result):
                break
            wait = result.retry_after
            await self._wait(SECONDS_BEFORE_RETRY[number - 1] if wait is None else wait, record)
        raise ModelCallError(result.message, result.reason, record, result.retry_after)

    def _can_retry(self, failure: Failure) -> bool:
        if failure.reason == FailureReason.TIMEOUT and not self._profile.retries_timeouts:
            return False
        return failure.can_retry and (failure.retry_after or 0) <= MAX_WAIT_SECONDS

    async def _try_once(
        self, messages: list[BaseMessage], answer_type: type[BaseModel], record: CallRecord
    ) -> ModelAnswer | Failure:
        try:
            result = await self._request(messages, answer_type, record)
        except Exception as error:  # each package has its own error types
            rejected = read_rejected_answer(error)
            if rejected is None:
                return read_failure(error, self._profile.provider)
            record.add_tokens(rejected.usage)
            return ModelAnswer(rejected.text, rejected.cut_off)

        raw: AIMessage = result["raw"]
        record.add_tokens(raw.usage_metadata)
        if isinstance(result["parsing_error"], ModelRefusalError):
            return read_failure(result["parsing_error"], self._profile.provider)
        details = raw.response_metadata
        # Ollama calls it done_reason.
        finish_reason = details.get("finish_reason") or details.get("done_reason")
        return ModelAnswer(raw.text, cut_off=finish_reason == "length")

    async def _request(
        self, messages: list[BaseMessage], answer_type: type[BaseModel], record: CallRecord
    ) -> dict[str, Any]:
        # A schema and not the type itself, because LangChain would then check the answer too. It
        # accepts some answers that were cut off, and for OpenAI the number of tokens is lost.
        model = self._model.with_structured_output(
            make_strict_schema(answer_type), method="json_schema", strict=True, include_raw=True
        )
        record.requests += 1
        started = perf_counter()
        try:
            async with asyncio.timeout(self._profile.request_seconds):
                return await model.ainvoke(messages)
        finally:  # also when the time limit of the whole ask stops it
            record.seconds += perf_counter() - started

    async def _wait(self, seconds: float, record: CallRecord) -> None:
        started = perf_counter()
        try:
            await asyncio.sleep(seconds)
        finally:
            record.waited_seconds += perf_counter() - started
