import re
from datetime import date, time

from app.checks.cost_estimator import CostEstimator
from app.checks.distance import straight_km
from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_context import PlanContext
from app.checks.rain import has_dry_day, is_wet
from app.checks.stop_count_check import MEALS
from app.enums.pace import Pace
from app.models.place import Place

# Our own choice: about twice the sights that fit in a day, so that the model has a choice.
MAX_SIGHTS = {Pace.RELAXED: 8, Pace.NORMAL: 10, Pace.PACKED: 12}
MAX_RESTAURANTS = 5
NEAR_KM = 10  # in a straight line

# The day has visits from 09:00 to 21:00. Half hours, so that a short opening is not missed.
HALF_HOURS = [
    (time(hour, 0), time(hour, 30)) if first else (time(hour, 30), time(hour + 1, 0))
    for hour in range(9, 21)
    for first in (True, False)
]

# The start of a word the user may say, and the kinds of place that fit. Only the start, so that
# "religio" matches both "religion" and "religious". A kind that is not here still matches its own
# name, such as "zoo".
INTEREST_KINDS = {
    "histor": {
        *("museum", "fort", "castle", "ruins", "archaeological_site", "monument", "memorial"),
        *("historic", "palace", "manor", "tomb"),
    },
    "art": {"museum", "gallery", "artwork"},
    "temple": {"place_of_worship"},
    "church": {"place_of_worship"},
    "mosque": {"place_of_worship"},
    "religio": {"place_of_worship"},
    "spiritual": {"place_of_worship"},
    "nature": {"park", "beach", "viewpoint", "garden", "nature_reserve", "peak"},
    "wildlife": {"zoo", "nature_reserve", "aquarium"},
    "animal": {"zoo", "nature_reserve", "aquarium"},
    "view": {"viewpoint"},
}


class PlacePicker:
    """Chooses the short list of places the model may use for one day. No model or network."""

    def __init__(self, hours_reader: OpeningHoursReader, estimator: CostEstimator) -> None:
        self._hours_reader = hours_reader
        self._estimator = estimator

    def pick(self, day_number: int, context: PlanContext, free_first: bool = False) -> list[Place]:
        """Return the sights, best first, and then the restaurants.

        If the day is already planned, its suitable places stay on the list, for a repair.
        free_first: put sights without an entry fee before the others, to save money.
        """
        day = context.request.date_of(day_number)
        used: set[str] = set()
        current: set[str] = set()
        for number, planned in enumerate(context.days, start=1):
            (current if number == day_number else used).update(s.place_id for s in planned.stops)

        suitable = [place for place in context.places.values() if self._fits(place, day, context)]
        sights = [p for p in suitable if not p.serves_food and p.id not in used]
        restaurants = [place for place in suitable if place.serves_food]

        middle = self._find_middle(sights, restaurants, current, context)
        if middle is None:
            return restaurants[:MAX_RESTAURANTS]
        return [
            *self._pick_sights(sights, middle, current, context, free_first),
            *self._pick_restaurants(restaurants, middle, current, used, context),
        ]

    def _fits(self, place: Place, day: date, context: PlanContext) -> bool:
        """Leave out places that would certainly give an error."""
        if place.serves_food:
            diets = context.request.diet or set()
            if any(place.diet_options.get(diet) is False for diet in diets):
                return False
        elif (
            place.indoor is False
            and is_wet(context.weather.get(day))
            and has_dry_day(context.weather.values())
        ):
            return False
        return not self._is_closed_all_day(place, day)

    def _is_closed_all_day(self, place: Place, day: date) -> bool:
        return bool(place.opening_hours) and all(
            self._hours_reader.status(place, day, start, end) == "closed"
            for start, end in HALF_HOURS
        )

    def _find_middle(
        self,
        sights: list[Place],
        restaurants: list[Place],
        current: set[str],
        context: PlanContext,
    ) -> Place | None:
        """Return the sight with the best sights around it, and with restaurants for the meals.

        For a repair, it is one of the sights the day already has.
        """
        limit = MAX_SIGHTS[context.request.pace]

        def rate(middle: Place) -> tuple[bool, int]:
            meals = sum(straight_km(middle, place) <= NEAR_KM for place in restaurants)
            near = [place for place in sights if straight_km(middle, place) <= NEAR_KM]
            scores = sorted((self._score(place, context) for place in near), reverse=True)
            return meals >= MEALS, sum(scores[:limit])

        planned = [sight for sight in sights if sight.id in current]
        return max(planned or sights, key=rate, default=None)

    def _pick_sights(
        self,
        sights: list[Place],
        middle: Place,
        current: set[str],
        context: PlanContext,
        free_first: bool,
    ) -> list[Place]:
        def rank(sight: Place) -> tuple[bool, bool, bool, int, float]:
            km = straight_km(middle, sight)
            is_far = km > NEAR_KM
            # Among far sights only the distance counts, because they are there to fill the list.
            score = 0 if is_far else -self._score(sight, context)
            costs_money = free_first and not self._estimator.is_free(sight, context)
            return sight.id not in current, is_far, costs_money, score, km

        return sorted(sights, key=rank)[: MAX_SIGHTS[context.request.pace]]

    def _pick_restaurants(
        self,
        restaurants: list[Place],
        middle: Place,
        current: set[str],
        used: set[str],
        context: PlanContext,
    ) -> list[Place]:
        diets = context.request.diet or set()

        def rank(place: Place) -> tuple[bool, bool, int, bool, float]:
            km = straight_km(middle, place)
            offered = sum(place.diet_options.get(diet) is True for diet in diets)
            # The diet first: eating at the same place twice is better than not being able to eat.
            return place.id not in current, km > NEAR_KM, -offered, place.id in used, km

        return sorted(restaurants, key=rank)[:MAX_RESTAURANTS]

    def _score(self, sight: Place, context: PlanContext) -> int:
        """Return 1 to 4. An interest of the user counts more than a well-known sight."""
        matches = any(self._matches(sight, interest) for interest in context.request.interests)
        return 1 + 2 * matches + bool(sight.wikidata_id)

    def _matches(self, sight: Place, interest: str) -> bool:
        words = re.findall(r"\w+", interest.casefold())
        own_name = sight.kind.replace("_", " ")
        return any(
            word.startswith(own_name)
            or any(
                word.startswith(start) and sight.kind in kinds
                for start, kinds in INTEREST_KINDS.items()
            )
            for word in words
        )
