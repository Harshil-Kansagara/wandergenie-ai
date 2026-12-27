from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.checks.rain import has_dry_day, is_wet
from app.enums.pace import Pace
from app.models.plan import DayPlan, Problem

MEALS = 2  # in one day
# Our own choice. The meals are included.
MIN_STOPS = {Pace.RELAXED: 4, Pace.NORMAL: 5, Pace.PACKED: 6}


class StopCountCheck(PlanCheck):
    """Finds days with too few stops, so that an empty day never passes."""

    name = "stop_count"

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error if a stop can be added, or a warning if too few places are left."""
        problems: list[Problem] = []
        minimum = MIN_STOPS[context.request.pace]

        for day_number, day in enumerate(context.days, start=1):
            count = len({stop.place_id for stop in day.stops})
            if count >= minimum:
                continue

            possible = min(minimum, self._count_suitable(day, context))
            if count < possible:
                severity = "error"
                message = f"This day has {count} stops. Plan at least {possible}."
            else:
                severity = "warning"
                message = (
                    f"This day has only {count} stops, because there are too few suitable places."
                )
            problems.append(
                Problem(day=day_number, check=self.name, message=message, severity=severity)
            )

        return problems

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
            if place.serves_food:
                restaurants += 1
            elif place.id not in used and not (avoid_outdoors and place.indoor is False):
                sights += 1
        return sights + min(restaurants, MEALS)
