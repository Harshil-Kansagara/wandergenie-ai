"""The script with MODEL=fake: a whole trip without a key or network."""

import asyncio
import logging
from datetime import timedelta
from typing import Any, NoReturn

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.serializer import make_serializer
from app.agent.state import TripState
from app.agent.trip_agent import TripAgent
from app.core.config import Settings
from app.enums.diet import Diet
from app.models.call_record import CallRecord
from app.models.plan import DayPlan
from app.models.trip import TripRequest
from scripts import goa_sample, plan_trip
from tests.helpers.agent_data import make_problem, make_state
from tests.helpers.plan_data import START, make_place, make_stop
from tests.helpers.trip_data import TripWorld, understood


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any, **__: Any) -> NoReturn:
        raise AssertionError("the network was used")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)


def run(settings: Settings, *typed: str) -> list[str]:
    """Type these lines, and return the questions they answered."""
    lines, asked = list(typed), []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return lines.pop(0)

    asyncio.run(plan_trip.run(settings, "A weekend in Goa", ask))
    assert lines == []
    return asked


def test_whole_trip_with_a_repair(settings: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    run(settings, "15000", "")
    output = capsys.readouterr().out
    in_order = [
        "Read your request",
        "your budget",
        "Found Goa, India",
        "Is this right?",
        "Found 10 places, and the weather for 2 days",
        "Planned day 1",
        "Planned day 2",
        "1 error\n",
        "is closed",
        "Repaired the plan",
        "no errors",
        "Day 1, Saturday",
        "21 to 32 °C, 0 mm of rain",
        "Gratitude Cafe",
        "Day 2, Sunday",
        "Please note:",
        "Estimated cost: about ₹",
        "of your ₹15,000",
        "Requests: 5",
        "Errors in the first check: 1",
        "Repair rounds: 1",
        "OpenStreetMap",
    ]
    position = 0
    for text in in_order:
        position = output.find(text, position)
        assert position >= 0, f"missing or too early: {text}"
    assert "Not solved" not in output


def test_enter_skips_the_question_and_confirms_the_place(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    prompts = run(settings, "", "")
    assert ["skip" in prompts[0], "yes" in prompts[1]] == [True, True]
    assert "Requests: 4" in capsys.readouterr().out  # skipping costs no request


def plan_world(world: TripWorld, *typed: str) -> tuple[TripState, list[str]]:
    """Plan in a small test world. Return the trip, and the questions the lines answered."""
    lines, asked = list(typed), []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return lines.pop(0)

    agent = TripAgent(world.graph, InMemorySaver(serde=make_serializer()))
    state = asyncio.run(plan_trip.plan_trip(agent, "2 days in Goa", ask))
    assert lines == []
    return state, asked


def test_other_text_corrects_the_trip(capsys: pytest.CaptureFixture[str]) -> None:
    world = TripWorld(understand=[understood(days=3), understood()])
    state, _ = plan_world(world, "only 2 days", "")
    assert [message.text for message in state["conversation"]][-1] == "only 2 days"
    assert world.places.searched == ["Goa", "Goa"]  # never "only 2 days"
    assert len(state["days"]) == 2
    assert "Goa, India, 2 days" in capsys.readouterr().out


def test_unknown_place_can_be_corrected(capsys: pytest.CaptureFixture[str]) -> None:
    world = TripWorld(understand=[understood(destination="Gooa"), understood()])
    state, prompts = plan_world(world, "I mean Goa", "")
    assert "yes" not in prompts[0]  # there is no place to confirm
    assert "was not found" in capsys.readouterr().out
    assert len(state["days"]) == 2


@pytest.mark.parametrize("typed", ["yes", "Y", " Yes ", "ok"])
def test_yes_is_not_a_correction(
    settings: Settings, capsys: pytest.CaptureFixture[str], typed: str
) -> None:
    run(settings, "", typed)
    assert "Planned day 2" in capsys.readouterr().out


def test_no_asks_what_to_change(settings: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    prompts = run(settings, "", "no", "", "yes", "Goa", "yes")
    assert prompts[2:5] == ["What should we change? "] * 3  # until something is typed
    output = capsys.readouterr().out
    assert "was not found" not in output
    assert "Planned day 2" in output


@pytest.mark.parametrize("weekday", range(7))
def test_sample_starts_on_the_next_saturday(weekday: int) -> None:
    today = START + timedelta(days=weekday)  # START is a Monday
    saturday = goa_sample.find_weekend(today)
    assert saturday.weekday() == goa_sample.SATURDAY
    assert 1 <= (saturday - today).days <= 7


# The model's reason may be wrong about a diet, so the map data is shown next to each restaurant


@pytest.mark.parametrize(
    ("kind", "options", "diet", "label"),
    [
        ("cafe", {}, {Diet.VEGETARIAN}, "(cafe, vegetarian: not stated)"),
        ("cafe", {Diet.VEGETARIAN: True}, {Diet.VEGETARIAN}, "(cafe, vegetarian: yes)"),
        ("cafe", {Diet.VEGETARIAN: False}, {Diet.VEGETARIAN}, "(cafe, vegetarian: no)"),
        (
            "cafe",
            {Diet.HALAL: True},
            {Diet.HALAL, Diet.GLUTEN_FREE},
            "(cafe, gluten free: not stated, halal: yes)",
        ),
        ("cafe", {Diet.VEGAN: True}, {Diet.HALAL}, "(cafe, halal: not stated)"),
        ("cafe", {Diet.VEGAN: True}, set(), "(cafe)"),
        ("cafe", {}, None, "(cafe)"),
        ("city_gate", {}, {Diet.VEGETARIAN}, "(city gate)"),
    ],
)
def test_diet_is_shown_next_to_each_restaurant(
    kind: str, options: dict[Diet, bool], diet: set[Diet] | None, label: str
) -> None:
    place = make_place("node/1", kind=kind, diet_options=options)
    state = make_state(
        request=TripRequest(start_date=START, days=1, diet=diet),
        location=goa_sample.GOA,
        places={place.id: place},
        days=[DayPlan(date=START, stops=[make_stop(place.id)])],
    )
    assert f"{place.name} {label}\n" in plan_trip.write_plan(state)


# What is shown when something went wrong


def test_plan_shows_the_failure_and_what_is_not_solved() -> None:
    state = make_state(
        failure="The daily limit is reached.",
        request=TripRequest(start_date=START, days=1),
        location=goa_sample.GOA,
        days=[DayPlan(date=START, stops=[make_stop("node/99")])],
        problems=[make_problem("warning", day=None), make_problem("error", day=1)],
    )
    text = plan_trip.write_plan(state)
    assert "stopped early: The daily limit is reached." in text
    assert "Unknown place" in text
    assert "Not solved:\n- Day 1: Closed." in text
    assert "Please note:\n- Closed." in text


def test_day_without_a_forecast_says_so() -> None:
    state = make_state(
        request=TripRequest(start_date=START, days=1),
        days=[DayPlan(date=START, stops=[])],
        location=goa_sample.GOA,
    )
    assert "no forecast yet" in plan_trip.write_plan(state)
    assert "Estimated cost" not in plan_trip.write_plan(state)  # the group size is unknown


def test_estimated_cost_without_a_budget() -> None:
    state = make_state(
        request=TripRequest(start_date=START, days=1, travellers=2),
        days=[DayPlan(date=START, stops=[])],
        location=goa_sample.GOA,
    )
    assert "about ₹1,200 for food" in plan_trip.write_plan(state)  # ₹600 for each person


@pytest.mark.parametrize(
    ("budget", "expected"),
    [
        (1_200, "about ₹1,200 of your ₹1,200 for food"),
        (1_000, "without flights and hotels. That is ₹200 over your budget of ₹1,000."),
    ],
)
def test_estimated_cost_says_if_it_is_over_the_budget(budget: int, expected: str) -> None:
    state = make_state(
        request=TripRequest(start_date=START, days=1, travellers=2, budget_inr=budget),
        days=[DayPlan(date=START, stops=[])],
        location=goa_sample.GOA,
    )
    text = plan_trip.write_plan(state)
    assert expected in text
    assert ("over your budget" in text) == (budget < 1_200)


def test_cost_adds_up_all_calls() -> None:
    values = {"provider": "groq", "model": "m", "answer_type": "DayDraft"}
    calls = [
        CallRecord(**values, input_tokens=900, output_tokens=300, seconds=1.5, requests=1),
        CallRecord(**values, input_tokens=1_100, output_tokens=None, seconds=2, requests=2),
        CallRecord(**values, waited_seconds=4, requests=1),  # a failed call without numbers
    ]
    text = plan_trip.write_cost(make_state(calls=calls))
    assert "Requests: 4" in text
    assert "2,000 in, 300 out" in text
    assert "3.5 s, and 4.0 s waiting" in text


def test_missing_token_numbers_are_not_shown_as_zero() -> None:
    call = CallRecord(provider="fake", model="fake", answer_type="DayDraft", requests=1)
    assert "Tokens: not reported" in plan_trip.write_cost(make_state(calls=[call]))


def test_missing_key_gives_a_short_error(settings: Settings) -> None:
    real_model = settings.model_copy(update={"model": "groq:openai/gpt-oss-120b"})
    with pytest.raises(SystemExit, match="GROQ_API_KEY"):
        run(real_model)


# The --debug option


@pytest.mark.parametrize(
    ("arguments", "words", "debug"),
    [
        (["2 days in Goa"], "2 days in Goa", False),
        (["--debug", "2 days", "in Goa"], "2 days in Goa", True),
        (["2 days in Goa", "--debug"], "2 days in Goa", True),
        (["--debug"], plan_trip.REQUEST, True),
        ([], plan_trip.REQUEST, False),
    ],
)
def test_debug_is_an_option_and_not_part_of_the_trip(
    arguments: list[str], words: str, debug: bool
) -> None:
    assert plan_trip.read_arguments(arguments) == (words, debug)


@pytest.mark.parametrize(("debug", "ours"), [(True, logging.DEBUG), (False, logging.WARNING)])
def test_debug_is_only_for_our_own_code(debug: bool, ours: int) -> None:
    root, app = logging.getLogger(), logging.getLogger("app")
    before = root.level, app.level
    try:
        plan_trip.set_log_levels(debug)
        assert logging.getLogger("app.agent.trip_graph").getEffectiveLevel() == ours
        # Other libraries can write whole prompts at DEBUG.
        assert logging.getLogger("langchain").getEffectiveLevel() == logging.WARNING
    finally:
        root.setLevel(before[0])
        app.setLevel(before[1])
