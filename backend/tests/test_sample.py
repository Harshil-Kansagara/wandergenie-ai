"""MODEL=fake: every trip must be the same, whatever was planned before it."""

import asyncio
from datetime import timedelta

import pytest

from app.agent.trip_agent import SavedTrip, TripAgent
from app.core.config import Settings
from app.core.trip_agent_factory import TripAgentFactory
from app.models.conversation import DetailsReply
from app.sample.goa import SATURDAY, SampleWeatherSource, find_weekend
from scripts.plan_trip import create_memory_storage
from tests.helpers.plan_data import GOA, START
from tests.helpers.trip_data import CONFIRM, SKIP, call_types
from tests.helpers.trip_runs import change, read, reply, start


@pytest.fixture
def agent(settings: Settings) -> TripAgent:
    storage = create_memory_storage()
    return TripAgentFactory(settings).create(storage.checkpointer, storage.store)


def plan(agent: TripAgent) -> SavedTrip:
    trip_id = start(agent)[0].trip_id
    assert "budget" in read(agent, trip_id).question.text
    reply(agent, trip_id, DetailsReply(text="15000"))
    reply(agent, trip_id, CONFIRM)
    return read(agent, trip_id)


def test_second_trip_is_the_same_as_the_first(agent: TripAgent) -> None:
    first, second = plan(agent), plan(agent)
    assert second.state["request"].budget_inr == 15_000
    assert len(second.state["days"]) == 2
    assert second.state["days"] == first.state["days"]
    assert call_types(second.state) == call_types(first.state)
    assert "DayRepair" in call_types(second.state)


def test_trips_at_the_same_time_do_not_mix(agent: TripAgent) -> None:
    ids = [start(agent)[0].trip_id for _ in range(2)]
    for trip_id in ids:
        reply(agent, trip_id, SKIP)
    for trip_id in ids:
        reply(agent, trip_id, CONFIRM)
    first, second = (read(agent, trip_id) for trip_id in ids)
    assert first.state["days"] == second.state["days"]


def test_trip_can_be_changed_after_another_trip_was_changed(agent: TripAgent) -> None:
    for _ in range(2):
        trip = plan(agent)
        change(agent, trip.trip_id, "start later on day 2")
        changed = read(agent, trip.trip_id).state["days"]
        assert changed[0] == trip.state["days"][0]
        assert changed[1].stops[0].start.hour == 10


@pytest.mark.parametrize("weekday", range(7))
def test_sample_starts_on_the_next_saturday(weekday: int) -> None:
    today = START + timedelta(days=weekday)  # START is a Monday
    saturday = find_weekend(today)
    assert saturday.weekday() == SATURDAY
    assert 1 <= (saturday - today).days <= 7


def test_weather_is_for_the_days_of_the_trip() -> None:
    """Also when the server has been running for weeks."""
    later = START + timedelta(days=60)
    forecast = asyncio.run(SampleWeatherSource().get_forecast(GOA, later, 2))
    assert list(forecast) == [later, later + timedelta(days=1)]
    assert all(forecast.values())


def test_answers_take_a_moment_so_that_the_steps_are_visible(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []

    async def note_wait(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.sample.goa_model.asyncio.sleep", note_wait)
    slow = settings.model_copy(update={"sample_seconds": 1.5})
    storage = create_memory_storage()
    start(TripAgentFactory(slow).create(storage.checkpointer, storage.store))
    assert waits == [1.5]
