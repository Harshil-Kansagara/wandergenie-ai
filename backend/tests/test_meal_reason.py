import pytest

from app.agent.meal_reason import write_meal_reason
from app.enums.diet import Diet
from app.models.trip import TripRequest
from tests.helpers.plan_data import make_place

VEGETARIAN = {Diet.VEGETARIAN}
ASK = "not stated, so ask before you go."


@pytest.mark.parametrize(
    ("options", "diet", "other_diet", "expected"),
    [
        ({Diet.VEGETARIAN: True}, VEGETARIAN, [], "Vegetarian: yes."),
        ({Diet.VEGETARIAN: False}, VEGETARIAN, [], "Vegetarian: no."),
        ({}, VEGETARIAN, [], f"Vegetarian: {ASK}"),
        # The map never has an answer for a need outside our list.
        ({Diet.VEGETARIAN: True}, VEGETARIAN, ["Jain"], f"Vegetarian: yes. Jain: {ASK}"),
        ({}, None, ["nut  allergy\n", "Jain"], f"Nut allergy: {ASK} Jain: {ASK}"),
        (
            {Diet.HALAL: True},
            {Diet.HALAL, Diet.GLUTEN_FREE},
            [],
            f"Gluten free: {ASK} Halal: yes.",
        ),
        ({Diet.VEGAN: True}, set(), [], "A place to eat."),
        ({Diet.VEGAN: True}, None, [], "A place to eat."),
    ],
)
def test_reason_uses_only_our_data(
    options: dict[Diet, bool], diet: set[Diet] | None, other_diet: list[str], expected: str
) -> None:
    place = make_place("node/1", kind="cafe", diet_options=options)
    assert write_meal_reason(place, TripRequest(diet=diet, other_diet=other_diet)) == expected
