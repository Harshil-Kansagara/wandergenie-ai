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
from datetime import UTC, date, datetime

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from app.agent.day_planner import DayPlanner
from app.agent.day_prompt_writer import DayPromptWriter
from app.agent.edit_reader import EditReader
from app.agent.edit_rules import EditRules
from app.agent.edit_steps import EditSteps
from app.agent.errors import CannotEditError, TripNotFoundError, UnreadableTripError
from app.agent.place_picker import PlacePicker
from app.agent.plan_changer import PlanChanger
from app.agent.plan_repairer import PlanRepairer
from app.agent.request_reader import RequestReader
from app.agent.serializer import make_serializer
from app.agent.state import TripState
from app.agent.trip_agent import SavedTrip, TripAgent, TripStep
from app.agent.trip_graph import TripGraph
from app.agent.trip_questions import TripQuestions
from app.agent.wish_rules import WishRules
from app.checks.budget_check import BudgetCheck
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.diet_check import DietCheck
from app.checks.known_places_check import KnownPlacesCheck
from app.checks.opening_hours_check import OpeningHoursCheck
from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_checker import PlanChecker
from app.checks.stop_count_check import StopCountCheck
from app.checks.travel_time_check import TravelTimeCheck
from app.checks.weather_check import WeatherCheck
from app.core.application import HTTP_TIMEOUT_SECONDS
from app.core.cache import CacheFactory
from app.core.config import Settings, get_settings
from app.core.logging import LoggingConfigurator
from app.llm.chat_model_factory import ChatModelFactory
from app.llm.fake_chat_model import FakeChatModel
from app.llm.model_client import ModelClient
from app.llm.structured_model import StructuredModel
from app.models.conversation import DetailsReply, PlaceReply
from app.storage.database import Database
from app.storage.errors import DatabaseError
from app.storage.trip_store import InMemoryTripStore, TripStore
from app.travel.place_mapper import PlaceMapper
from app.travel.place_ranker import PlaceRanker
from app.travel.place_source import GeoapifyPlaceSource, InMemoryPlaceSource, PlaceSource
from app.travel.weather_source import InMemoryWeatherSource, OpenMeteoWeatherSource, WeatherSource
from scripts import goa_sample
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
            checkpointer = await database.create_checkpointer(make_serializer())
            storage = Storage(checkpointer, database.create_trip_store(), is_saved=True)
        except DatabaseError as error:
            if is_required:
                raise
            print(f"This trip will not be saved. {error}\n")
            storage = create_memory_storage()
        yield storage


def create_agent(
    model: StructuredModel,
    place_source: PlaceSource,
    weather_source: WeatherSource,
    storage: Storage,
) -> TripAgent:
    """Connect the real classes."""
    estimator, hours_reader = CostEstimator(COSTS), OpeningHoursReader()
    planner = DayPlanner(model, PlacePicker(hours_reader, estimator), DayPromptWriter(estimator))
    checker = PlanChecker(
        [
            KnownPlacesCheck(),
            StopCountCheck(),
            OpeningHoursCheck(hours_reader),
            DietCheck(),
            TravelTimeCheck(),
            WeatherCheck(),
            BudgetCheck(estimator),
        ]
    )
    repairer = PlanRepairer(planner, checker, estimator)
    edit_steps = EditSteps(
        reader=EditReader(model, date.today),
        rules=EditRules(date.today),
        changer=PlanChanger(place_source, weather_source),
        planner=planner,
        wish_rules=WishRules(checker, estimator),
        checker=checker,
        repairer=repairer,
        now=lambda: datetime.now(UTC),
    )
    graph = TripGraph(
        reader=RequestReader(model, today=date.today),
        questions=TripQuestions(date.today, estimator),
        place_source=place_source,
        weather_source=weather_source,
        planner=planner,
        checker=checker,
        repairer=repairer,
        edit_steps=edit_steps,
        now=lambda: datetime.now(UTC),
    )
    return TripAgent(graph, storage.checkpointer, storage.store)


def create_sample_agent(settings: Settings, storage: Storage) -> TripAgent:
    """For MODEL=fake: prepared answers about the places in goa_sample."""
    profile = ChatModelFactory(settings).profile
    answers = goa_sample.make_answers(date.today())
    return create_agent(
        StructuredModel(ModelClient(FakeChatModel(answers=answers), profile), profile),
        InMemoryPlaceSource({"goa": goa_sample.GOA}, {goa_sample.GOA.place_id: goa_sample.PLACES}),
        InMemoryWeatherSource(goa_sample.make_weather(date.today())),
        storage,
    )


def create_model(settings: Settings) -> StructuredModel:
    try:
        factory = ChatModelFactory(settings)
        return StructuredModel(ModelClient(factory.create(), factory.profile), factory.profile)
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
        await show_steps(agent.reply(trip_id, ask_user(trip, ask)))
    return trip


async def plan_trip(agent: TripAgent, words: str, ask: Ask, is_saved: bool) -> SavedTrip:
    """Plan a new trip. Its ID is shown first, so that it is known if the script is stopped."""
    trip_id = None
    async for step in agent.start(words):
        if trip_id is None and is_saved:
            print(f"  {write_open_command(step.trip_id)}")
        trip_id = step.trip_id
        if text := write_step(step):
            print(f"  {text}")
    return await finish_plan(agent, trip_id, ask)


async def open_trip(agent: TripAgent, trip_id: str, ask: Ask) -> SavedTrip:
    """Continue a saved trip where it stopped. A finished one is only opened."""
    trip = await agent.read(trip_id)
    if trip.is_unfinished:
        print("Continuing where it stopped.\n")
        await show_steps(agent.resume(trip_id))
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
                await show_steps(agent.resume(trip.trip_id))
            else:
                await show_steps(agent.edit(trip.trip_id, typed))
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
    if settings.model == "fake":
        print(
            "MODEL=fake: prepared answers and invented weather. It only knows Goa, and with every "
            "change day 2 starts later.\n"
        )
        await use_trip(create_sample_agent(settings, storage), options, storage, ask)
        return

    model = create_model(settings)
    cache = CacheFactory(settings).create()
    try:
        async with httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_SECONDS, headers={"User-Agent": "WanderGenie-AI"}
        ) as client:
            places = GeoapifyPlaceSource(
                client, cache, PlaceMapper(), PlaceRanker(), settings.geoapify_api_key
            )
            weather = OpenMeteoWeatherSource(client, cache)
            await use_trip(create_agent(model, places, weather, storage), options, storage, ask)
    finally:
        await cache.close()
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
