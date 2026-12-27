import math
from typing import Literal

from app.checks.cost_estimator import CostEstimator
from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.models.plan import Problem

ERROR_FACTOR = 1.2  # more than 20% over the budget is an error


class BudgetCheck(PlanCheck):
    """Compares the budget with a rough cost of food, entry fees and local travel."""

    name = "budget"

    def __init__(self, estimator: CostEstimator) -> None:
        self._estimator = estimator

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error if the trip costs far too much, or a warning if a little or unknown."""
        budget = context.request.budget_inr
        if budget is None or context.request.travellers is None:
            return self._problem(
                "warning",
                "The budget was not checked. Tell us your budget and the number of travellers.",
            )

        food, total = self._estimator.food(context), self._estimator.total(context)
        if food is None or total is None:
            return self._problem(
                "warning",
                "The budget was not checked, because we have no prices for "
                f"{context.location.country or 'this destination'}.",
            )

        # The agent cannot make food cheaper, so this is not an error.
        if food > budget:
            return self._problem(
                "warning",
                f"The budget is too small. Food alone costs about ₹{food:,} (estimated, using "
                f"Indian prices, not flights or hotels), and the budget is ₹{budget:,}. "
                "Raise the budget or plan fewer days.",
            )

        if total <= budget:
            return []

        return self._problem(
            "error" if total > budget * ERROR_FACTOR else "warning",
            f"Food, entry fees and local travel cost about ₹{math.ceil(total):,} (estimated, using "
            f"Indian prices, not flights or hotels), and the budget is ₹{budget:,}. "
            "Choose free sights or places that are closer together.",
        )

    def _problem(self, severity: Literal["error", "warning"], message: str) -> list[Problem]:
        return [Problem(day=None, check=self.name, message=message, severity=severity)]
