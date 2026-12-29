"""Plan a whole trip in the terminal: answer the questions, and see each step and what it cost.

Run from backend/: uv run python -m scripts.plan_trip "A weekend in Jaipur for 2, we like history"

Add --debug to see the logs of our own code too.

With MODEL=fake it always plans the same weekend in Goa, without a key or network.
"""

import asyncio
import logging
import math
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime

import httpx
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.day_planner import DayPlanner
from app.agent.day_prompt_writer import DayPromptWriter
from app.agent.edit_reader import EditReader
from app.agent.edit_rules import EditRules
from app.agent.edit_steps import EditSteps
from app.agent.failure_text import write_failure
from app.agent.place_picker import PlacePicker
from app.agent.plan_changer import PlanChanger
from app.agent.plan_repairer import PlanRepairer
from app.agent.prompts import write_date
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
from app.checks.plan_context import PlanContext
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
from app.models.daily_weather import DailyWeather
from app.models.plan import Problem
from app.storage.trip_store import InMemoryTripStore
from app.travel.place_mapper import PlaceMapper
from app.travel.place_ranker import PlaceRanker
from app.travel.place_source import GeoapifyPlaceSource, InMemoryPlaceSource, PlaceSource
from app.travel.weather_source import InMemoryWeatherSource, OpenMeteoWeatherSource, WeatherSource
from scripts import goa_sample

REQUEST = "A weekend in Goa for 2 vegetarians who like history and beaches"
PLACE_CREDITS = "Powered by Geoapify. © OpenStreetMap contributors."
WEATHER_CREDITS = "Weather data by Open-Meteo.com."

Ask = Callable[[str], str]
YES = {"", "y", "yes", "ok"}  # "" is only Enter
NO = {"n", "no"}


def create_agent(
    model: StructuredModel, place_source: PlaceSource, weather_source: WeatherSource
) -> TripAgent:
    """Connect the real classes. The trips are lost when the script ends."""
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
    return TripAgent(graph, InMemorySaver(serde=make_serializer()), InMemoryTripStore())


def create_sample_agent(settings: Settings) -> TripAgent:
    """For MODEL=fake: prepared answers about the places in goa_sample."""
    profile = ChatModelFactory(settings).profile
    answers = goa_sample.make_answers(date.today())
    return create_agent(
        StructuredModel(ModelClient(FakeChatModel(answers=answers), profile), profile),
        InMemoryPlaceSource({"goa": goa_sample.GOA}, {goa_sample.GOA.place_id: goa_sample.PLACES}),
        InMemoryWeatherSource(goa_sample.make_weather(date.today())),
    )


def create_model(settings: Settings) -> StructuredModel:
    try:
        factory = ChatModelFactory(settings)
        return StructuredModel(ModelClient(factory.create(), factory.profile), factory.profile)
    except ValueError as error:  # MODEL is not allowed, or its key is missing
        sys.exit(f"Error: {error}")


def write_problem(problem: Problem) -> str:
    return f"Day {problem.day}: {problem.message}" if problem.day else problem.message


def write_step(step: TripStep) -> str | None:
    """Say what one step did, or return None if the user does not need to know."""
    changes = step.changes
    if changes.get("failure"):
        return None  # shown with the plan
    match step.node:
        case "understand":
            return "Read your request"
        case "find_location" if changes["location"]:
            return f"Found {changes['location'].full_name}"
        case "get_travel_data" if "places" in changes:
            return (
                f"Found {len(changes['places'])} places, "
                f"and the weather for {len(changes['forecast'])} days"
            )
        case "draft_day":
            return f"Planned day {len(changes['days'])}"
        case "check":
            errors = [problem for problem in changes["problems"] if problem.severity == "error"]
            noun = "error" if len(errors) == 1 else "errors"
            lines = [f"Checked the plan: {len(errors) or 'no'} {noun}", *map(write_problem, errors)]
            return "\n    ".join(lines)
        case "repair":
            return "Repaired the plan" if changes["last_repair_helped"] else "No better plan found"
    return None


def write_weather(weather: DailyWeather | None) -> str:
    if weather is None:
        return "no forecast yet"
    return (
        f"{weather.min_celsius:.0f} to {weather.max_celsius:.0f} °C, "
        f"{weather.rain_mm:.0f} mm of rain"
    )


def write_trip_cost(state: TripState) -> str | None:
    """Return the estimate, or None if there is no plan or a price or the group size is unknown."""
    request, location = state["request"], state["location"]
    if not state["days"] or location is None:
        return None
    context = PlanContext(request, location, state["days"], state["places"], weather={})
    total = CostEstimator(COSTS).total(context)
    if total is None:
        return None
    total, budget = math.ceil(total), request.budget_inr
    is_over = budget is not None and total > budget
    share = f" of your ₹{budget:,}" if budget and not is_over else ""
    text = (
        f"Estimated cost: about ₹{total:,}{share} for food, entry fees and local travel, "
        "without flights and hotels."
    )
    if is_over:
        text += f" That is ₹{total - budget:,} over your budget of ₹{budget:,}."
    return text


def write_plan(state: TripState) -> str:
    """Return the days, and what the user should know about them."""
    lines: list[str] = []
    if state["failure"]:
        reason = write_failure(state["failure"], datetime.now(UTC), is_saved=False)
        lines.append(f"\nPlanning stopped early: {reason}")

    forecast = {weather.date: weather for weather in state["forecast"]}
    for number, day in enumerate(state["days"], start=1):
        weather = write_weather(forecast.get(day.date))
        lines.append(f"\nDay {number}, {write_date(day.date)} ({weather})")
        for stop in day.stops:
            place = state["places"].get(stop.place_id)
            name = f"{place.name} ({place.kind.replace('_', ' ')})" if place else "Unknown place"
            lines.append(
                f"  {stop.start:%H:%M}-{stop.end:%H:%M}  {name}\n               {stop.reason}"
            )

    for title, severity in (("Not solved", "error"), ("Please note", "warning")):
        found = [write_problem(p) for p in state["problems"] if p.severity == severity]
        if found:
            lines.append(f"\n{title}:\n" + "\n".join(f"- {text}" for text in found))

    if cost := write_trip_cost(state):
        lines.append(f"\n{cost}")
    return "\n".join(lines)


def write_cost(state: TripState) -> str:
    """Add up every call, also the failed ones."""
    calls = state["calls"]
    tokens = [
        [count for count in counts if count is not None]
        for counts in ([c.input_tokens for c in calls], [c.output_tokens for c in calls])
    ]
    known = f"{sum(tokens[0]):,} in, {sum(tokens[1]):,} out" if any(tokens) else "not reported"
    return "\n".join(
        [
            f"Requests: {sum(call.requests for call in calls)}",
            f"Tokens: {known}",
            f"Model time: {sum(call.seconds for call in calls):.1f} s, "
            f"and {sum(call.waited_seconds for call in calls):.1f} s waiting to try again",
            f"Errors in the first check: {len(state['first_errors'] or [])}",
            f"Repair rounds: {state['repairs']}",
        ]
    )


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


async def plan_trip(agent: TripAgent, words: str, ask: Ask) -> TripState:
    """Show each step and ask each question until the trip is finished."""
    steps = agent.start(words)
    while True:
        async for step in steps:
            trip_id = step.trip_id
            if text := write_step(step):
                print(f"  {text}")
        trip = await agent.read(trip_id)
        if trip.question is None:
            return trip.state
        steps = agent.reply(trip_id, ask_user(trip, ask))


async def run(settings: Settings, words: str, ask: Ask) -> None:
    """Plan with the model in MODEL, and show the result."""
    print(f"{words}\n")
    if settings.model == "fake":
        print("MODEL=fake: prepared answers and invented weather. It only knows Goa.\n")
        state = await plan_trip(create_sample_agent(settings), words, ask)
    else:
        model = create_model(settings)
        cache = CacheFactory(settings).create()
        try:
            async with httpx.AsyncClient(
                timeout=HTTP_TIMEOUT_SECONDS, headers={"User-Agent": "WanderGenie-AI"}
            ) as client:
                places = GeoapifyPlaceSource(
                    client, cache, PlaceMapper(), PlaceRanker(), settings.geoapify_api_key
                )
                agent = create_agent(model, places, OpenMeteoWeatherSource(client, cache))
                state = await plan_trip(agent, words, ask)
        finally:
            await cache.close()
    print(f"{write_plan(state)}\n\n{write_cost(state)}\n\n{PLACE_CREDITS}")
    if settings.model != "fake":
        print(WEATHER_CREDITS)


def read_arguments(arguments: list[str]) -> tuple[str, bool]:
    """Return the words about the trip, and if --debug is on."""
    words = " ".join(argument for argument in arguments if argument != "--debug")
    return words or REQUEST, "--debug" in arguments


def set_log_levels(debug: bool) -> None:
    """Show only warnings, because the steps already say what happens."""
    logging.getLogger().setLevel(logging.WARNING)
    # Only our own code, because other libraries can write whole prompts at DEBUG.
    logging.getLogger("app").setLevel(logging.DEBUG if debug else logging.NOTSET)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # place names can be in any script
    settings = get_settings()
    LoggingConfigurator(settings).configure()
    words, debug = read_arguments(sys.argv[1:])
    set_log_levels(debug)
    try:
        asyncio.run(run(settings, words, ask=input))
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped. The trip was not saved.")


if __name__ == "__main__":
    main()
