import logging
from dataclasses import dataclass

from app.agent.day_prompt_writer import DayPromptWriter
from app.agent.meal_reason import write_meal_reason
from app.agent.place_picker import PlacePicker
from app.agent.short_ids import read_short_id
from app.checks.plan_context import PlanContext
from app.llm.structured_model import StructuredModel
from app.models.call_record import CallRecord
from app.models.edit import EditRequest
from app.models.place import Place
from app.models.plan import DayDraft, DayEdit, DayPlan, DayRepair, Problem, Stop

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PlannedDay:
    """A day, and what it cost. No calls if there was nothing to choose from."""

    day: DayPlan
    calls: list[CallRecord]


class DayPlanner:
    """Lets the model draft, repair or change one day. Code decides the date and the offer."""

    def __init__(
        self, model: StructuredModel, picker: PlacePicker, writer: DayPromptWriter
    ) -> None:
        self._model = model
        self._picker = picker
        self._writer = writer

    async def draft(self, day_number: int, context: PlanContext) -> PlannedDay:
        """Plan a new day. Its places are not used on the days that context already has.

        Raises ModelCallError if the model gives no usable answer.
        """
        places = self._picker.pick(day_number, context)
        if not places:
            return PlannedDay(self._make_day(day_number, [], context), calls=[])

        messages = self._writer.write_draft(day_number, places, context)
        result = await self._model.ask(messages, DayDraft)
        stops = self._read_stops(result.value, places)
        day = self._make_day(day_number, stops, context)
        self._log("draft", day_number, places, result.value, day)
        return PlannedDay(day, calls=[result.record])

    async def repair(
        self, day_number: int, problems: list[Problem], context: PlanContext
    ) -> PlannedDay:
        """Plan a day again. Returns the old day if the new one has fewer real stops.

        Raises ModelCallError if the model gives no usable answer.
        """
        old = context.days[day_number - 1]
        save_money = any(problem.check == "budget" for problem in problems)
        places = self._picker.pick(day_number, context, free_first=save_money)
        if not places:
            return PlannedDay(old, calls=[])

        messages = self._writer.write_repair(day_number, places, problems, context)
        result = await self._model.ask(messages, DayRepair)
        stops = self._read_stops(result.value, places)
        new = self._make_day(day_number, stops, context)
        self._log("repair", day_number, places, result.value, new)

        # Otherwise deleting a stop would be the easiest way to pass the checks.
        needed = min(self._count_real(old, context), len(places))
        is_enough = self._count_real(new, context) >= needed
        return PlannedDay(new if is_enough else old, calls=[result.record])

    async def edit(
        self, day_number: int, wish: EditRequest, last_problem: str | None, context: PlanContext
    ) -> PlannedDay:
        """Plan a day again as the user wants. The caller decides if the new day is good enough.

        last_problem: why the last answer was not. Raises ModelCallError if there is no usable
        answer.
        """
        places = self._picker.pick(
            day_number, context, free_first=wish.cheaper, more_of=wish.more_of
        )
        if not places:
            return PlannedDay(context.days[day_number - 1], calls=[])

        messages = self._writer.write_edit(day_number, places, wish, last_problem, context)
        result = await self._model.ask(messages, DayEdit)
        stops = self._read_stops(result.value, places)
        day = self._make_day(day_number, stops, context)
        self._log("edit", day_number, places, result.value, day)
        return PlannedDay(day, calls=[result.record])

    def _read_stops(self, answer: DayDraft, places: list[Place]) -> list[Stop]:
        """Put the real IDs back. places: the list the model has seen."""
        return [
            stop.model_copy(update={"place_id": read_short_id(stop.place_id, places)})
            for stop in answer.stops
        ]

    def _make_day(self, day_number: int, stops: list[Stop], context: PlanContext) -> DayPlan:
        """Add the date and the reasons for the meals, and drop places that were used before.

        An invented place stays, so that the checks report it.
        """
        seen = {
            stop.place_id
            for number, day in enumerate(context.days, start=1)
            for stop in day.stops
            if number != day_number and not self._serves_food(stop, context)
        }
        kept: list[Stop] = []
        for stop in sorted(stops, key=lambda stop: stop.start):
            if stop.place_id not in seen:
                seen.add(stop.place_id)
                kept.append(self._explain_meal(stop, context))
        return DayPlan(date=context.request.date_of(day_number), stops=kept)

    def _log(
        self, task: str, day_number: int, places: list[Place], answer: DayDraft, day: DayPlan
    ) -> None:
        """Show if a short day comes from the model, or from the stops we dropped."""
        fields = {
            "task": task,
            "day": day_number,
            "offered": len(places),
            "answered": len(answer.stops),
            "kept": len(day.stops),
        }
        logger.debug("Day planned", extra={"fields": fields})

    def _count_real(self, day: DayPlan, context: PlanContext) -> int:
        """Leave out invented places, because removing one is a good repair."""
        return sum(stop.place_id in context.places for stop in day.stops)

    def _explain_meal(self, stop: Stop, context: PlanContext) -> Stop:
        """Replace the reason of a meal with our data. A sight keeps the reason of the model."""
        if not self._serves_food(stop, context):
            return stop
        reason = write_meal_reason(context.places[stop.place_id], context.request)
        return stop.model_copy(update={"reason": reason})

    def _serves_food(self, stop: Stop, context: PlanContext) -> bool:
        place = context.places.get(stop.place_id)
        return place is not None and place.serves_food
