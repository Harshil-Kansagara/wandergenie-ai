from collections.abc import AsyncIterator, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.api.visitor_reader import VisitorReader
from app.models.trip_action import NewTrip, TripAnswer, TripChange, TripIds
from app.models.trip_view import ListedTripView, TripView
from app.services.trip_runs import TripRun, TripRuns


class TripController:
    """Exposes /api/trips. There is no endpoint for all trips, because there is no login.

    Starting, answering, editing and resuming a trip answer with a stream of events.
    """

    def __init__(self, runs: TripRuns, visitors: VisitorReader) -> None:
        self._runs = runs
        self._visitors = visitors
        self.router = APIRouter(prefix="/api/trips", tags=["trips"])
        self._add_stream("", self.start)
        self._add_stream("/{trip_id}/reply", self.reply)
        self._add_stream("/{trip_id}/edit", self.edit)
        self._add_stream("/{trip_id}/resume", self.resume)
        self.router.add_api_route("/list", self.find, methods=["POST"])
        self.router.add_api_route("/{trip_id}", self.read, methods=["GET"])
        self.router.add_api_route("/{trip_id}/undo", self.undo, methods=["POST"])
        self.router.add_api_route(
            "/{trip_id}", self.delete, methods=["DELETE"], status_code=status.HTTP_204_NO_CONTENT
        )

    async def start(self, body: NewTrip, request: Request) -> AsyncIterator[TripRun]:
        with await self._runs.start(body.text, self._visitors.read(request)) as run:
            yield run

    async def reply(
        self, trip_id: str, body: TripAnswer, request: Request
    ) -> AsyncIterator[TripRun]:
        visitor = self._visitors.read(request)
        with await self._runs.reply(trip_id, body.question_id, body.to_reply(), visitor) as run:
            yield run

    async def edit(
        self, trip_id: str, body: TripChange, request: Request
    ) -> AsyncIterator[TripRun]:
        with await self._runs.edit(trip_id, body.text, self._visitors.read(request)) as run:
            yield run

    async def resume(self, trip_id: str, request: Request) -> AsyncIterator[TripRun]:
        with await self._runs.resume(trip_id, self._visitors.read(request)) as run:
            yield run

    async def undo(self, trip_id: str) -> TripView:
        return await self._runs.undo(trip_id)

    async def read(self, trip_id: str) -> TripView:
        return await self._runs.read(trip_id)

    async def find(self, body: TripIds) -> list[ListedTripView]:
        """Return the trips that still exist, the last changed first."""
        return await self._runs.find(body.trip_ids)

    async def delete(self, trip_id: str) -> None:
        await self._runs.delete(trip_id)

    def _add_stream(self, path: str, open_run: Callable[..., AsyncIterator[TripRun]]) -> None:
        """Add an endpoint that sends the events of a run.

        open_run is a dependency, because its errors must come before the stream: afterwards the
        status is already 200. FastAPI also closes it when the browser leaves.
        """

        async def stream(
            run: Annotated[TripRun, Depends(open_run)],
        ) -> AsyncIterator[ServerSentEvent]:
            async for event in run.events():
                yield ServerSentEvent(event=event.name, data=event.data)

        self.router.add_api_route(
            path,
            stream,
            methods=["POST"],
            response_class=EventSourceResponse,
            name=open_run.__name__,
        )
