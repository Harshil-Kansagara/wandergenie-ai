import asyncio
import logging

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import BaseModel, ValidationError

from app.enums.failure_reason import FailureReason
from app.llm.answer_schema import describe_problems, parse_answer
from app.llm.errors import ModelCallError
from app.llm.model_client import ModelClient
from app.llm.model_profile import ModelProfile
from app.llm.model_result import ModelResult
from app.models.call_record import CallRecord

MAX_ANSWERS = 2

logger = logging.getLogger(__name__)


class StructuredModel:
    """Asks the model a question and returns a checked Pydantic object."""

    def __init__(self, client: ModelClient, profile: ModelProfile) -> None:
        self._client = client
        self._profile = profile

    async def ask[T: BaseModel](
        self, messages: list[BaseMessage], answer_type: type[T]
    ) -> ModelResult[T]:
        """Return a valid answer and what it cost.

        Raises ModelCallError, which has the record too.
        """
        record = CallRecord(
            provider=self._profile.provider,
            model=self._profile.name,
            answer_type=answer_type.__name__,
        )
        try:
            value = await self._ask_in_time(messages, answer_type, record)
        except ModelCallError as error:
            record.failure_reason = error.reason
            self._log(logging.WARNING, "Model call failed", record)
            raise
        self._log(logging.INFO, "Model call", record)
        return ModelResult(value, record)

    async def _ask_in_time[T: BaseModel](
        self, messages: list[BaseMessage], answer_type: type[T], record: CallRecord
    ) -> T:
        limit = self._profile.ask_seconds
        try:
            async with asyncio.timeout(limit):
                return await self._get_valid_answer(messages, answer_type, record)
        except TimeoutError:
            message = f"{self._profile.provider} gave no valid answer in {limit:g} seconds."
            raise ModelCallError(message, FailureReason.TIME_LIMIT, record) from None

    async def _get_valid_answer[T: BaseModel](
        self, messages: list[BaseMessage], answer_type: type[T], record: CallRecord
    ) -> T:
        """Return an answer that fits the type. If it does not, show the model what is wrong.

        Raises ModelCallError after MAX_ANSWERS bad answers.
        """
        conversation = list(messages)  # a copy, because the list belongs to the caller
        for _ in range(MAX_ANSWERS):
            answer = await self._client.send(conversation, answer_type, record)
            if answer.cut_off:  # bad even if it fits the type, because the end is missing
                reason = FailureReason.CUT_OFF
                correction = "Your answer was too long and was cut off. Give a shorter one."
            elif not answer.text.strip():
                reason = FailureReason.INVALID_ANSWER
                correction = "Your answer was empty. Answer in the required format."
            else:
                try:
                    return parse_answer(answer.text, answer_type)
                except ValidationError as error:
                    reason = FailureReason.INVALID_ANSWER
                    problems = describe_problems(error)
                    correction = f"Your answer does not fit the required format:\n{problems}"
                    # Only here, because the other two have nothing the model could correct.
                    conversation.append(AIMessage(answer.text))
            conversation.append(HumanMessage(correction))

        # Raised here and not in the except block, because Pydantic's error contains the answer and
        # would be part of the traceback.
        message = f"The model gave {MAX_ANSWERS} answers that cannot be used."
        raise ModelCallError(message, reason, record)

    def _log(self, level: int, message: str, record: CallRecord) -> None:
        fields = record.model_dump(mode="json")
        fields["seconds"] = round(record.seconds, 1)
        fields["waited_seconds"] = round(record.waited_seconds, 1)
        logger.log(level, message, extra={"fields": fields})
