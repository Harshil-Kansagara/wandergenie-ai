"""The answers for MODEL=fake: what a model could say about the trip in goa.py."""

import asyncio
import json
import re
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

from app.llm.fake_chat_model import bind_answer_type
from app.sample.goa import (
    ANVEET,
    BAGA_BEACH,
    BRAGANZA_HOUSE,
    CAJI_SQUARE,
    CHAPEL,
    FORT,
    GRATITUDE,
    GRUMPS,
    OLD_GOA,
    VIEWPOINT,
    find_weekend,
)

VEGETARIAN = "A meal that fits the group's vegetarian diet."
MORNING = [
    (FORT, "09:00", "10:30", "A riverside fort for a group that likes history."),
    (VIEWPOINT, "11:00", "12:00", "A look over the city between two longer visits."),
]
BEACH = (BAGA_BEACH, "15:00", "17:30", "A free afternoon on the beach.")
# Grumps opens at 19:00, so there is something to repair.
FIRST_DAY = [
    *MORNING,
    (GRUMPS, "13:00", "14:00", VEGETARIAN),
    BEACH,
    (GRATITUDE, "19:00", "20:00", "It has vegan and vegetarian food."),
]
REPAIRED_DAY = [
    *MORNING,
    (GRATITUDE, "13:00", "14:00", "It has vegan and vegetarian food."),
    BEACH,
    (GRUMPS, "19:00", "20:00", VEGETARIAN),
]
SECOND_DAY = [
    (OLD_GOA, "09:00", "11:00", "The historic centre, for the group's main interest."),
    (CHAPEL, "11:15", "12:00", "A short visit close to Old Goa."),
    (ANVEET, "13:00", "14:00", VEGETARIAN),
    (BRAGANZA_HOUSE, "15:00", "16:30", "A historic house, now a museum."),
    (CAJI_SQUARE, "19:00", "20:00", VEGETARIAN),
]
LATER_DAY = [
    (OLD_GOA, "10:00", "12:00", "The historic centre, for the group's main interest."),
    (CHAPEL, "12:15", "12:45", "A short visit close to Old Goa."),
    (ANVEET, "13:30", "14:30", VEGETARIAN),
    (BRAGANZA_HOUSE, "15:30", "16:45", "A historic house, now a museum."),
    (CAJI_SQUARE, "19:00", "20:00", VEGETARIAN),
]


class GoaChatModel(BaseChatModel):
    """Always plans the same weekend in Goa, whatever the user types.

    It looks only at the messages and remembers nothing, so many trips can use it at once.
    """

    today: Callable[[], date]
    # Before each answer, so that the steps can be seen one by one.
    seconds: float

    @property
    def _llm_type(self) -> str:
        return "goa-sample"

    def with_structured_output(self, schema: dict[str, Any], **_: Any) -> Runnable:
        return bind_answer_type(self, schema)

    def _generate(
        self, messages: Sequence[BaseMessage], *_: Any, answer_type: str, **__: Any
    ) -> ChatResult:
        answer = AIMessage(json.dumps(self._choose(answer_type, messages)))
        return ChatResult(generations=[ChatGeneration(message=answer)])

    async def _agenerate(
        self, messages: Sequence[BaseMessage], *_: Any, **options: Any
    ) -> ChatResult:
        await asyncio.sleep(self.seconds)
        return self._generate(messages, **options)

    def _choose(self, answer_type: str, messages: Sequence[BaseMessage]) -> dict[str, Any]:
        match answer_type:
            case "TripReading":
                return self._read_trip(messages)
            case "DayDraft":
                is_first = re.search(r"^Day 1 of", messages[-1].text) is not None
                return write_day(FIRST_DAY if is_first else SECOND_DAY)
            case "DayRepair":
                return write_day(REPAIRED_DAY)
            case "EditRequest":
                return {"kind": "days", "days": [2], "wish": "start later"}
            case "DayEdit":
                return write_day(LATER_DAY)
        raise ValueError(f"The sample has no answer for {answer_type}")

    def _read_trip(self, messages: Sequence[BaseMessage]) -> dict[str, Any]:
        """The budget is only there after our first question, so that there is one."""
        already_asked = any(isinstance(message, AIMessage) for message in messages)
        return {
            "destination": "Goa",
            "start_date": find_weekend(self.today()).isoformat(),
            "days": 2,
            "travellers": 2,
            "budget_inr": 15_000 if already_asked else None,
            "add_diet": ["vegetarian"],
            "interests": ["history", "beaches"],
        }


def write_day(stops: list[tuple[str, str, str, str]]) -> dict[str, Any]:
    names = ("place_id", "start", "end", "reason")
    return {"stops": [dict(zip(names, stop, strict=True)) for stop in stops]}
