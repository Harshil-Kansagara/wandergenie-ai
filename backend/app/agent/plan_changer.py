import logging
from dataclasses import dataclass, field

from app.agent.food_needs import change_needs, explain_change
from app.agent.meal_reason import explain_meal
from app.agent.plan_versions import read_version
from app.agent.prompts import write_date
from app.agent.state import TripState
from app.enums.edit_kind import EditKind
from app.models.daily_weather import DailyWeather
from app.models.edit import EditRequest
from app.models.place import Place
from app.models.plan import DayPlan
from app.models.plan_version import PlanVersion
from app.models.trip import TripRequest
from app.travel.errors import TravelDataError
from app.travel.place_source import PlaceSource
from app.travel.weather_source import WeatherSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChangedPlan:
    """The copy of the plan after a change, before it is checked."""

    plan: PlanVersion
    # The numbers of new days, which still have to be drafted.
    days_to_plan: list[int] = field(default_factory=list)
    # Only the new ones.
    places: dict[str, Place] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


class PlanChanger:
    """Changes the budget, the food needs or the dates of a plan. It uses no model.

    The stops stay the same. The checks find out which days no longer work.
    """

    def __init__(self, place_source: PlaceSource, weather_source: WeatherSource) -> None:
        self._place_source = place_source
        self._weather_source = weather_source

    async def change(self, edit: EditRequest, state: TripState) -> ChangedPlan:
        """Return a changed copy of the plan. If a service fails, the old data is used."""
        plan = read_version(state)
        match edit.kind:
            case EditKind.BUDGET:
                request = plan.request.model_copy(update={"budget_inr": edit.budget_inr})
                return ChangedPlan(plan.model_copy(update={"request": request}))
            case EditKind.DIET:
                return await self._change_diet(edit, plan, state)
            case EditKind.START_DATE:
                request = plan.request.model_copy(update={"start_date": edit.start_date})
                return ChangedPlan(await self._move(plan, request, plan.days, state))
            case EditKind.LENGTH:
                return await self._change_length(edit, plan, state)
            case _:
                raise ValueError(f"{edit.kind} does not change the whole plan")

    async def _change_diet(
        self, edit: EditRequest, plan: PlanVersion, state: TripState
    ) -> ChangedPlan:
        """Also write the reasons of all meals again, because they say what suits the group."""
        old = plan.request
        request = change_needs(old, edit)
        places, notes = state["places"], explain_change(old, request)
        # The first search did not look for restaurants with the new diet.
        if (request.diet or set()) - (old.diet or set()):
            try:
                found = await self._place_source.find_places(state["location"], request.diet)
                # The old ones stay as they are, because the plan uses them.
                places = {place.id: place for place in found} | places
            except TravelDataError:
                notes.append(
                    "We could not search for more restaurants, so we used the ones we had found."
                )

        days = [
            day.model_copy(
                update={"stops": [explain_meal(stop, places, request) for stop in day.stops]}
            )
            for day in plan.days
        ]
        new_places = {id_: place for id_, place in places.items() if id_ not in state["places"]}
        changed = plan.model_copy(update={"request": request, "days": days})
        return ChangedPlan(changed, places=new_places, notes=notes)

    async def _change_length(
        self, edit: EditRequest, plan: PlanVersion, state: TripState
    ) -> ChangedPlan:
        """New days come after the last one. Without its first days, the trip starts later."""
        old = plan.request
        if edit.total_days > old.days:
            request = old.model_copy(update={"days": edit.total_days})
            new_days = list(range(old.days + 1, edit.total_days + 1))
            return ChangedPlan(await self._move(plan, request, plan.days, state), new_days)

        kept = [number for number in range(1, old.days + 1) if number not in edit.days]
        request = old.model_copy(
            update={"days": edit.total_days, "start_date": old.date_of(kept[0])}
        )
        days = [plan.days[number - 1] for number in kept]
        notes = []
        if removed := kept[0] - 1:
            first = "first day" if removed == 1 else f"first {removed} days"
            start = write_date(request.start_date)
            notes = [f"Without its {first}, the trip now starts on {start}."]
        return ChangedPlan(await self._move(plan, request, days, state), notes=notes)

    async def _move(
        self, plan: PlanVersion, request: TripRequest, days: list[DayPlan], state: TripState
    ) -> PlanVersion:
        """Give the days their dates in the new request, and get the weather for new dates."""
        dated = [
            day.model_copy(update={"date": request.date_of(number)})
            for number, day in enumerate(days, start=1)
        ]
        forecast = plan.forecast
        if self._dates(request) - self._dates(plan.request):
            forecast = await self._find_forecast(request, state) or forecast
        return plan.model_copy(update={"request": request, "days": dated, "forecast": forecast})

    async def _find_forecast(
        self, request: TripRequest, state: TripState
    ) -> list[DailyWeather] | None:
        """Return None if it fails. The checks warn about every day without a forecast."""
        try:
            found = await self._weather_source.get_forecast(
                state["location"], request.start_date, request.days
            )
        except TravelDataError:
            logger.warning("No new forecast, so the old one is used")
            return None
        return [weather for weather in found.values() if weather is not None]

    def _dates(self, request: TripRequest) -> set[object]:
        return {request.date_of(number) for number in range(1, request.days + 1)}
