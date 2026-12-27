import json
from typing import Any

from pydantic import BaseModel, ValidationError

# OpenAI documents the keywords it accepts, and rejects a schema with any other. These two are not
# on its list. Pydantic still checks the original type.
REMOVED_KEYWORDS = ("default", "uniqueItems")


def make_strict_schema(answer_type: type[BaseModel]) -> dict[str, Any]:
    """Return the JSON schema of the type, changed to follow the rules of strict mode.

    Every property is required and no others are allowed. A property that was optional can be null.
    """
    schema = answer_type.model_json_schema()
    return _make_strict(schema, schema.get("$defs", {}))


def _make_strict(schema: Any, definitions: dict[str, Any]) -> Any:
    if isinstance(schema, list):
        return [_make_strict(item, definitions) for item in schema]
    if not isinstance(schema, dict):
        return schema

    strict = {
        key: _make_strict(value, definitions)
        for key, value in schema.items()
        if key != "properties"
    }
    for keyword in REMOVED_KEYWORDS:
        strict.pop(keyword, None)
    # Groq then accepts only times such as "09:00:00Z", and the models write "09:00".
    if strict.get("format") == "time":
        del strict["format"]

    # Kept apart from the keywords, so that a property may have a name such as "default".
    if "properties" in schema:
        required = schema.get("required", [])
        strict["properties"] = {
            name: _make_strict(
                value if name in required else _allow_null(value, definitions), definitions
            )
            for name, value in schema["properties"].items()
        }
        strict["required"] = list(schema["properties"])
        strict["additionalProperties"] = False
    return strict


def _allow_null(schema: dict[str, Any], definitions: dict[str, Any]) -> dict[str, Any]:
    if {"type": "null"} in schema.get("anyOf", []):
        return schema
    # Groq rejects a reference to an enum next to null, so the enum itself is written here.
    if "$ref" in schema:
        schema = definitions[schema["$ref"].removeprefix("#/$defs/")]
    return {"anyOf": [schema, {"type": "null"}]}


def parse_answer[T: BaseModel](text: str, answer_type: type[T]) -> T:
    """Turn the text of an answer into the type. Null becomes the default of the field, if any.

    Only the fields of the type itself are treated this way, not those of a type inside it.

    Raises pydantic.ValidationError if the text is not JSON or does not fit the type.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return answer_type.model_validate_json(text)  # raises the error that describes the problem

    if isinstance(data, dict):
        fields = answer_type.model_fields
        data = {
            name: value
            for name, value in data.items()
            if value is not None or name not in fields or fields[name].is_required()
        }
    return answer_type.model_validate_json(json.dumps(data))


def describe_problems(error: ValidationError) -> str:
    """Return one line for each problem. Shorter than Pydantic's own text, to save tokens."""
    lines = []
    for problem in error.errors(include_url=False, include_input=False):
        path = ".".join(str(part) for part in problem["loc"]) or "answer"
        lines.append(f"- {path}: {problem['msg']}")
    return "\n".join(lines)
