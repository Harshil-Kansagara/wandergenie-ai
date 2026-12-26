import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from app.models.place import Place
from app.travel.place_mapper import PlaceMapper

# Real places, with unneeded fields removed. Powered by Geoapify (https://www.geoapify.com).
# © OpenStreetMap contributors, Open Database License (https://www.openstreetmap.org/copyright).
DATA = Path(__file__).parent / "data" / "geoapify_places.json"
RECORDS: list[dict[str, Any]] = json.loads(DATA.read_text(encoding="utf-8"))

FAMILY_RESTAURANT = 6284253086
RIMO = 7020444486  # has no diet tags
CHEEKY_MONKEY = 6266316594
BRAGANZA_HOUSE = 1408882771
BAGA_BEACH = 6423947
REIS_MAGOS_FORT = 194550880


def tags_of(record: dict[str, Any]) -> dict[str, Any]:
    tags: dict[str, Any] = record["properties"]["datasource"]["raw"]
    return tags


def record(osm_id: int) -> dict[str, Any]:
    return deepcopy(next(r for r in RECORDS if tags_of(r)["osm_id"] == osm_id))


def place(osm_id: int, **changed_tags: str | int) -> Place:
    changed = record(osm_id)
    tags_of(changed).update(changed_tags)
    result = PlaceMapper().to_place(changed)
    assert result is not None
    return result


@pytest.mark.parametrize(
    ("osm_id", "expected"),
    [
        (FAMILY_RESTAURANT, "node/6284253086"),
        (REIS_MAGOS_FORT, "way/194550880"),
        (BAGA_BEACH, "relation/6423947"),
    ],
)
def test_id_has_the_full_type(osm_id: int, expected: str) -> None:
    assert place(osm_id).id == expected


def test_english_name_is_preferred() -> None:
    assert place(FAMILY_RESTAURANT).name == "Caji Square Family rest"


def test_local_name_is_used_without_an_english_one() -> None:
    assert place(12243907296).name == "Grümps"


def test_english_name_is_enough() -> None:
    changed = record(1496872519)
    del tags_of(changed)["name"]
    result = PlaceMapper().to_place(changed)
    assert result is not None
    assert result.name == "Albert Hall"


def test_name_sent_as_a_number_becomes_text() -> None:
    assert place(RIMO, name=1944).name == "1944"


@pytest.mark.parametrize(
    ("osm_id", "expected"),
    [
        (BAGA_BEACH, (15.5573721, 73.75098)),  # raw has a slightly different point
        (REIS_MAGOS_FORT, (15.4965081, 73.8091316)),  # raw has none
    ],
)
def test_coordinates_come_from_the_result(osm_id: int, expected: tuple[float, float]) -> None:
    result = place(osm_id)
    assert (result.latitude, result.longitude) == expected


def test_zero_is_a_real_coordinate() -> None:
    changed = record(BAGA_BEACH)
    changed["properties"].update(lat=0.0, lon=0.0)
    result = PlaceMapper().to_place(changed)
    assert result is not None
    assert (result.latitude, result.longitude) == (0.0, 0.0)


def test_opening_hours_are_kept_as_written() -> None:
    assert place(FAMILY_RESTAURANT).opening_hours == "Mo-Su 11:00-14:30, 18:30-23:00"
    assert place(REIS_MAGOS_FORT).opening_hours is None


def test_place_without_a_name_is_skipped() -> None:
    changed = record(BRAGANZA_HOUSE)
    del tags_of(changed)["name"]
    del changed["properties"]["name"]
    assert PlaceMapper().to_place(changed) is None


def test_place_without_coordinates_is_skipped() -> None:
    changed = record(BRAGANZA_HOUSE)
    del changed["properties"]["lat"]
    del changed["properties"]["lon"]
    assert PlaceMapper().to_place(changed) is None


@pytest.mark.parametrize(
    ("osm_id", "kind", "indoor"),
    [
        (FAMILY_RESTAURANT, "restaurant", True),
        (CHEEKY_MONKEY, "cafe", True),
        (1496872519, "museum", True),
        (BRAGANZA_HOUSE, "museum", True),  # also historic=manor
        (BAGA_BEACH, "beach", False),  # also tourism=attraction
        (198742827, "viewpoint", False),
        (272783001, "park", False),
        (REIS_MAGOS_FORT, "fort", None),  # also tourism=attraction
    ],
)
def test_kind_and_indoor(osm_id: int, kind: str, indoor: bool | None) -> None:
    result = place(osm_id)
    assert (result.kind, result.indoor) == (kind, indoor)


@pytest.mark.parametrize(
    ("osm_id", "kind"),
    [
        (1241285499, "attraction"),  # no other kind
        (10854176, "place_of_worship"),
        (44016384, "place_of_worship"),  # also historic=yes
        (245632163, "historic"),  # only historic=yes
    ],
)
def test_kind(osm_id: int, kind: str) -> None:
    assert place(osm_id).kind == kind


def test_wikidata_id_is_kept() -> None:
    assert place(REIS_MAGOS_FORT).wikidata_id == "Q10283654"
    assert place(RIMO).wikidata_id is None


def test_opening_hours_sent_as_a_number_become_text() -> None:
    assert place(RIMO, opening_hours=24).opening_hours == "24"


@pytest.mark.parametrize(
    ("changed_tags", "kind"),
    [
        ({"tourism": "attraction", "historic": "yes"}, "attraction"),
        ({"tourism": "attraction", "historic": "fort", "leisure": "park"}, "fort"),
        ({"amenity": "yes"}, "attraction"),  # nothing useful, but still a valid Place
    ],
)
def test_kind_from_changed_tags(changed_tags: dict[str, str], kind: str) -> None:
    changed = record(RIMO)
    del tags_of(changed)["amenity"]
    tags_of(changed).update(changed_tags)
    result = PlaceMapper().to_place(changed)
    assert result is not None
    assert result.kind == kind


@pytest.mark.parametrize(
    ("osm_id", "kind"), [(FAMILY_RESTAURANT, "restaurant"), (CHEEKY_MONKEY, "cafe")]
)
def test_food_place_inside_an_attraction_keeps_its_kind(osm_id: int, kind: str) -> None:
    assert place(osm_id, tourism="attraction", historic="building").kind == kind


@pytest.mark.parametrize(
    ("osm_id", "expected"),
    [
        (REIS_MAGOS_FORT, {}),
        (RIMO, {}),
        (FAMILY_RESTAURANT, {"vegetarian": True}),
        (5921458664, {"vegetarian": True}),  # only
        (CHEEKY_MONKEY, {"vegan": True, "vegetarian": True}),  # vegan is "only"
        (10724332882, {"vegan": True, "vegetarian": True}),  # vegetarian not stated
        (8914549948, {"gluten_free": True, "vegan": True, "vegetarian": True}),
    ],
)
def test_diet_options(osm_id: int, expected: dict[str, bool]) -> None:
    assert place(osm_id).diet_options == expected


# The saved places have no examples of these values, so the tests add them.
@pytest.mark.parametrize(
    ("changed_tags", "expected"),
    [
        ({"diet:vegetarian": "no"}, {"vegetarian": False, "vegan": False}),
        ({"diet:vegan": "no"}, {"vegan": False}),  # says nothing about vegetarian
        ({"diet:vegan": "yes", "diet:vegetarian": "no"}, {}),  # contradiction
        ({"diet:vegan": "only", "diet:vegetarian": "no", "diet:halal": "yes"}, {"halal": True}),
        ({"diet:halal": "only"}, {"halal": True}),
        ({"diet:halal": "no", "diet:kosher": "yes"}, {"halal": False, "kosher": True}),
        ({"diet:vegan": "limited", "diet:gluten_free": "yes"}, {"gluten_free": True}),
        ({"diet:local": "yes"}, {}),  # not one of our diets
    ],
)
def test_diet_options_from_changed_tags(
    changed_tags: dict[str, str], expected: dict[str, bool]
) -> None:
    assert place(RIMO, **changed_tags).diet_options == expected
