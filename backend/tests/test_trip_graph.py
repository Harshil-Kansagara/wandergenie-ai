"""The whole graph with our real classes, a fake model and in-memory travel data."""

import asyncio
import json
from datetime import date
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent.day_planner import DayPlanner
from app.agent.day_prompt_writer import DayPromptWriter
from app.agent.place_picker import PlacePicker
from app.agent.plan_repairer import PlanRepairer
from app.agent.request_reader import RequestReader
from app.agent.state import TripState
from app.agent.trip_graph import TripGraph
from app.agent.trip_questions import TripQuestions
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.known_places_check import KnownPlacesCheck
from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_checker import PlanChecker
from app.checks.stop_count_check import StopCountCheck
from app.checks.weather_check import WeatherCheck
from app.enums.diet import Diet
from app.llm.fake_chat_model import FakeChatModel
from app.llm.structured_model import StructuredModel
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.daily_weather import DailyWeather
from app.models.location import Location
from app.models.place import Place
from app.models.trip import TripRequest
from app.travel.errors import TravelDataError
from app.travel.place_source import InMemoryPlaceSource
from app.travel.weather_source import InMemoryWeatherSource
from tests.agent_data import make_state
from tests.llm_data import FAKE, make_client
from tests.plan_data import GOA, START, make_place, make_weather

CONFIG = {"configurable": {"thread_id": "trip"}}
JAIPUR = GOA.model_copy(update={"name": "Jaipur", "full_name": "Jaipur, India", "place_id": "j"})
EMPTY_TOWN = GOA.model_copy(update={"name": "Empty", "full_name": "Empty, India", "place_id": "e"})
# Three sights for each day, such as "1a", and two restaurants.
PLACES = [make_place(f"{day}{letter}") for day in range(1, 15) for letter in "abc"] + [
    make_place(name, kind="restaurant") for name in ("lunch", "dinner")
]
BROKEN = "not JSON"  # the model fails after two answers like this
CONFIRM = PlaceReply(new_destination=None)
SKIP = DetailsReply(text=None)


def understood(**changes: Any) -> str:
    """What the model reads in the user's words. Everything is stated, unless changed to None."""
    request = {
        "destination": "Goa",
        "start_date": START.isoformat(),
        "days": 2,
        "travellers": 2,
        "budget_inr": 90_000,
        "diet": [],
    }
    return json.dumps(dict.fromkeys(TripRequest.model_fields) | request | changes)


def stop_ids(day: int, errors: int = 0) -> list[str]:
    """Return five stops. Each error is an invented place instead of a sight."""
    sights = [f"{day}{letter}" for letter in "abc"]
    invented = [f"invented {id_}" for id_ in sights[:errors]]
    return [*invented, *sights[errors:], "lunch", "dinner"]


def day(number: int, errors: int = 0) -> str:
    stops = [
        {"place_id": id_, "start": f"{hour:02}:00", "end": f"{hour:02}:30", "reason": "Quiet"}
        for hour, id_ in enumerate(stop_ids(number, errors), start=9)
    ]
    return json.dumps({"stops": stops})


class PlacesForTest(InMemoryPlaceSource):
    """Counts the location searches, and can fail."""

    def __init__(self, fail: bool) -> None:
        locations = {"goa": GOA, "jaipur": JAIPUR, "empty": EMPTY_TOWN}
        super().__init__(locations, {"goa": PLACES, "j": PLACES})
        self._fail = fail
        self.searched: list[str] = []
        self.diets: list[set[Diet] | None] = []

    async def find_location(self, destination: str) -> Location:
        self.searched.append(destination)
        return await super().find_location(destination)

    async def find_places(self, location: Location, diet: set[Diet] | None = None) -> list[Place]:
        self.diets.append(diet)
        if self._fail:
            raise TravelDataError("The place search failed.")
        return await super().find_places(location, diet)


class BrokenWeather(InMemoryWeatherSource):
    async def get_forecast(self, *_: Any) -> dict[date, DailyWeather | None]:
        raise TravelDataError("The weather service failed.")


class Trip:
    """One trip. The answers are what the model gives for each type, in order."""

    def __init__(
        self,
        understand: list[str] | None = None,
        drafts: list[str] | None = None,
        repairs: list[str] | None = None,
        places_fail: bool = False,
        weather_fails: bool = False,
    ) -> None:
        self.model = FakeChatModel(
            answers={
                "TripRequest": understand or [understood()],
                "DayDraft": drafts or [day(1), day(2)],
                "DayRepair": repairs or [BROKEN],
            }
        )
        self.places = PlacesForTest(places_fail)
        forecast = [weather for weather in make_weather(1, 1).values() if weather]
        weather = BrokenWeather([]) if weather_fails else InMemoryWeatherSource(forecast)
        model = StructuredModel(make_client(self.model), FAKE)
        estimator = CostEstimator(COSTS)
        planner = DayPlanner(
            model, PlacePicker(OpeningHoursReader(), estimator), DayPromptWriter(estimator)
        )
        checker = PlanChecker([KnownPlacesCheck(), StopCountCheck(), WeatherCheck()])
        self._graph = TripGraph(
            reader=RequestReader(model, today=lambda: START),
            questions=TripQuestions(today=lambda: START),
            place_source=self.places,
            weather_source=weather,
            planner=planner,
            checker=checker,
            repairer=PlanRepairer(planner, checker, estimator),
        ).build(InMemorySaver())
        self.question: Question | None = None

    def start(self, words: str = "2 days in Goa") -> TripState:
        return self._run(make_state(conversation=[HumanMessage(words)]))

    def reply(self, reply: DetailsReply | PlaceReply) -> TripState:
        return self._run(Command(resume=reply))

    def plan(self) -> TripState:
        self.start()
        return self.reply(CONFIRM)

    def _run(self, value: TripState | Command) -> TripState:
        """Run until the next question or the end."""
        result = asyncio.run(self._graph.ainvoke(value, CONFIG, version="v2"))
        self.question = result.interrupts[0].value if result.interrupts else None
        return result.value


def planned(state: TripState) -> list[list[str]]:
    return [[stop.place_id for stop in day.stops] for day in state["days"]]


def call_types(state: TripState) -> list[str]:
    return [call.answer_type for call in state["calls"]]


# Questions about the details


def test_complete_request_goes_straight_to_the_confirmation() -> None:
    trip = Trip()
    state = trip.start()
    assert trip.question == Question(
        kind="place", text="Goa, India, 2 days from Monday 4 January 2027. Is this right?"
    )
    assert (state["location"], state["request"].days) == (GOA, 2)
    assert call_types(state) == ["TripRequest"]


def test_missing_details_are_asked_for() -> None:
    trip = Trip(understand=[understood(days=None), understood(days=2)])
    trip.start("Goa")
    assert trip.question.kind == "details"
    assert "how many days" in trip.question.text
    assert trip.places.searched == []

    asked = trip.question.text
    state = trip.reply(DetailsReply(text="2 days"))
    assert trip.question.kind == "place"
    words = [(type(message), message.text) for message in state["conversation"]]
    assert words == [(HumanMessage, "Goa"), (AIMessage, asked), (HumanMessage, "2 days")]
    assert call_types(state) == ["TripRequest", "TripRequest"]


def test_optional_details_are_asked_for_only_once() -> None:
    trip = Trip(understand=[understood(budget_inr=None)])
    trip.start()
    assert "budget" in trip.question.text
    trip.reply(DetailsReply(text="I do not know"))
    assert trip.question.kind == "place"


def test_optional_question_can_be_skipped_without_a_model_call() -> None:
    trip = Trip(understand=[understood(budget_inr=None)])
    trip.start()
    state = trip.reply(SKIP)
    assert trip.question.kind == "place"
    assert call_types(state) == ["TripRequest"]


def test_required_question_cannot_be_skipped() -> None:
    trip = Trip(understand=[understood(days=None, budget_inr=None)])
    trip.start()
    state = trip.reply(SKIP)
    assert trip.question.kind == "details"
    assert "how many days" in trip.question.text
    assert "budget" not in trip.question.text
    assert call_types(state) == ["TripRequest"]


def test_failure_to_understand_ends_the_trip() -> None:
    trip = Trip(understand=[BROKEN])
    state = trip.start()
    assert trip.question is None
    assert "cannot be used" in state["failure"]
    assert call_types(state) == ["TripRequest"]  # a failed call is paid for too


# The confirmation


def test_planning_waits_for_the_confirmation() -> None:
    trip = Trip()
    assert trip.start()["days"] == []
    assert trip.places.diets == []
    assert planned(trip.reply(CONFIRM)) == [stop_ids(1), stop_ids(2)]
    assert trip.question is None
    # Once, because LangGraph runs a paused node again from its start.
    assert trip.places.searched == ["Goa"]


def test_another_place_is_confirmed_too() -> None:
    trip = Trip()
    trip.start()
    state = trip.reply(PlaceReply(new_destination="Jaipur"))
    assert trip.question.text.startswith("Jaipur, India, 2 days")
    assert (state["request"].destination, state["location"]) == ("Jaipur", JAIPUR)
    assert state["days"] == []


def test_unknown_place_can_be_corrected() -> None:
    trip = Trip(understand=[understood(destination="Gooa")])
    state = trip.start()
    assert trip.question == Question(
        kind="place", text="This destination was not found. Check the spelling."
    )
    assert (state["location"], state["failure"]) == (None, None)
    trip.reply(PlaceReply(new_destination="Goa"))
    assert trip.question.text.startswith("Goa, India")


def test_unknown_place_cannot_be_confirmed() -> None:
    trip = Trip(understand=[understood(destination="Gooa")])
    trip.start()
    question = trip.question
    assert trip.reply(CONFIRM)["days"] == []
    assert trip.question == question


def test_unknown_new_place_does_not_leave_the_old_location() -> None:
    trip = Trip()
    trip.start()
    assert trip.reply(PlaceReply(new_destination="Gooa"))["location"] is None


def test_only_words_of_the_user_are_added_to_the_conversation() -> None:
    trip = Trip(understand=[understood(budget_inr=None)])
    trip.start("2 days in Goa")
    trip.reply(SKIP)
    asked = trip.question.text
    trip.reply(PlaceReply(new_destination="Jaipur"))
    state = trip.reply(CONFIRM)
    texts = [message.text for message in state["conversation"]]
    assert texts == ["2 days in Goa", asked, "Jaipur"]


# Travel data


def test_diet_is_used_to_find_places() -> None:
    trip = Trip(understand=[understood(diet=["vegan"])])
    trip.plan()
    assert trip.places.diets == [{Diet.VEGAN}]


def test_location_without_places_asks_for_another_one() -> None:
    trip = Trip(understand=[understood(destination="Empty")])
    state = trip.plan()
    assert trip.question.kind == "place"
    assert "Empty, India. Please" in trip.question.text
    assert (state["location"], state["failure"], state["days"]) == (None, None, [])

    trip.reply(PlaceReply(new_destination="Goa"))
    assert planned(trip.reply(CONFIRM)) == [stop_ids(1), stop_ids(2)]


def test_failed_place_search_ends_the_trip() -> None:
    trip = Trip(places_fail=True)
    state = trip.plan()
    assert (trip.question, state["failure"]) == (None, "The place search failed.")
    assert call_types(state) == ["TripRequest"]


def test_missing_weather_does_not_stop_the_plan() -> None:
    state = Trip(weather_fails=True).plan()
    assert planned(state) == [stop_ids(1), stop_ids(2)]
    assert (state["forecast"], state["failure"]) == ([], None)
    assert "weather" in [problem.check for problem in state["problems"]]


def test_forecast_has_no_gaps() -> None:
    drafts = [day(1), day(2), day(3)]
    state = Trip(understand=[understood(days=3)], drafts=drafts).plan()  # weather for two days
    assert [type(weather) for weather in state["forecast"]] == [DailyWeather, DailyWeather]


# Drafting


def test_good_plan_needs_no_repair() -> None:
    state = Trip().plan()
    assert [day.date.day for day in state["days"]] == [4, 5]
    assert call_types(state) == ["TripRequest", "DayDraft", "DayDraft"]
    assert (state["problems"], state["first_errors"], state["repairs"]) == ([], [], 0)


def test_no_sight_is_on_two_days() -> None:
    state = Trip(drafts=[day(1), day(1)], repairs=[day(2)]).plan()
    sights = [id_ for ids in planned(state) for id_ in ids if id_ not in ("lunch", "dinner")]
    assert len(sights) == len(set(sights))


def test_failure_halfway_keeps_the_finished_days() -> None:
    state = Trip(drafts=[day(1, errors=1), BROKEN]).plan()
    assert planned(state) == [stop_ids(1, errors=1)]
    assert "cannot be used" in state["failure"]
    assert [problem.check for problem in state["problems"]] == ["known_places"]
    assert call_types(state) == ["TripRequest", "DayDraft", "DayDraft"]  # and no repair


def test_failure_on_the_first_day_ends_without_a_check() -> None:
    state = Trip(drafts=[BROKEN]).plan()
    assert (state["days"], state["first_errors"]) == ([], None)
    assert "cannot be used" in state["failure"]


# Repairs


def test_bad_day_is_repaired_and_the_other_day_stays() -> None:
    trip = Trip(drafts=[day(1), day(2, errors=1)], repairs=[day(2)])
    state = trip.plan()
    assert planned(state) == [stop_ids(1), stop_ids(2)]
    assert call_types(state).count("DayRepair") == 1
    assert (state["problems"], state["repairs"], state["last_repair_helped"]) == ([], 1, True)
    assert [(p.day, p.severity) for p in state["first_errors"]] == [(2, "error")]


def test_first_errors_have_no_warnings() -> None:
    state = Trip(drafts=[day(1, errors=1), day(2)], repairs=[day(1)], weather_fails=True).plan()
    assert [problem.check for problem in state["first_errors"]] == ["known_places"]


def test_repairs_stop_after_three_rounds() -> None:
    worst = json.loads(day(2, errors=3))
    worst["stops"][3]["place_id"] = "invented lunch"
    repairs = [day(2, errors=3), day(2, errors=2), day(2, errors=1), day(2)]
    state = Trip(drafts=[day(1), json.dumps(worst)], repairs=repairs).plan()
    assert (state["repairs"], state["last_repair_helped"]) == (3, True)
    assert planned(state)[1] == stop_ids(2, errors=1)
    assert [problem.severity for problem in state["problems"]] == ["error"]


def test_worse_repair_is_not_kept_and_ends_the_repairs() -> None:
    state = Trip(drafts=[day(1), day(2, errors=1)], repairs=[day(2, errors=2)]).plan()
    assert planned(state)[1] == stop_ids(2, errors=1)
    assert (state["repairs"], state["last_repair_helped"]) == (1, False)
    assert call_types(state).count("DayRepair") == 1


def test_failure_while_repairing_keeps_the_plan() -> None:
    state = Trip(drafts=[day(1), day(2, errors=1)], repairs=[BROKEN]).plan()
    assert planned(state) == [stop_ids(1), stop_ids(2, errors=1)]
    assert "cannot be used" in state["failure"]
    assert call_types(state).count("DayRepair") == 1


def test_second_round_only_has_the_day_repairs_that_are_left() -> None:
    """Six bad days use six day repairs, so three are left for the second round."""
    state = Trip(
        understand=[understood(days=6)],
        drafts=[day(number, errors=3) for number in range(1, 7)],
        repairs=[day(number, errors=2) for number in range(1, 7)]
        + [day(number, errors=1) for number in range(1, 7)],
    ).plan()
    assert call_types(state).count("DayRepair") == 9
    assert planned(state)[2:4] == [stop_ids(3, errors=1), stop_ids(4, errors=2)]
    assert state["repairs"] == 2


@pytest.mark.parametrize("errors", [0, 2])
def test_longest_trip_is_planned(errors: int) -> None:
    state = Trip(
        understand=[understood(days=14)],
        drafts=[day(number, errors) for number in range(1, 15)],
        repairs=[day(number) for number in range(1, 15)],
    ).plan()
    assert len(state["days"]) == 14
    assert call_types(state).count("DayRepair") == (9 if errors else 0)
