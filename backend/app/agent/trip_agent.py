import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from app.agent.errors import (
    CannotEditError,
    CannotResumeError,
    TripNotFoundError,
    UnexpectedReplyError,
)
from app.agent.plan_versions import read_version
from app.agent.saved_state import check_state, find_new_fields
from app.agent.state import TripState
from app.agent.trip_graph import TripGraph
from app.agent.trip_title import write_title
from app.enums.trip_status import TripStatus
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.edit import Edit
from app.models.trip import TripRequest
from app.models.trip_failure import TripFailure
from app.models.trip_summary import TripSummary
from app.storage.trip_store import TripStore

logger = logging.getLogger(__name__)

# Before the plan. Each one is a model call that no daily limit counts.
MAX_TYPED_ANSWERS = 5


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
    # New for each question, so that an old answer is not used for the next one.
    question_id: str | None
    # It stopped halfway, or it is still running. resume continues it.
    is_unfinished: bool
    # Fields that are newer than the saved trip. The next run saves them.
    new_fields: dict[str, Any]

    @property
    def status(self) -> TripStatus:
        if self.question is not None:
            return TripStatus.WAITING
        return TripStatus.UNFINISHED if self.is_unfinished else TripStatus.FINISHED


def create_trip_id() -> str:
    """Return a random ID. It is enough to open a trip, so nobody may be able to guess it."""
    return str(uuid4())


def is_trip_id(text: str) -> bool:
    """Tell whether this could be an ID, exactly as create_trip_id writes it."""
    try:
        return str(UUID(text)) == text
    except ValueError:
        return False


class TripAgent:
    """Starts trips and continues them. The only class that the script and the API need.

    start, reply, edit and resume first check if the action is possible, and raise an error if
    not. Then they return the steps. Nothing runs before the first step is asked for. Close the
    steps to stop early, and resume continues after the last step that was given.
    """

    def __init__(
        self, graph: TripGraph, checkpointer: BaseCheckpointSaver, store: TripStore
    ) -> None:
        """checkpointer: saves the whole trip. store: the list of trips."""
        self._graph = graph.build(checkpointer)
        self._checkpointer = checkpointer
        self._store = store

    async def start(self, trip_id: str, words: str) -> AsyncGenerator[TripStep]:
        """Start a trip, and run until a question or the end.

        trip_id: from create_trip_id. A question is not a step: call read for it.
        """
        await self._store.check()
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
            "edit": None,
            "edit_notes": [],
            "unwanted": set(),
            "previous": None,
        }

        return self._start(trip_id, state)

    async def _start(self, trip_id: str, state: TripState) -> AsyncGenerator[TripStep]:
        # Before the first step is saved, so that every saved trip is in the list.
        await self._store.add(trip_id, write_title(state["request"]))
        async with aclosing(self._run(trip_id, state)) as steps:
            async for step in steps:
                yield step

    async def reply(
        self, trip_id: str, question_id: str, reply: DetailsReply | PlaceReply
    ) -> AsyncGenerator[TripStep]:
        """Answer the question of a trip, and run until the next question or the end.

        Raises TripNotFoundError, or UnexpectedReplyError if the trip is not waiting, now asks
        another question, or needs the other kind of reply. The trip does not change then.
        """
        saved = await self.read(trip_id)

        if saved.question is None:
            raise UnexpectedReplyError("This trip is not waiting for an answer.")

        if question_id != saved.question_id:
            raise UnexpectedReplyError(
                "This question is already answered. Please look at the trip again."
            )

        if saved.question.kind == "details" and not isinstance(reply, DetailsReply):
            raise UnexpectedReplyError("Please answer the question about your trip.")

        # Text can correct anything, but a skip would not say if the place is right.
        is_skip = isinstance(reply, DetailsReply) and reply.text is None
        if saved.question.kind == "place" and is_skip:
            raise UnexpectedReplyError("Please confirm the trip, or say what to change.")

        if self._is_typed(reply) and self._count_typed(saved) >= MAX_TYPED_ANSWERS:
            raise UnexpectedReplyError(
                f"You can type at most {MAX_TYPED_ANSWERS} answers for one trip. Please continue "
                "without typing, or start a new trip."
            )

        return self._continue(saved, Command(resume=reply, update=saved.new_fields))

    async def edit(self, trip_id: str, words: str) -> AsyncGenerator[TripStep]:
        """Change one part of a finished plan. What was changed or refused is in edit_notes.

        Replaces an earlier edit that stopped halfway. Raises TripNotFoundError, or
        CannotEditError if the trip is not finished. The trip does not change then.
        """
        saved = await self.read(trip_id)
        self._check_plan_is_finished(saved)
        if not words.strip():
            raise CannotEditError("Please say what you want to change.")

        changes = {
            "start_at": "read_edit",
            "edit": Edit(words=words.strip()),
            "edit_notes": [],
            "failure": None,
        }
        return self._continue(saved, saved.new_fields | changes)

    async def undo(self, trip_id: str) -> SavedTrip:
        """Go back to the plan before the last change, without a model. A second undo returns it.

        A change that stopped halfway is only cancelled, because it did not change the plan yet.
        Raises TripNotFoundError, or CannotEditError if there is nothing to undo.
        """
        saved = await self.read(trip_id)
        self._check_plan_is_finished(saved)
        previous = saved.state["previous"]
        if saved.is_unfinished:
            changes = {"edit_notes": ["The change that stopped halfway was cancelled."]}
        elif previous is None:
            raise CannotEditError("There is no change to undo.")
        else:
            changes = {**dict(previous), "previous": read_version(saved.state), "edit_notes": []}

        # As the last step of an edit, so that nothing runs after it.
        await self._graph.aupdate_state(
            self._config(trip_id),
            saved.new_fields | changes | {"edit": None, "failure": None},
            as_node="finish_edit",
        )
        saved = await self.read(trip_id)
        await self._update_list(saved, saved.status)
        return saved

    async def resume(self, trip_id: str) -> AsyncGenerator[TripStep]:
        """Continue a trip that stopped halfway. Finished steps are kept and not paid for again.

        Raises TripNotFoundError, or CannotResumeError if the trip is waiting for an answer or is
        finished. The trip does not change then.
        """
        saved = await self.read(trip_id)
        if saved.question is not None:
            raise CannotResumeError("This trip is waiting for your answer.")
        if not saved.is_unfinished:
            # The list can be behind, if the app stopped just after the last step.
            await self._update_list(saved, saved.status)
            raise CannotResumeError("This trip is already finished.")

        failure = saved.state["failure"]
        # LangGraph can only continue a run that was interrupted. After a failure that we caught,
        # the run is over, so a new one begins at the step that failed.
        if failure:
            run_input = saved.new_fields | self._start_again(failure)
        else:
            run_input = Command(update=saved.new_fields) if saved.new_fields else None
        return self._continue(saved, run_input)

    async def read(self, trip_id: str) -> SavedTrip:
        """Return a trip without running anything.

        Raises TripNotFoundError, or UnreadableTripError if its data does not fit our types.
        """
        self._check_id(trip_id)
        snapshot = await self._graph.aget_state(self._config(trip_id))

        if not snapshot.values:
            raise TripNotFoundError

        new_fields = find_new_fields(snapshot.values)
        interrupt = snapshot.interrupts[0] if snapshot.interrupts else None
        question = interrupt and interrupt.value
        state = check_state({**snapshot.values, **new_fields}, question)

        return SavedTrip(
            trip_id=trip_id,
            state=state,
            question=question,
            question_id=interrupt and interrupt.id,
            is_unfinished=question is None
            and (bool(snapshot.next) or state["failure"] is not None),
            new_fields=new_fields,
        )

    async def find(self, trip_ids: list[str]) -> list[TripSummary]:
        """Return the trips that exist, the last changed first."""
        return await self._store.find([id_ for id_ in trip_ids if is_trip_id(id_)])

    async def correct_list(self, trip_id: str) -> None:
        """Save the status in the list, after a run was closed early."""
        saved = await self.read(trip_id)
        await self._update_list(saved, saved.status)

    async def delete(self, trip_id: str) -> None:
        """Delete everything about a trip, also if it cannot be read any more.

        Raises TripNotFoundError.
        """
        self._check_id(trip_id)
        # The list last: if this stops halfway, the trip is still there to delete again.
        await self._checkpointer.adelete_thread(trip_id)
        if not await self._store.delete(trip_id):
            raise TripNotFoundError

    def _check_id(self, trip_id: str) -> None:
        """The ID comes from the browser, and PostgreSQL refuses some characters."""
        if not is_trip_id(trip_id):
            raise TripNotFoundError

    def _is_typed(self, reply: DetailsReply | PlaceReply) -> bool:
        words = reply.text if isinstance(reply, DetailsReply) else reply.new_destination
        return words is not None

    def _count_typed(self, saved: SavedTrip) -> int:
        messages = saved.state["conversation"]
        # The first message is the request itself.
        return sum(isinstance(message, HumanMessage) for message in messages) - 1

    def _check_plan_is_finished(self, saved: SavedTrip) -> None:
        if saved.question is not None:
            raise CannotEditError("This trip is waiting for your answer. Please answer it first.")
        # When only an edit stopped, the plan itself is finished.
        if saved.is_unfinished and saved.state["edit"] is None:
            raise CannotEditError("This trip is not finished yet. Please continue it first.")

    async def _continue(
        self, saved: SavedTrip, input: dict[str, Any] | Command | None
    ) -> AsyncGenerator[TripStep]:
        # If this run is lost, the list already says that it did not finish.
        await self._update_list(saved, TripStatus.UNFINISHED)
        async with aclosing(self._run(saved.trip_id, input)) as steps:
            async for step in steps:
                yield step

    async def _update_list(self, saved: SavedTrip, status: TripStatus) -> None:
        await self._store.update(saved.trip_id, write_title(saved.state["request"]), status)

    def _start_again(self, failure: TripFailure) -> dict[str, Any]:
        changes: dict[str, Any] = {
            "start_at": failure.step,
            "failure": None,
        }
        if failure.step == "check":
            changes["last_repair_helped"] = None  # the round that failed was not a real try
        if failure.step == "draft_day":
            changes["first_errors"] = None  # they were about only a part of the plan
        return changes

    async def _run(
        self,
        trip_id: str,
        input: dict[str, Any] | Command | None,
    ) -> AsyncGenerator[TripStep]:
        started = monotonic()
        parts = self._graph.astream(
            input,
            config=self._config(trip_id),
            stream_mode=["updates"],
            version="v2",
            # Save each step before the next one starts, so that a crash cannot lose it.
            durability="sync",
        )
        # Python closes a loop that stopped early only later, and LangGraph could still be saving
        # then. aclosing waits until it is done.
        async with aclosing(parts):
            async for part in parts:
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

        await self.correct_list(trip_id)

    def _config(self, trip_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": trip_id}}

    def _log_step(self, trip_id: str, node: str, seconds: float) -> None:
        # Only the start of the ID, because the whole ID is enough to open the trip.
        fields = {"trip": trip_id[:8], "node": node, "seconds": round(seconds, 1)}
        logger.info("Step done", extra={"fields": fields})
