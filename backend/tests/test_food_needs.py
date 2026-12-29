from typing import Any

import pytest

from app.agent.food_needs import change_needs, write_needs
from app.agent.serializer import make_serializer
from app.enums.diet import Diet
from app.models.edit import EditRequest
from app.models.plan_version import PlanVersion
from app.models.trip import TripRequest

VEGETARIAN, VEGAN = Diet.VEGETARIAN, Diet.VEGAN
TRIP = TripRequest(diet={VEGETARIAN}, other_diet=["nut allergy", "no onion"])


@pytest.mark.parametrize(
    ("values", "diet", "other"),
    [
        ({}, {VEGETARIAN}, ["nut allergy", "no onion"]),
        # The model did not repeat the others.
        ({"add_other_diet": ["Jain"]}, {VEGETARIAN}, ["nut allergy", "no onion", "Jain"]),
        ({"add_diet": {VEGAN}}, {VEGETARIAN, VEGAN}, ["nut allergy", "no onion"]),
        ({"remove_other_diet": [2]}, {VEGETARIAN}, ["nut allergy"]),
        ({"remove_diet": {VEGETARIAN}}, set(), ["nut allergy", "no onion"]),
        ({"add_diet": {VEGAN}, "remove_diet": {VEGETARIAN}}, {VEGAN}, ["nut allergy", "no onion"]),
        ({"add_other_diet": [" Nut  Allergy", " "]}, {VEGETARIAN}, ["nut allergy", "no onion"]),
        # Both at once makes no sense, so the need stays.
        ({"add_diet": {VEGETARIAN}, "remove_diet": {VEGETARIAN}}, {VEGETARIAN}, TRIP.other_diet),
    ],
)
def test_only_a_named_need_is_removed(
    values: dict[str, Any], diet: set[Diet], other: list[str]
) -> None:
    new = change_needs(TRIP, EditRequest(kind="diet", **values))
    assert (new.diet, new.other_diet) == (diet, other)


def test_unknown_diet_does_not_become_no_restrictions() -> None:
    edit = EditRequest(kind="diet", add_other_diet=["Jain"], remove_diet={VEGAN})
    assert change_needs(TripRequest(), edit).diet is None


@pytest.mark.parametrize(
    ("request_", "expected"),
    [
        (TripRequest(), "not stated"),
        (TripRequest(diet=set()), "none"),
        (
            TripRequest(diet={VEGAN, Diet.GLUTEN_FREE}, other_diet=["nut\nallergy"]),
            "gluten free, vegan, nut allergy",
        ),
    ],
)
def test_needs_as_text(request_: TripRequest, expected: str) -> None:
    assert write_needs(request_) == expected


@pytest.mark.parametrize(
    ("saved", "expected"), [("nut allergy", ["nut allergy"]), (None, []), ("", [])]
)
@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings")
def test_trip_with_the_old_text_still_loads(saved: str | None, expected: list[str]) -> None:
    """Also inside the plan for undo."""
    old = TripRequest.model_construct(destination="Goa", other_diet=saved)
    version = PlanVersion.model_construct(request=old, forecast=[], days=[], problems=[])
    serializer = make_serializer()
    loaded, previous = serializer.loads_typed(serializer.dumps_typed([old, version]))
    assert loaded == previous.request == TripRequest(destination="Goa", other_diet=expected)
