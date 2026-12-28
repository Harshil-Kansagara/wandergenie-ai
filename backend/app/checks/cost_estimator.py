import math
from itertools import pairwise

from app.checks.country_costs import CAR_SEATS, CountryCosts
from app.checks.distance import road_km
from app.checks.plan_context import PlanContext
from app.models.location import Location
from app.models.place import Place
from app.models.plan import DayPlan
from app.models.trip import TripRequest


class CostEstimator:
    """Estimates what a plan costs, in rupees, without flights and hotels.

    Every method returns None if we do not know the number of travellers or the country's prices.
    """

    def __init__(self, costs: dict[str, CountryCosts]) -> None:
        """costs: by the country of the location, such as "India"."""
        self._costs = costs

    def food(self, context: PlanContext) -> int | None:
        return self.food_for(context.request, context.location, len(context.days))

    def food_for(self, request: TripRequest, location: Location, days: int) -> int | None:
        """Return the cost of food before there is a plan."""
        prices = self._prices(location)
        if prices is None or request.travellers is None:
            return None
        return prices.food_per_person_day * request.travellers * days

    def day_cost(self, day: DayPlan, context: PlanContext) -> float | None:
        """Return the entry fees and local travel of one day. Food costs the same every day."""
        prices, travellers = self._prices(context.location), context.request.travellers
        if prices is None or travellers is None:
            return None

        stops = sorted(day.stops, key=lambda stop: stop.start)
        places = [context.places[s.place_id] for s in stops if s.place_id in context.places]
        return self._entry_cost(places, prices, travellers) + self._travel_cost(
            places, prices, travellers
        )

    def total(self, context: PlanContext) -> float | None:
        food = self.food(context)
        if food is None:
            return None
        return food + sum(self.day_cost(day, context) or 0 for day in context.days)

    def is_free(self, place: Place, context: PlanContext) -> bool:
        """Say if this kind of place usually has no entry fee. False if we have no prices."""
        prices = self._prices(context.location)
        return prices is not None and place.kind in prices.free_kinds

    def _prices(self, location: Location) -> CountryCosts | None:
        return self._costs.get(location.country) if location.country else None

    def _entry_cost(self, places: list[Place], prices: CountryCosts, travellers: int) -> int:
        paid_visits = sum(place.kind not in prices.free_kinds for place in places)
        return paid_visits * prices.entry * travellers

    def _travel_cost(self, places: list[Place], prices: CountryCosts, travellers: int) -> float:
        km = sum(road_km(start, end) for start, end in pairwise(places))
        return km * prices.car_per_km * math.ceil(travellers / CAR_SEATS)
