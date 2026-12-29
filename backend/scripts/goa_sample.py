"""A weekend in Goa for MODEL=fake, so that a whole trip can be planned without a key or network.

The places are real, from Geoapify and OpenStreetMap (© OpenStreetMap contributors, ODbL),
recorded in December 2026. The weather and the answers are invented.
"""

import json
from datetime import date, timedelta

from app.enums.diet import Diet
from app.models.daily_weather import DailyWeather
from app.models.location import BoundingBox, Location
from app.models.place import Place

SATURDAY = 5

GOA = Location(
    name="Goa",
    full_name="Goa, India",
    latitude=15.3004543,
    longitude=74.0855134,
    box=BoundingBox(west=73.6756012, south=14.7529315, east=74.3361139, north=15.8007631),
    place_id="51aa17320d798552405999e26025d5992e40f00101f90125afab0000000000c0020a920303476f61",
    is_state=True,
    region_code="IN-GA",
    country="India",
)

FORT, VIEWPOINT, BAGA_BEACH = "way/194550880", "node/198742827", "relation/6423947"
OLD_GOA, CHAPEL, BRAGANZA_HOUSE = "node/245632163", "way/44016384", "way/1408882771"
GRATITUDE, GRUMPS = "node/10724332882", "node/12243907296"
ANVEET, CAJI_SQUARE = "node/5921458664", "node/6284253086"

PLACES = [
    Place(
        id="way/194550880",
        name="Reis Magos Fort",
        kind="fort",
        latitude=15.4965081,
        longitude=73.8091316,
        wikidata_id="Q10283654",
    ),
    Place(
        id="node/198742827",
        name="Panjim city view point",
        kind="viewpoint",
        latitude=15.4900856,
        longitude=73.828682,
        indoor=False,
    ),
    Place(
        id="relation/6423947",
        name="Baga Beach",
        kind="beach",
        latitude=15.5573721,
        longitude=73.75098,
        indoor=False,
        wikidata_id="Q26793786",
    ),
    Place(
        id="node/245632163",
        name="Old Goa",
        kind="historic",
        latitude=15.5023329,
        longitude=73.9117432,
        wikidata_id="Q553907",
    ),
    Place(
        id="way/44016384",
        name="Our Lady of the Hill Chapel",
        kind="place_of_worship",
        latitude=15.5044779,
        longitude=73.9235186,
        wikidata_id="Q28041245",
    ),
    Place(
        id="way/1408882771",
        name="Braganza House",
        kind="museum",
        latitude=15.2611993,
        longitude=74.0435367,
        indoor=True,
    ),
    Place(
        id="node/10724332882",
        name="Gratitude Cafe",
        kind="restaurant",
        latitude=15.5753121,
        longitude=73.7472715,
        opening_hours="Mo-Su 09:45-22:30",
        indoor=True,
        diet_options={Diet.VEGAN: True, Diet.VEGETARIAN: True},
    ),
    Place(
        id="node/12243907296",
        name="Grümps",
        kind="restaurant",
        latitude=15.546424,
        longitude=73.804764,
        opening_hours="Mo,We-Su 19:00-24:00",
        indoor=True,
        diet_options={Diet.VEGETARIAN: True, Diet.GLUTEN_FREE: True},
    ),
    Place(
        id="node/5921458664",
        name="Anveet Pure. Veg Restaurant",
        kind="restaurant",
        latitude=15.4018734,
        longitude=74.0035187,
        indoor=True,
        diet_options={Diet.VEGETARIAN: True},
    ),
    Place(
        id="node/6284253086",
        name="Caji Square Family rest",
        kind="restaurant",
        latitude=15.3486128,
        longitude=73.893538,
        opening_hours="Mo-Su 11:00-14:30, 18:30-23:00",
        indoor=True,
        diet_options={Diet.VEGETARIAN: True},
    ),
]


def find_weekend(today: date) -> date:
    """Return the next Saturday, never today."""
    return today + timedelta(days=(SATURDAY - today.weekday() - 1) % 7 + 1)


def make_weather(today: date) -> list[DailyWeather]:
    saturday = find_weekend(today)
    return [
        DailyWeather(date=saturday, min_celsius=21, max_celsius=32, rain_mm=0),
        DailyWeather(date=saturday + timedelta(days=1), min_celsius=22, max_celsius=31, rain_mm=1),
    ]


def make_answers(today: date) -> dict[str, list[str]]:
    """Return the answers of the model, whatever the user types.

    The first one has no budget, so that there is a question. The first day has lunch at Grumps,
    which opens at 19:00, so that there is a repair.
    """
    request = {
        "destination": "Goa",
        "start_date": find_weekend(today).isoformat(),
        "days": 2,
        "travellers": 2,
        "add_diet": ["vegetarian"],
        "interests": ["history", "beaches"],
    }
    morning = [
        (FORT, "09:00", "10:30", "A riverside fort for a group that likes history."),
        (VIEWPOINT, "11:00", "12:00", "A look over the city between two longer visits."),
    ]
    beach = (BAGA_BEACH, "15:00", "17:30", "A free afternoon on the beach.")
    second_day = [
        (OLD_GOA, "09:00", "11:00", "The historic centre, for the group's main interest."),
        (CHAPEL, "11:15", "12:00", "A short visit close to Old Goa."),
        (ANVEET, "13:00", "14:00", "A meal that fits the group's vegetarian diet."),
        (BRAGANZA_HOUSE, "15:00", "16:30", "A historic house, now a museum."),
        (CAJI_SQUARE, "19:00", "20:00", "A meal that fits the group's vegetarian diet."),
    ]
    return {
        "TripReading": [json.dumps(request), json.dumps(request | {"budget_inr": 15_000})],
        "DayDraft": [
            _write_day(
                *morning,
                (GRUMPS, "13:00", "14:00", "A meal that fits the group's vegetarian diet."),
                beach,
                (GRATITUDE, "19:00", "20:00", "It has vegan and vegetarian food."),
            ),
            _write_day(*second_day),
        ],
        "EditRequest": [json.dumps({"kind": "days", "days": [2], "wish": "start later"})],
        "DayEdit": [
            _write_day(
                (OLD_GOA, "10:00", "12:00", "The historic centre, for the group's main interest."),
                (CHAPEL, "12:15", "12:45", "A short visit close to Old Goa."),
                (ANVEET, "13:30", "14:30", "A meal that fits the group's vegetarian diet."),
                (BRAGANZA_HOUSE, "15:30", "16:45", "A historic house, now a museum."),
                (CAJI_SQUARE, "19:00", "20:00", "A meal that fits the group's vegetarian diet."),
            )
        ],
        "DayRepair": [
            _write_day(
                *morning,
                (GRATITUDE, "13:00", "14:00", "It has vegan and vegetarian food."),
                beach,
                (GRUMPS, "19:00", "20:00", "A meal that fits the group's vegetarian diet."),
            )
        ],
    }


def _write_day(*stops: tuple[str, str, str, str]) -> str:
    names = ("place_id", "start", "end", "reason")
    return json.dumps({"stops": [dict(zip(names, stop, strict=True)) for stop in stops]})
