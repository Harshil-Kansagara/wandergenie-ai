from collections.abc import Callable
from datetime import date

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.calendar_text import write_calendar
from app.agent.clean_text import clean_text
from app.agent.prompts import READ_EDIT, write_date
from app.agent.stop_numbers import number_stops
from app.llm.model_result import ModelResult
from app.llm.structured_model import StructuredModel
from app.models.edit import EditRequest
from app.models.place import Place
from app.models.plan import DayPlan
from app.models.trip import TripRequest

MAX_NAME = 60  # characters


class EditReader:
    """Turns the user's words about a finished plan into an EditRequest. It changes nothing."""

    def __init__(self, model: StructuredModel, today: Callable[[], date]) -> None:
        self._model = model
        self._today = today

    async def read(
        self, words: str, request: TripRequest, days: list[DayPlan], places: dict[str, Place]
    ) -> ModelResult[EditRequest]:
        """request, days and places: the trip as it is now.

        Raises ModelCallError if the model gives no usable answer.
        """
        messages = [
            SystemMessage(self._write_instructions(request)),
            HumanMessage(f"The plan:\n{self._write_plan(days, places)}\n\nThe user says:\n{words}"),
        ]
        return await self._model.ask(messages, EditRequest)

    def _write_instructions(self, request: TripRequest) -> str:
        needs = [diet.replace("_", " ") for diet in sorted(request.diet or ())]
        others = [f"{n} {clean_text(need)}" for n, need in enumerate(request.other_diet, start=1)]
        budget = "not stated" if request.budget_inr is None else f"{request.budget_inr} rupees"
        return READ_EDIT.format(
            **write_calendar(self._today()),
            days=request.days,
            start=write_date(request.date_of(1)),
            budget=budget,
            diet=", ".join(needs) or "none",
            other_diet=", ".join(others) or "none",
        )

    def _write_plan(self, days: list[DayPlan], places: dict[str, Place]) -> str:
        numbers = number_stops(days)
        lines: list[str] = []
        for day_number, day in enumerate(days, start=1):
            stops = []
            for stop in day.stops:
                place = places.get(stop.place_id)
                name = clean_text(place.name)[:MAX_NAME] if place else "Unknown place"
                kind = f" ({place.kind.replace('_', ' ')})" if place else ""
                stops.append(f"{numbers[stop.place_id]} {name}{kind}")
            lines.append(f"Day {day_number}: {' | '.join(stops) or 'no stops'}")
        return "\n".join(lines)
