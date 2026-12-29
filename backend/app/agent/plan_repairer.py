import logging
from collections.abc import Set
from dataclasses import dataclass, field, replace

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
    # Why the round stopped early.
    failure: ModelCallError | None = None
    # The numbers of the days that got a new answer, also if it was not better.
    tried: list[int] = field(default_factory=list)


class PlanRepairer:
    """Repairs the days with errors, one at a time, and keeps a new day only if it is better."""

    def __init__(self, planner: DayPlanner, checker: PlanChecker, estimator: CostEstimator) -> None:
        self._planner = planner
        self._checker = checker
        self._estimator = estimator

    async def repair(
        self,
        context: PlanContext,
        problems: list[Problem],
        max_days: int,
        skip_days: Set[int] = frozenset(),
    ) -> RepairRound:
        """Repair at most max_days days, those with the most errors first.

        skip_days: the numbers of days that must not change.
        """
        errors = self._errors_by_day(context, problems, skip_days)
        most_first = sorted(errors, key=lambda day_number: (-len(errors[day_number]), day_number))
        helped = False
        calls: list[CallRecord] = []
        tried: list[int] = []

        for day_number in most_first[:max_days]:
            try:
                planned = await self._planner.repair(day_number, errors[day_number], context)
            except ModelCallError as error:
                calls.append(error.record)
                return RepairRound(context.days, helped, calls, error, tried)

            tried.append(day_number)
            calls += planned.calls
            days = list(context.days)
            days[day_number - 1] = planned.day
            candidate = replace(context, days=days)
            is_better = self._is_better(candidate, context)
            self._log(day_number, context, candidate, is_better)
            if is_better:
                context = candidate
                helped = True
        return RepairRound(context.days, helped, calls, tried=tried)

    def _errors_by_day(
        self, context: PlanContext, problems: list[Problem], skip_days: Set[int]
    ) -> dict[int, list[Problem]]:
        """An error about the whole trip, such as the budget, goes to the most expensive day."""
        free = [n for n in range(1, len(context.days) + 1) if n not in skip_days]
        errors: dict[int, list[Problem]] = {}
        for problem in problems:
            if problem.severity != "error" or not free:
                continue
            day_number = problem.day or self._most_expensive_day(context, free)
            if day_number in free:
                errors.setdefault(day_number, []).append(problem)
        return errors

    def _most_expensive_day(self, context: PlanContext, day_numbers: list[int]) -> int:
        def cost(day_number: int) -> float:
            return self._estimator.day_cost(context.days[day_number - 1], context) or 0

        return max(day_numbers, key=cost)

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
