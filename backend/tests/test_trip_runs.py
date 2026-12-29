import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from app.agent.errors import CannotEditError, TripBusyError, TripNotFoundError, UnexpectedReplyError
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.enums.usage_kind import UsageKind
from app.models.conversation import DetailsReply
from app.models.edit import EditRequest
from app.models.plan import DayDraft
from app.models.trip_reading import TripReading
from app.services.errors import LimitReachedError, PlannerBusyError
from app.services.run_slots import RunSlots
from app.services.trip_limits import TripLimits
from app.services.trip_lock import TripLock
from app.services.trip_runs import TripEvent, TripRun, TripRuns
from app.services.trip_view_maker import TripViewMaker
from app.storage.errors import UNREACHABLE, DatabaseError
from app.storage.trip_store import InMemoryTripStore
from tests.helpers.gate import Gate
from tests.helpers.trip_data import BROKEN, CONFIRM, NOW, SKIP, TripWorld, day, edit, understood
from tests.helpers.trip_runs import make_agent

ANNA = "anna"


class CountedLimits(TripLimits):
    """Remembers what was counted, and can refuse."""

    def __init__(self) -> None:
        self.counted: list[tuple[str, str]] = []
        self.is_reached = False

    async def count(self, kind: UsageKind, visitor: str) -> None:
        if self.is_reached:
            raise LimitReachedError("At most 3 trips a day.", retry_at=NOW)
        self.counted.append((kind, visitor))


class Service:
    """The runs of a small test world. The test can look inside its parts."""

    def __init__(self, slots: int | None = None, **world: Any) -> None:
        self.world = TripWorld(**world)
        self.store = InMemoryTripStore()
        self.agent = make_agent(self.world, store=self.store)
        self.lock = TripLock()
        self.limits = CountedLimits()
        self.runs = TripRuns(
            self.agent,
            self.lock,
            TripViewMaker(CostEstimator(COSTS)),
            self.limits,
            RunSlots(slots),
        )

    async def start(self) -> str:
        """Run a new trip until its question, and return its ID."""
        return (await listen(await self.runs.start("2 days in Goa", ANNA)))[0].data.trip_id

    async def confirm(self, trip_id: str) -> TripRun:
        question = (await self.runs.read(trip_id)).question
        return await self.runs.reply(trip_id, question.id, CONFIRM, ANNA)

    async def plan(self) -> str:
        """Plan a whole trip, and return its ID."""
        trip_id = await self.start()
        await listen(await self.confirm(trip_id))
        return trip_id

    async def wait_until_free(self, trip_id: str) -> None:
        async with asyncio.timeout(5):
            while self.lock.is_held(trip_id):
                await asyncio.sleep(0.001)

    def drafts(self) -> int:
        """Count the days the model was asked for."""
        return sum(
            "Answer with the stops of this day only" in messages[0].text
            for messages in self.world.model.requests
        )


async def listen(run: TripRun) -> list[TripEvent]:
    with run:
        return [event async for event in run.events()]


def names(events: list[TripEvent]) -> list[str]:
    return [event.name for event in events]


# The events


def test_new_trip_starts_with_its_id_and_ends_with_a_question() -> None:
    async def work() -> None:
        service = Service()
        events = await listen(await service.runs.start("2 days in Goa", ANNA))
        assert names(events) == ["started", "step", "step", "question"]
        first, last = events[0].data, events[-1].data
        assert first.trip_id == last.trip_id
        assert last.question.answers == ["text", "confirm"]

    asyncio.run(work())


def test_reply_ends_with_the_plan() -> None:
    async def work() -> None:
        service = Service()
        events = await listen(await service.confirm(await service.start()))
        assert names(events) == ["started", *["step"] * 4, "plan"]
        assert len(events[-1].data.days) == 2
        assert events[-1].data.is_running is False

    asyncio.run(work())


def test_id_arrives_before_the_first_model_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """Otherwise a trip that is lost in the first step could not be found again."""

    async def work() -> None:
        gate = Gate(monkeypatch, TripReading)
        service = Service()
        with await service.runs.start("2 days in Goa", ANNA) as run:
            events = run.events()
            assert (await anext(events)).name == "started"
            assert service.world.model.requests == []
            gate.is_open.set()
            assert (await anext(events)).name == "step"

    asyncio.run(work())


def test_failed_model_ends_with_stopped_and_resume_continues() -> None:
    async def work() -> None:
        service = Service(drafts=[day(1), BROKEN, BROKEN, day(2)])
        trip_id = await service.start()
        last = (await listen(await service.confirm(trip_id)))[-1]
        assert (last.name, last.data.status, len(last.data.days)) == ("stopped", "unfinished", 1)
        assert "Planning stopped early" in last.data.stopped.message
        last = (await listen(await service.runs.resume(trip_id, ANNA)))[-1]
        assert (last.name, len(last.data.days)) == ("plan", 2)

    asyncio.run(work())


def test_edit_and_undo() -> None:
    async def work() -> None:
        service = Service(edits=[edit("budget", budget_inr=80_000)])
        trip_id = await service.plan()
        last = (await listen(await service.runs.edit(trip_id, "the budget is 80000", ANNA)))[-1]
        assert (last.name, last.data.details.budget_inr, last.data.can_undo) == (
            "plan",
            80_000,
            True,
        )
        assert (await service.runs.undo(trip_id)).details.budget_inr == 90_000

    asyncio.run(work())


def test_next_action_is_possible_as_soon_as_the_last_event_arrives() -> None:
    """A fast click must not get "busy" for a run that is over."""

    async def work() -> None:
        service = Service()
        with await service.runs.start("2 days in Goa", ANNA) as run:
            async for event in run.events():
                if event.name == "question":
                    trip = event.data
                    assert not service.lock.is_held(trip.trip_id)
                    again = await service.runs.reply(trip.trip_id, trip.question.id, CONFIRM, ANNA)
                    assert names(await listen(again))[-1] == "plan"

    asyncio.run(work())


# Errors


def test_action_that_is_not_possible_fails_before_there_is_a_stream() -> None:
    async def work() -> None:
        service = Service()
        trip_id = await service.start()
        question_id = (await service.runs.read(trip_id)).question.id
        with pytest.raises(UnexpectedReplyError):
            await service.runs.reply(trip_id, question_id, SKIP, ANNA)
        with pytest.raises(UnexpectedReplyError):
            await service.runs.reply(trip_id, "old", CONFIRM, ANNA)
        with pytest.raises(CannotEditError):
            await service.runs.edit(trip_id, "cheaper", ANNA)
        with pytest.raises(TripNotFoundError):
            await service.runs.resume("unknown", ANNA)
        assert not service.lock.is_held(trip_id)
        assert not service.lock.is_held("unknown")

    asyncio.run(work())


def fail_with(error: Exception) -> Callable[..., Awaitable[None]]:
    async def fail(*_: Any) -> None:
        raise error

    return fail


def test_database_that_fails_during_a_run_ends_with_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def work() -> None:
        service = Service()
        trip_id = await service.start()
        monkeypatch.setattr(service.store, "update", fail_with(DatabaseError(UNREACHABLE)))
        last = (await listen(await service.confirm(trip_id)))[-1]
        assert (last.name, last.data.code) == ("error", "unavailable")
        assert "DATABASE_URL" not in last.data.message  # that text is for the developer
        assert not service.lock.is_held(trip_id)

    asyncio.run(work())


def test_unexpected_error_does_not_show_or_log_its_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def work() -> str:
        service = Service()
        trip_id = await service.start()
        monkeypatch.setattr(service.store, "update", fail_with(KeyError("my private words")))
        last = (await listen(await service.confirm(trip_id)))[-1]
        assert (last.name, last.data.code) == ("error", "unexpected")
        assert "private" not in last.data.message
        return trip_id

    caplog.set_level(logging.DEBUG, logger="app")
    trip_id = asyncio.run(work())
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.fields["error"] == "KeyError"
    assert "trip_agent.py" in record.fields["place"]  # the last place in our own code
    logged = caplog.text + str([getattr(r, "fields", "") for r in caplog.records])
    assert "private" not in logged
    assert trip_id not in logged


# One action at a time


@pytest.mark.parametrize("action", ["edit", "resume", "undo", "delete"])
def test_other_actions_are_refused_while_a_trip_is_planned(
    monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    async def work() -> None:
        gate = Gate(monkeypatch, DayDraft)
        service = Service()
        trip_id = await service.start()
        with await service.confirm(trip_id) as run:
            await gate.reached.wait()
            arguments = {"edit": ["cheaper", ANNA], "resume": [ANNA]}.get(action, [])
            with pytest.raises(TripBusyError):
                await getattr(service.runs, action)(trip_id, *arguments)
            assert (await service.runs.read(trip_id)).is_running  # reading is always possible
            gate.is_open.set()
            assert [event.name async for event in run.events()][-1] == "plan"
        assert not (await service.runs.read(trip_id)).is_running

    asyncio.run(work())


def test_new_trip_is_held_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """The browser knows its ID from the first event."""

    async def work() -> None:
        gate = Gate(monkeypatch, TripReading)
        service = Service()
        with await service.runs.start("2 days in Goa", ANNA) as run:
            trip_id = (await anext(run.events())).data.trip_id
            await gate.reached.wait()
            with pytest.raises(TripBusyError):
                await service.runs.delete(trip_id)
            gate.is_open.set()

    asyncio.run(work())


def test_trips_do_not_wait_for_each_other(monkeypatch: pytest.MonkeyPatch) -> None:
    async def work() -> None:
        service = Service()
        other = await service.plan()
        gate = Gate(monkeypatch, TripReading)
        with await service.runs.start("2 days in Goa", ANNA):
            await gate.reached.wait()
            await service.runs.delete(other)
            gate.is_open.set()

    asyncio.run(work())


# When the browser leaves


def test_trip_stays_held_until_the_step_is_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    async def work() -> None:
        gate = Gate(monkeypatch, DayDraft)
        service = Service()
        trip_id = await service.start()
        with await service.confirm(trip_id):
            await gate.reached.wait()
        # The browser is gone, in the middle of the first day.
        await asyncio.sleep(0.05)
        assert service.lock.is_held(trip_id)
        with pytest.raises(TripBusyError):
            await service.runs.resume(trip_id, ANNA)

        gate.is_open.set()
        await service.wait_until_free(trip_id)
        trip = await service.runs.read(trip_id)
        assert (len(trip.days), trip.status) == (1, "unfinished")  # and day 2 was not started
        assert service.drafts() == 1
        assert "You can continue it" in trip.stopped.message

        last = (await listen(await service.runs.resume(trip_id, ANNA)))[-1]
        assert (last.name, len(last.data.days)) == ("plan", 2)
        assert service.drafts() == 2  # day 1 was not paid for again

    asyncio.run(work())


def test_reader_that_is_cancelled_does_not_cancel_the_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FastAPI cancels the stream when the connection is lost."""

    async def work() -> None:
        gate = Gate(monkeypatch, DayDraft)
        service = Service()
        trip_id = await service.start()
        reader = asyncio.create_task(listen(await service.confirm(trip_id)))
        await gate.reached.wait()
        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader
        assert service.lock.is_held(trip_id)
        gate.is_open.set()
        await service.wait_until_free(trip_id)
        assert len((await service.runs.read(trip_id)).days) == 1

    asyncio.run(work())


def test_request_that_is_cancelled_during_the_checks_runs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def work() -> None:
        service = Service()
        trip_id = await service.start()
        question_id = (await service.runs.read(trip_id)).question.id
        read, is_open = service.agent.read, asyncio.Event()

        async def read_slowly(id_: str) -> Any:
            await is_open.wait()
            return await read(id_)

        monkeypatch.setattr(service.agent, "read", read_slowly)
        request = asyncio.create_task(service.runs.reply(trip_id, question_id, CONFIRM, ANNA))
        await asyncio.sleep(0.01)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        is_open.set()
        await service.wait_until_free(trip_id)
        trip = await service.runs.read(trip_id)
        assert (trip.status, trip.question.id) == ("waiting", question_id)
        assert service.drafts() == 0

    asyncio.run(work())


def test_list_is_right_when_the_browser_leaves_in_the_last_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused change is over after its first step, so nothing is left to resume."""

    async def work() -> None:
        gate = Gate(monkeypatch, EditRequest)
        service = Service(edits=[edit("several")])
        trip_id = await service.plan()
        with await service.runs.edit(trip_id, "cheaper and longer", ANNA):
            await gate.reached.wait()
        gate.is_open.set()
        await service.wait_until_free(trip_id)
        [listed] = await service.store.find([trip_id])
        assert (await service.runs.read(trip_id)).status == listed.status == "finished"

    asyncio.run(work())


# When the server stops


def test_closing_waits_until_every_step_is_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    async def work() -> None:
        gate = Gate(monkeypatch, DayDraft)
        service = Service()
        trip_id = await service.start()
        run = await service.confirm(trip_id)
        await gate.reached.wait()
        closing = asyncio.create_task(service.runs.close())
        await asyncio.sleep(0.01)
        assert not closing.done()
        gate.is_open.set()
        await closing
        assert not service.lock.is_held(trip_id)
        assert [event.name async for event in run.events()][-1] == "stopped"
        assert len((await service.runs.read(trip_id)).days) == 1

    asyncio.run(work())


def test_closing_during_the_checks_starts_and_counts_nothing() -> None:
    """The request must not wait forever."""

    async def work() -> None:
        service = Service()
        request = asyncio.create_task(service.runs.start("2 days in Goa", ANNA))
        while not service.runs._runs:
            await asyncio.sleep(0)
        await service.runs.close()
        async with asyncio.timeout(5):
            assert await listen(await request) == []
        assert service.limits.counted == []
        assert not service.store._trips

    asyncio.run(work())


def test_finished_runs_are_not_kept_in_memory() -> None:
    async def work() -> None:
        service = Service()
        await service.plan()
        await asyncio.sleep(0)
        assert not service.runs._runs

    asyncio.run(work())


# The limits


def test_what_counts_and_what_is_free() -> None:
    async def work() -> None:
        service = Service(
            understand=[understood(), understood()],
            edits=[edit("budget", budget_inr=80_000)],
        )
        trip_id = await service.start()
        question_id = (await service.runs.read(trip_id)).question.id
        await listen(
            await service.runs.reply(trip_id, question_id, DetailsReply(text="2 days"), ANNA)
        )
        await listen(await service.confirm(trip_id))
        assert service.limits.counted == [("trip", ANNA)]  # answers before the plan are free

        await listen(await service.runs.edit(trip_id, "the budget is 80000", ANNA))
        assert service.limits.counted[1:] == [("change", ANNA)]
        await service.runs.undo(trip_id)
        await service.runs.delete(trip_id)
        assert len(service.limits.counted) == 2

    asyncio.run(work())


def test_resume_counts_after_a_failed_model() -> None:
    async def work() -> None:
        service = Service(drafts=[day(1), BROKEN, BROKEN, day(2)])
        trip_id = await service.plan()
        await listen(await service.runs.resume(trip_id, ANNA))
        assert service.limits.counted == [("trip", ANNA), ("change", ANNA)]

    asyncio.run(work())


def test_resume_is_free_after_a_lost_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    async def work() -> None:
        gate = Gate(monkeypatch, DayDraft)
        service = Service()
        trip_id = await service.start()
        with await service.confirm(trip_id):
            await gate.reached.wait()
        gate.is_open.set()
        await service.wait_until_free(trip_id)
        await listen(await service.runs.resume(trip_id, ANNA))
        assert service.limits.counted == [("trip", ANNA)]

    asyncio.run(work())


def test_action_that_does_not_start_is_not_counted() -> None:
    async def work() -> None:
        service = Service(slots=1)
        trip_id = await service.plan()
        with pytest.raises(CannotEditError):
            await service.runs.edit(trip_id, " ", ANNA)
        with service.runs._slots.take(), pytest.raises(PlannerBusyError):
            await service.runs.edit(trip_id, "cheaper", ANNA)
        with service.lock.hold(trip_id), pytest.raises(TripBusyError):
            await service.runs.edit(trip_id, "cheaper", ANNA)
        assert service.limits.counted == [("trip", ANNA)]

    asyncio.run(work())


def test_reached_limit_changes_nothing() -> None:
    async def work() -> None:
        service = Service(edits=[edit("budget", budget_inr=80_000)])
        trip_id = await service.plan()
        before, asked = await service.runs.read(trip_id), len(service.world.model.requests)
        service.limits.is_reached = True
        with pytest.raises(LimitReachedError):
            await service.runs.edit(trip_id, "the budget is 80000", ANNA)
        with pytest.raises(LimitReachedError):
            await service.runs.start("2 days in Goa", ANNA)
        assert await service.runs.read(trip_id) == before
        assert len(service.world.model.requests) == asked
        assert len(service.store._trips) == 1  # no empty trip in the list

    asyncio.run(work())


def test_only_so_many_trips_are_planned_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    async def work() -> None:
        gate = Gate(monkeypatch, TripReading)
        service = Service(slots=1)
        with await service.runs.start("2 days in Goa", ANNA) as run:
            await gate.reached.wait()
            with pytest.raises(PlannerBusyError):
                await service.runs.start("2 days in Goa", ANNA)
            gate.is_open.set()
            async for event in run.events():
                if event.name == "question":  # the place is free by now
                    await listen(await service.runs.start("2 days in Goa", ANNA))

    asyncio.run(work())


# Reading and deleting


def test_deleted_trip_is_gone() -> None:
    async def work() -> None:
        service = Service()
        trip_id = await service.plan()
        await service.runs.delete(trip_id)
        for action in (service.runs.read, service.runs.delete, service.runs.undo):
            with pytest.raises(TripNotFoundError):
                await action(trip_id)

    asyncio.run(work())


def test_correction_asks_a_new_question() -> None:
    async def work() -> None:
        service = Service(understand=[understood(), understood(days=3)])
        trip_id = await service.start()
        old = (await service.runs.read(trip_id)).question.id
        run = await service.runs.reply(trip_id, old, DetailsReply(text="3 days"), ANNA)
        last = (await listen(run))[-1]
        assert (last.name, last.data.details.days) == ("question", 3)
        assert last.data.question.id != old

    asyncio.run(work())
