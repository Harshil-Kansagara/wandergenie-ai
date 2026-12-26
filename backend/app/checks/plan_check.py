from abc import ABC, abstractmethod
from typing import ClassVar

from app.checks.plan_context import PlanContext
from app.models.plan import Problem


class PlanCheck(ABC):
    """Looks for one kind of problem in a plan, without a model or the network.

    An error is certain and the agent can fix it. Anything unknown or not fixable is a warning.
    """

    # Goes into Problem.check, such as "opening_hours".
    name: ClassVar[str]
    # Such as "Check opening hours for {count} places". None means warnings are not grouped.
    grouped_warning: ClassVar[str | None] = None

    @abstractmethod
    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return every problem found, or an empty list.

        A message names the place, the reason and what would fix it.
        """
