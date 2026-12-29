from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.agent.edit_reader import EditReader
from app.agent.edit_rules import EditRules
from app.agent.failure_text import make_failure
from app.agent.state import TripState
from app.llm.errors import ModelCallError


class EditSteps:
    """The steps of the graph that change a finished plan. Each returns the fields it changes.

    They work on state["edit"]. The days of the trip stay as they are until the last step.
    """

    def __init__(self, reader: EditReader, rules: EditRules, now: Callable[[], datetime]) -> None:
        """now: the time with a time zone."""
        self._reader = reader
        self._rules = rules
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
