from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.checks.rain import has_dry_day, is_wet
from app.enums.pace import Pace
from app.models.place import Place
from app.models.plan import DayPlan, Problem

MEALS = 2  # in one day, at different places
# Our own choice. The meals are included.
MIN_STOPS = {Pace.RELAXED: 4, Pace.NORMAL: 5, Pace.PACKED: 6}


class StopCountCheck(PlanCheck):
    """Finds days with too few stops or meals, so that an empty day never passes."""

    name = "stop_count"

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error if a stop or meal can be added, or a warning if nothing is left."""
        problems: list[Problem] = []
        for day_number, day in enumerate(context.days, start=1):
            for problem in (
                self._check_stops(day_number, day, context),
                self._check_meals(day_number, day, context),
            ):
                if problem is not None:
                    problems.append(problem)
        return problems

    def _check_stops(self, day_number: int, day: DayPlan, context: PlanContext) -> Problem | None:
        minimum = MIN_STOPS[context.request.pace]
        count = len({stop.place_id for stop in day.stops})
        if count >= minimum:
            return None

        possible = min(minimum, self._count_suitable(day, context))
        if count < possible:
            message = f"This day has {count} stops. Plan at least {possible}."
            return Problem(day=day_number, check=self.name, message=message, severity="error")
        message = f"This day has only {count} stops, because there are too few suitable places."
        return Problem(day=day_number, check=self.name, message=message, severity="warning")

    def _check_meals(self, day_number: int, day: DayPlan, context: PlanContext) -> Problem | None:
        """Lunch and dinner must be at different places. They may be used on other days too."""
        restaurants = {p.id for p in context.places.values() if self._can_eat_at(p, context)}
        count = len({stop.place_id for stop in day.stops} & restaurants)
        if count >= MEALS:
            return None

        possible = min(MEALS, sum(self._is_allowed(id_, day, context) for id_ in restaurants))
        if count < possible:
            message = f"Places to eat on this day: {count}. Plan at least {possible}."
            return Problem(day=day_number, check=self.name, message=message, severity="error")
        message = (
            f"Places to eat on this day: {count}, because there are too few suitable restaurants."
        )
        return Problem(day=day_number, check=self.name, message=message, severity="warning")

    def _can_eat_at(self, place: Place, context: PlanContext) -> bool:
        """Leave out a restaurant that states "no" to a needed diet, but not an unknown one."""
        diets = context.request.diet or set()
        return place.serves_food and all(
            place.diet_options.get(diet) is not False for diet in diets
        )

    def _is_allowed(self, place_id: str, day: DayPlan, context: PlanContext) -> bool:
        """Leave out a place the user does not want, unless this day still has it."""
        return place_id not in context.unwanted or any(s.place_id == place_id for s in day.stops)

    def _count_suitable(self, day: DayPlan, context: PlanContext) -> int:
        """Count the sights this day could use, and restaurants for its meals.

        A restaurant may be used on several days, but a sight may not.
        """
        used = {stop.place_id for other in context.days if other is not day for stop in other.stops}
        avoid_outdoors = is_wet(context.weather.get(day.date)) and has_dry_day(
            context.weather.values()
        )
        sights = restaurants = 0
        for place in context.places.values():
            if not self._is_allowed(place.id, day, context):
                continue
            if place.serves_food:
                restaurants += self._can_eat_at(place, context)
            elif place.id not in used and not (avoid_outdoors and place.indoor is False):
                sights += 1
        return sights + min(restaurants, MEALS)
