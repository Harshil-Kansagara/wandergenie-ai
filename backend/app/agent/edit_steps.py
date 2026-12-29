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
from app.agent.plan_changer import PlanChanger
from app.agent.plan_repairer import PlanRepairer
from app.agent.plan_versions import make_context, read_version
from app.agent.routing import MAX_EDIT_REPAIRS
from app.agent.state import TripState
from app.agent.stop_numbers import number_stops
from app.agent.wish_rules import WishRules
from app.checks.plan_checker import PlanChecker
from app.enums.edit_kind import EditKind
from app.llm.errors import ModelCallError
from app.models.trip_failure import StartStep

logger = logging.getLogger(__name__)


class EditSteps:
    """The steps of the graph that change a finished plan. Each returns the fields it changes.

    They work on the copy in state["edit"]. The plan of the trip stays as it is until finish.
    """

    def __init__(
        self,
        reader: EditReader,
        rules: EditRules,
        changer: PlanChanger,
        planner: DayPlanner,
        wish_rules: WishRules,
        checker: PlanChecker,
        repairer: PlanRepairer,
        now: Callable[[], datetime],
    ) -> None:
        """now: the time with a time zone."""
        self._reader = reader
        self._rules = rules
        self._changer = changer
        self._planner = planner
        self._wish_rules = wish_rules
        self._checker = checker
        self._repairer = repairer
        self._now = now

    async def read(self, state: TripState) -> dict[str, Any]:
        """Read the user's words. If the change is not possible, explain it and end the edit."""
        edit, trip, days = state["edit"], state["request"], state["days"]
        try:
            result = await self._reader.read(edit.words, trip, days, state["places"])
        except ModelCallError as error:
            return self._stop("read_edit", error)

        request = self._rules.complete(result.value, trip, days)
        if problem := self._rules.find_problem(request, trip, days):
            return {"edit": None, "edit_notes": [problem], "calls": [result.record]}
        return {
            "edit": edit.model_copy(update={"request": request}),
            "calls": [result.record],
        }

    async def prepare(self, state: TripState) -> dict[str, Any]:
        """Copy the plan, and change on the copy what code can change."""
        edit = state["edit"]
        if edit.request.kind == EditKind.DAYS:
            return self._prepare_days(state)

        changed = await self._changer.change(edit.request, state)
        changes = {"plan": changed.plan, "days_to_plan": changed.days_to_plan}
        return {
            "edit": edit.model_copy(update=changes),
            "edit_notes": changed.notes,
            "places": state["places"] | changed.places,
        }

    def _prepare_days(self, state: TripState) -> dict[str, Any]:
        """Choose the days to plan again. A day that cannot improve is left out."""
        edit, plan = state["edit"], read_version(state)
        numbers = number_stops(plan.days)
        avoided = {id_ for id_, number in numbers.items() if number in edit.request.avoid_stops}
        plan = plan.model_copy(update={"unwanted": plan.unwanted | avoided})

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

        A changed day that is not good enough is tried once more. Then the old day stays.
        """
        if state["edit"].request.kind == EditKind.LENGTH:
            return await self._add_day(state)

        edit = state["edit"]
        number = edit.days_to_plan[0]
        context = make_context(edit.plan, state)
        try:
            planned = await self._planner.edit(number, edit.request, edit.last_problem, context)
        except ModelCallError as error:
            return self._stop("plan_edit_day", error)

        problem = self._wish_rules.find_problem(planned.day, number, edit.request, context)
        fields = {"day": number, "good_enough": problem is None}
        logger.debug("Day changed", extra={"fields": fields})

        if problem and edit.last_problem is None and edit.repairs < MAX_EDIT_REPAIRS:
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

    async def _add_day(self, state: TripState) -> dict[str, Any]:
        """Draft the next new day, as for a new trip."""
        edit = state["edit"]
        context = make_context(edit.plan, state)
        try:
            planned = await self._planner.draft(edit.days_to_plan[0], context)
        except ModelCallError as error:
            return self._stop("plan_edit_day", error)

        plan = edit.plan.model_copy(update={"days": [*edit.plan.days, planned.day]})
        changes = {"plan": plan, "days_to_plan": edit.days_to_plan[1:]}
        return {"edit": edit.model_copy(update=changes), "calls": planned.calls}

    async def check(self, state: TripState) -> dict[str, Any]:
        """Run every check on the whole copy, so that its problems belong to it.

        The locked days are chosen once, after the first check. A repair must not unlock another
        day.
        """
        edit = state["edit"]
        problems = self._checker.check(make_context(edit.plan, state))
        log_check(problems)
        locked = edit.locked_days
        if locked is None:
            locked = choose_locked_days(edit.request, problems, len(edit.plan.days))
        plan = edit.plan.model_copy(update={"problems": problems})
        return {"edit": edit.model_copy(update={"plan": plan, "locked_days": locked})}

    async def repair(self, state: TripState) -> dict[str, Any]:
        """Repair one day that is not locked. If that does not help, another day is next."""
        edit = state["edit"]
        result = await self._repairer.repair(
            make_context(edit.plan, state),
            edit.plan.problems,
            max_days=1,
            skip_days=edit.locked_days | edit.failed_days,
        )
        if result.failure:
            return self._stop("repair_edit", result.failure)

        changes = {
            "plan": edit.plan.model_copy(update={"days": result.days}),
            "repairs": edit.repairs + 1,
        }
        notes = state["edit_notes"]
        if result.helped:
            new = [f"We also changed day {number} to solve a problem." for number in result.tried]
            notes = [*notes, *(note for note in new if note not in notes)]
        else:
            changes["failed_days"] = edit.failed_days | set(result.tried)
        return {
            "edit": edit.model_copy(update=changes),
            "edit_notes": notes,
            "calls": result.calls,
        }

    async def finish(self, state: TripState) -> dict[str, Any]:
        """Make the copy the plan of the trip, and keep the old plan for undo.

        If nothing is different, the trip does not change, and undo goes back as before.
        """
        plan = state["edit"].plan
        if (plan.request, plan.days) == (state["request"], state["days"]):
            return {"edit": None}
        return {**dict(plan), "previous": read_version(state), "edit": None}

    def _stop(self, step: StartStep, error: ModelCallError) -> dict[str, Any]:
        """Keep the copy as it is, so that the edit can continue at this step."""
        return {"failure": make_failure(step, error, self._now()), "calls": [error.record]}
