from collections.abc import Sequence
from datetime import date, time

from app.agent.place_kinds import is_kind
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


class PlacePicker:
    """Chooses the short list of places the model may use for one day. No model or network."""

    def __init__(self, hours_reader: OpeningHoursReader, estimator: CostEstimator) -> None:
        self._hours_reader = hours_reader
        self._estimator = estimator

    def pick(
        self,
        day_number: int,
        context: PlanContext,
        free_first: bool = False,
        more_of: Sequence[str] = (),
    ) -> list[Place]:
        """Return the sights, best first, and then the restaurants.

        If the day is already planned, its suitable places stay on the list, for a repair.
        free_first: put sights without an entry fee before the others, to save money.
        more_of: kinds of places the user wants more of. They come first, and the day may move to
        the area that has the most of them.
        """
        day = context.request.date_of(day_number)
        used: set[str] = set()
        current: set[str] = set()
        for number, planned in enumerate(context.days, start=1):
            (current if number == day_number else used).update(s.place_id for s in planned.stops)

        if more_of:
            current = set()  # the old area may not have any of them

        suitable = [place for place in context.places.values() if self._fits(place, day, context)]
        sights = [p for p in suitable if not p.serves_food and p.id not in used]
        restaurants = [place for place in suitable if place.serves_food]

        middle = self._find_middle(sights, restaurants, current, context, more_of)
        if middle is None:
            return restaurants[:MAX_RESTAURANTS]
        return [
            *self._pick_sights(sights, middle, current, context, free_first, more_of),
            *self._pick_restaurants(restaurants, middle, current, used, context, more_of),
        ]

    def _fits(self, place: Place, day: date, context: PlanContext) -> bool:
        """Leave out places the user does not want, or that would certainly give an error."""
        if place.id in context.unwanted:
            return False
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
        more_of: Sequence[str],
    ) -> Place | None:
        """Return the sight with the best sights around it, and with restaurants for the meals.

        For a repair, it is one of the sights the day already has.
        """
        limit = MAX_SIGHTS[context.request.pace]

        def rate(middle: Place) -> tuple[bool, int, int]:
            meals = sum(straight_km(middle, place) <= NEAR_KM for place in restaurants)
            near = [place for place in sights if straight_km(middle, place) <= NEAR_KM]
            scores = sorted((self._score(place, context) for place in near), reverse=True)
            # Before the score, or many good museums would win when the user asks for beaches.
            wanted = sum(self._is_wanted(place, more_of) for place in near)
            return meals >= MEALS, wanted, sum(scores[:limit])

        planned = [sight for sight in sights if sight.id in current]
        return max(planned or sights, key=rate, default=None)

    def _pick_sights(
        self,
        sights: list[Place],
        middle: Place,
        current: set[str],
        context: PlanContext,
        free_first: bool,
        more_of: Sequence[str],
    ) -> list[Place]:
        def rank(sight: Place) -> tuple[bool, bool, bool, bool, int, float]:
            km = straight_km(middle, sight)
            is_far = km > NEAR_KM
            # Among far sights only the distance counts, because they are there to fill the list.
            score = 0 if is_far else -self._score(sight, context)
            costs_money = free_first and not self._estimator.is_free(sight, context)
            is_other = not self._is_wanted(sight, more_of)
            return sight.id not in current, is_far, is_other, costs_money, score, km

        return sorted(sights, key=rank)[: MAX_SIGHTS[context.request.pace]]

    def _pick_restaurants(
        self,
        restaurants: list[Place],
        middle: Place,
        current: set[str],
        used: set[str],
        context: PlanContext,
        more_of: Sequence[str],
    ) -> list[Place]:
        diets = context.request.diet or set()

        def rank(place: Place) -> tuple[bool, bool, int, bool, bool, float]:
            km = straight_km(middle, place)
            offered = sum(place.diet_options.get(diet) is True for diet in diets)
            is_other = not self._is_wanted(place, more_of)
            is_far = km > NEAR_KM
            # The diet first: eating at the same place twice is better than not being able to eat.
            return place.id not in current, is_far, -offered, is_other, place.id in used, km

        return sorted(restaurants, key=rank)[:MAX_RESTAURANTS]

    def _is_wanted(self, place: Place, more_of: Sequence[str]) -> bool:
        return any(is_kind(place, kind) for kind in more_of)

    def _score(self, sight: Place, context: PlanContext) -> int:
        """Return 1 to 4. An interest of the user counts more than a well-known sight."""
        matches = any(is_kind(sight, interest) for interest in context.request.interests)
        return 1 + 2 * matches + bool(sight.wikidata_id)
