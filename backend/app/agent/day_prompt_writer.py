import math

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from app.agent.prompts import DRAFT, REPAIR, write_date
from app.agent.short_ids import write_short_ids
from app.checks.cost_estimator import CostEstimator
from app.checks.plan_context import PlanContext
from app.checks.rain import is_wet
from app.checks.stop_count_check import MEALS, MIN_STOPS
from app.enums.pace import Pace
from app.models.place import Place
from app.models.plan import DayPlan, Problem

MAX_STOPS = {Pace.RELAXED: 5, Pace.NORMAL: 6, Pace.PACKED: 8}
MAX_NAME = 60  # characters
MAX_HOURS = 100
KM_PER_DEGREE = 111.2  # of latitude


class DayPromptWriter:
    """Writes the messages that ask the model to draft or repair one day."""

    def __init__(self, estimator: CostEstimator) -> None:
        self._estimator = estimator

    def write_draft(
        self, day_number: int, places: list[Place], context: PlanContext
    ) -> list[BaseMessage]:
        low, high = self._stop_limits(places, context)
        return [
            SystemMessage(DRAFT.format(low=low, high=high)),
            HumanMessage(self._describe(day_number, places, context, show_free=False)),
        ]

    def write_repair(
        self,
        day_number: int,
        places: list[Place],
        problems: list[Problem],
        context: PlanContext,
    ) -> list[BaseMessage]:
        day = context.days[day_number - 1]
        low, high = self._stop_limits(places, context)
        stops = max(low, min(len(day.stops), len(places)))
        save_money = any(problem.check == "budget" for problem in problems)
        parts = [
            self._describe(day_number, places, context, show_free=save_money),
            f"The day now:\n{self._write_stops(day, places, context)}",
            "Problems:\n" + "\n".join(f"- {self._clean(p.message)}" for p in problems),
        ]
        return [
            SystemMessage(REPAIR.format(low=low, high=max(high, stops), stops=stops)),
            HumanMessage("\n\n".join(parts)),
        ]

    def _stop_limits(self, places: list[Place], context: PlanContext) -> tuple[int, int]:
        """Return how many stops to ask for. Never more than the list allows."""
        restaurants = sum(place.serves_food for place in places)
        possible = len(places) - restaurants + min(restaurants, MEALS)
        pace = context.request.pace
        return min(MIN_STOPS[pace], possible), min(MAX_STOPS[pace], possible)

    def _describe(
        self, day_number: int, places: list[Place], context: PlanContext, show_free: bool
    ) -> str:
        request = context.request
        diets = sorted(diet.replace("_", " ") for diet in request.diet or ())
        if request.other_diet:
            diets.append(self._clean(request.other_diet))
        travellers = f"{request.travellers} travellers" if request.travellers else "size unknown"
        lines = [
            f"Day {day_number} of {request.days}: {write_date(request.date_of(day_number))}.",
            f"Weather: {self._write_weather(day_number, context)}.",
            f"Group: {travellers}. Diet: {', '.join(diets) or 'not stated'}. "
            f"Interests: {', '.join(request.interests) or 'not stated'}. Pace: {request.pace}.",
            "",
            "place_id | name | kind | position | opening hours | notes",
            *self._write_places(places, context, show_free),
        ]
        return "\n".join(lines)

    def _write_weather(self, day_number: int, context: PlanContext) -> str:
        weather = context.weather.get(context.request.date_of(day_number))
        if weather is None:
            return "no forecast"
        text = (
            f"{weather.min_celsius:.0f} to {weather.max_celsius:.0f} °C, "
            f"{weather.rain_mm:.0f} mm of rain"
        )
        return f"{text}. Heavy rain, so prefer indoor places" if is_wet(weather) else text

    def _write_places(
        self, places: list[Place], context: PlanContext, show_free: bool
    ) -> list[str]:
        middle_lat = sum(place.latitude for place in places) / len(places)
        middle_lon = sum(place.longitude for place in places) / len(places)
        # A degree of longitude is shorter away from the equator.
        km_per_lon = KM_PER_DEGREE * math.cos(math.radians(middle_lat))

        short_ids = write_short_ids(places)
        lines: list[str] = []
        for place in places:
            east = round((place.longitude - middle_lon) * km_per_lon)
            north = round((place.latitude - middle_lat) * KM_PER_DEGREE)
            notes = [f"{d}: {'yes' if ok else 'no'}" for d, ok in place.diet_options.items()]
            if place.serves_food:
                # Said out loud, because the model once called such a restaurant vegetarian.
                unknown = (context.request.diet or set()) - place.diet_options.keys()
                notes += [f"{d}: not stated" for d in sorted(unknown)]
            if show_free and self._estimator.is_free(place, context):
                notes.append("free entry")
            columns = [
                short_ids[place.id],
                self._clean(place.name)[:MAX_NAME],
                place.kind,
                f"{east}, {north}",
                self._clean(place.opening_hours or "unknown")[:MAX_HOURS],
                ", ".join(notes),
            ]
            lines.append(" | ".join(columns))
        return lines

    def _write_stops(self, day: DayPlan, places: list[Place], context: PlanContext) -> str:
        short_ids = write_short_ids(places)
        lines: list[str] = []
        for stop in day.stops:
            place = context.places.get(stop.place_id)
            name = self._clean(place.name)[:MAX_NAME] if place else "Unknown place"
            # A place that is closed that day, for example, is no longer on offer.
            shown = short_ids.get(stop.place_id, f"{name} (not in the list)")
            lines.append(f"- {shown} from {stop.start:%H:%M} to {stop.end:%H:%M}")
        return "\n".join(lines) or "- no stops"

    def _clean(self, text: str) -> str:
        """Keep text from outside on one line and in one column, so it cannot look like ours."""
        return " ".join(text.replace("|", " ").split())
