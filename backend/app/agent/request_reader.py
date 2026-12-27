from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta

from langchain_core.messages import BaseMessage, SystemMessage

from app.agent.prompts import UNDERSTAND
from app.llm.call_record import ModelResult
from app.llm.structured_model import StructuredModel
from app.models.trip import TripRequest

MONDAY, SATURDAY = 0, 5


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
        instructions = SystemMessage(self._write_instructions())
        result = await self._model.ask([instructions, *conversation], TripRequest)
        return replace(result, value=self._merge(earlier, result.value))

    def _write_instructions(self) -> str:
        today = self._today()
        coming_days = [today + timedelta(days=number) for number in range(1, 8)]
        weekend = next(day for day in coming_days if day.weekday() == SATURDAY)
        next_week = next(day for day in coming_days if day.weekday() == MONDAY)
        return UNDERSTAND.format(
            today=self._write_date(today),
            coming_days=", ".join(self._write_date(day) for day in coming_days),
            weekend=self._write_date(weekend),
            next_week=self._write_date(next_week),
        )

    def _write_date(self, day: date) -> str:
        return f"{day:%A} {day.day} {day:%B %Y}"

    def _merge(self, earlier: TripRequest, new: TripRequest) -> TripRequest:
        """Code does this and not the model, because it could forget a detail."""
        # Only what the model filled in. Without this, a pace the user did not mention again would
        # go back to normal.
        changes = {name: getattr(new, name) for name in new.model_fields_set}
        if not new.interests:  # an empty list says nothing, but an empty diet does
            changes.pop("interests", None)
        return earlier.model_copy(update=changes)
