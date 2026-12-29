from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.enums.pace import Pace
from app.llm.answer_schema import make_strict_schema, parse_answer
from app.models.edit import EditRequest
from app.models.plan import DayEdit, DayPlan, Stop
from app.models.trip import TripRequest
from app.models.trip_reading import TripReading

NULL = {"type": "null"}


def find_parts(schema: Any) -> list[dict[str, Any]]:
    """Return every dictionary inside the schema."""
    if isinstance(schema, list):
        return [part for item in schema for part in find_parts(item)]
    if not isinstance(schema, dict):
        return []
    return [schema, *(part for value in schema.values() for part in find_parts(value))]


@pytest.mark.parametrize(
    "answer_type", [TripRequest, TripReading, DayPlan, Stop, EditRequest, DayEdit]
)
def test_every_object_follows_the_rules_of_strict_mode(answer_type: type[BaseModel]) -> None:
    parts = find_parts(make_strict_schema(answer_type))
    objects = [part for part in parts if part.get("type") == "object"]
    assert objects
    for part in objects:
        assert part["required"] == list(part["properties"])
        assert part["additionalProperties"] is False
    assert not any("default" in part or "uniqueItems" in part for part in parts)


def test_only_optional_properties_can_be_null() -> None:
    trip = make_strict_schema(TripRequest)["properties"]
    assert all(NULL in schema["anyOf"] for schema in trip.values())

    stop = make_strict_schema(Stop)["properties"]
    assert not any("anyOf" in schema for schema in stop.values())


def test_limits_and_descriptions_are_kept() -> None:
    days = make_strict_schema(TripRequest)["properties"]["days"]
    assert days["anyOf"] == [{"type": "integer", "minimum": 1, "maximum": 14}, NULL]
    assert make_strict_schema(Stop)["description"] == Stop.__doc__
    assert make_strict_schema(DayPlan)["properties"]["date"]["format"] == "date"


def test_optional_enum_is_written_out() -> None:
    # Groq rejects a reference to an enum next to null.
    pace, null = make_strict_schema(TripRequest)["properties"]["pace"]["anyOf"]
    assert (pace["type"], pace["enum"]) == ("string", ["relaxed", "normal", "packed"])
    assert null == NULL


def test_time_has_no_format() -> None:
    # With it, Groq accepts only times such as "09:00:00Z", and the model writes "09:00".
    stop = make_strict_schema(DayPlan)["$defs"]["Stop"]["properties"]
    assert stop["start"]["type"] == "string"
    assert "format" not in stop["start"]
    assert "format" not in stop["end"]


def test_type_itself_is_not_changed() -> None:
    before = TripRequest.model_json_schema()
    make_strict_schema(TripRequest)
    assert TripRequest.model_json_schema() == before


def test_property_can_have_the_name_of_a_keyword() -> None:
    class Choice(BaseModel):
        default: str

    assert make_strict_schema(Choice)["required"] == ["default"]
    assert "default" in make_strict_schema(Choice)["properties"]


def test_null_becomes_the_default_of_the_field() -> None:
    trip = parse_answer('{"destination": "Goa", "interests": null, "pace": null}', TripRequest)
    assert trip == TripRequest(destination="Goa", interests=[], pace=Pace.NORMAL)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Sorry, I cannot do that.",
        "null",
        "[]",
        '{"date": "2027-01-04", "stops": [',
        '{"date": null, "stops": []}',  # null is only for fields that have a default
        '{"date": "2027-01-04", "stops": [{"place_id": "fort"}]}',
    ],
)
def test_every_bad_answer_gives_the_same_type_of_error(text: str) -> None:
    with pytest.raises(ValidationError):
        parse_answer(text, DayPlan)
