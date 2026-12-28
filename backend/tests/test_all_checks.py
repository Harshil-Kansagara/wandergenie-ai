from app.checks.budget_check import BudgetCheck
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import CountryCosts
from app.checks.diet_check import DietCheck
from app.checks.known_places_check import KnownPlacesCheck
from app.checks.opening_hours_check import OpeningHoursCheck
from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_checker import PlanChecker
from app.checks.stop_count_check import StopCountCheck
from app.checks.travel_time_check import TravelTimeCheck
from app.checks.weather_check import WeatherCheck
from app.enums.diet import Diet
from app.models.plan import Problem
from tests.helpers.plan_data import make_context, make_place, make_stop, make_weather

PRICES = CountryCosts(
    food_per_person_day=100, car_per_km=10, entry=50, free_kinds=frozenset({"beach", "restaurant"})
)


def test_all_checks_together_on_a_bad_plan() -> None:
    museum = make_place(
        "museum", name="Goa State Museum", indoor=True, opening_hours="Tu-Su 09:30-17:30"
    )
    restaurant = make_place(
        "restaurant",
        name="Spice Garden",
        kind="restaurant",
        indoor=True,
        opening_hours="24/7",
        diet_options={Diet.VEGETARIAN: False},
    )
    beach = make_place("beach", name="Baga Beach", kind="beach", indoor=False)
    fort = make_place("fort", name="Aguada Fort", kind="fort")
    context = make_context(
        [  # a dry Monday
            make_stop("museum", "10:00", "11:00"),
            make_stop("restaurant", "12:00", "13:00"),
            make_stop("node/99", "14:00", "15:00"),
        ],
        [  # a wet Tuesday
            make_stop("beach", "10:00", "12:00"),
            make_stop("fort", "11:00", "13:00"),
        ],
        places=[museum, restaurant, beach, fort],
        weather=make_weather(0, 40),
        diet={Diet.VEGETARIAN},
        travellers=2,
        budget_inr=450,  # food costs 400, and the museum and the fort 200
    )
    checker = PlanChecker(
        [
            KnownPlacesCheck(),
            StopCountCheck(),
            DietCheck(),
            TravelTimeCheck(),
            WeatherCheck(),
            BudgetCheck(CostEstimator({"India": PRICES})),
            OpeningHoursCheck(OpeningHoursReader()),
        ]
    )

    assert checker.check(context) == [
        Problem(
            day=1,
            check="known_places",
            message="node/99 is not in the list of places. Choose a place from the list instead.",
            severity="error",
            place_ids=["node/99"],
        ),
        Problem(
            day=1,
            check="stop_count",
            message="This day has only 3 stops, because there are too few suitable places.",
            severity="warning",
        ),
        Problem(
            day=1,
            check="stop_count",
            message="Places to eat on this day: 0, because there are too few suitable restaurants.",
            severity="warning",
        ),
        Problem(
            day=2,
            check="stop_count",
            message="This day has only 2 stops, because there are too few suitable places.",
            severity="warning",
        ),
        Problem(
            day=2,
            check="stop_count",
            message="Places to eat on this day: 0, because there are too few suitable restaurants.",
            severity="warning",
        ),
        Problem(
            day=1,
            check="diet",
            message=(
                "Spice Garden does not offer vegetarian food. Choose another restaurant or cafe."
            ),
            severity="error",
            place_ids=["restaurant"],
        ),
        Problem(
            day=2,
            check="travel_time",
            message=(
                "The visits to Baga Beach and Aguada Fort overlap. Start the second visit later."
            ),
            severity="error",
            place_ids=["beach", "fort"],
        ),
        Problem(
            day=2,
            check="weather",
            message=(
                "Baga Beach is outdoors, and heavy rain is forecast. "
                "Move it to a drier day or choose an indoor place."
            ),
            severity="error",
            place_ids=["beach"],
        ),
        Problem(
            day=2,
            check="weather",
            message=(
                "Heavy rain is forecast, and we do not know if Aguada Fort is indoors. "
                "Check before you go."
            ),
            severity="warning",
            place_ids=["fort"],
        ),
        Problem(
            day=None,
            check="budget",
            message=(
                "Food, entry fees and local travel cost about ₹600 (estimated, using Indian "
                "prices, not flights or hotels), and the budget is ₹450. "
                "Choose free sights or places that are closer together."
            ),
            severity="error",
        ),
        Problem(
            day=1,
            check="opening_hours",
            message=(
                "Goa State Museum is closed for some or all of the visit from 10:00 to 11:00. "
                "Its opening hours are Tu-Su 09:30-17:30. Choose another time, day or place."
            ),
            severity="error",
            place_ids=["museum"],
        ),
        Problem(
            day=2,
            check="opening_hours",
            message="Check opening hours for 2 places",
            severity="warning",
            place_ids=["beach", "fort"],
        ),
    ]
