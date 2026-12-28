from typing import Any

import pytest

from app.enums.diet import Diet
from app.models.location import BoundingBox
from app.models.place import Place
from app.travel.place_ranker import MAX_RESTAURANTS, MAX_SIGHTS, PlaceRanker
from tests.helpers.plan_data import make_place

BOX = BoundingBox(west=0, south=0, east=3, north=3)
VEGETARIAN = {Diet.VEGETARIAN}


def restaurant(
    name: str,
    diet_options: dict[Diet, bool] | None = None,
    at: tuple[float, float] = (0.5, 0.5),
    opening_hours: str | None = None,
) -> Place:
    return Place(
        id=f"node/{name}",
        name=name,
        kind="restaurant",
        longitude=at[0],
        latitude=at[1],
        opening_hours=opening_hours,
        diet_options=diet_options or {},
    )


def sight(name: str, at: tuple[float, float], wikidata_id: str | None = None) -> Place:
    return Place(
        id=f"node/{name}",
        name=name,
        kind="fort",
        longitude=at[0],
        latitude=at[1],
        wikidata_id=wikidata_id,
    )


def make_sight(place_id: str, **changes: Any) -> Place:
    return make_place(place_id, **({"latitude": 0.5, "longitude": 0.5} | changes))


def names(places: list[Place]) -> list[str]:
    return [place.name for place in places]


def test_wikidata_sights_come_first() -> None:
    places = [sight("unknown", (0.5, 0.5)), sight("famous", (0.5, 0.5), "Q1")]
    assert names(PlaceRanker().pick_sights(places, BOX)) == ["famous", "unknown"]


def test_beach_resorts_are_not_sights() -> None:
    beach = make_sight("beach", kind="beach")
    resort = make_sight("resort", kind="beach_resort", wikidata_id="Q1")
    assert PlaceRanker().pick_sights([resort, beach], BOX) == [beach]


def test_beach_resort_does_not_hide_the_beach_of_the_same_name() -> None:
    beach = make_sight("beach", name="Vagator Beach", kind="beach")
    resort = make_sight("resort", name="Vagator Beach", kind="beach_resort", opening_hours="24/7")
    assert PlaceRanker().pick_sights([resort, beach], BOX) == [beach]


def test_busy_area_does_not_fill_the_list() -> None:
    busy = [sight(f"busy{i}", (0.5, 0.5), f"Q{i}") for i in range(MAX_SIGHTS + 10)]
    quiet = sight("quiet", (2.5, 2.5), "Q999")
    picked = PlaceRanker().pick_sights([*busy, quiet], BOX)
    assert len(picked) == MAX_SIGHTS
    assert quiet in picked


def test_spreading_never_replaces_a_wikidata_sight() -> None:
    famous = [sight(f"famous{i}", (0.5, 0.5), f"Q{i}") for i in range(MAX_SIGHTS)]
    unknown = sight("unknown", (2.5, 2.5))  # in an empty cell
    assert PlaceRanker().pick_sights([unknown, *famous], BOX) == famous


def test_places_on_or_outside_the_edge_are_kept() -> None:
    places = [sight("corner", (3, 3)), sight("outside", (-1, 4))]
    assert len(PlaceRanker().pick_sights(places, BOX)) == 2


def test_box_without_a_size_works() -> None:
    point = BoundingBox(west=1, south=1, east=1, north=1)
    assert len(PlaceRanker().pick_sights([sight("only", (1, 1))], point)) == 1


@pytest.mark.parametrize("diet", [None, set()])  # both mean no restriction
def test_without_a_diet_restaurants_with_details_come_first(diet: set[Diet] | None) -> None:
    places = [
        restaurant("nothing"),
        restaurant("hours", opening_hours="24/7"),
        restaurant("diet", {Diet.VEGAN: True}),
    ]
    assert names(PlaceRanker().pick_restaurants(places, BOX, diet)) == ["hours", "diet", "nothing"]


def test_with_a_diet_known_opening_hours_come_first_in_each_group() -> None:
    places = [
        restaurant("fill"),
        restaurant("fill with hours", opening_hours="24/7"),
        restaurant("yes", {Diet.VEGETARIAN: True}),
        restaurant("yes with hours", {Diet.VEGETARIAN: True}, opening_hours="24/7"),
    ]
    picked = PlaceRanker().pick_restaurants(places, BOX, VEGETARIAN)
    assert names(picked) == ["yes with hours", "yes", "fill with hours", "fill"]


def test_stated_no_is_never_included() -> None:
    places = [restaurant("no", {Diet.VEGETARIAN: False}), restaurant("not stated")]
    assert names(PlaceRanker().pick_restaurants(places, BOX, VEGETARIAN)) == ["not stated"]


def test_no_to_one_of_several_diets_excludes_the_place() -> None:
    places = [restaurant("mixed", {Diet.HALAL: True, Diet.GLUTEN_FREE: False})]
    assert PlaceRanker().pick_restaurants(places, BOX, {Diet.HALAL, Diet.GLUTEN_FREE}) == []


def test_yes_to_more_diets_comes_first() -> None:
    places = [
        restaurant("none"),
        restaurant("one", {Diet.HALAL: True}),
        restaurant("both", {Diet.HALAL: True, Diet.GLUTEN_FREE: True}),
    ]
    picked = PlaceRanker().pick_restaurants(places, BOX, {Diet.HALAL, Diet.GLUTEN_FREE})
    assert names(picked) == ["both", "one", "none"]


def test_spreading_never_replaces_a_place_that_states_the_diet() -> None:
    stated = [restaurant(f"yes{i}", {Diet.VEGETARIAN: True}) for i in range(MAX_RESTAURANTS - 1)]
    fill = [restaurant(f"fill{i}", at=(i + 0.5, 2.5)) for i in range(3)]  # in empty cells
    picked = PlaceRanker().pick_restaurants([*fill, *stated], BOX, VEGETARIAN)
    assert len(picked) == MAX_RESTAURANTS
    assert picked[:-1] == stated


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param({"name": "Fort Aguada"}, {"name": "aguada FORT"}, id="other order"),
        pytest.param({"name": "Sé Cathedral"}, {"name": "Se Cathedral"}, id="accent"),
        pytest.param({"name": "Albert Hall"}, {"name": "Albert Hall Museum"}, id="longer name"),
        pytest.param(
            {"name": "Old Church", "wikidata_id": "Q1", "latitude": 0.0},
            {"name": "Basilica", "wikidata_id": "Q1", "latitude": 1.0},
            id="same Wikidata ID, far apart",
        ),
    ],
)
def test_same_sight_is_picked_once(first: dict[str, Any], second: dict[str, Any]) -> None:
    places = [make_sight("a", **first), make_sight("b", **second)]
    assert len(PlaceRanker().pick_sights(places, BOX)) == 1


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param({"name": "Fort Aguada"}, {"name": "Aguada Jail"}, id="other words"),
        # 0.005 degrees of latitude are about 556 m.
        pytest.param(
            {"name": "Mahadev Temple"},
            {"name": "Mahadev Temple", "latitude": 0.505},
            id="far apart",
        ),
        pytest.param(
            {"name": "Albert Hall"},
            {"name": "Albert Hall Museum", "latitude": 0.505},
            id="longer name, far apart",
        ),
        pytest.param({"name": "Haveli"}, {"name": "Haveli Museum"}, id="only one word in common"),
        pytest.param({"name": "!!!"}, {"name": "???"}, id="names without words"),
    ],
)
def test_different_sights_are_both_picked(first: dict[str, Any], second: dict[str, Any]) -> None:
    places = [make_sight("a", **first), make_sight("b", **second)]
    assert len(PlaceRanker().pick_sights(places, BOX)) == 2


def test_same_sight_keeps_the_shorter_name() -> None:
    entry = make_sight("entry", name="Reis Magos Fort Entry")
    fort = make_sight("fort", name="Reis Magos Fort")
    assert PlaceRanker().pick_sights([entry, fort], BOX) == [fort]


def test_same_sight_keeps_the_entry_that_says_more() -> None:
    places = [
        make_sight("a", name="Fort Aguada"),
        make_sight("b", name="Aguada Fort", opening_hours="Mo-Su 09:00-17:30"),
    ]
    assert [place.id for place in PlaceRanker().pick_sights(places, BOX)] == ["b"]
