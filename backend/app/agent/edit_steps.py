import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.agent.check_log import log_check
from app.agent.day_planner import DayPlanner
from app.agent.edit_reader import EditReader
from app.agent.edit_rules import EditRules
from app.agent.failure_text import make_failure
from app.agent.locked_days import choose_locked_days
from app.agent.plan_versions import make_context, read_version
from app.agent.state import TripState
from app.agent.stop_numbers import number_stops
from app.agent.wish_rules import WishRules
from app.checks.plan_checker import PlanChecker
from app.llm.errors import ModelCallError

logger = logging.getLogger(__name__)

MAX_REPAIRS = 3  # for one edit: second tries for a day


class EditSteps:
    """The steps of the graph that change a finished plan. Each returns the fields it changes.

    They work on the copy in state["edit"]. The plan of the trip stays as it is until finish.
    """

    def __init__(
        self,
        reader: EditReader,
        rules: EditRules,
        planner: DayPlanner,
        wish_rules: WishRules,
        checker: PlanChecker,
        now: Callable[[], datetime],
    ) -> None:
        """now: the time with a time zone."""
        self._reader = reader
        self._rules = rules
        self._planner = planner
        self._wish_rules = wish_rules
        self._checker = checker
        self._now = now

    async def read(self, state: TripState) -> dict[str, Any]:
        """Read the user's words. If the change is not possible, explain it and end the edit."""
        edit, trip, days = state["edit"], state["request"], state["days"]
        try:
            result = await self._reader.read(edit.words, trip, days, state["places"])
        except ModelCallError as error:
            return {
                "failure": make_failure("read_edit", error, self._now()),
                "calls": [error.record],
            }

        request = self._rules.complete(result.value, trip, days)
        if problem := self._rules.find_problem(request, trip, days):
            return {"edit": None, "edit_notes": [problem], "calls": [result.record]}
        return {
            "edit": edit.model_copy(update={"request": request}),
            "calls": [result.record],
        }

    async def prepare(self, state: TripState) -> dict[str, Any]:
        """Copy the plan, and choose the days to plan again. A day that cannot improve is not."""
        edit, plan = state["edit"], read_version(state)
        numbers = number_stops(plan.days)
        avoided = {id_ for id_, number in numbers.items() if number in edit.request.avoid_stops}
        plan = plan.model_copy(update={"unwanted": plan.unwanted | avoided})

        # Chosen once. A repair must not unlock another day.
        locked = choose_locked_days(edit.request, plan.problems, len(plan.days))
        context = make_context(plan, state)
        days_to_plan: list[int] = []
        notes: list[str] = []
        for number in edit.request.days:
            if number in locked:
                continue
            if obstacle := self._wish_rules.find_obstacle(number, edit.request, context):
                notes.append(obstacle)
            else:
                days_to_plan.append(number)

        changes = {"plan": plan, "locked_days": locked, "days_to_plan": days_to_plan}
        return {"edit": edit.model_copy(update=changes), "edit_notes": notes}

    async def plan_day(self, state: TripState) -> dict[str, Any]:
        """Plan the next day again, with one model call, so that every finished day is saved.

        A day that is not good enough is tried once more. Then the old day stays.
        """
        edit = state["edit"]
        number = edit.days_to_plan[0]
        context = make_context(edit.plan, state)
        try:
            planned = await self._planner.edit(number, edit.request, edit.last_problem, context)
        except ModelCallError as error:
            return {
                "failure": make_failure("plan_edit_day", error, self._now()),
                "calls": [error.record],
            }

        problem = self._wish_rules.find_problem(planned.day, number, edit.request, context)
        fields = {"day": number, "good_enough": problem is None}
        logger.debug("Day changed", extra={"fields": fields})

        if problem and edit.last_problem is None and edit.repairs < MAX_REPAIRS:
            changes = {"last_problem": problem, "repairs": edit.repairs + 1}
            return {"edit": edit.model_copy(update=changes), "calls": planned.calls}

        changes = {"days_to_plan": edit.days_to_plan[1:], "last_problem": None}
        notes = state["edit_notes"]
        if problem:
            notes = [*notes, f"We kept the old day {number}. {problem}"]
        else:
            days = list(edit.plan.days)
            days[number - 1] = planned.day
            changes["plan"] = edit.plan.model_copy(update={"days": days})
            if not self._wish_rules.can_check(edit.request, context):
                notes = [
                    *notes,
                    f"We changed day {number}, but we cannot check if it is what you want. "
                    "Please look at it.",
                ]
        return {
            "edit": edit.model_copy(update=changes),
            "edit_notes": notes,
            "calls": planned.calls,
        }

    async def check(self, state: TripState) -> dict[str, Any]:
        """Run every check on the whole copy, so that its problems belong to it."""
        edit = state["edit"]
        problems = self._checker.check(make_context(edit.plan, state))
        log_check(problems)
        plan = edit.plan.model_copy(update={"problems": problems})
        return {"edit": edit.model_copy(update={"plan": plan})}

    async def finish(self, state: TripState) -> dict[str, Any]:
        """Make the copy the plan of the trip, and keep the old plan for undo.

        If every day stayed the same, the trip does not change, and undo goes back as before.
        """
        plan = state["edit"].plan
        if plan.days == state["days"]:
            return {"edit": None}
        return {**dict(plan), "previous": read_version(state), "edit": None}
