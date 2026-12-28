import logging
from dataclasses import dataclass, replace

from app.agent.day_planner import DayPlanner
from app.checks.cost_estimator import CostEstimator
from app.checks.plan_checker import PlanChecker
from app.checks.plan_context import PlanContext
from app.llm.errors import ModelCallError
from app.models.call_record import CallRecord
from app.models.plan import DayPlan, Problem

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RepairRound:
    """The plan after one round. It is never worse than before."""

    days: list[DayPlan]
    helped: bool  # at least one day is better
    calls: list[CallRecord]
    # Why the round stopped early, in words for the user.
    failure: str | None = None


class PlanRepairer:
    """Repairs the days with errors, one at a time, and keeps a new day only if it is better."""

    def __init__(self, planner: DayPlanner, checker: PlanChecker, estimator: CostEstimator) -> None:
        self._planner = planner
        self._checker = checker
        self._estimator = estimator

    async def repair(
        self, context: PlanContext, problems: list[Problem], max_days: int
    ) -> RepairRound:
        """Repair at most max_days days, those with the most errors first."""
        errors = self._errors_by_day(context, problems)
        most_first = sorted(errors, key=lambda day_number: (-len(errors[day_number]), day_number))
        helped = False
        calls: list[CallRecord] = []

        for day_number in most_first[:max_days]:
            try:
                planned = await self._planner.repair(day_number, errors[day_number], context)
            except ModelCallError as error:
                calls.append(error.record)
                return RepairRound(context.days, helped, calls, error.user_message)

            calls += planned.calls
            days = list(context.days)
            days[day_number - 1] = planned.day
            candidate = replace(context, days=days)
            is_better = self._is_better(candidate, context)
            self._log(day_number, context, candidate, is_better)
            if is_better:
                context = candidate
                helped = True
        return RepairRound(context.days, helped, calls)

    def _errors_by_day(
        self, context: PlanContext, problems: list[Problem]
    ) -> dict[int, list[Problem]]:
        """An error about the whole trip, such as the budget, goes to the most expensive day."""
        errors: dict[int, list[Problem]] = {}
        for problem in problems:
            if problem.severity == "error":
                day_number = problem.day or self._most_expensive_day(context)
                errors.setdefault(day_number, []).append(problem)
        return errors

    def _most_expensive_day(self, context: PlanContext) -> int:
        costs = [self._estimator.day_cost(day, context) or 0 for day in context.days]
        return costs.index(max(costs)) + 1

    def _is_better(self, new: PlanContext, old: PlanContext) -> bool:
        """Fewer errors is better. If both are over the budget, so is a lower cost."""
        new_errors, old_errors = self._find_errors(new), self._find_errors(old)
        if len(new_errors) != len(old_errors):
            return len(new_errors) < len(old_errors)

        # Without this, three useful savings could each be thrown away.
        if "budget" in new_errors and "budget" in old_errors:
            return (self._estimator.total(new) or 0) < (self._estimator.total(old) or 0)
        return False

    def _log(self, day_number: int, old: PlanContext, new: PlanContext, kept: bool) -> None:
        fields = {
            "day": day_number,
            "errors_before": len(self._find_errors(old)),  # in the whole plan
            "errors_after": len(self._find_errors(new)),
            "kept": kept,
        }
        logger.debug("Day repaired", extra={"fields": fields})

    def _find_errors(self, context: PlanContext) -> list[str]:
        """Return the name of the check for each error."""
        return [p.check for p in self._checker.check(context) if p.severity == "error"]
