from typing import ClassVar

from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.enums.diet import Diet
from app.models.plan import Problem


class DietCheck(PlanCheck):
    """Finds restaurants and cafes that may not suit what the group eats."""

    name = "diet"
    grouped_warning: ClassVar[str | None] = "Check the diet options at {count} places"

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error if a place states "no" to a needed diet, or a warning if not stated."""
        problems: list[Problem] = []
        diets, other_diet = context.request.diet, context.request.other_diet

        if other_diet:
            problems.append(
                Problem(
                    day=None,
                    check=self.name,
                    message=(
                        f"We could not check the restaurants for: {', '.join(other_diet)}. "
                        "Ask each one before you go."
                    ),
                    severity="warning",
                )
            )

        # None means the user did not say. The other diet is an answer too.
        if diets is None and not other_diet:
            return [
                Problem(
                    day=None,
                    check=self.name,
                    message=(
                        "Restaurants were not checked, because we do not know what the group eats. "
                        "Tell us about any diets."
                    ),
                    severity="warning",
                )
            ]

        # An empty set means the group has no restrictions.
        if not diets:
            return problems

        for day_number, day in enumerate(context.days, start=1):
            for stop in day.stops:
                place = context.places.get(stop.place_id)
                if place is None or not place.serves_food:
                    continue

                unsupported = {diet for diet in diets if place.diet_options.get(diet) is False}
                if unsupported:
                    problems.append(
                        Problem(
                            day=day_number,
                            check=self.name,
                            message=(
                                f"{place.name} does not offer {self._names(unsupported)} food. "
                                "Choose another restaurant or cafe."
                            ),
                            severity="error",
                            place_ids=[place.id],
                        )
                    )
                    continue

                not_stated = diets - place.diet_options.keys()
                if not_stated:
                    problems.append(
                        Problem(
                            day=day_number,
                            check=self.name,
                            message=(
                                f"{place.name} does not say if it offers "
                                f"{self._names(not_stated)} food. Ask before you go."
                            ),
                            severity="warning",
                            place_ids=[place.id],
                        )
                    )

        return problems

    def _names(self, diets: set[Diet]) -> str:
        """Return text such as "gluten free, halal"."""
        return ", ".join(sorted(diet.replace("_", " ") for diet in diets))
