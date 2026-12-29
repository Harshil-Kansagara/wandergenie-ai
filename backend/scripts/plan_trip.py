"""Plan a whole trip in the terminal: answer the questions, and see each step and what it cost.

Run from backend/: uv run python -m scripts.plan_trip "A weekend in Jaipur for 2, we like history"

Then type what you want to change, or "undo". The trip is saved in PostgreSQL: --trip with its ID
opens it again, and continues it if it stopped halfway. Without PostgreSQL the script works too, but
the trip is gone when it ends. Add --debug to see the logs of our own code.

With MODEL=fake it always plans the same weekend in Goa, without a key or network.
"""

import asyncio
import logging
import sys
from argparse import ArgumentParser
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from app.agent.errors import CannotEditError, TripNotFoundError, UnreadableTripError
from app.agent.serializer import make_serializer
from app.agent.state import TripState
from app.agent.trip_agent import SavedTrip, TripAgent, TripStep, create_trip_id
from app.core.config import Settings, get_settings
from app.core.logging import LoggingConfigurator
from app.core.trip_agent_factory import TripAgentFactory
from app.models.conversation import DetailsReply, PlaceReply
from app.storage.database import Database
from app.storage.errors import DatabaseError
from app.storage.trip_store import InMemoryTripStore, TripStore
from scripts.trip_text import write_cost, write_plan, write_step, write_stop

REQUEST = "A weekend in Goa for 2 vegetarians who like history and beaches"
PLACE_CREDITS = "Powered by Geoapify. © OpenStreetMap contributors."
WEATHER_CREDITS = "Weather data by Open-Meteo.com."

Ask = Callable[[str], str]
YES = {"", "y", "yes", "ok"}  # "" is only Enter
NO = {"n", "no"}


@dataclass(frozen=True)
class Options:
    """What the user typed after the name of the script."""

    words: str = REQUEST
    trip_id: str | None = None
    debug: bool = False


@dataclass(frozen=True)
class Storage:
    checkpointer: BaseCheckpointSaver
    store: TripStore
    # False if the trips are lost when the script ends.
    is_saved: bool


def create_memory_storage() -> Storage:
    return Storage(InMemorySaver(serde=make_serializer()), InMemoryTripStore(), is_saved=False)


@asynccontextmanager
async def open_storage(url: SecretStr, is_required: bool) -> AsyncIterator[Storage]:
    """Use PostgreSQL, or memory if it does not work.

    is_required: a saved trip is needed, so raise DatabaseError instead.
    """
    async with AsyncExitStack() as stack:
        try:
            database = await stack.enter_async_context(Database(url))
            await database.check_tables()
            checkpointer = database.create_checkpointer(make_serializer())
            storage = Storage(checkpointer, database.create_trip_store(), is_saved=True)
        except DatabaseError as error:
            if is_required:
                raise
            print(f"This trip will not be saved. {error}\n")
            storage = create_memory_storage()
        yield storage


def create_agent_factory(settings: Settings) -> TripAgentFactory:
    try:
        return TripAgentFactory(settings)
    except ValueError as error:  # MODEL is not allowed, or its key is missing
        sys.exit(f"Error: {error}")


def ask_user(trip: SavedTrip, ask: Ask) -> DetailsReply | PlaceReply:
    """Show the question, and turn what the user types into a reply."""
    print(f"\n{trip.question.text}")
    if trip.question.kind == "details":
        return DetailsReply(text=ask("Your answer, or Enter to skip: ").strip() or None)

    if trip.state["location"]:
        typed = ask("Enter or yes to confirm, or type what to change: ").strip()
        if typed.casefold() in YES:
            return PlaceReply(new_destination=None)
        if typed.casefold() not in NO:
            return DetailsReply(text=typed)

    # "yes" and "no" say nothing about the change, so they are not worth a model call.
    while (typed := ask("What should we change? ").strip()).casefold() in YES | NO:
        pass
    return DetailsReply(text=typed)


async def show_steps(steps: AsyncIterator[TripStep]) -> None:
    async for step in steps:
        if text := write_step(step):
            print(f"  {text}")


async def finish_plan(agent: TripAgent, trip_id: str, ask: Ask) -> SavedTrip:
    """Ask each question until the trip is finished, or stopped halfway."""
    while (trip := await agent.read(trip_id)).question is not None:
        reply = ask_user(trip, ask)
        await show_steps(await agent.reply(trip_id, trip.question_id, reply))
    return trip


async def plan_trip(agent: TripAgent, words: str, ask: Ask, is_saved: bool) -> SavedTrip:
    """Plan a new trip. Its ID is shown first, so that it is known if the script is stopped."""
    trip_id = create_trip_id()
    steps = await agent.start(trip_id, words)
    if is_saved:
        print(f"  {write_open_command(trip_id)}")
    await show_steps(steps)
    return await finish_plan(agent, trip_id, ask)


async def open_trip(agent: TripAgent, trip_id: str, ask: Ask) -> SavedTrip:
    """Continue a saved trip where it stopped. A finished one is only opened."""
    trip = await agent.read(trip_id)
    if trip.is_unfinished:
        print("Continuing where it stopped.\n")
        await show_steps(await agent.resume(trip_id))
    return await finish_plan(agent, trip_id, ask)


async def change_trip(agent: TripAgent, trip: SavedTrip, ask: Ask, is_saved: bool) -> SavedTrip:
    """Change the plan as often as the user wants. Return the trip as it is then."""
    # Only a finished plan can be changed. When only a change stopped, the plan is finished.
    while not trip.is_unfinished or trip.state["edit"]:
        options = ['"undo" to go back', "Enter to finish"]
        if trip.is_unfinished:
            options.insert(0, '"continue" to try again')
        typed = ask(f"\nWhat should we change? ({', '.join(options)}): ").strip()
        command = typed.casefold()
        if command in NO | {""}:
            break
        if command in YES:
            continue

        before = trip.state
        try:
            if command == "undo":
                await agent.undo(trip.trip_id)
            elif command == "continue" and trip.is_unfinished:
                await show_steps(await agent.resume(trip.trip_id))
            else:
                await show_steps(await agent.edit(trip.trip_id, typed))
        except CannotEditError as error:
            print(error)
            continue
        trip = await agent.read(trip.trip_id)
        show_change(before, trip.state, is_saved)
    return trip


def show_change(before: TripState, after: TripState, is_saved: bool) -> None:
    """Show the notes, and the plan only if it is different."""
    notes = [write_stop(after, is_saved), *after["edit_notes"]]
    if lines := [note for note in notes if note]:
        print("\n" + "\n".join(lines))
    if (before["days"], before["request"]) != (after["days"], after["request"]):
        print(f"{write_plan(after)}\n\n{PLACE_CREDITS}")


def write_open_command(trip_id: str) -> str:
    return f"To open this trip again: uv run python -m scripts.plan_trip --trip {trip_id}"


async def use_trip(agent: TripAgent, options: Options, storage: Storage, ask: Ask) -> None:
    """Plan or open a trip, let the user change it, and show what it cost."""
    if options.trip_id:
        trip = await open_trip(agent, options.trip_id, ask)
    else:
        print(f"{options.words}\n")
        trip = await plan_trip(agent, options.words, ask, storage.is_saved)

    if stopped := write_stop(trip.state, storage.is_saved):
        print(f"\n{stopped}")
    print(f"{write_plan(trip.state)}\n\n{PLACE_CREDITS}")
    trip = await change_trip(agent, trip, ask, storage.is_saved)
    print(f"\n{write_cost(trip.state)}")
    if storage.is_saved:
        print(f"\n{write_open_command(trip.trip_id)}")


async def run(settings: Settings, options: Options, storage: Storage, ask: Ask) -> None:
    """Use the model in MODEL."""
    is_sample = settings.model == "fake"
    if is_sample:
        print(
            "MODEL=fake: prepared answers and invented weather. It only knows Goa, and a change "
            "always starts day 2 later.\n"
        )
    agent_factory = create_agent_factory(settings)
    try:
        agent = agent_factory.create(storage.checkpointer, storage.store)
        await use_trip(agent, options, storage, ask)
    finally:
        await agent_factory.close()
    if not is_sample:
        print(WEATHER_CREDITS)


async def start(settings: Settings, options: Options) -> None:
    is_required = options.trip_id is not None
    async with open_storage(settings.database_url, is_required) as storage:
        await run(settings, options, storage, ask=input)


def read_arguments(arguments: Sequence[str]) -> Options:
    parser = ArgumentParser(prog="plan_trip", description="Plan a trip, or change a saved one.")
    parser.add_argument("words", nargs="*", help="what you want, in your own words")
    parser.add_argument("--trip", metavar="ID", help="open a saved trip")
    parser.add_argument("--debug", action="store_true", help="show the logs of our own code")
    found = parser.parse_intermixed_args(arguments)
    if found.trip and found.words:
        parser.error("use --trip without words. You can change the trip after it is opened.")
    return Options(" ".join(found.words) or REQUEST, found.trip, found.debug)


def set_log_levels(debug: bool) -> None:
    """Show only warnings, because the steps already say what happens."""
    logging.getLogger().setLevel(logging.WARNING)
    # Only our own code, because other libraries can write whole prompts at DEBUG.
    logging.getLogger("app").setLevel(logging.DEBUG if debug else logging.NOTSET)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # place names can be in any script
    options = read_arguments(sys.argv[1:])
    settings = get_settings()
    LoggingConfigurator(settings).configure()
    set_log_levels(options.debug)
    try:
        # psycopg does not work with the default event loop of Windows.
        asyncio.run(start(settings, options), loop_factory=asyncio.SelectorEventLoop)
    except (DatabaseError, TripNotFoundError, UnreadableTripError) as error:
        sys.exit(f"Error: {error}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")


if __name__ == "__main__":
    main()
