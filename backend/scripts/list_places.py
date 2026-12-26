"""List the places the agent would get for a destination, and count the requests.

Run from backend/: uv run python -m scripts.list_places Goa --diet vegetarian
"""

import argparse
import asyncio
import sys

import httpx

from app.core.application import HTTP_TIMEOUT_SECONDS
from app.core.cache import CacheFactory
from app.core.config import get_settings
from app.enums.diet import Diet
from app.models.location import Location
from app.models.place import Place
from app.travel.errors import TravelDataError
from app.travel.place_mapper import PlaceMapper
from app.travel.place_ranker import PlaceRanker
from app.travel.place_source import GeoapifyPlaceSource

CREDITS = "Powered by Geoapify. © OpenStreetMap contributors."


def full_name(location: Location) -> str:
    if not location.country or location.country == location.name:
        return location.name
    return f"{location.name}, {location.country}"


def describe(place: Place) -> str:
    diets = [
        f"{diet}: {'yes' if offered else 'no'}" for diet, offered in place.diet_options.items()
    ]
    details = [place.opening_hours or "hours unknown", *diets]
    return f"{place.kind:<18} {place.name} ({', '.join(details)})"


async def list_places(destination: str, diet: set[Diet]) -> None:
    settings = get_settings()
    requests = 0

    async def count(_: httpx.Request) -> None:
        nonlocal requests
        requests += 1

    cache = CacheFactory(settings).create()
    try:
        async with httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_SECONDS, event_hooks={"request": [count]}
        ) as client:
            source = GeoapifyPlaceSource(
                client, cache, PlaceMapper(), PlaceRanker(), settings.geoapify_api_key
            )
            location = await source.find_location(destination)
            places = await source.find_places(location, diet)
    finally:
        await cache.close()

    for place in places:
        print(describe(place))
    print(f"\n{full_name(location)}: {len(places)} places, {requests} requests\n{CREDITS}")


def main() -> None:
    parser = argparse.ArgumentParser(description="List the places for a destination.")
    parser.add_argument("destination")
    parser.add_argument("--diet", nargs="+", type=Diet, choices=list(Diet), default=[])
    arguments = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")  # place names can be in any script
    try:
        asyncio.run(list_places(arguments.destination, set(arguments.diet)))
    except TravelDataError as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
