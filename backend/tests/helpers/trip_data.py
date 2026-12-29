"""Real agent classes with a fake model and in-memory travel data, for a trip to Goa."""

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from app.agent.day_planner import DayPlanner
from app.agent.day_prompt_writer import DayPromptWriter
from app.agent.edit_reader import EditReader
from app.agent.edit_rules import EditRules
from app.agent.edit_steps import EditSteps
from app.agent.place_picker import PlacePicker
from app.agent.plan_changer import PlanChanger
from app.agent.plan_repairer import PlanRepairer
from app.agent.request_reader import RequestReader
from app.agent.state import TripState
from app.agent.trip_graph import TripGraph
from app.agent.trip_questions import TripQuestions
from app.agent.wish_rules import WishRules
from app.checks.budget_check import BudgetCheck
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.diet_check import DietCheck
from app.checks.known_places_check import KnownPlacesCheck
from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_checker import PlanChecker
from app.checks.stop_count_check import StopCountCheck
from app.checks.weather_check import WeatherCheck
from app.enums.diet import Diet
from app.llm.fake_chat_model import FakeChatModel
from app.llm.structured_model import StructuredModel
from app.models.conversation import DetailsReply, PlaceReply
from app.models.daily_weather import DailyWeather
from app.models.edit import EditRequest
from app.models.location import Location
from app.models.place import Place
from app.models.trip_reading import TripReading
from app.travel.errors import TravelDataError
from app.travel.place_source import InMemoryPlaceSource
from app.travel.weather_source import InMemoryWeatherSource
from tests.helpers.llm_data import FAKE, make_client
from tests.helpers.plan_data import GOA, START, make_place, make_weather

JAIPUR = GOA.model_copy(update={"name": "Jaipur", "full_name": "Jaipur, India", "place_id": "j"})
EMPTY_TOWN = GOA.model_copy(update={"name": "Empty", "full_name": "Empty, India", "place_id": "e"})
# Three museums for each day, such as "1a", three restaurants, and an outdoor sight without a fee.
PLACES = (
    [make_place(f"{day}{letter}") for day in range(1, 15) for letter in "abc"]
    + [make_place(name, kind="restaurant") for name in ("lunch", "dinner")]
    + [make_place("grill", kind="restaurant", diet_options={Diet.VEGAN: False})]
    + [make_place("beach", kind="beach", indoor=False)]
)
# Found only by a search with this diet.
VEGAN_PLACE = make_place("green", kind="restaurant", diet_options={Diet.VEGAN: True})
DRY, WET = 1, 40  # mm of rain
NOW = datetime(2027, 1, 3, 12, tzinfo=UTC)
BROKEN = "not JSON"  # the model fails after two answers like this
CONFIRM = PlaceReply(new_destination=None)
SKIP = DetailsReply(text=None)


def understood(**changes: Any) -> str:
    """What the model reads in the user's words. Everything is stated, unless changed to None.

    The group has no food needs, unless they are added or removed.
    """
    request = {
        "destination": "Goa",
        "start_date": START.isoformat(),
        "days": 2,
        "travellers": 2,
        "budget_inr": 90_000,
        "no_restrictions": not any("diet" in name for name in changes),
    }
    return json.dumps(dict.fromkeys(TripReading.model_fields) | request | changes)


def edit(kind: str, **changes: Any) -> str:
    """What the model reads in the words about a change."""
    return json.dumps(dict.fromkeys(EditRequest.model_fields) | {"kind": kind} | changes)


def stop_ids(day: int, errors: int = 0) -> list[str]:
    """Return five stops. Each error is an invented place instead of a sight."""
    sights = [f"{day}{letter}" for letter in "abc"]
    invented = [f"invented {id_}" for id_ in sights[:errors]]
    return [*invented, *sights[errors:], "lunch", "dinner"]


def day(number: int, errors: int = 0) -> str:
    return day_with(*stop_ids(number, errors))


def day_with(*place_ids: str) -> str:
    """One stop an hour, from 09:00."""
    stops = [
        {"place_id": id_, "start": f"{hour:02}:00", "end": f"{hour:02}:30", "reason": "Quiet"}
        for hour, id_ in enumerate(place_ids, start=9)
    ]
    return json.dumps({"stops": stops})


class PlacesForTest(InMemoryPlaceSource):
    """Counts the location searches, and can fail."""

    def __init__(self, fail: bool) -> None:
        locations = {"goa": GOA, "jaipur": JAIPUR, "empty": EMPTY_TOWN}
        super().__init__(locations, {"goa": PLACES, "j": PLACES})
        self.fail = fail
        self.searched: list[str] = []
        self.diets: list[set[Diet] | None] = []

    async def find_location(self, destination: str) -> Location:
        self.searched.append(destination)
        return await super().find_location(destination)

    async def find_places(self, location: Location, diet: set[Diet] | None = None) -> list[Place]:
        self.diets.append(diet)
        if self.fail:
            raise TravelDataError("The place search failed.")
        places = await super().find_places(location, diet)
        return [*places, VEGAN_PLACE] if Diet.VEGAN in (diet or ()) else places


class WeatherForTest(InMemoryWeatherSource):
    """Counts the requests, and can fail."""

    def __init__(self, forecast: list[DailyWeather], fail: bool) -> None:
        super().__init__(forecast)
        self.fail = fail
        self.requests = 0

    async def get_forecast(
        self, location: Location, start_date: date, days: int
    ) -> dict[date, DailyWeather | None]:
        self.requests += 1
        if self.fail:
            raise TravelDataError("The weather service failed.")
        return await super().get_forecast(location, start_date, days)


class TripWorld:
    """Everything around the graph. The answers are what the model gives for each type, in order."""

    def __init__(
        self,
        understand: list[str | Exception] | None = None,
        drafts: list[str | Exception] | None = None,
        repairs: list[str | Exception] | None = None,
        edits: list[str | Exception] | None = None,
        new_days: list[str | Exception] | None = None,
        places_fail: bool = False,
        weather_fails: bool = False,
        rain: Sequence[int] = (DRY, DRY),
    ) -> None:
        """rain: in mm for each day, from START."""
        self.model = FakeChatModel(
            answers={
                "TripReading": understand or [understood()],
                "DayDraft": drafts or [day(1), day(2)],
                "DayRepair": repairs or [BROKEN],
                "EditRequest": edits or [BROKEN],
                "DayEdit": new_days or [BROKEN],
            }
        )
        self.places = PlacesForTest(places_fail)
        forecast = [weather for weather in make_weather(*rain).values() if weather]
        self.weather = WeatherForTest(forecast, weather_fails)
        model = StructuredModel(make_client(self.model), FAKE)
        estimator = CostEstimator(COSTS)
        planner = DayPlanner(
            model, PlacePicker(OpeningHoursReader(), estimator), DayPromptWriter(estimator)
        )
        checker = PlanChecker(
            [
                KnownPlacesCheck(),
                StopCountCheck(),
                DietCheck(),
                WeatherCheck(),
                BudgetCheck(estimator),
            ]
        )
        repairer = PlanRepairer(planner, checker, estimator)
        self.graph = TripGraph(
            reader=RequestReader(model, today=lambda: START),
            questions=TripQuestions(today=lambda: START, estimator=estimator),
            place_source=self.places,
            weather_source=self.weather,
            planner=planner,
            checker=checker,
            repairer=repairer,
            edit_steps=EditSteps(
                reader=EditReader(model, lambda: START),
                rules=EditRules(lambda: START),
                changer=PlanChanger(self.places, self.weather),
                planner=planner,
                wish_rules=WishRules(checker, estimator),
                checker=checker,
                repairer=repairer,
                now=lambda: NOW,
            ),
            now=lambda: NOW,
        )


def planned(state: TripState) -> list[list[str]]:
    return [[stop.place_id for stop in day.stops] for day in state["days"]]


def call_types(state: TripState) -> list[str]:
    return [call.answer_type for call in state["calls"]]
