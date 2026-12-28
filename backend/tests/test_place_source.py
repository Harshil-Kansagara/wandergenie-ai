import asyncio
import json
import logging
import math
import time
import traceback
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.cache import DiskCache
from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.enums.diet import Diet
from app.models.location import BoundingBox, Location
from app.models.place import Place
from app.travel import place_source
from app.travel.errors import TravelDataError
from app.travel.place_mapper import PlaceMapper
from app.travel.place_ranker import MAX_RESTAURANTS, PlaceRanker
from app.travel.place_source import (
    MAX_RESULTS,
    SIGHT_CATEGORIES,
    GeoapifyPlaceSource,
    InMemoryPlaceSource,
)
from tests.test_place_mapper import BAGA_BEACH, RIMO, record, tags_of

# Real locations, with unneeded fields removed. Credits as in test_place_mapper.py.
LOCATIONS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "data" / "geoapify_locations.json").read_text(encoding="utf-8")
)
KEY = "not-a-real-key"

SMALL_CITY = Location(
    name="Small City",
    full_name="Small City, India",
    latitude=15.5,
    longitude=73.8,
    box=BoundingBox(west=73.7, south=15.4, east=73.9, north=15.6),
    place_id="small-city",
    is_state=False,
    region_code="IN-GA",
)
STATE = Location(
    name="State",
    full_name="State, India",
    latitude=16,
    longitude=74,
    box=BoundingBox(west=73, south=15, east=75, north=17),
    place_id="state",
    is_state=True,
    region_code="IN-GA",
)


def copies(
    of: int, first_id: int, count: int, region: str | None = "IN-GA", **tags: str
) -> list[dict[str, Any]]:
    """Copy one real place, with new IDs, names and tags."""
    original = record(of)
    tags_of(original).pop("wikidata", None)
    tags_of(original).pop("name:en", None)
    if region:
        original["properties"]["iso3166_2"] = region
    result = []
    for osm_id in range(first_id, first_id + count):
        copy = deepcopy(original)
        copy["properties"]["place_id"] = f"place-{osm_id}"
        # Sights with the same name and position would count as one.
        tags_of(copy).update({"osm_id": osm_id, "name": f"Copy {osm_id}"} | tags)
        result.append(copy)
    return result


def restaurants(first_id: int, count: int, **tags: str) -> list[dict[str, Any]]:
    return copies(RIMO, first_id, count, **tags)


def beaches(
    first_id: int, count: int = 1, region: str | None = "IN-GA", **tags: str
) -> list[dict[str, Any]]:
    return copies(BAGA_BEACH, first_id, count, region, **tags)


def ids(places: list[Place]) -> set[int]:
    return {int(place.id.split("/")[1]) for place in places}


def reply(**body: Any) -> httpx.Response:
    return httpx.Response(200, content=json.dumps(body))


class FakeServer:
    """Answers with a function, and remembers the requests."""

    def __init__(self, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []
        self.times: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.times.append(time.monotonic())
        return self.answer(request)

    def params(self, name: str, category: str) -> list[str]:
        """Return one parameter of every search for this category."""
        searches = [request.url.params for request in self.requests]
        return [params[name] for params in searches if params["categories"] == category]


def location_server(found: str = "goa", **changes: Any) -> FakeServer:
    """Always find the same location. A change of None removes that field."""
    result = {k: v for k, v in (LOCATIONS[found] | changes).items() if v is not None}
    return FakeServer(lambda _: reply(results=[result]))


def place_server(**by_category: list[dict[str, Any]]) -> FakeServer:
    """Give the same places for every area. Write "__" for the "." in a category."""
    found = {name.replace("__", "."): features for name, features in by_category.items()}
    return FakeServer(lambda r: reply(features=found.get(r.url.params["categories"], [])))


class FakeGeoapify:
    """Answers restaurant searches, and remembers which searches were made."""

    def __init__(self, with_diet: list[dict[str, Any]], general: list[dict[str, Any]]) -> None:
        self._with_diet = with_diet
        self._general = general
        self.searches: list[tuple[str, str | None]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        category = request.url.params["categories"]
        conditions = request.url.params.get("conditions")
        self.searches.append((category, conditions))
        features: list[dict[str, Any]] = []
        if category == "catering.restaurant":
            features = self._with_diet if conditions else self._general
        return httpx.Response(200, content=json.dumps({"features": features}))

    @property
    def general_searches(self) -> int:
        return self.searches.count(("catering.restaurant", None))

    @property
    def diet_searches(self) -> int:
        return sum(conditions is not None for _, conditions in self.searches)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(place_source, "SECONDS_BETWEEN_REQUESTS", 0)


def use[T](
    server: Callable[[httpx.Request], httpx.Response],
    folder: Path,
    action: Callable[[GeoapifyPlaceSource], Awaitable[T]],
    key: SecretStr | None = SecretStr(KEY),  # noqa: B008
) -> T:
    """Run one action with a new source. The cache in the folder is kept between calls."""

    async def run() -> T:
        async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as client:
            cache = DiskCache(folder)
            return await action(
                GeoapifyPlaceSource(client, cache, PlaceMapper(), PlaceRanker(), key)
            )

    return asyncio.run(run())


def locate(server: FakeServer, folder: Path, destination: str = "Goa") -> Location:
    return use(server, folder, lambda source: source.find_location(destination))


def find(
    server: FakeServer | FakeGeoapify,
    folder: Path,
    *diets: Diet,
    location: Location = SMALL_CITY,
) -> list[Place]:
    return use(server, folder, lambda source: source.find_places(location, set(diets)))


# Requests, errors and the key


def no_connection(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"Cannot connect to {request.url}", request=request)


def timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout(f"No answer from {request.url}", request=request)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(no_connection, id="no connection"),
        pytest.param(timeout, id="timeout"),
        pytest.param(lambda _: httpx.Response(401), id="wrong key"),
        pytest.param(lambda _: httpx.Response(429), id="too many requests"),
        pytest.param(lambda _: httpx.Response(500), id="server error"),
        pytest.param(lambda _: httpx.Response(200, text="<html>"), id="not JSON"),
    ],
)
def test_every_failure_is_a_travel_data_error_without_the_key(
    answer: Callable[[httpx.Request], httpx.Response], tmp_path: Path
) -> None:
    with pytest.raises(TravelDataError) as caught:
        locate(FakeServer(answer), tmp_path)
    assert str(caught.value)
    # The full traceback is what would be logged.
    assert KEY not in "".join(traceback.format_exception(caught.value))


def changed(original: dict[str, Any], path: str, value: Any = None) -> dict[str, Any]:
    """Copy a real result and replace one field, such as "bbox.lon1". None removes it."""
    result = deepcopy(original)
    *parents, name = path.split(".")
    target = result
    for parent in parents:
        target = target[parent]
    if value is None:
        del target[name]
    else:
        target[name] = value
    return result


GOA = LOCATIONS["goa"]
BEACH = beaches(1)[0]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({}, id="no results field"),
        pytest.param([], id="a list"),
        pytest.param({"results": None}, id="results is null"),
        pytest.param({"results": {}}, id="results is not a list"),
        pytest.param({"results": [None]}, id="result is null"),
        pytest.param({"results": [changed(GOA, "place_id")]}, id="no place_id"),
        pytest.param({"results": [changed(GOA, "result_type")]}, id="no result_type"),
        pytest.param({"results": [changed(GOA, "bbox.lon1")]}, id="half a box"),
        pytest.param({"results": [changed(GOA, "lat", "north")]}, id="wrong latitude"),
    ],
)
def test_unexpected_location_answer_is_an_error_and_is_not_saved(
    answer: Any, tmp_path: Path
) -> None:
    server = FakeServer(lambda _: httpx.Response(200, content=json.dumps(answer)))
    with pytest.raises(TravelDataError, match="could not be read"):
        locate(server, tmp_path)
    server.answer = location_server().answer
    assert locate(server, tmp_path).name == "Goa"


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({}, id="no features field"),
        pytest.param([], id="a list"),
        pytest.param({"features": None}, id="features is null"),
        pytest.param({"features": {}}, id="features is not a list"),
        pytest.param({"features": [None]}, id="feature is null"),
        pytest.param({"features": [changed(BEACH, "properties")]}, id="no properties"),
        pytest.param({"features": [changed(BEACH, "properties.datasource")]}, id="no datasource"),
        pytest.param({"features": [changed(BEACH, "properties.datasource.raw")]}, id="no tags"),
        pytest.param(
            {"features": [changed(BEACH, "properties.lat", "north")]}, id="wrong latitude"
        ),
    ],
)
def test_unexpected_places_answer_is_an_error_and_is_not_saved(answer: Any, tmp_path: Path) -> None:
    server = FakeServer(lambda _: httpx.Response(200, content=json.dumps(answer)))
    with pytest.raises(TravelDataError, match="could not be read"):
        find(server, tmp_path)
    server.answer = place_server(beach=[BEACH]).answer
    assert ids(find(server, tmp_path)) == {1}


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param(changed(BEACH, "properties.datasource"), id="no datasource"),
        pytest.param(changed(BEACH, "properties.datasource.raw"), id="no tags"),
        pytest.param(changed(BEACH, "properties.datasource.raw", {}), id="empty tags"),
        pytest.param(changed(BEACH, "properties.lat", "north"), id="wrong latitude"),
    ],
)
def test_unreadable_place_is_skipped_and_logged(
    broken: dict[str, Any], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    server = place_server(beach=[*beaches(1), broken, *beaches(2)])
    assert ids(find(server, tmp_path)) == {1, 2}
    [warning] = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert warning.getMessage() == "Skipped 1 of 3 places that could not be read"


def test_places_without_a_name_are_not_an_error(tmp_path: Path) -> None:
    nameless = beaches(1)[0]
    for tag in ("name", "name:en"):
        tags_of(nameless).pop(tag, None)
    assert find(place_server(beach=[nameless]), tmp_path) == []


@contextmanager
def debug_logging(settings: Settings) -> Iterator[None]:
    """Set up logging as the app does, with every message shown. Undo it afterwards."""
    root, httpx_logger = logging.getLogger(), logging.getLogger("httpx")
    handlers, root_level, httpx_level = root.handlers[:], root.level, httpx_logger.level
    httpx_logger.setLevel(logging.NOTSET)
    LoggingConfigurator(settings).configure()
    root.setLevel(logging.DEBUG)
    try:
        yield
    finally:
        root.handlers[:] = handlers
        root.setLevel(root_level)
        httpx_logger.setLevel(httpx_level)


def test_key_is_sent_but_never_logged_or_saved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], settings: Settings
) -> None:
    server = location_server()
    with debug_logging(settings):
        locate(server, tmp_path)
        logging.getLogger("test").debug("logging works")
    assert server.requests[0].url.params["apiKey"] == KEY

    output = capsys.readouterr()
    assert "logging works" in output.out
    assert KEY not in output.out + output.err
    saved = [file.read_text(encoding="utf-8") for file in tmp_path.iterdir()]
    assert saved
    assert not any(KEY in text for text in saved)


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_without_a_key_only_saved_answers_work(key: SecretStr | None, tmp_path: Path) -> None:
    server = location_server()
    goa = locate(server, tmp_path)
    assert use(server, tmp_path, lambda source: source.find_location("Goa"), key) == goa
    with pytest.raises(TravelDataError):
        use(server, tmp_path, lambda source: source.find_location("Jaipur"), key)
    assert len(server.requests) == 1


def test_searches_at_the_same_time_share_the_request_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(place_source, "SECONDS_BETWEEN_REQUESTS", 0.1)
    server = location_server()

    async def three_users(source: GeoapifyPlaceSource) -> None:
        await asyncio.gather(*(source.find_location(name) for name in ("Goa", "Jaipur", "Pune")))

    use(server, tmp_path, three_users)
    first, second, third = server.times
    # A little under 0.1, because timers on Windows are not exact.
    assert second - first > 0.07
    assert third - second > 0.07


# find_location


def test_location_of_a_state(tmp_path: Path) -> None:
    server = location_server()
    assert locate(server, tmp_path) == Location(
        name="Goa",
        full_name="Goa, India",
        latitude=15.3004543,
        longitude=74.0855134,
        box=BoundingBox(west=73.6756012, south=14.7529315, east=74.3361139, north=15.8007631),
        place_id=LOCATIONS["goa"]["place_id"],
        is_state=True,
        region_code="IN-GA",
        country="India",
    )
    request = server.requests[0]
    assert request.url.path == "/v1/geocode/search"
    assert request.url.params["text"].lower() == "goa"
    assert request.url.params["format"] == "json"
    assert request.url.params["lang"] == "en"
    assert request.url.params["limit"] == "1"


def test_location_without_a_country_is_still_found(tmp_path: Path) -> None:
    assert locate(location_server(country=None), tmp_path).country is None


def test_full_name_shows_which_place_was_found(tmp_path: Path) -> None:
    # A real place, but probably not the one a user who types this is looking for.
    jaipurr = locate(location_server("jaipurr"), tmp_path, "Jaipurr")
    assert jaipurr.full_name == "Jaipurr, Boudh, India"


@pytest.mark.parametrize(
    ("name", "country", "expected"),
    [
        ("Goa", "India", "Goa, India"),
        ("Singapore", "Singapore", "Singapore"),
        ("Goa", None, "Goa"),
    ],
)
def test_missing_full_name_is_built_from_the_name_and_country(
    name: str, country: str | None, expected: str, tmp_path: Path
) -> None:
    server = location_server(name=name, country=country, formatted=None)
    assert locate(server, tmp_path).full_name == expected


@pytest.mark.parametrize(
    ("found", "changes"),
    [
        pytest.param("havelock_island", {}, id="amenity allowed by its category"),
        pytest.param("jim_corbett", {}, id="amenity allowed by its size"),
        pytest.param("goa", {"result_type": "island"}, id="unknown type"),
    ],
)
def test_real_destinations_are_allowed(found: str, changes: dict[str, Any], tmp_path: Path) -> None:
    location = locate(location_server(found, **changes), tmp_path)
    assert location.place_id == LOCATIONS[found]["place_id"]


@pytest.mark.parametrize(
    ("found", "changes"),
    [
        pytest.param("taj_mahal", {}, id="small amenity"),
        pytest.param("taj_mahal", {"category": None, "bbox": None}, id="amenity of unknown size"),
        pytest.param("taj_mahal", {"result_type": "building"}, id="building"),
        pytest.param("pariss", {}, id="street"),
        pytest.param("postcode", {}, id="postcode"),
    ],
)
def test_streets_buildings_and_postcodes_are_rejected_and_not_saved(
    found: str, changes: dict[str, Any], tmp_path: Path
) -> None:
    with pytest.raises(TravelDataError, match="city, region or state") as caught:
        locate(location_server(found, **changes), tmp_path, "Ooty and nearby places")
    assert LOCATIONS[found]["formatted"] in str(caught.value)
    assert 'for "Ooty and nearby places"' in str(caught.value)  # what we searched for
    assert list(tmp_path.iterdir()) == []


def test_location_of_a_city_is_not_a_state(tmp_path: Path) -> None:
    jaipur = locate(location_server("jaipur"), tmp_path, "Jaipur")
    assert jaipur.name == "Jaipur"
    assert not jaipur.is_state


def test_location_is_saved_whatever_the_capitals_and_spaces(tmp_path: Path) -> None:
    server = location_server()
    assert locate(server, tmp_path, "Goa") == locate(server, tmp_path, "  gOA ")
    assert len(server.requests) == 1


def test_unknown_location_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(TravelDataError):
        locate(FakeServer(lambda _: reply(results=[])), tmp_path, "Nowhere")


def test_empty_destination_makes_no_request(tmp_path: Path) -> None:
    server = location_server()
    with pytest.raises(TravelDataError):
        locate(server, tmp_path, "   ")
    assert server.requests == []


def size_km(box: BoundingBox) -> tuple[int, int]:
    """Return the width and the height."""
    middle = math.radians((box.south + box.north) / 2)
    width = (box.east - box.west) * place_source.KM_PER_DEGREE * math.cos(middle)
    return round(width), round((box.north - box.south) * place_source.KM_PER_DEGREE)


def test_small_town_is_searched_with_the_places_around_it(tmp_path: Path) -> None:
    ooty = {"lon1": 76.66, "lat1": 11.37, "lon2": 76.74, "lat2": 11.45}  # 9 km wide
    box = locate(location_server("jaipur", bbox=ooty), tmp_path).box
    assert size_km(box) == (40, 40)
    assert (box.west + box.east) / 2 == pytest.approx(76.70)
    assert (box.south + box.north) / 2 == pytest.approx(11.41)
    assert box.west < 76.80 < box.east  # Coonoor
    assert box.south < 11.35 < box.north


def test_only_the_short_side_is_widened(tmp_path: Path) -> None:
    long_town = {"lon1": 74, "lat1": 15, "lon2": 74.1, "lat2": 16}
    box = locate(location_server("jaipur", bbox=long_town), tmp_path).box
    assert (box.south, box.north) == (15, 16)
    assert size_km(box)[0] == 40


def test_wider_area_stays_on_the_map(tmp_path: Path) -> None:
    edge = {"lon1": 179.9, "lat1": -17, "lon2": 180, "lat2": -16.9}
    assert locate(location_server("jaipur", bbox=edge), tmp_path).box.east == 180


def test_island_is_not_widened(tmp_path: Path) -> None:
    """The next island can be in the area, but no road goes there."""
    bbox = LOCATIONS["havelock_island"]["bbox"]
    box = locate(location_server("havelock_island"), tmp_path).box
    assert (box.west, box.east) == (bbox["lon1"], bbox["lon2"])


def test_location_without_a_box_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(TravelDataError):
        locate(location_server(bbox=None), tmp_path)


def test_location_over_200_km_from_corner_to_corner_is_too_large(tmp_path: Path) -> None:
    # Each side is about 167 km, but the diagonal is about 236 km.
    box = {"lon1": 10, "lat1": 0, "lon2": 11.5, "lat2": 1.5}
    with pytest.raises(TravelDataError, match="smaller"):
        locate(location_server(bbox=box), tmp_path)


def test_degrees_of_longitude_are_shorter_far_from_the_equator(tmp_path: Path) -> None:
    # The same size in degrees as the box above, but about 182 km from corner to corner.
    box = {"lon1": 10, "lat1": 64, "lon2": 11.5, "lat2": 65.5}
    assert locate(location_server(bbox=box), tmp_path).box.north == 65.5


# find_places: which searches are made


def test_city_is_searched_by_its_box(tmp_path: Path) -> None:
    server = place_server()
    find(server, tmp_path)
    assert server.requests[0].url.path == "/v2/places"
    for category in (*SIGHT_CATEGORIES, "catering.restaurant", "catering.cafe"):
        [area] = server.params("filter", category)
        assert area == "rect:73.7,15.4,73.9,15.6"
    assert server.params("limit", "beach") == ["500"]
    assert server.params("lang", "beach") == ["en"]


def test_diet_is_only_used_for_restaurants(tmp_path: Path) -> None:
    server = place_server()
    find(server, tmp_path, Diet.VEGETARIAN, Diet.HALAL)
    with_conditions = {
        request.url.params["categories"]: request.url.params["conditions"]
        for request in server.requests
        if "conditions" in request.url.params
    }
    assert with_conditions == {
        "catering.restaurant": "halal,vegetarian",
        "catering.cafe": "halal,vegetarian",
    }


def test_full_search_is_split_into_four_once(tmp_path: Path) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params["categories"] != "beach":
            return reply(features=[])
        if params["filter"] == "place:state":
            return reply(features=beaches(1, MAX_RESULTS))
        west, south, _, _ = map(float, params["filter"].removeprefix("rect:").split(","))
        # Each quarter is full too, and has one well-known beach that was missing before.
        quarter = int(west - 73) * 2 + int(south - 15)
        known = beaches(1000 + quarter, wikidata=f"Q{quarter + 1}")
        return reply(features=[*beaches(1, MAX_RESULTS - 1), *known])

    server = FakeServer(answer)
    places = find(server, tmp_path, location=STATE)

    whole, *quarters = server.params("filter", "beach")
    assert whole == "place:state"
    boxes = [tuple(map(float, area.removeprefix("rect:").split(","))) for area in quarters]
    assert sorted(boxes) == [(73, 15, 74, 16), (73, 16, 74, 17), (74, 15, 75, 16), (74, 16, 75, 17)]
    assert ids(places) >= {1000, 1001, 1002, 1003}


def test_search_that_is_not_full_is_not_split(tmp_path: Path) -> None:
    server = place_server(beach=beaches(1, MAX_RESULTS - 1))
    find(server, tmp_path, location=STATE)
    assert server.params("filter", "beach") == ["place:state"]


# find_places: which places are kept


def split_server(whole: list[dict[str, Any]], quarter: list[dict[str, Any]]) -> FakeServer:
    """The first beach search is full, so it is split. Every quarter gives the same places."""

    def answer(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params["categories"] != "beach":
            return reply(features=[])
        is_whole = params["filter"] in ("place:state", "rect:73.7,15.4,73.9,15.6")
        return reply(features=whole if is_whole else quarter)

    return FakeServer(answer)


def full_search(*known: dict[str, Any]) -> list[dict[str, Any]]:
    return [*known, *beaches(5000, MAX_RESULTS - len(known))]


def test_first_search_of_a_state_keeps_every_place(tmp_path: Path) -> None:
    # Geoapify already used the exact boundary, so a missing or different code does not matter.
    found = [*beaches(1), *beaches(2, region="IN-KA"), *beaches(3, region=None)]
    assert ids(find(place_server(beach=found), tmp_path, location=STATE)) == {1, 2, 3}


def test_places_outside_a_state_are_dropped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    # Known places have a Wikidata ID, so that the ranker always picks them.
    first = beaches(1, region=None, wikidata="Q1")
    quarter = [
        *first,  # found again, so it is not counted as dropped
        *beaches(2, wikidata="Q2"),
        *beaches(3, region="IN-KA", wikidata="Q3"),
        *beaches(4, 2, region=None, wikidata="Q4"),
    ]
    places = find(split_server(full_search(*first), quarter), tmp_path, location=STATE)
    assert {1, 2} <= ids(places)
    assert not ids(places) & {3, 4, 5}
    # Each of the four quarters gives the same places.
    assert "dropped 4 with another region code and 8 without one" in caplog.text


def test_state_without_a_region_code_is_not_split(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    server = split_server(full_search(), [])
    find(server, tmp_path, location=STATE.model_copy(update={"region_code": None}))
    assert server.params("filter", "beach") == ["place:state"]
    [warning] = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert "region code" in warning.getMessage()


@pytest.mark.parametrize("code", ["IN-GA", None])
def test_city_keeps_every_place_in_its_box(code: str | None, tmp_path: Path) -> None:
    # The quarters cover the same box as the first search, so there is nothing to drop.
    quarter = [
        *beaches(1, region="IN-KA", wikidata="Q1"),
        *beaches(2, region=None, wikidata="Q2"),
    ]
    city = SMALL_CITY.model_copy(update={"region_code": code})
    places = find(split_server(full_search(), quarter), tmp_path, location=city)
    assert {1, 2} <= ids(places)


def test_sights_come_before_restaurants_without_duplicates(tmp_path: Path) -> None:
    server = place_server(
        tourism__sights=[*beaches(1), *restaurants(50, 1)],  # a restaurant is not a sight
        beach=[*beaches(1), *beaches(2)],
        catering__restaurant=restaurants(50, 2),
        catering__cafe=restaurants(50, 1),
    )
    places = find(server, tmp_path)
    assert ids(places[:2]) == {1, 2}
    assert ids(places[2:]) == {50, 51}
    assert len(places) == 4


def test_nothing_is_saved_when_one_category_fails(tmp_path: Path) -> None:
    server = place_server(tourism__sights=beaches(1), beach=beaches(2))
    works = server.answer

    def fail_on_beaches(request: httpx.Request) -> httpx.Response:
        is_beach = request.url.params["categories"] == "beach"
        return httpx.Response(500) if is_beach else works(request)

    server.answer = fail_on_beaches
    with pytest.raises(TravelDataError):
        find(server, tmp_path)
    server.answer = works
    assert ids(find(server, tmp_path)) == {1, 2}


def test_damaged_saved_answers_are_fetched_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def damaged(cache: DiskCache, key: str) -> str:
        return "[{}]"

    monkeypatch.setattr(DiskCache, "get", damaged)
    assert locate(location_server(), tmp_path).name == "Goa"
    assert ids(find(place_server(beach=beaches(1)), tmp_path)) == {1}


# find_places: restaurants with a diet


def test_small_city_is_filled_up_with_restaurants_that_do_not_state_the_diet(
    tmp_path: Path,
) -> None:
    vegetarian = restaurants(1, 3, **{"diet:vegetarian": "yes"})
    # The general search finds the same three again.
    geoapify = FakeGeoapify(vegetarian, [*restaurants(100, 40), *vegetarian])
    places = find(geoapify, tmp_path, Diet.VEGETARIAN)
    assert len(places) == MAX_RESTAURANTS
    assert len({place.id for place in places}) == MAX_RESTAURANTS
    assert [place.diet_options for place in places[:3]] == [{Diet.VEGETARIAN: True}] * 3
    assert all(place.diet_options == {} for place in places[3:])


def test_stated_no_is_never_used_to_fill_up(tmp_path: Path) -> None:
    general = [*restaurants(100, 2), *restaurants(200, 30, **{"diet:vegetarian": "no"})]
    geoapify = FakeGeoapify(restaurants(1, 3, **{"diet:vegetarian": "yes"}), general)
    places = find(geoapify, tmp_path, Diet.VEGETARIAN)
    assert len(places) == 5
    assert all(place.diet_options.get(Diet.VEGETARIAN) is not False for place in places)


def test_general_search_is_skipped_when_the_diet_filter_gives_enough(tmp_path: Path) -> None:
    vegetarian = restaurants(1, MAX_RESTAURANTS, **{"diet:vegetarian": "yes"})
    geoapify = FakeGeoapify(vegetarian, restaurants(100, 40))
    assert len(find(geoapify, tmp_path, Diet.VEGETARIAN)) == MAX_RESTAURANTS
    assert geoapify.general_searches == 0


def test_general_search_is_shared_by_users_with_different_diets(tmp_path: Path) -> None:
    geoapify = FakeGeoapify([], restaurants(100, 40))
    find(geoapify, tmp_path)
    find(geoapify, tmp_path, Diet.VEGETARIAN)
    find(geoapify, tmp_path, Diet.HALAL)
    assert geoapify.general_searches == 1
    assert geoapify.diet_searches == 4  # two categories for each of the two diets


def test_second_search_makes_no_requests(tmp_path: Path) -> None:
    geoapify = FakeGeoapify([], restaurants(100, 5))
    first = find(geoapify, tmp_path, Diet.VEGAN)
    requests = len(geoapify.searches)
    assert find(geoapify, tmp_path, Diet.VEGAN) == first
    assert len(geoapify.searches) == requests


# InMemoryPlaceSource


def test_in_memory_source_returns_its_fixed_data() -> None:
    beach = PlaceMapper().to_place(beaches(1)[0])
    assert beach is not None
    source = InMemoryPlaceSource({"state": STATE}, {"state": [beach]})
    assert asyncio.run(source.find_location("  State ")) == STATE
    assert asyncio.run(source.find_places(STATE)) == [beach]
    assert asyncio.run(source.find_places(SMALL_CITY)) == []
    with pytest.raises(TravelDataError):
        asyncio.run(source.find_location("Nowhere"))
