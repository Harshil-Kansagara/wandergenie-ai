import asyncio
import logging
import math
from abc import ABC, abstractmethod
from datetime import timedelta
from typing import Any

import httpx
from pydantic import SecretStr, TypeAdapter, ValidationError

from app.core.cache import Cache, cache_key
from app.enums.diet import Diet
from app.models.location import BoundingBox, Location
from app.models.place import Place
from app.travel.errors import TravelDataError
from app.travel.place_mapper import PlaceMapper
from app.travel.place_ranker import MAX_RESTAURANTS, PlaceRanker

GEOCODE_URL = "https://api.geoapify.com/v1/geocode/search"
PLACES_URL = "https://api.geoapify.com/v2/places"

SIGHT_CATEGORIES = (
    "tourism.sights",
    "tourism.attraction",
    "religion.place_of_worship",
    "entertainment.museum",
    "leisure.park",
    "beach",
)
RESTAURANT_CATEGORIES = ("catering.restaurant", "catering.cafe")

MAX_RESULTS = 500  # the most Geoapify returns for one search
MAX_AREA_KM = 200
# A small town has too few sights for a long trip, so the places around it are searched too. About
# the size of Jaipur.
MIN_AREA_KM = 40
# Never a destination. Any other type is allowed, so a type we did not expect still works.
BLOCKED_TYPES = ("street", "building", "postcode")
# Geoapify calls both hotels and islands an "amenity". Most islands have the category
# "populated_place", but Phi Phi does not, so a large area is allowed too. Size alone is not
# enough, because a small island is hardly larger than an airport.
MIN_AMENITY_KM = 10
SECONDS_BETWEEN_REQUESTS = 0.25  # the free plan allows 5 requests a second
CACHE_TIME = timedelta(days=30)

KM_PER_DEGREE = 111.2  # of latitude
PLACE_LIST = TypeAdapter(list[Place])
UNREADABLE = "The place search sent an answer that could not be read. Try again later."

logger = logging.getLogger(__name__)


class PlaceSource(ABC):
    """Finds real locations and places."""

    @abstractmethod
    async def find_location(self, destination: str) -> Location:
        """Find a destination such as "Goa".

        Raises TravelDataError if it is not found, is not a city, region or state, is too large,
        or cannot be fetched.
        """

    @abstractmethod
    async def find_places(self, location: Location, diet: set[Diet] | None = None) -> list[Place]:
        """Return the sights, then the restaurants, for this location.

        diet: only for the restaurants. None and an empty set both mean no restriction.

        Raises TravelDataError if the places cannot be fetched.
        """


class GeoapifyPlaceSource(PlaceSource):
    """Finds locations and places with Geoapify, and saves the answers in the cache.

    The key is part of every URL. Never log a URL, put one in an error or save one.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        cache: Cache,
        mapper: PlaceMapper,
        ranker: PlaceRanker,
        api_key: SecretStr | None,
    ) -> None:
        """api_key: None or empty means that only saved answers can be used."""
        self._client = client
        self._cache = cache
        self._mapper = mapper
        self._ranker = ranker
        self._api_key = api_key
        self._request_lock = asyncio.Lock()

    async def find_location(self, destination: str) -> Location:
        """Find a destination in the cache, or with one Geocoding request."""
        cleaned = " ".join(destination.split()).casefold()
        if not cleaned:
            raise TravelDataError("Please enter a destination.")

        key = cache_key("location", cleaned)
        cached = await self._cache.get(key)
        if cached is not None:
            try:
                return Location.model_validate_json(cached)
            except ValidationError:
                logger.warning("Invalid location cache entry; fetching again.")

        params = {"text": cleaned, "format": "json", "lang": "en", "limit": 1}
        results = self._items(await self._get(GEOCODE_URL, params), "results")
        if not results:
            raise TravelDataError("This destination was not found. Check the spelling.")

        location = self._to_location(results[0], destination.strip())
        if self._diagonal_km(location.box) > MAX_AREA_KM:
            raise TravelDataError(
                f"{location.name} is too large for one trip. Try a smaller place, such as a city."
            )
        await self._cache.set(key, location.model_dump_json(), CACHE_TIME)
        return location

    async def find_places(self, location: Location, diet: set[Diet] | None = None) -> list[Place]:
        """Return the best sights, then the best restaurants."""
        found = await self._find("sights", location, SIGHT_CATEGORIES)
        sights = [place for place in found if not place.serves_food]
        restaurants = await self._find_restaurants(location, diet)
        return self._ranker.pick_sights(sights, location.box) + restaurants

    async def _find_restaurants(self, location: Location, diet: set[Diet] | None) -> list[Place]:
        """Search with the diet first. If that gives too few, fill up from the general search."""
        found: list[Place] = []
        if diet:
            found = await self._find("restaurants", location, RESTAURANT_CATEGORIES, diet)
            picked = self._ranker.pick_restaurants(found, location.box, diet)
            if len(picked) == MAX_RESTAURANTS:
                return picked

        general = await self._find("restaurants", location, RESTAURANT_CATEGORIES)
        return self._ranker.pick_restaurants(
            self._without_duplicates(found + general), location.box, diet
        )

    async def _find(
        self,
        name: str,
        location: Location,
        categories: tuple[str, ...],
        diet: set[Diet] | None = None,
    ) -> list[Place]:
        """Return every place in these categories, from the cache or with new searches.

        Saved before ranking, and only if every category worked. Without a diet, all users share
        one cache entry.
        """
        key = cache_key("places", name, location.place_id, *sorted(diet or ()))
        cached = await self._cache.get(key)
        if cached is not None:
            try:
                return PLACE_LIST.validate_json(cached)
            except ValidationError:
                logger.warning("Invalid places cache entry; fetching again.")

        places: list[Place] = []
        for category in categories:
            results = await self._search(location, category, diet)
            places.extend(self._to_places(results))
        places = self._without_duplicates(places)

        await self._cache.set(key, PLACE_LIST.dump_json(places).decode(), CACHE_TIME)
        return places

    async def _search(
        self, location: Location, category: str, diet: set[Diet] | None
    ) -> list[dict[str, Any]]:
        """Return every Geoapify result for one category.

        A full answer may miss some places, so then each quarter is searched too, but only once.

        For a state, the first search uses its exact boundary, so all its results are kept. The
        quarters also cover neighbouring states, so their results need the right region code.
        Geoapify cannot join a place and a rect filter: on 2026-12-25 it ignored the place part.
        """
        whole = f"place:{location.place_id}" if location.is_state else self._rect(location.box)
        results = await self._fetch_places(category, whole, diet)
        if len(results) < MAX_RESULTS:
            return results
        if location.is_state and not location.region_code:
            logger.warning(
                "%s has no region code, so its full %s search is not split. Some places may be "
                "missing.",
                location.name,
                category,
            )
            return results

        extra: list[dict[str, Any]] = []
        for quarter in self._quarters(location.box):
            extra += await self._fetch_places(category, self._rect(quarter), diet)
        if location.is_state:
            extra = self._inside_region(extra, results, location, category)
        return results + extra

    def _inside_region(
        self,
        extra: list[dict[str, Any]],
        found: list[dict[str, Any]],
        location: Location,
        category: str,
    ) -> list[dict[str, Any]]:
        """Return the new results with the region code of the location. Log how many are dropped."""
        found_ids = {result["properties"].get("place_id") for result in found}
        new = [r for r in extra if r["properties"].get("place_id") not in found_ids]
        codes = [result["properties"].get("iso3166_2") for result in new]
        without_code = sum(not code for code in codes)
        inside = [r for r, code in zip(new, codes, strict=True) if code == location.region_code]
        logger.info(
            "%s, %s: dropped %d with another region code and %d without one",
            location.name,
            category,
            len(new) - len(inside) - without_code,
            without_code,
        )
        return inside

    async def _fetch_places(
        self, category: str, area_filter: str, diet: set[Diet] | None
    ) -> list[dict[str, Any]]:
        """Send one Places request and return its results.

        The "named" condition is left out, because it hides real places such as Palolem Beach.
        """
        params: dict[str, str | int] = {
            "categories": category,
            "filter": area_filter,
            "limit": MAX_RESULTS,
            "lang": "en",
        }
        if diet:
            params["conditions"] = ",".join(sorted(diet))
        results = self._items(await self._get(PLACES_URL, params), "features")
        if not all(isinstance(result.get("properties"), dict) for result in results):
            raise TravelDataError(UNREADABLE)
        return results

    async def _get(self, url: str, params: dict[str, str | int]) -> Any:
        """Send one request with the key and return the JSON, which can have any shape.

        Every failure becomes a TravelDataError. It is raised after the except blocks, so that it
        does not carry the httpx error, which contains the URL with the key.
        """
        if not self._api_key:
            raise TravelDataError("New places cannot be searched, because no Geoapify key is set.")

        params = {**params, "apiKey": self._api_key.get_secret_value()}
        try:
            # All users share the lock, so searches at the same time stay under the limit.
            async with self._request_lock:
                await asyncio.sleep(SECONDS_BETWEEN_REQUESTS)
                response = await self._client.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            message = self._status_message(error.response.status_code)
        except httpx.TimeoutException:
            message = "The place search took too long. Try again."
        except httpx.HTTPError:
            message = "The place search could not be reached. Try again later."
        except ValueError:  # not JSON
            message = UNREADABLE
        raise TravelDataError(message)

    def _status_message(self, status: int) -> str:
        if status == 401:
            return "The place search refused the Geoapify key."
        if status == 429:
            return "The place search has had too many requests. Try again later."
        return f"The place search failed with status {status}. Try again later."

    def _items(self, answer: Any, name: str) -> list[dict[str, Any]]:
        """Return the list of results. A missing list must not look like "nothing found"."""
        items = answer.get(name) if isinstance(answer, dict) else None
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise TravelDataError(UNREADABLE)
        return items

    def _to_location(self, result: dict[str, Any], searched: str) -> Location:
        """Turn one Geocoding result into a Location, if it is a place to travel to.

        searched: what the user or the model asked for, only for the error.
        """
        try:
            name = result.get("name") or result["formatted"]
            full_name = result.get("formatted") or self._full_name(name, result.get("country"))
            box = self._to_box(result.get("bbox"))
            if not self._is_destination(result, box):
                raise TravelDataError(
                    f'The search for "{searched}" found "{full_name}". '
                    "Enter a city, region or state instead."
                )
            if box is None:
                raise TravelDataError(
                    "This destination has no known area. Try another city, region or state."
                )
            return Location(
                name=name,
                full_name=full_name,
                latitude=result["lat"],
                longitude=result["lon"],
                box=self._widen(box) if self._has_land_around(result) else box,
                place_id=result["place_id"],
                is_state=result["result_type"] == "state",
                region_code=result.get("iso3166_2"),
                country=result.get("country"),
            )
        except (KeyError, TypeError, ValueError):
            raise TravelDataError(UNREADABLE) from None

    def _full_name(self, name: str, country: str | None) -> str:
        return name if not country or country == name else f"{name}, {country}"

    def _to_box(self, box: dict[str, float] | None) -> BoundingBox | None:
        """Small places can have no box."""
        if not box:
            return None
        return BoundingBox(west=box["lon1"], south=box["lat1"], east=box["lon2"], north=box["lat2"])

    def _is_destination(self, result: dict[str, Any], box: BoundingBox | None) -> bool:
        """Return False for a street, a building, a postcode or a single place such as a hotel."""
        if result["result_type"] != "amenity":
            return result["result_type"] not in BLOCKED_TYPES
        if "populated_place" in (result.get("category") or ""):
            return True
        return box is not None and self._diagonal_km(box) >= MIN_AMENITY_KM

    def _to_places(self, results: list[dict[str, Any]]) -> list[Place]:
        """Turn Places results into places. Skip any that cannot be read or have no name.

        Raises TravelDataError if there are results, but none of them can be read.
        """
        places: list[Place | None] = []
        for result in results:
            try:
                if result["properties"]["datasource"]["raw"]:
                    places.append(self._mapper.to_place(result))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue

        skipped = len(results) - len(places)
        if results and not places:
            raise TravelDataError(UNREADABLE)
        if skipped:
            logger.warning("Skipped %d of %d places that could not be read", skipped, len(results))
        return [place for place in places if place is not None]

    def _has_land_around(self, result: dict[str, Any]) -> bool:
        """False for a state, which has its own boundary, and for an "amenity", often an island."""
        return result["result_type"] not in ("state", "amenity")

    def _widen(self, box: BoundingBox) -> BoundingBox:
        """Make each side at least MIN_AREA_KM long, around the same middle."""
        middle_lon, middle_lat = (box.west + box.east) / 2, (box.south + box.north) / 2
        half_height = MIN_AREA_KM / 2 / KM_PER_DEGREE
        # A degree of longitude gets shorter away from the equator.
        half_width = half_height / math.cos(math.radians(middle_lat))
        return BoundingBox(
            west=max(-180, min(box.west, middle_lon - half_width)),
            south=max(-90, min(box.south, middle_lat - half_height)),
            east=min(180, max(box.east, middle_lon + half_width)),
            north=min(90, max(box.north, middle_lat + half_height)),
        )

    def _diagonal_km(self, box: BoundingBox) -> float:
        """Return the distance from corner to corner. Accurate enough for a size limit."""
        middle = math.radians((box.south + box.north) / 2)
        # A degree of longitude gets shorter away from the equator.
        width = (box.east - box.west) * KM_PER_DEGREE * math.cos(middle)
        height = (box.north - box.south) * KM_PER_DEGREE
        return math.hypot(width, height)

    def _quarters(self, box: BoundingBox) -> list[BoundingBox]:
        """Split a box into four equal boxes."""
        middle_x = (box.west + box.east) / 2
        middle_y = (box.south + box.north) / 2
        return [
            BoundingBox(west=west, south=south, east=east, north=north)
            for west, east in ((box.west, middle_x), (middle_x, box.east))
            for south, north in ((box.south, middle_y), (middle_y, box.north))
        ]

    def _rect(self, box: BoundingBox) -> str:
        return f"rect:{box.west},{box.south},{box.east},{box.north}"

    def _without_duplicates(self, places: list[Place]) -> list[Place]:
        return list({place.id: place for place in places}.values())


class InMemoryPlaceSource(PlaceSource):
    """Returns fixed data, for tests and the model comparison. Not a cache."""

    def __init__(self, locations: dict[str, Location], places: dict[str, list[Place]]) -> None:
        """locations: by lowercase name, such as "goa". places: by the place_id of a location."""
        self._locations = locations
        self._places = places

    async def find_location(self, destination: str) -> Location:
        location = self._locations.get(destination.strip().lower())
        if location is None:
            raise TravelDataError("This destination was not found. Check the spelling.")
        return location

    async def find_places(self, location: Location, diet: set[Diet] | None = None) -> list[Place]:
        """Return the fixed places, or an empty list. The diet is ignored."""
        return self._places.get(location.place_id, [])
