from typing import ClassVar

from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.models.plan import Problem


class OpeningHoursCheck(PlanCheck):
    """Finds stops at places that are closed, or may be closed."""

    name = "opening_hours"
    grouped_warning: ClassVar[str | None] = "Check opening hours for {count} places"

    def __init__(self, reader: OpeningHoursReader) -> None:
        self._reader = reader

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error for a stop when the place is closed, or a warning if we do not know."""
        problems: list[Problem] = []

        for day_number, day in enumerate(context.days, start=1):
            for stop in day.stops:
                place = context.places.get(stop.place_id)
                if place is None:
                    continue

                status = self._reader.status(place, day.date, stop.start, stop.end)
                if status == "open":
                    continue
                if status == "closed":
                    message = (
                        f"{place.name} is closed for some or all of the visit from "
                        f"{stop.start:%H:%M} to {stop.end:%H:%M}. Its opening hours are "
                        f"{place.opening_hours}. Choose another time, day or place."
                    )
                else:
                    message = (
                        f"We do not know if {place.name} is open at this time. Check before you go."
                    )
                problems.append(
                    Problem(
                        day=day_number,
                        check=self.name,
                        message=message,
                        severity="error" if status == "closed" else "warning",
                        place_ids=[place.id],
                    )
                )

        return problems
