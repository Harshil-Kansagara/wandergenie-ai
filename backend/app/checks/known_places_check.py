from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.models.plan import Problem


class KnownPlacesCheck(PlanCheck):
    """Finds stops that use a place ID the model invented."""

    name = "known_places"

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return one error for each stop whose place ID is not in context.places."""
        problems: list[Problem] = []

        for day_number, day in enumerate(context.days, start=1):
            for stop in day.stops:
                if stop.place_id not in context.places:
                    problems.append(
                        Problem(
                            day=day_number,
                            check=self.name,
                            message=(
                                f"{stop.place_id} is not in the list of places. "
                                "Choose a place from the list instead."
                            ),
                            severity="error",
                            place_ids=[stop.place_id],
                        )
                    )

        return problems
