"""Run a TripAgent from a normal test, one action at a time."""

import asyncio

from langgraph.checkpoint.memory import InMemorySaver

from app.agent.serializer import make_serializer
from app.agent.trip_agent import SavedTrip, TripAgent, TripStep
from app.models.conversation import DetailsReply, PlaceReply
from app.storage.trip_store import InMemoryTripStore
from tests.helpers.trip_data import CONFIRM, TripWorld


def make_agent(
    world: TripWorld,
    checkpointer: InMemorySaver | None = None,
    store: InMemoryTripStore | None = None,
) -> TripAgent:
    checkpointer = checkpointer or InMemorySaver(serde=make_serializer())
    return TripAgent(world.graph, checkpointer, store or InMemoryTripStore())


def find(store: InMemoryTripStore, trip_id: str) -> tuple[str, str]:
    [trip] = asyncio.run(store.find([trip_id]))
    return trip.title, trip.status


def start(agent: TripAgent, words: str = "2 days in Goa") -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.start(words)]

    return asyncio.run(run())


def reply(agent: TripAgent, trip_id: str, answer: DetailsReply | PlaceReply) -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.reply(trip_id, answer)]

    return asyncio.run(run())


def resume(agent: TripAgent, trip_id: str) -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.resume(trip_id)]

    return asyncio.run(run())


def stop_after(agent: TripAgent, trip_id: str, node: str) -> None:
    """Confirm the trip, and close the connection when this node has finished."""

    async def run() -> None:
        steps = agent.reply(trip_id, CONFIRM)
        async for step in steps:
            if step.node == node:
                await steps.aclose()

    asyncio.run(run())


def change(agent: TripAgent, trip_id: str, words: str = "make day 2 cheaper") -> list[TripStep]:
    async def run() -> list[TripStep]:
        return [step async for step in agent.edit(trip_id, words)]

    return asyncio.run(run())


def finish(agent: TripAgent) -> str:
    """Plan a trip, and return its ID."""
    trip_id = start(agent)[0].trip_id
    reply(agent, trip_id, CONFIRM)
    return trip_id


def read(agent: TripAgent, trip_id: str) -> SavedTrip:
    return asyncio.run(agent.read(trip_id))


def nodes(steps: list[TripStep]) -> list[str]:
    return [step.node for step in steps]
