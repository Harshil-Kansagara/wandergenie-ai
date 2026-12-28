import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import uuid4

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from app.agent.errors import CannotResumeError, TripNotFoundError, UnexpectedReplyError
from app.agent.saved_state import check_state, find_new_fields
from app.agent.state import TripState
from app.agent.trip_graph import TripGraph
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.trip import TripRequest
from app.models.trip_failure import TripFailure

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TripStep:
    """One node that has just finished."""

    trip_id: str
    node: str
    # The fields the node returned. Empty if it changed nothing.
    changes: dict[str, Any]


@dataclass(frozen=True)
class SavedTrip:
    """A trip as it is now."""

    trip_id: str
    state: TripState
    # None when the trip is not waiting for the user.
    question: Question | None
    # It stopped halfway, or it is still running. resume continues it.
    is_unfinished: bool
    # Fields that are newer than the saved trip. The next run saves them.
    new_fields: dict[str, Any]


class TripAgent:
    """Starts trips and continues them. The only class that the script and the API need."""

    def __init__(self, graph: TripGraph, checkpointer: BaseCheckpointSaver) -> None:
        self._graph = graph.build(checkpointer)

    async def start(self, words: str) -> AsyncIterator[TripStep]:
        """Start a trip with a new random ID, and run until a question or the end.

        Gives each step as soon as it is done. A question is not a step: call read for it.
        """
        trip_id = str(uuid4())

        state: TripState = {
            "start_at": "understand",
            "conversation": [HumanMessage(content=words)],
            "question": None,
            "request": TripRequest(),
            "location": None,
            "places": {},
            "forecast": [],
            "days": [],
            "problems": [],
            "first_errors": None,
            "repairs": 0,
            "last_repair_helped": None,
            "calls": [],
            "failure": None,
        }

        async for step in self._run(trip_id, state):
            yield step

    async def reply(
        self, trip_id: str, reply: DetailsReply | PlaceReply
    ) -> AsyncIterator[TripStep]:
        """Answer the question of a trip, and run until the next question or the end.

        Raises TripNotFoundError, or UnexpectedReplyError if the trip is not waiting or its
        question needs the other kind of reply. The trip does not change then.
        """
        saved = await self.read(trip_id)

        if saved.question is None:
            raise UnexpectedReplyError("This trip is not waiting for an answer.")

        if saved.question.kind == "details" and not isinstance(reply, DetailsReply):
            raise UnexpectedReplyError("Please answer the question about your trip.")

        # Text can correct anything, but a skip would not say if the place is right.
        is_skip = isinstance(reply, DetailsReply) and reply.text is None
        if saved.question.kind == "place" and is_skip:
            raise UnexpectedReplyError("Please confirm the trip, or say what to change.")

        async for step in self._run(trip_id, Command(resume=reply, update=saved.new_fields)):
            yield step

    async def resume(self, trip_id: str) -> AsyncIterator[TripStep]:
        """Continue a trip that stopped halfway. Finished steps are kept and not paid for again.

        Raises TripNotFoundError, or CannotResumeError if the trip is waiting for an answer or is
        finished. The trip does not change then.
        """
        saved = await self.read(trip_id)
        if saved.question is not None:
            raise CannotResumeError("This trip is waiting for your answer.")
        if not saved.is_unfinished:
            raise CannotResumeError("This trip is already finished.")

        failure = saved.state["failure"]
        # LangGraph can only continue a run that was interrupted. After a failure that we caught,
        # the run is over, so a new one begins at the step that failed.
        if failure:
            run_input = saved.new_fields | self._start_again(failure)
        else:
            run_input = Command(update=saved.new_fields) if saved.new_fields else None
        async for step in self._run(trip_id, run_input):
            yield step

    async def read(self, trip_id: str) -> SavedTrip:
        """Return a trip without running anything.

        Raises TripNotFoundError, or UnreadableTripError if its data does not fit our types.
        """
        config = {
            "configurable": {
                "thread_id": trip_id,
            }
        }

        snapshot = await self._graph.aget_state(config)

        if not snapshot.values:
            raise TripNotFoundError(f"Trip {trip_id} was not found.")

        new_fields = find_new_fields(snapshot.values)
        question = snapshot.interrupts[0].value if snapshot.interrupts else None
        state = check_state({**snapshot.values, **new_fields}, question)

        return SavedTrip(
            trip_id=trip_id,
            state=state,
            question=question,
            is_unfinished=question is None
            and (bool(snapshot.next) or state["failure"] is not None),
            new_fields=new_fields,
        )

    def _start_again(self, failure: TripFailure) -> dict[str, Any]:
        changes: dict[str, Any] = {
            "start_at": failure.step,
            "failure": None,
            "last_repair_helped": None,  # the round that failed says nothing about the next one
        }
        if failure.step == "draft_day":
            changes["first_errors"] = None  # they were about only a part of the plan
        return changes

    async def _run(
        self,
        trip_id: str,
        input: dict[str, Any] | Command | None,
    ) -> AsyncIterator[TripStep]:
        config = {
            "configurable": {
                "thread_id": trip_id,
            }
        }

        started = monotonic()
        async for part in self._graph.astream(
            input,
            config=config,
            stream_mode=["updates"],
            version="v2",
            # Save each step before the next one starts, so that a crash cannot lose it.
            durability="sync",
        ):
            for node, changes in part["data"].items():
                if node == "__interrupt__":
                    continue

                self._log_step(trip_id, node, monotonic() - started)
                yield TripStep(
                    trip_id=trip_id,
                    node=node,
                    changes=changes or {},
                )
                started = monotonic()  # the caller may have been slow with the last step

    def _log_step(self, trip_id: str, node: str, seconds: float) -> None:
        # Only the start of the ID, because the whole ID is enough to open the trip.
        fields = {"trip": trip_id[:8], "node": node, "seconds": round(seconds, 1)}
        logger.info("Step done", extra={"fields": fields})
