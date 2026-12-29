from collections import Counter
from dataclasses import replace

from app.agent.clean_text import clean_text
from app.agent.place_kinds import is_kind, is_known
from app.checks.cost_estimator import CostEstimator
from app.checks.plan_checker import PlanChecker
from app.checks.plan_context import PlanContext
from app.models.edit import EditRequest
from app.models.plan import DayPlan, Problem


class WishRules:
    """Decides if a changed day is good enough. It uses no model.

    The context always has the old day, and the places the user does not want.
    """

    def __init__(self, checker: PlanChecker, estimator: CostEstimator) -> None:
        self._checker = checker
        self._estimator = estimator

    def can_check(self, wish: EditRequest, context: PlanContext) -> bool:
        """Say if code can check all of the wish. If not, the user must look at the day."""
        can: list[bool] = []
        if wish.cheaper:
            can.append(self._estimator.total(context) is not None)
        if wish.avoid_stops:
            can.append(True)
        can += [is_known(kind, context.places.values()) for kind in wish.more_of]
        return bool(can) and all(can)

    def find_obstacle(self, number: int, wish: EditRequest, context: PlanContext) -> str | None:
        """Explain why planning this day again cannot help, or return None if it can."""
        day = context.days[number - 1]
        if self._knows_kinds(wish, context) and not self._count_unused(number, wish, context):
            return f"We found no more {self._write_kinds(wish)} for day {number}."

        only_cheaper = wish.cheaper and not (wish.avoid_stops or wish.more_of)
        if only_cheaper and self._estimator.day_cost(day, context) == 0:
            return f"Day {number} already has no entry fees or travel costs."

        only_avoid = wish.avoid_stops and not (wish.cheaper or wish.more_of)
        if only_avoid and not self._has_unwanted(day, context):
            return f"That stop is not on day {number}."
        return None

    def find_problem(
        self, new: DayPlan, number: int, wish: EditRequest, context: PlanContext
    ) -> str | None:
        """Explain why the new day is not good enough, or return None if it is.

        The text is for the user, and for the model when it tries again.
        """
        old = context.days[number - 1]
        if self._times(new) == self._times(old):
            return "The new day is the same as before."

        problems = [
            self._check_cost(new, old, wish, context),
            "The new day still has a stop that the user does not want."
            if self._has_unwanted(new, context)
            else None,
            self._check_kinds(new, old, wish, context),
            *(
                f"The new day has a problem: {p.message}"
                for p in self._new_errors(new, number, context)
            ),
        ]
        return " ".join(problem for problem in problems if problem) or None

    def _check_cost(
        self, new: DayPlan, old: DayPlan, wish: EditRequest, context: PlanContext
    ) -> str | None:
        before = self._estimator.day_cost(old, context)
        after = self._estimator.day_cost(new, context)
        if not wish.cheaper or before is None or after is None:
            return None
        # Whole rupees, so that the text never says that 700 must be less than 700. A day without
        # costs can only stay like that.
        before, after = round(before), round(after)
        if after < before or after == 0:
            return None
        return (
            f"The new day costs about ₹{after:,} for entry fees and local travel, "
            f"and the old day costs ₹{before:,}. It must be cheaper."
        )

    def _check_kinds(
        self, new: DayPlan, old: DayPlan, wish: EditRequest, context: PlanContext
    ) -> str | None:
        if not self._knows_kinds(wish, context):
            return None
        if self._count_kinds(new, wish, context) > self._count_kinds(old, wish, context):
            return None
        return f"The new day does not have more {self._write_kinds(wish)} than before."

    def _new_errors(self, new: DayPlan, number: int, context: PlanContext) -> list[Problem]:
        """Return the errors of checks that find more errors than on the old day."""
        days = list(context.days)
        days[number - 1] = new
        before = Counter(problem.check for problem in self._find_errors(number, context))
        errors = self._find_errors(number, replace(context, days=days))
        after = Counter(problem.check for problem in errors)
        return [problem for problem in errors if after[problem.check] > before[problem.check]]

    def _find_errors(self, number: int, context: PlanContext) -> list[Problem]:
        """Return the errors of this day and of the whole trip, such as the budget."""
        return [
            problem
            for problem in self._checker.check(context)
            if problem.severity == "error" and problem.day in (number, None)
        ]

    def _knows_kinds(self, wish: EditRequest, context: PlanContext) -> bool:
        places = context.places.values()
        return bool(wish.more_of) and all(is_known(kind, places) for kind in wish.more_of)

    def _count_unused(self, number: int, wish: EditRequest, context: PlanContext) -> int:
        """Count the places of this kind that the day could still get."""
        used = {
            stop.place_id
            for other, day in enumerate(context.days, start=1)
            for stop in day.stops
            # Only a restaurant may be used on several days.
            if other == number or not self._serves_food(stop.place_id, context)
        }
        return sum(
            any(is_kind(place, kind) for kind in wish.more_of)
            for place in context.places.values()
            if place.id not in used | context.unwanted
        )

    def _count_kinds(self, day: DayPlan, wish: EditRequest, context: PlanContext) -> int:
        places = [
            context.places[id_] for id_ in {s.place_id for s in day.stops} & context.places.keys()
        ]
        return sum(any(is_kind(place, kind) for kind in wish.more_of) for place in places)

    def _has_unwanted(self, day: DayPlan, context: PlanContext) -> bool:
        return any(stop.place_id in context.unwanted for stop in day.stops)

    def _serves_food(self, place_id: str, context: PlanContext) -> bool:
        place = context.places.get(place_id)
        return place is not None and place.serves_food

    def _times(self, day: DayPlan) -> list[tuple[object, ...]]:
        """Leave out the reasons, because new words are not a new day."""
        return [(stop.place_id, stop.start, stop.end) for stop in day.stops]

    def _write_kinds(self, wish: EditRequest) -> str:
        return " or ".join(clean_text(kind) for kind in wish.more_of)
