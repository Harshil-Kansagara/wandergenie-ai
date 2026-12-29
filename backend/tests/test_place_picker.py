from dataclasses import replace
from typing import Any

import pytest

from app.agent.place_picker import MAX_RESTAURANTS, PlacePicker
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.opening_hours_reader import OpeningHoursReader
from app.enums.diet import Diet
from app.enums.pace import Pace
from app.models.place import Place
from app.models.plan import Stop
from tests.helpers.plan_data import make_context, make_place, make_stop, make_weather

PICKER = PlacePicker(OpeningHoursReader(), CostEstimator(COSTS))
WET, DRY = 35.0, 0.0
KM = 1 / 111.2  # in degrees of latitude


def sight(place_id: str, km: float = 0, **changes: Any) -> Place:
    """km: how far north of the others it is."""
    return make_place(place_id, latitude=15.5 + km * KM, **changes)


def food(place_id: str, km: float = 0, **changes: Any) -> Place:
    return sight(place_id, km, **({"kind": "restaurant"} | changes))


def pick(
    places: list[Place],
    *days: list[Stop],
    day: int = 1,
    rain: list[float] | None = None,
    **request: Any,
) -> list[str]:
    """Pick for one day of a trip. Each list of stops is a day that is already planned."""
    planned = days or ([],)  # a trip has at least one day
    context = make_context(*planned, places=places, weather=make_weather(*rain or []), **request)
    return [place.id for place in PICKER.pick(day, context)]


@pytest.mark.parametrize(
    ("pace", "count"), [(Pace.RELAXED, 8), (Pace.NORMAL, 10), (Pace.PACKED, 12)]
)
def test_list_is_short(pace: Pace, count: int) -> None:
    places = [sight(f"s{n}", n / 10) for n in range(20)] + [food(f"f{n}") for n in range(20)]
    picked = pick(places, pace=pace)
    assert len(picked) == count + MAX_RESTAURANTS
    assert sum(place_id.startswith("f") for place_id in picked) == MAX_RESTAURANTS


def test_empty_list_when_there_are_no_places() -> None:
    assert pick([]) == []


# What is left out


def test_sights_of_other_days_are_left_out() -> None:
    assert pick([sight("a"), sight("b")], [make_stop("a")], day=2) == ["b"]


@pytest.mark.parametrize(
    ("rain", "expected"),
    [
        pytest.param([WET, DRY], ["museum", "fort"], id="another day is dry"),
        pytest.param([WET, WET], ["beach", "museum", "fort"], id="every day is wet"),
        pytest.param([DRY, WET], ["beach", "museum", "fort"], id="this day is dry"),
    ],
)
def test_outdoor_places_wait_for_a_dry_day(rain: list[float], expected: list[str]) -> None:
    places = [
        sight("beach", kind="beach", indoor=False),
        sight("museum", indoor=True),
        sight("fort", kind="fort", indoor=None),
    ]
    assert sorted(pick(places, rain=rain)) == sorted(expected)


@pytest.mark.parametrize(
    ("hours", "is_listed"),
    [
        ("Tu-Su 09:00-17:00", False),  # the first day is a Monday
        ("Mo 10:15-11:15", True),
        ("Mo-Su 22:00-23:00", False),  # after the last visit
        (None, True),
        ("ask the owner", True),
    ],
)
def test_places_closed_all_day_are_left_out(hours: str | None, is_listed: bool) -> None:
    assert ("a" in pick([sight("a", opening_hours=hours)])) == is_listed
    assert ("f" in pick([food("f", opening_hours=hours)])) == is_listed


def test_restaurant_that_states_no_to_a_diet_is_left_out() -> None:
    places = [food("no", diet_options={Diet.VEGAN: False}), food("unknown")]
    assert pick(places, diet={Diet.VEGAN}) == ["unknown"]


def test_unwanted_place_is_left_out_also_on_the_day_that_has_it() -> None:
    places = [sight("a"), sight("b"), food("f1"), food("f2")]
    context = make_context([make_stop("a"), make_stop("f1")], places=places)
    context = replace(context, unwanted={"a", "f1"})
    assert [place.id for place in PICKER.pick(1, context)] == ["b", "f2"]


# Where the day takes place


def test_day_is_where_the_most_good_sights_are() -> None:
    lonely = [sight("lonely")]
    group = [sight(f"g{n}", 100 + n) for n in range(3)]
    foods = [food("f1", 0), food("f2", 0), food("f3", 100), food("f4", 100)]
    assert set(pick(lonely + group + foods)[:3]) == {"g0", "g1", "g2"}


def test_area_without_restaurants_is_avoided() -> None:
    group = [sight(f"g{n}", 100 + n) for n in range(3)]
    assert pick([*group, sight("a"), food("f1"), food("f2")])[0] == "a"


def test_far_sights_only_fill_an_empty_list() -> None:
    near = [sight(f"n{n}", n / 10) for n in range(10)]
    far = sight("far", 50, wikidata_id="Q1")
    assert "far" not in pick([far, *near])
    assert "far" in pick([far, *near[:5]])


def test_known_sights_and_interests_come_first() -> None:
    places = [
        sight("plain"),
        sight("known", wikidata_id="Q1"),
        sight("beach", kind="beach"),
        sight("known beach", kind="beach", wikidata_id="Q2"),
    ]
    assert pick(places, interests=["beaches"]) == ["known beach", "beach", "known", "plain"]


@pytest.mark.parametrize(
    ("interest", "kind"),
    [
        ("History", "fort"),
        ("historical places", "castle"),
        ("temples", "place_of_worship"),
        ("religion", "place_of_worship"),
        ("religious sites", "place_of_worship"),
        ("nature", "park"),
        ("art galleries", "gallery"),
        ("zoos", "zoo"),  # not in the table, but it is the name of the kind
    ],
)
def test_interest_matches_the_kind(interest: str, kind: str) -> None:
    places = [sight("other", kind="attraction"), sight("match", kind=kind)]
    assert pick(places, interests=[interest])[0] == "match"


def test_unknown_interest_changes_nothing() -> None:
    assert pick([sight("a"), sight("b")], interests=["surfing", ""]) == ["a", "b"]


def test_free_sights_come_first_only_to_save_money() -> None:
    places = [sight("paid", wikidata_id="Q1"), sight("free", kind="beach")]
    context = make_context([], places=places, travellers=2)
    assert [place.id for place in PICKER.pick(1, context)] == ["paid", "free"]
    assert [place.id for place in PICKER.pick(1, context, free_first=True)] == ["free", "paid"]


def test_more_of_a_kind_comes_first_and_can_move_the_day() -> None:
    """Without this, "more beaches" for a day in the city would offer none."""
    city = [sight(f"m{n}", n / 10, wikidata_id=f"Q{n}") for n in range(12)]
    coast = [sight(f"beach{n}", 50 + n, kind="beach") for n in range(3)]
    foods = [food("f1"), food("f2"), food("f3", 50), food("cafe", 51, kind="cafe")]
    context = make_context([make_stop("m0")], places=city + coast + foods, interests=["museums"])

    def pick_more(*more_of: str) -> list[str]:
        return [place.id for place in PICKER.pick(1, context, more_of=more_of)]

    assert pick_more()[0] == "m0"
    assert set(pick_more("beaches")[:3]) == {"beach0", "beach1", "beach2"}
    assert pick_more("beaches", "cafes")[10] == "cafe"


# Restaurants


def test_restaurants_fit_the_diet_then_are_unused_then_near() -> None:
    offers = {Diet.VEGAN: True}
    places = [
        sight("a"),
        food("far", 30, diet_options=offers),
        food("used", 0, diet_options=offers),
        food("near", 1),
        food("nearer", 0.5),
        food("vegan", 5, diet_options=offers),
    ]
    picked = pick(places, [make_stop("used")], day=2, diet={Diet.VEGAN})
    assert picked == ["a", "vegan", "used", "nearer", "near", "far"]


# Repair


def test_repair_keeps_the_suitable_places_of_the_day() -> None:
    group = [sight(f"g{n}", 100, wikidata_id=f"Q{n}") for n in range(15)]
    day = [make_stop("old"), make_stop("closed"), make_stop("old food"), make_stop("node/99")]
    places = [*group, sight("old"), sight("near", 1), sight("closed", opening_hours="off")]
    foods = [food(f"f{n}", 0) for n in range(8)] + [food("old food", 9)]
    picked = pick(places + foods, day)
    assert picked[:2] == ["old", "near"]
    assert "old food" in picked
    assert "closed" not in picked
    assert len(picked) == 10 + MAX_RESTAURANTS
