import math
from itertools import pairwise
from typing import Literal

from app.checks.country_costs import CAR_SEATS, CountryCosts
from app.checks.distance import road_km
from app.checks.plan_check import PlanCheck
from app.checks.plan_context import PlanContext
from app.models.place import Place
from app.models.plan import DayPlan, Problem

ERROR_FACTOR = 1.2  # more than 20% over the budget is an error


class BudgetCheck(PlanCheck):
    """Compares the budget with a rough cost of food, entry fees and local travel."""

    name = "budget"

    def __init__(self, costs: dict[str, CountryCosts]) -> None:
        """costs: by the country of the location, such as "India"."""
        self._costs = costs

    def find_problems(self, context: PlanContext) -> list[Problem]:
        """Return an error if the trip costs far too much, or a warning if a little or unknown."""
        budget = context.request.budget_inr
        travellers = context.request.travellers
        if budget is None or travellers is None:
            return self._problem(
                "warning",
                "The budget was not checked. Tell us your budget and the number of travellers.",
            )

        country = context.location.country
        prices = self._costs.get(country) if country else None
        if prices is None:
            return self._problem(
                "warning",
                "The budget was not checked, because we have no prices for "
                f"{country or 'this destination'}.",
            )

        # The agent cannot make food cheaper, so this is not an error.
        food = prices.food_per_person_day * travellers * len(context.days)
        if food > budget * ERROR_FACTOR:
            return self._problem(
                "warning",
                f"The budget is too small. Food alone costs about ₹{food:,} (estimated, using "
                f"Indian prices, not flights or hotels), and the budget is ₹{budget:,}. "
                "Raise the budget or plan fewer days.",
            )

        total = food
        for day in context.days:
            places = self._places_in_order(day, context)
            total += self._entry_cost(places, prices, travellers)
            total += self._travel_cost(places, prices, travellers)
        if total <= budget:
            return []

        return self._problem(
            "error" if total > budget * ERROR_FACTOR else "warning",
            f"Food, entry fees and local travel cost about ₹{math.ceil(total):,} (estimated, using "
            f"Indian prices, not flights or hotels), and the budget is ₹{budget:,}. "
            "Choose free sights or places that are closer together.",
        )

    def _problem(self, severity: Literal["error", "warning"], message: str) -> list[Problem]:
        return [Problem(day=None, check=self.name, message=message, severity=severity)]

    def _places_in_order(self, day: DayPlan, context: PlanContext) -> list[Place]:
        """Return the known places of one day, in order of start time."""
        stops = sorted(day.stops, key=lambda stop: stop.start)
        return [context.places[s.place_id] for s in stops if s.place_id in context.places]

    def _entry_cost(self, places: list[Place], prices: CountryCosts, travellers: int) -> int:
        paid_visits = sum(place.kind not in prices.free_kinds for place in places)
        return paid_visits * prices.entry * travellers

    def _travel_cost(self, places: list[Place], prices: CountryCosts, travellers: int) -> float:
        km = sum(road_km(start, end) for start, end in pairwise(places))
        return km * prices.car_per_km * math.ceil(travellers / CAR_SEATS)
