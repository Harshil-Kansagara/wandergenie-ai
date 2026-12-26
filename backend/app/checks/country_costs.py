from dataclasses import dataclass

CAR_SEATS = 4  # passengers in one taxi


@dataclass(frozen=True)
class CountryCosts:
    """Rough prices in rupees, for local visitors. On the low side, so an error is more certain."""

    food_per_person_day: int
    # For one car. A larger group needs more cars.
    car_per_km: int
    # For one person and one visit.
    entry: int
    # Kinds of place without an entry fee. A meal is already part of the food.
    free_kinds: frozenset[str]


INDIA = CountryCosts(
    # Estimate, 2026-12-26. Travellers report $6 to $39 a day (BudgetYourTrip), so this is low.
    food_per_person_day=600,
    # Estimate, 2026-12-26, from press reports: Mumbai taxis 21.90, Goa taxis 24 after 8 km.
    car_per_km=25,
    # Estimate, 2026-12-26, for Indian visitors. Websites give 40 or 50 for Qutub Minar.
    entry=50,
    # Estimate, 2026-12-26: our own assumption.
    free_kinds=frozenset({"beach", "place_of_worship", "park", "viewpoint", "restaurant", "cafe"}),
)

# By Location.country.
COSTS = {"India": INDIA}
