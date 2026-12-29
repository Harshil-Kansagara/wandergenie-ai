"""The script with MODEL=fake: a whole trip without a key or network."""

import asyncio
import logging
import re
from dataclasses import replace
from datetime import timedelta
from typing import Any, NoReturn

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.serializer import make_serializer
from app.agent.state import TripState
from app.agent.trip_agent import TripAgent
from app.core.config import Settings
from app.models.call_record import CallRecord
from app.models.plan import DayPlan
from app.models.trip import TripRequest
from app.storage.trip_store import InMemoryTripStore
from scripts import goa_sample, plan_trip, trip_text
from scripts.plan_trip import Options, Storage, create_memory_storage
from tests.helpers.agent_data import make_failure, make_problem, make_state
from tests.helpers.plan_data import START, make_stop
from tests.helpers.trip_data import BROKEN, TripWorld, day, day_with, edit, understood


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any, **__: Any) -> NoReturn:
        raise AssertionError("the network was used")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)


def run(
    settings: Settings, *typed: str, storage: Storage | None = None, trip_id: str | None = None
) -> list[str]:
    """Type these lines, and return the questions they answered."""
    lines, asked = list(typed), []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return lines.pop(0)

    options = Options("A weekend in Goa", trip_id)
    asyncio.run(plan_trip.run(settings, options, storage or create_memory_storage(), ask))
    assert lines == []
    return asked


def test_whole_trip_with_a_repair(settings: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    run(settings, "15000", "", "")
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
        "Gratitude Cafe (restaurant)",
        "Vegetarian: yes.",
        "Day 2, Sunday",
        "Please note:",
        "Estimated cost: about ₹",
        "of your ₹15,000",
        "OpenStreetMap",
        "Requests: 5",
        "Errors in the first check: 1",
        "Repair rounds: 1",
    ]
    position = 0
    for text in in_order:
        position = output.find(text, position)
        assert position >= 0, f"missing or too early: {text}"
    assert "Not solved" not in output


def test_enter_skips_the_question_and_confirms_the_place(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    prompts = run(settings, "", "", "")
    assert ["skip" in prompts[0], "yes" in prompts[1], "undo" in prompts[2]] == [True] * 3
    assert "Requests: 4" in capsys.readouterr().out  # skipping costs no request


def plan_world(world: TripWorld, *typed: str) -> tuple[TripState, list[str]]:
    """Plan in a small test world. Return the trip, and the questions the lines answered."""
    lines, asked = list(typed), []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return lines.pop(0)

    agent = TripAgent(world.graph, InMemorySaver(serde=make_serializer()), InMemoryTripStore())
    trip = asyncio.run(plan_trip.plan_trip(agent, "2 days in Goa", ask, is_saved=False))
    assert lines == []
    return trip.state, asked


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
    run(settings, "", typed, "")
    assert "Planned day 2" in capsys.readouterr().out


def test_no_asks_what_to_change(settings: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    prompts = run(settings, "", "no", "", "yes", "Goa", "yes", "")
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


# What is shown when something went wrong


def test_plan_shows_the_failure_and_what_is_not_solved() -> None:
    state = make_state(
        failure=make_failure("The daily limit is reached."),
        request=TripRequest(start_date=START, days=1),
        location=goa_sample.GOA,
        days=[DayPlan(date=START, stops=[make_stop("node/99")])],
        problems=[make_problem("warning", day=None), make_problem("error", day=1)],
    )
    assert (
        trip_text.write_stop(state, True) == "Planning stopped early: The daily limit is reached."
    )
    text = trip_text.write_plan(state)
    assert "Unknown place" in text
    assert "Not solved:\n- Day 1: Closed." in text
    assert "Please note:\n- Closed." in text


def test_day_without_a_forecast_says_so() -> None:
    state = make_state(
        request=TripRequest(start_date=START, days=1),
        days=[DayPlan(date=START, stops=[])],
        location=goa_sample.GOA,
    )
    assert "no forecast yet" in trip_text.write_plan(state)
    assert "Estimated cost" not in trip_text.write_plan(state)  # the group size is unknown


def test_estimated_cost_without_a_budget() -> None:
    state = make_state(
        request=TripRequest(start_date=START, days=1, travellers=2),
        days=[DayPlan(date=START, stops=[])],
        location=goa_sample.GOA,
    )
    assert "about ₹1,200 for food" in trip_text.write_plan(state)  # ₹600 for each person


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
    text = trip_text.write_plan(state)
    assert expected in text
    assert ("over your budget" in text) == (budget < 1_200)


def test_cost_adds_up_all_calls() -> None:
    values = {"provider": "groq", "model": "m", "answer_type": "DayDraft"}
    calls = [
        CallRecord(**values, input_tokens=900, output_tokens=300, seconds=1.5, requests=1),
        CallRecord(**values, input_tokens=1_100, output_tokens=None, seconds=2, requests=2),
        CallRecord(**values, waited_seconds=4, requests=1),  # a failed call without numbers
    ]
    text = trip_text.write_cost(make_state(calls=calls))
    assert "Requests: 4" in text
    assert "2,000 in, 300 out" in text
    assert "3.5 s, and 4.0 s waiting" in text


def test_missing_token_numbers_are_not_shown_as_zero() -> None:
    call = CallRecord(provider="fake", model="fake", answer_type="DayDraft", requests=1)
    assert "Tokens: not reported" in trip_text.write_cost(make_state(calls=[call]))


def test_missing_key_gives_a_short_error(settings: Settings) -> None:
    real_model = settings.model_copy(update={"model": "groq:openai/gpt-oss-120b"})
    with pytest.raises(SystemExit, match="GROQ_API_KEY"):
        run(real_model)


# The options


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["2 days in Goa"], Options("2 days in Goa")),
        (["--debug", "2 days", "in Goa"], Options("2 days in Goa", debug=True)),
        (["2 days", "--debug", "in Goa"], Options("2 days in Goa", debug=True)),
        ([], Options(plan_trip.REQUEST)),
        (["--trip", "abc", "--debug"], Options(trip_id="abc", debug=True)),
    ],
)
def test_options_are_not_part_of_the_trip(arguments: list[str], expected: Options) -> None:
    assert plan_trip.read_arguments(arguments) == expected


def test_saved_trip_cannot_be_mixed_with_a_new_one(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        plan_trip.read_arguments(["--trip", "abc", "2 days in Goa"])
    assert "without words" in capsys.readouterr().err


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


# Changing the plan


def use_world(
    world: TripWorld, storage: Storage, *typed: str, trip_id: str | None = None
) -> list[str]:
    """Plan or open a trip in a small test world. Return the questions the lines answered."""
    lines, asked = list(typed), []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return lines.pop(0)

    agent = TripAgent(world.graph, storage.checkpointer, storage.store)
    options = Options("2 days in Goa", trip_id)
    asyncio.run(plan_trip.use_trip(agent, options, storage, ask))
    assert lines == []
    return asked


CHEAPER = edit("days", days=[2], cheaper=True)
FREE_DAY = day_with("beach", "2a", "2b", "lunch", "dinner")


def test_plan_can_be_changed_and_changed_back(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    run(settings, "", "", "start later on day 2", "undo", "")
    output = capsys.readouterr().out
    before, after = "09:00-11:00  Old Goa", "10:00-12:00  Old Goa"
    assert output.index(before) < output.index(after) < output.rindex(before)
    assert "Read your change" in output
    assert "Changed your plan" in output
    assert "Please look at it" in output
    assert "Requests: 6" in output  # undo costs nothing


def test_refused_change_is_explained_without_the_same_plan_again(
    capsys: pytest.CaptureFixture[str],
) -> None:
    world = TripWorld(edits=[edit("days", days=[7], cheaper=True)])
    use_world(world, create_memory_storage(), "", "make day 7 cheaper", "undo", "")
    output = capsys.readouterr().out
    assert "This trip has 2 days, so there is no day 7." in output
    assert "There is no change to undo." in output
    assert output.count("Day 1, Monday") == 1


@pytest.mark.parametrize("typed", ["no", "N", ""])
def test_no_and_enter_finish_without_a_model_call(typed: str) -> None:
    world = TripWorld()
    use_world(world, create_memory_storage(), "", "yes", typed)  # "yes" does not say what
    assert len(world.model.requests) == 3


def test_change_that_stopped_can_be_continued(capsys: pytest.CaptureFixture[str]) -> None:
    world = TripWorld(edits=[CHEAPER], new_days=[BROKEN, BROKEN, FREE_DAY])
    asked = use_world(world, create_memory_storage(), "", "cheaper", "continue", "")
    output = capsys.readouterr().out
    assert "The change stopped halfway, and your plan is still the same" in output
    assert ["continue" in prompt for prompt in asked[1:]] == [False, True, False]
    assert "Place beach" in output


def test_plan_that_stopped_cannot_be_changed(capsys: pytest.CaptureFixture[str]) -> None:
    asked = use_world(TripWorld(drafts=[day(1), BROKEN]), create_memory_storage(), "")
    assert len(asked) == 1  # only the place
    assert "Planning stopped early" in capsys.readouterr().out


# Opening a saved trip


def make_saved_storage() -> Storage:
    """In memory, but it stays between two runs, as PostgreSQL does."""
    return replace(create_memory_storage(), is_saved=True)


def find_trip_id(output: str) -> str:
    return re.search(r"--trip (\S+)", output)[1]


def test_saved_trip_can_be_opened_and_changed(capsys: pytest.CaptureFixture[str]) -> None:
    storage = make_saved_storage()
    use_world(TripWorld(), storage, "", "")
    output = capsys.readouterr().out
    trip_id = find_trip_id(output)
    assert output.index(trip_id) < output.index("Is this right?")  # known before anything stops

    world = TripWorld(edits=[CHEAPER], new_days=[FREE_DAY])
    use_world(world, storage, "cheaper", "", trip_id=trip_id)
    assert "Place beach" in capsys.readouterr().out
    assert len(world.model.requests) == 2  # the plan is not made again


def test_trip_that_stopped_continues_when_it_is_opened(capsys: pytest.CaptureFixture[str]) -> None:
    storage = make_saved_storage()
    use_world(TripWorld(drafts=[day(1), BROKEN]), storage, "")
    trip_id = find_trip_id(capsys.readouterr().out)
    use_world(TripWorld(drafts=[day(2)]), storage, "", trip_id=trip_id)
    output = capsys.readouterr().out
    assert "Continuing where it stopped." in output
    assert "Day 2, Tuesday" in output


def test_question_is_asked_again_when_the_trip_is_opened(
    capsys: pytest.CaptureFixture[str],
) -> None:
    storage = make_saved_storage()
    with pytest.raises(IndexError):  # nothing is typed, as when the window is closed
        use_world(TripWorld(), storage)
    trip_id = find_trip_id(capsys.readouterr().out)
    use_world(TripWorld(), storage, "", "", trip_id=trip_id)
    output = capsys.readouterr().out
    assert "Is this right?" in output
    assert "Continuing" not in output


def test_trip_that_is_not_saved_shows_no_command(capsys: pytest.CaptureFixture[str]) -> None:
    use_world(TripWorld(), create_memory_storage(), "", "")
    assert "--trip" not in capsys.readouterr().out
