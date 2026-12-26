import math
from datetime import time
from itertools import pairwise

from app.checks.distance import road_km, travel_minutes
from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.models.plan import Problem

MAX_TRAVEL_HOURS = 3  # in one day


class TravelTimeCheck(PlanCheck):
    """Finds stops that cannot be reached in time, and days with too much travel."""

    name = "travel_time"

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error for each stop that starts too soon, or a warning for a long day."""
        problems: list[Problem] = []

        for day_number, day in enumerate(context.days, start=1):
            stops = [stop for stop in day.stops if stop.place_id in context.places]
            stops.sort(key=lambda stop: stop.start)

            for index, following in enumerate(stops[1:], start=1):
                # Not always the stop just before it, because a long visit can still be going on.
                previous = max(stops[:index], key=lambda stop: stop.end)
                start_place = context.places[previous.place_id]
                end_place = context.places[following.place_id]
                needed = travel_minutes(road_km(start_place, end_place))

                gap = self._minutes(following.start) - self._minutes(previous.end)
                if gap >= needed:
                    continue
                if gap < 0:
                    message = (
                        f"The visits to {start_place.name} and {end_place.name} overlap. "
                        "Start the second visit later."
                    )
                else:
                    message = (
                        f"Getting from {start_place.name} to {end_place.name} takes about "
                        f"{math.ceil(needed)} minutes, but the plan leaves {gap}. "
                        "Start the second visit later or choose a closer place."
                    )
                problems.append(
                    Problem(
                        day=day_number,
                        check=self.name,
                        message=message,
                        severity="error",
                        place_ids=[start_place.id, end_place.id],
                    )
                )

            places = [context.places[stop.place_id] for stop in stops]
            total_minutes = sum(travel_minutes(road_km(a, b)) for a, b in pairwise(places))
            if total_minutes > MAX_TRAVEL_HOURS * 60:
                hours, minutes = divmod(math.ceil(total_minutes), 60)
                problems.append(
                    Problem(
                        day=day_number,
                        check=self.name,
                        message=(
                            f"This day has about {hours} h {minutes} min of travel. "
                            "Choose places that are closer together."
                        ),
                        severity="warning",
                    )
                )

        return problems

    def _minutes(self, value: time) -> int:
        """Return the minutes since midnight, because Python cannot subtract two times."""
        return value.hour * 60 + value.minute
