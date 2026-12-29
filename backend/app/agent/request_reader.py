from collections.abc import Callable
from dataclasses import replace
from datetime import date

from langchain_core.messages import BaseMessage, SystemMessage

from app.agent.calendar_text import write_calendar
from app.agent.prompts import UNDERSTAND
from app.llm.model_result import ModelResult
from app.llm.structured_model import StructuredModel
from app.models.trip import TripRequest


class RequestReader:
    """Turns the user's words into a TripRequest."""

    def __init__(self, model: StructuredModel, today: Callable[[], date]) -> None:
        self._model = model
        self._today = today

    async def read(
        self, conversation: list[BaseMessage], earlier: TripRequest
    ) -> ModelResult[TripRequest]:
        """Read the whole conversation, and keep the earlier details that it does not change.

        Raises ModelCallError if the model gives no usable answer.
        """
        instructions = SystemMessage(UNDERSTAND.format(**write_calendar(self._today())))
        result = await self._model.ask([instructions, *conversation], TripRequest)
        return replace(result, value=self._merge(earlier, result.value))

    def _merge(self, earlier: TripRequest, new: TripRequest) -> TripRequest:
        """Code does this and not the model, because it could forget a detail."""
        # Only what the model filled in. Without this, a pace the user did not mention again would
        # go back to normal.
        changes = {name: getattr(new, name) for name in new.model_fields_set}
        # An empty list says nothing here, but an empty diet does.
        for name in ("interests", "other_diet"):
            if not getattr(new, name):
                changes.pop(name, None)
        return earlier.model_copy(update=changes)
