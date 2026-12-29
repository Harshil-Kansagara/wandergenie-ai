import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import BaseModel

from app.agent.trip_agent import TripAgent, TripStep, create_trip_id
from app.enums.trip_status import TripStatus
from app.models.conversation import DetailsReply, PlaceReply
from app.models.trip_view import StartedView, TripView
from app.services.error_view_maker import log_error, make_error_view
from app.services.trip_lock import TripLock
from app.services.trip_view_maker import TripViewMaker

EventName = Literal["started", "step", "question", "plan", "stopped", "error"]
LAST_EVENTS: dict[TripStatus, EventName] = {
    TripStatus.WAITING: "question",
    TripStatus.FINISHED: "plan",
    TripStatus.UNFINISHED: "stopped",
}

# Checks if an action is possible, and returns its steps.
OpenSteps = Callable[[], Awaitable[AsyncGenerator[TripStep]]]


@dataclass(frozen=True)
class TripEvent:
    name: EventName
    data: BaseModel


class TripRun:
    """What the browser hears about one action. The action itself runs in the background.

    Use it with "with": when the block ends, the action stops after the step it is doing.
    """

    def __init__(self) -> None:
        self.is_stopped = False
        self._checked = asyncio.Event()
        self._refusal: Exception | None = None
        # None is the end.
        self._events: asyncio.Queue[TripEvent | None] = asyncio.Queue()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()

    def stop(self) -> None:
        self.is_stopped = True

    async def wait_for_checks(self) -> None:
        """Raise the error if the action is not possible."""
        await self._checked.wait()
        if self._refusal:
            raise self._refusal

    async def events(self) -> AsyncIterator[TripEvent]:
        while (event := await self._events.get()) is not None:
            yield event

    # The background task uses these.

    def accept(self) -> None:
        self._checked.set()

    def send(self, event: TripEvent) -> None:
        self._events.put_nowait(event)

    def fail(self, error: Exception) -> None:
        """Before the checks are done, the request gets the error. Afterwards the stream does."""
        if self._checked.is_set():
            log_error(error)
            self.send(TripEvent("error", make_error_view(error)))
        else:
            self._refusal = error
            self._checked.set()

    def end(self) -> None:
        self._events.put_nowait(None)


class TripRuns:
    """Everything a user can do with a trip, one action at a time.

    start, reply, edit and resume run in the background, so that a lost connection never cancels
    a step that is already paid for. They return when the checks are done, and raise the errors
    of TripAgent or TripBusyError if the action is not possible.
    """

    def __init__(self, agent: TripAgent, lock: TripLock, views: TripViewMaker) -> None:
        self._agent = agent
        self._lock = lock
        self._views = views
        # Also keeps the tasks alive, because asyncio itself does not.
        self._runs: dict[asyncio.Task[None], TripRun] = {}

    async def start(self, words: str) -> TripRun:
        trip_id = create_trip_id()
        return await self._begin(trip_id, lambda: self._agent.start(trip_id, words))

    async def reply(
        self, trip_id: str, question_id: str, reply: DetailsReply | PlaceReply
    ) -> TripRun:
        return await self._begin(trip_id, lambda: self._agent.reply(trip_id, question_id, reply))

    async def edit(self, trip_id: str, words: str) -> TripRun:
        return await self._begin(trip_id, lambda: self._agent.edit(trip_id, words))

    async def resume(self, trip_id: str) -> TripRun:
        return await self._begin(trip_id, lambda: self._agent.resume(trip_id))

    async def undo(self, trip_id: str) -> TripView:
        with self._lock.hold(trip_id):
            saved = await self._agent.undo(trip_id)
        return self._views.make_trip(saved, is_running=False)

    async def delete(self, trip_id: str) -> None:
        with self._lock.hold(trip_id):
            await self._agent.delete(trip_id)

    async def read(self, trip_id: str) -> TripView:
        """Return the trip as it is now, also while an action is running."""
        saved = await self._agent.read(trip_id)
        return self._views.make_trip(saved, is_running=self._lock.is_held(trip_id))

    async def close(self) -> None:
        """Stop every action after its step, and wait until it is saved."""
        for run in self._runs.values():
            run.stop()
        await asyncio.gather(*self._runs)

    async def _begin(self, trip_id: str, open_steps: OpenSteps) -> TripRun:
        run = TripRun()
        task = asyncio.create_task(self._work(run, trip_id, open_steps))
        self._runs[task] = run
        task.add_done_callback(self._runs.pop)
        try:
            await run.wait_for_checks()
        except asyncio.CancelledError:  # the request is gone, so nobody will listen
            run.stop()
            raise
        return run

    async def _work(self, run: TripRun, trip_id: str, open_steps: OpenSteps) -> None:
        """Hold the trip from before the checks until the last save."""
        try:
            with self._lock.hold(trip_id):
                async with aclosing(await open_steps()) as steps:
                    run.accept()
                    last = await self._follow(run, trip_id, steps)
            # The trip is free now, so the user can answer at once.
            if last:
                run.send(last)
        except Exception as error:
            run.fail(error)
        finally:
            run.end()

    async def _follow(
        self, run: TripRun, trip_id: str, steps: AsyncGenerator[TripStep]
    ) -> TripEvent | None:
        """Send the steps, and return the last event. None if nothing was run."""
        if run.is_stopped:
            return None
        run.send(TripEvent("started", StartedView(trip_id=trip_id)))
        async for step in steps:
            if view := self._views.make_step(step):
                run.send(TripEvent("step", view))
            if run.is_stopped:
                await steps.aclose()  # saves the step
                await self._agent.correct_list(trip_id)
                break
        saved = await self._agent.read(trip_id)
        view = self._views.make_trip(saved, is_running=False)
        return TripEvent(LAST_EVENTS[saved.status], view)
