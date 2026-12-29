"""The whole graph with our real classes, a fake model and in-memory travel data."""

import asyncio
import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent.state import TripState
from app.enums.diet import Diet
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.daily_weather import DailyWeather
from app.models.trip_failure import TripFailure
from tests.helpers.agent_data import make_state
from tests.helpers.plan_data import GOA
from tests.helpers.trip_data import (
    BROKEN,
    CONFIRM,
    JAIPUR,
    SKIP,
    TripWorld,
    call_types,
    day,
    planned,
    stop_ids,
    understood,
)

CONFIG = {"configurable": {"thread_id": "trip"}}


class Trip:
    """One trip in a TripWorld."""

    def __init__(self, **world: Any) -> None:
        self._world = TripWorld(**world)
        self.places = self._world.places
        self._graph = self._world.graph.build(InMemorySaver())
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


# Questions about the details


def test_complete_request_goes_straight_to_the_confirmation() -> None:
    trip = Trip()
    state = trip.start()
    assert trip.question == Question(
        kind="place",
        text="Goa, India, 2 days from Monday 4 January 2027. Food needs: none. Is this right?",
    )
    assert (state["location"], state["request"].days) == (GOA, 2)
    assert call_types(state) == ["TripReading"]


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
    assert call_types(state) == ["TripReading", "TripReading"]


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
    assert call_types(state) == ["TripReading"]


def test_required_question_cannot_be_skipped() -> None:
    trip = Trip(understand=[understood(days=None, budget_inr=None)])
    trip.start()
    state = trip.reply(SKIP)
    assert trip.question.kind == "details"
    assert "how many days" in trip.question.text
    assert "budget" not in trip.question.text
    assert call_types(state) == ["TripReading"]


def test_failure_to_understand_ends_the_trip() -> None:
    trip = Trip(understand=[BROKEN])
    state = trip.start()
    assert trip.question is None
    assert "cannot be used" in state["failure"].message
    assert call_types(state) == ["TripReading"]  # a failed call is paid for too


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


@pytest.mark.parametrize("found", [True, False])
def test_anything_can_be_corrected_at_the_confirmation(found: bool) -> None:
    first = understood(destination="Goa" if found else "Gooa")
    second = understood(destination="Jaipur", start_date="2027-01-06", days=3)
    trip = Trip(understand=[first, second])
    trip.start("2 days in Goa")
    asked = trip.question.text

    state = trip.reply(DetailsReply(text="Jaipur, 3 days from Wednesday"))
    assert trip.question == Question(
        kind="place",
        text="Jaipur, India, 3 days from Wednesday 6 January 2027. Food needs: none. "
        "Is this right?",
    )
    assert (state["location"], state["days"]) == (JAIPUR, [])
    words = [(type(message), message.text) for message in state["conversation"]]
    assert words == [
        (HumanMessage, "2 days in Goa"),
        (AIMessage, asked),
        (HumanMessage, "Jaipur, 3 days from Wednesday"),
    ]
    assert call_types(state) == ["TripReading", "TripReading"]


def test_correction_can_lead_to_a_question_about_the_details() -> None:
    trip = Trip(understand=[understood(), understood(start_date="2027-01-03"), understood()])
    trip.start()
    state = trip.reply(DetailsReply(text="Start on the 3rd"))
    assert trip.question.kind == "details"
    assert "3 January 2027 is in the past" in trip.question.text
    assert state["location"] is None  # the old one is no longer confirmed
    trip.reply(DetailsReply(text="The 4th then"))
    assert trip.question.text.startswith("Goa, India, 2 days from Monday")


def test_correction_does_not_ask_for_the_optional_details_again() -> None:
    trip = Trip(understand=[understood(budget_inr=None), understood(budget_inr=None, days=3)])
    trip.start()
    trip.reply(SKIP)
    trip.reply(DetailsReply(text="3 days"))
    assert trip.question.text.startswith("Goa, India, 3 days")


def test_corrected_trip_can_be_planned() -> None:
    trip = Trip(understand=[understood(days=3), understood()])
    trip.start()
    trip.reply(DetailsReply(text="Only 2 days"))
    assert planned(trip.reply(CONFIRM)) == [stop_ids(1), stop_ids(2)]


def test_skipping_does_not_confirm_the_place() -> None:
    trip = Trip()
    trip.start()
    question = trip.question
    assert trip.reply(SKIP)["days"] == []
    assert trip.question == question


def test_correction_keeps_a_food_need_that_the_model_does_not_repeat() -> None:
    """The user has a nut allergy, and says at the confirmation: "we are Jain too"."""
    trip = Trip(
        understand=[understood(add_other_diet=["nut allergy"]), understood(add_other_diet=["Jain"])]
    )
    trip.start()
    state = trip.reply(DetailsReply(text="we are Jain too"))
    assert state["request"].other_diet == ["nut allergy", "Jain"]
    assert "Food needs: nut allergy, Jain." in trip.question.text


def test_no_restrictions_does_not_remove_known_needs() -> None:
    answers = [
        understood(add_diet=["vegan"], add_other_diet=["nut allergy"]),
        understood(),
        understood(remove_diet=["vegan"]),
    ]
    trip = Trip(understand=answers)
    trip.start()
    state = trip.reply(DetailsReply(text="we eat everything"))
    assert trip.question == Question(
        kind="details",
        text="We know these food needs: vegan, nut allergy. Which of them no longer applies?",
    )
    assert (state["request"].diet, state["request"].other_diet) == ({Diet.VEGAN}, ["nut allergy"])
    trip.reply(DetailsReply(text="we are not vegan"))
    assert "Food needs: nut allergy. Is this right?" in trip.question.text


# Travel data


def test_diet_is_used_to_find_places() -> None:
    trip = Trip(understand=[understood(add_diet=["vegan"])])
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
    assert trip.question is None
    assert state["failure"] == TripFailure(
        message="The place search failed.", step="get_travel_data"
    )
    assert call_types(state) == ["TripReading"]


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
    assert call_types(state) == ["TripReading", "DayDraft", "DayDraft"]
    assert (state["problems"], state["first_errors"], state["repairs"]) == ([], [], 0)


def test_no_sight_is_on_two_days() -> None:
    state = Trip(drafts=[day(1), day(1)], repairs=[day(2)]).plan()
    sights = [id_ for ids in planned(state) for id_ in ids if id_ not in ("lunch", "dinner")]
    assert len(sights) == len(set(sights))


def test_failure_halfway_keeps_the_finished_days() -> None:
    state = Trip(drafts=[day(1, errors=1), BROKEN]).plan()
    assert planned(state) == [stop_ids(1, errors=1)]
    assert "cannot be used" in state["failure"].message
    assert [problem.check for problem in state["problems"]] == ["known_places"]
    assert call_types(state) == ["TripReading", "DayDraft", "DayDraft"]  # and no repair


def test_failure_on_the_first_day_ends_without_a_check() -> None:
    state = Trip(drafts=[BROKEN]).plan()
    assert (state["days"], state["first_errors"]) == ([], None)
    assert "cannot be used" in state["failure"].message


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
    assert "cannot be used" in state["failure"].message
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
