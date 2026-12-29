"""What the agent logs: enough to find a problem, and nothing the user or the model wrote."""

import asyncio
import logging
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.serializer import make_serializer
from app.agent.trip_agent import TripAgent, create_trip_id
from app.core.logging import LocalFormatter
from app.storage.trip_store import InMemoryTripStore
from tests.helpers.trip_data import (
    BROKEN,
    CONFIRM,
    TripWorld,
    day,
    day_with,
    edit,
    stop_ids,
    understood,
)
from tests.helpers.trip_runs import send_reply, start_trip

WORDS = "my private words"


@pytest.fixture
def logs(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG, logger="app")
    return caplog


def plan(world: TripWorld, *changes: str) -> str:
    """Plan a whole trip, ask for these changes, and return its ID."""

    async def run() -> str:
        agent = TripAgent(world.graph, InMemorySaver(serde=make_serializer()), InMemoryTripStore())
        trip_id = await start_trip(agent, WORDS)
        await send_reply(agent, trip_id, CONFIRM)
        for words in changes:
            _ = [step async for step in await agent.edit(trip_id, words)]
        return trip_id

    return asyncio.run(run())


def find(logs: pytest.LogCaptureFixture, message: str) -> list[dict[str, Any]]:
    return [record.fields for record in logs.records if record.getMessage() == message]


def test_each_step_is_logged_with_its_trip_and_time(logs: pytest.LogCaptureFixture) -> None:
    trip_id = plan(TripWorld())
    steps = find(logs, "Step done")
    assert [step["node"] for step in steps] == [
        *("understand", "find_location", "confirm", "get_travel_data"),
        *("draft_day", "draft_day", "check"),
    ]
    assert {step["trip"] for step in steps} == {trip_id[:8]}  # not the whole ID
    assert all(step["seconds"] >= 0 for step in steps)


def test_time_of_a_step_leaves_out_the_caller(
    logs: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller may be slow, for example when it sends the step to a browser."""
    clock = [0.0]
    monkeypatch.setattr("app.agent.trip_agent.monotonic", lambda: clock[0])

    async def run() -> None:
        agent = TripAgent(
            TripWorld().graph, InMemorySaver(serde=make_serializer()), InMemoryTripStore()
        )
        async for _ in await agent.start(create_trip_id(), WORDS):
            clock[0] += 60

    asyncio.run(run())
    assert [step["seconds"] for step in find(logs, "Step done")] == [0, 0]


def test_check_says_which_checks_failed(logs: pytest.LogCaptureFixture) -> None:
    plan(TripWorld(drafts=[day(1, errors=2), day(2)], repairs=[day(1)]))
    first, second = find(logs, "Plan checked")
    assert (first["errors"], first["failed"]) == (2, "known_places")  # each name once
    assert (second["errors"], second["failed"]) == (0, "none")
    assert first["warnings"] == second["warnings"]


def test_missing_weather_is_a_warning(logs: pytest.LogCaptureFixture) -> None:
    plan(TripWorld(weather_fails=True))
    warnings = [record.getMessage() for record in logs.records if record.levelname == "WARNING"]
    assert warnings == ["No forecast, so the trip is planned without it"]


def test_empty_answer_can_be_told_from_dropped_stops(logs: pytest.LogCaptureFixture) -> None:
    # The second day repeats the first, so its three sights are dropped.
    plan(TripWorld(drafts=['{"stops": []}', day(1)], repairs=[day(3), day(2)]))
    planned = [
        (entry["task"], entry["day"], entry["answered"], entry["kept"])
        for entry in find(logs, "Day planned")
    ]
    assert planned[0] == ("draft", 1, 0, 0)
    assert ("repair", 1, 5, 5) in planned
    assert find(logs, "Day planned")[0]["offered"] > 0


def test_dropped_stops_are_logged(logs: pytest.LogCaptureFixture) -> None:
    plan(TripWorld(drafts=[day(1), day(1)], repairs=[day(2)]))
    second = find(logs, "Day planned")[1]
    assert (second["day"], second["answered"], second["kept"]) == (2, 5, 2)


@pytest.mark.parametrize(("errors_left", "kept"), [(0, True), (2, False)])
def test_repair_says_if_the_new_day_was_kept(
    logs: pytest.LogCaptureFixture, errors_left: int, kept: bool
) -> None:
    plan(TripWorld(drafts=[day(1, errors=2), day(2)], repairs=[day(1, errors=errors_left)]))
    expected = {"day": 1, "errors_before": 2, "errors_after": errors_left, "kept": kept}
    assert find(logs, "Day repaired") == [expected]


def test_logs_contain_nothing_the_user_or_the_model_wrote(logs: pytest.LogCaptureFixture) -> None:
    plan(
        TripWorld(
            understand=[understood(add_other_diet=["Jain"], interests=["old forts"])],
            drafts=[day(1, errors=1), day(2)],
            repairs=[day(1)],
        )
    )
    text = "\n".join(LocalFormatter().format(r) for r in logs.records if r.name.startswith("app"))
    assert "Plan checked" in text
    for private in (WORDS, "Goa", "Jain", "old forts", "90000", "Quiet", "invented"):
        assert private not in text


def test_logs_never_contain_the_wish_for_a_day(logs: pytest.LogCaptureFixture) -> None:
    wish = edit("days", days=[1], wish="secret proposal", more_of=["hidden caves"])
    world = TripWorld(edits=[wish], new_days=[day(1), day_with("beach", *stop_ids(1)[1:])])
    plan(world, "my private change")
    text = "\n".join(LocalFormatter().format(r) for r in logs.records)
    assert [entry["good_enough"] for entry in find(logs, "Day changed")] == [False, True]
    assert "node=finish_edit" in text
    for private in ("private change", "secret", "hidden", "beach"):
        assert private not in text


def test_logs_never_contain_the_words_or_food_needs_of_an_edit(
    logs: pytest.LogCaptureFixture,
) -> None:
    refused = edit("destination", wish="Secret Beach")
    diet = edit("diet", add_diet=["halal"], add_other_diet=["peanut allergy"])
    world = TripWorld(edits=[refused, "peanut, not JSON", BROKEN, diet])
    plan(world, "my private change", "again", "my private change")
    text = "\n".join(LocalFormatter().format(r) for r in logs.records)  # of every library too
    assert text.count("node=read_edit") == 3
    for private in ("private change", "halal", "peanut", "Secret Beach"):
        assert private not in text
