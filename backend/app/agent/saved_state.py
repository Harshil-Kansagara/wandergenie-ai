"""Checks a trip that was saved earlier, perhaps by an older version of the app.

LangGraph does not do this. If a saved object does not fit its type any more, it creates the object
without the missing fields, and only the code that uses it fails.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.agent.errors import UnreadableTripError
from app.agent.state import TripState
from app.models.conversation import Question

STATE = TypeAdapter(TripState)
QUESTION = TypeAdapter(Question | None)


def find_new_fields(values: Mapping[str, Any]) -> dict[str, Any]:
    """Return the fields that did not exist when the trip was saved, with their default.

    Every field that we add to TripState must be here. Any other missing field is an error.
    """
    added_later = {
        "start_at": "understand",
        "edit": None,
        "edit_notes": [],
        "unwanted": set(),
        "previous": None,
    }
    return {name: value for name, value in added_later.items() if name not in values}


def check_state(values: Mapping[str, Any], question: Any) -> TripState:
    """Return the same values. question: what the trip waits for, or None.

    Raises UnreadableTripError if a part is missing or wrong.
    """
    try:
        _check_models([*values.values(), question])
        checked = STATE.validate_python(values), QUESTION.validate_python(question)
    except ValidationError:
        checked = None
    # Pydantic turns a dictionary into our type, but the graph would get the dictionary.
    if checked != (values, question):
        raise UnreadableTripError("This trip was saved by another version and cannot be opened.")
    return values


def _check_models(values: Iterable[Any]) -> None:
    """Validate every object again. First the ones inside it, because its own rules use them."""
    for value in values:
        if isinstance(value, BaseModel):
            _check_models(dict(value).values())
            type(value).model_validate(dict(value))
        elif isinstance(value, dict):
            _check_models(value.values())
        elif isinstance(value, list | tuple | set):
            _check_models(value)
