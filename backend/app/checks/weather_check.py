from typing import ClassVar

from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.models.plan import Problem

WET_DAY_MM = 20  # rain in one day, or more


class WeatherCheck(PlanCheck):
    """Finds stops that heavy rain may spoil, and days without a forecast."""

    name = "weather"
    grouped_warning: ClassVar[str | None] = "Rain may affect {count} places"

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error for an outdoor stop that could move to a drier day, or a warning."""
        problems: list[Problem] = []
        missing_days: list[str] = []
        has_dry_day = False

        for day_number, day in enumerate(context.days, start=1):
            weather = context.weather.get(day.date)
            if weather is None:
                missing_days.append(str(day_number))
            elif weather.rain_mm < WET_DAY_MM:
                has_dry_day = True

        for day_number, day in enumerate(context.days, start=1):
            weather = context.weather.get(day.date)
            # A day without a forecast is not wet or dry. It gets its own warning below.
            if weather is None or weather.rain_mm < WET_DAY_MM:
                continue

            for stop in day.stops:
                place = context.places.get(stop.place_id)
                if place is None or place.indoor is True:
                    continue

                severity = "warning"
                if place.indoor is None:
                    message = (
                        f"Heavy rain is forecast, and we do not know if {place.name} is indoors. "
                        "Check before you go."
                    )
                elif has_dry_day:
                    severity = "error"
                    message = (
                        f"{place.name} is outdoors, and heavy rain is forecast. "
                        "Move it to a drier day or choose an indoor place."
                    )
                else:
                    message = (
                        f"{place.name} is outdoors, and heavy rain is forecast on every day we "
                        "have a forecast for. Consider an indoor place."
                    )
                problems.append(
                    Problem(
                        day=day_number,
                        check=self.name,
                        message=message,
                        severity=severity,
                        place_ids=[place.id],
                    )
                )

        if missing_days:
            problems.append(
                Problem(
                    day=None,
                    check=self.name,
                    message=(
                        f"There is no weather forecast for day(s) {', '.join(missing_days)}. "
                        "Check again closer to the trip."
                    ),
                    severity="warning",
                )
            )

        return problems
