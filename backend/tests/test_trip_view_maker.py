from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from app.agent.state import TripState
from app.agent.trip_agent import SavedTrip, TripStep
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.enums.diet import Diet
from app.models.conversation import Question
from app.models.edit import Edit
from app.models.plan import DayPlan, Problem
from app.models.plan_version import PlanVersion
from app.models.trip import TripRequest
from app.models.trip_view import StepView, TripView
from app.services.trip_view_maker import TripViewMaker
from tests.helpers.agent_data import make_failure, make_problem, make_state
from tests.helpers.plan_data import GOA, START, make_place, make_stop, make_weather
from tests.helpers.saved_trips import make_full_state
from tests.helpers.trip_data import CONFIRM, NOW, TripWorld, day, day_with, edit
from tests.helpers.trip_runs import change, finish, make_agent, read, reply, start

DAY = DayPlan(date=START, stops=[make_stop("fort")])
FORT = make_place("fort", kind="fort")


@pytest.fixture
def maker() -> TripViewMaker:
    return TripViewMaker(CostEstimator(COSTS))


def make_saved(question: Question | None = None, **changes: Any) -> SavedTrip:
    state = make_state(**changes)
    return SavedTrip(
        trip_id="trip",
        state=state,
        question=question,
        question_id="q1" if question else None,
        is_unfinished=question is None and state["failure"] is not None,
        new_fields={},
    )


def show(maker: TripViewMaker, question: Question | None = None, **changes: Any) -> TripView:
    return maker.make_trip(make_saved(question, **changes), is_running=False)


def make_version(state: TripState) -> PlanVersion:
    return PlanVersion(**{name: state[name] for name in PlanVersion.model_fields})


# The whole trip


def test_finished_trip_has_everything_the_page_needs(maker: TripViewMaker) -> None:
    agent = make_agent(TripWorld())
    view = maker.make_trip(read(agent, finish(agent)), is_running=False)
    assert (view.title, view.status, view.is_running) == ("2 days in Goa", "finished", False)
    assert (view.question, view.stopped, view.can_undo) == (None, None, False)
    assert (view.details.destination, view.details.days) == ("Goa, India", 2)
    assert [day.number for day in view.days] == [1, 2]
    assert view.days[0].date == START
    assert view.days[0].weather.rain_mm == 1
    assert any("Geoapify" in text and "OpenStreetMap" in text for text in view.credits)
    assert any("Open-Meteo" in text for text in view.credits)


def test_stop_has_its_name_position_and_times(maker: TripViewMaker) -> None:
    [stop] = show(maker, days=[DAY], places={"fort": FORT}).days[0].stops
    assert (stop.place_id, stop.name, stop.kind) == ("fort", "Place fort", "fort")
    assert (stop.latitude, stop.longitude) == (FORT.latitude, FORT.longitude)
    assert (len(stop.start), stop.start[2]) == (5, ":")  # 09:00, without seconds


def test_invented_place_has_no_position(maker: TripViewMaker) -> None:
    [stop] = show(maker, days=[DAY]).days[0].stops
    assert (stop.name, stop.latitude, stop.longitude) == ("Unknown place", None, None)


def test_places_that_are_not_in_the_plan_are_not_sent(maker: TripViewMaker) -> None:
    problem = Problem(
        day=1, check="x", message="Closed.", severity="warning", place_ids=["fort", "secret-place"]
    )
    places = {"fort": FORT, "secret-place": make_place("secret-place")}
    view = show(maker, days=[DAY], places=places, problems=[problem])
    assert view.problems[0].place_ids == ["fort"]
    assert (view.problems[0].day, view.problems[0].text) == (1, "Closed.")
    assert "secret-place" not in view.model_dump_json()


def test_nothing_internal_is_sent(maker: TripViewMaker) -> None:
    """A new field in the state must not reach the browser by accident."""
    state = make_full_state()
    saved = make_saved(**state)
    text = maker.make_trip(saved, is_running=False).model_dump_json()
    for call in state["calls"]:
        assert call.answer_type not in text
        assert call.model not in text
    for message in state["conversation"]:
        assert message.text not in text
    assert state["edit"].words not in text
    assert set(TripView.model_fields) == {
        *("trip_id", "title", "status", "is_running", "question", "details", "food_needs"),
        *("days", "problems", "notes", "cost", "stopped", "can_undo", "credits"),
    }


@pytest.mark.parametrize(
    ("request_", "expected"),
    [
        (TripRequest(), None),
        (TripRequest(diet=set()), []),
        (TripRequest(diet={Diet.VEGAN}, other_diet=["nut allergy"]), ["vegan", "nut allergy"]),
        (TripRequest(other_diet=["Jain"]), ["Jain"]),
    ],
)
def test_unknown_food_needs_are_not_the_same_as_none(
    maker: TripViewMaker, request_: TripRequest, expected: list[str] | None
) -> None:
    assert show(maker, request=request_).food_needs == expected


def test_day_without_a_forecast(maker: TripViewMaker) -> None:
    assert show(maker, days=[DAY], forecast=[]).days[0].weather is None


def test_running_trip_says_so(maker: TripViewMaker) -> None:
    assert maker.make_trip(make_saved(), is_running=True).is_running


# Questions


@pytest.mark.parametrize(
    ("kind", "location", "answers"),
    [
        ("details", None, ["text", "skip"]),
        ("place", GOA, ["text", "confirm"]),
        ("place", None, ["text"]),  # there is no place to confirm
    ],
)
def test_question_says_which_answers_fit(
    maker: TripViewMaker, kind: Any, location: Any, answers: list[str]
) -> None:
    view = show(maker, Question(kind=kind, text="Is this right?"), location=location)
    assert view.question.model_dump() == {
        "id": "q1",
        "kind": kind,
        "text": "Is this right?",
        "answers": answers,
    }
    assert view.status == "waiting"


# Cost


@pytest.mark.parametrize(
    ("budget", "text"),
    [
        (None, "about ₹1,200 for food"),
        (1_200, "about ₹1,200 of your ₹1,200"),
        (1_000, "₹200 over your budget of ₹1,000"),
    ],
)
def test_cost(maker: TripViewMaker, budget: int | None, text: str) -> None:
    request = TripRequest(start_date=START, days=1, travellers=2, budget_inr=budget)
    empty_day = DayPlan(date=START, stops=[])
    cost = show(maker, request=request, location=GOA, days=[empty_day]).cost
    assert (cost.total_inr, cost.budget_inr) == (1_200, budget)
    assert text in cost.text


def test_unknown_cost_is_not_zero(maker: TripViewMaker) -> None:
    request = TripRequest(start_date=START, days=1)  # the group size is unknown
    assert show(maker, request=request, location=GOA, days=[DAY]).cost is None
    assert show(maker, request=request).cost is None


# Trips that stopped, and undo


def test_stopped_trip_says_why_and_when_to_continue(maker: TripViewMaker) -> None:
    later = NOW + timedelta(hours=2)
    view = show(maker, failure=make_failure("The limit is reached.", retry_at=later))
    assert view.stopped.message == "Planning stopped early: The limit is reached."
    assert view.stopped.retry_at == later
    assert view.status == "unfinished"


def test_change_that_stopped_says_that_the_plan_is_the_same(maker: TripViewMaker) -> None:
    view = show(maker, failure=make_failure("No answer."), edit=Edit(words="cheaper"))
    assert "your plan is still the same: No answer." in view.stopped.message
    assert view.can_undo  # it cancels the change


def test_trip_with_a_lost_connection_can_be_continued(maker: TripViewMaker) -> None:
    saved = replace(make_saved(), is_unfinished=True)
    stopped = maker.make_trip(saved, is_running=False).stopped
    assert stopped.message == "Planning stopped early. You can continue it."
    # While it is still running, nothing has stopped.
    assert maker.make_trip(saved, is_running=True).stopped is None


def test_undo_is_possible_after_a_change(maker: TripViewMaker) -> None:
    previous = make_version(make_state())
    assert show(maker, previous=previous).can_undo
    assert not show(maker).can_undo
    # The agent refuses undo in these two.
    assert not show(maker, Question(kind="details", text="?"), previous=previous).can_undo
    assert not show(maker, previous=previous, failure=make_failure()).can_undo


def test_notes_of_the_last_change_are_shown(maker: TripViewMaker) -> None:
    assert show(maker, edit_notes=["We kept day 2."]).notes == ["We kept day 2."]


# Steps


def make_steps(maker: TripViewMaker, steps: list[TripStep]) -> list[StepView]:
    return [view for step in steps if (view := maker.make_step(step))]


def test_steps_of_a_new_trip(maker: TripViewMaker) -> None:
    agent = make_agent(TripWorld(drafts=[day(1), day(2, errors=1)], repairs=[day(2)]))
    first = start(agent)
    steps = make_steps(maker, [*first, *reply(agent, first[0].trip_id, CONFIRM)])
    assert [step.name for step in steps] == [
        *("request_read", "place_found", "travel_data_found", "day_planned", "day_planned"),
        *("plan_checked", "plan_repaired", "plan_checked"),
    ]
    assert [step.day for step in steps if step.name == "day_planned"] == [1, 2]
    assert steps[1].text == "Found Goa, India"
    checked, clean = steps[5], steps[7]
    assert (checked.text, clean.text) == (
        "Checked the plan: 1 error",
        "Checked the plan: no errors",
    )
    assert [(problem.severity, problem.day) for problem in checked.problems] == [("error", 2)]
    assert clean.problems == []


def test_steps_of_a_change(maker: TripViewMaker) -> None:
    free_day = day_with("beach", "2a", "2b", "lunch", "dinner")
    cheaper = edit("days", days=[2], cheaper=True)
    agent = make_agent(TripWorld(edits=[cheaper], new_days=[free_day]))
    steps = make_steps(maker, change(agent, finish(agent)))
    assert [step.name for step in steps] == [
        *("change_read", "day_planned", "plan_checked", "plan_changed")
    ]


@pytest.mark.parametrize("node", ["confirm", "understand"])
def test_step_that_says_nothing_new_is_left_out(maker: TripViewMaker, node: str) -> None:
    changes = {} if node == "confirm" else {"failure": make_failure()}
    assert maker.make_step(TripStep(trip_id="trip", node=node, changes=changes)) is None


def test_warnings_are_shown_with_the_plan_and_not_with_the_step(maker: TripViewMaker) -> None:
    step = TripStep(trip_id="trip", node="check", changes={"problems": [make_problem("warning")]})
    assert maker.make_step(step).problems == []


def test_weather_of_the_right_day(maker: TripViewMaker) -> None:
    days = [DAY, DayPlan(date=START + timedelta(days=1), stops=[])]
    view = show(maker, days=days, forecast=list(make_weather(3, 40).values()))
    assert [day.weather.rain_mm for day in view.days] == [3, 40]
