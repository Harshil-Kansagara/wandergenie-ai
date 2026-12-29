from collections.abc import Callable
from datetime import date

from langchain_core.messages import BaseMessage, SystemMessage

from app.agent.calendar_text import write_calendar
from app.agent.food_needs import change_needs, list_needs, write_for_model
from app.agent.prompts import UNDERSTAND
from app.llm.model_result import ModelResult
from app.llm.structured_model import StructuredModel
from app.models.trip import TripRequest
from app.models.trip_details import TripDetails
from app.models.trip_reading import TripReading


class RequestReader:
    """Reads the user's words about a new trip. merge_reading adds them to the request."""

    def __init__(self, model: StructuredModel, today: Callable[[], date]) -> None:
        self._model = model
        self._today = today

    async def read(
        self, conversation: list[BaseMessage], earlier: TripRequest
    ) -> ModelResult[TripReading]:
        """Read the whole conversation. earlier: what we know, from the messages before the last.

        Raises ModelCallError if the model gives no usable answer.
        """
        instructions = SystemMessage(
            UNDERSTAND.format(**write_calendar(self._today()), **write_for_model(earlier))
        )
        return await self._model.ask([instructions, *conversation], TripReading)


def merge_reading(earlier: TripRequest, reading: TripReading) -> TripRequest:
    """Add what the model read, and keep every earlier detail that it does not change.

    Code does this and not the model, because it could forget a detail.
    """
    # Only what the model filled in. Without this, a pace the user did not mention again would go
    # back to normal.
    names = reading.model_fields_set & TripDetails.model_fields.keys()
    changes = {name: getattr(reading, name) for name in names}
    if not reading.interests:  # an empty list says nothing
        changes.pop("interests", None)

    request = change_needs(earlier.model_copy(update=changes), reading)
    if reading.no_restrictions and not list_needs(request):
        request = request.model_copy(update={"diet": set()})
    return request


def must_name_need(earlier: TripRequest, reading: TripReading) -> bool:
    """Say if the user has no restrictions any more, but did not say which need is gone."""
    before = list_needs(earlier)
    left = list_needs(change_needs(earlier, reading))
    return reading.no_restrictions and bool(before) and set(before) <= set(left)
