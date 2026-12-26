from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.models.plan import Problem


class PlanChecker:
    """Runs every check, and groups warnings that say the same about several places."""

    def __init__(self, checks: list[PlanCheck]) -> None:
        self._checks = checks

    def check(self, context: PlanContext) -> list[Problem]:
        problems: list[Problem] = []
        for check in self._checks:
            problems += self._group_warnings(check, check.find_problems(context))
        return problems

    def _group_warnings(self, check: PlanCheck, problems: list[Problem]) -> list[Problem]:
        """Replace the warnings about one place each with a single warning, placed last.

        Nothing changes if they are all about the same place.
        """
        if check.grouped_warning is None:
            return problems

        single = [p for p in problems if p.severity == "warning" and len(p.place_ids) == 1]
        place_ids = list(dict.fromkeys(problem.place_ids[0] for problem in single))
        if len(place_ids) < 2:
            return problems

        days = {problem.day for problem in single}
        grouped = Problem(
            day=days.pop() if len(days) == 1 else None,
            check=check.name,
            message=check.grouped_warning.format(count=len(place_ids)),
            severity="warning",
            place_ids=place_ids,
        )
        return [problem for problem in problems if problem not in single] + [grouped]
