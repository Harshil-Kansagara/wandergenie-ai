import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from app.agent.check_log import log_check
from app.agent.day_planner import DayPlanner
from app.agent.edit_steps import EditSteps
from app.agent.failure_text import make_failure
from app.agent.plan_repairer import PlanRepairer
from app.agent.plan_versions import make_context, read_version
from app.agent.request_reader import RequestReader, merge_reading, must_name_need
from app.agent.routing import (
    MAX_DAY_REPAIRS,
    route_after_check,
    route_after_check_edit,
    route_after_draft,
    route_after_read_edit,
    route_after_repair_edit,
    route_after_travel_data,
    route_after_understand,
    route_edit_days,
    route_start,
)
from app.agent.state import TripState
from app.agent.trip_questions import TripQuestions
from app.checks.plan_checker import PlanChecker
from app.checks.plan_context import PlanContext
from app.llm.errors import ModelCallError
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.trip_failure import TripFailure
from app.travel.errors import TravelDataError
from app.travel.place_source import PlaceSource
from app.travel.weather_source import WeatherSource

logger = logging.getLogger(__name__)


class TripGraph:
    """Connects the steps of planning a trip.

    Each node calls one of our classes and returns only the fields it changes. The decisions are
    in routing.py, except after ask and confirm, where they depend on the reply.
    """

    def __init__(
        self,
        reader: RequestReader,
        questions: TripQuestions,
        place_source: PlaceSource,
        weather_source: WeatherSource,
        planner: DayPlanner,
        checker: PlanChecker,
        repairer: PlanRepairer,
        edit_steps: EditSteps,
        now: Callable[[], datetime],
    ) -> None:
        """now: the time with a time zone."""
        self._reader = reader
        self._questions = questions
        self._place_source = place_source
        self._weather_source = weather_source
        self._planner = planner
        self._checker = checker
        self._repairer = repairer
        self._edit_steps = edit_steps
        self._now = now

    def build(self, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
        """Add the nodes, named like the methods below, and the edges.

        "finish" is not a node. It leads to END. Do not rename a node: saved trips know its name.
        """
        graph = StateGraph(TripState)

        graph.add_node("understand", self._understand)
        graph.add_node("ask", self._ask)
        graph.add_node("find_location", self._find_location)
        graph.add_node("confirm", self._confirm)
        graph.add_node("get_travel_data", self._get_travel_data)
        graph.add_node("draft_day", self._draft_day)
        graph.add_node("check", self._check)
        graph.add_node("repair", self._repair)
        graph.add_node("read_edit", self._edit_steps.read)
        graph.add_node("prepare_edit", self._edit_steps.prepare)
        graph.add_node("plan_edit_day", self._edit_steps.plan_day)
        graph.add_node("check_edit", self._edit_steps.check)
        graph.add_node("repair_edit", self._edit_steps.repair)
        graph.add_node("finish_edit", self._edit_steps.finish)

        graph.add_conditional_edges(
            START,
            route_start,
            {
                "understand": "understand",
                "get_travel_data": "get_travel_data",
                "draft_day": "draft_day",
                "check": "check",
                "read_edit": "read_edit",
                "plan_edit_day": "plan_edit_day",
                "repair_edit": "repair_edit",
            },
        )

        graph.add_conditional_edges(
            "understand",
            route_after_understand,
            {
                "ask": "ask",
                "find_location": "find_location",
                "finish": END,
            },
        )

        # ask and confirm use Command to select their next node.
        graph.add_edge("find_location", "confirm")

        graph.add_conditional_edges(
            "get_travel_data",
            route_after_travel_data,
            {
                "confirm": "confirm",
                "draft_day": "draft_day",
                "finish": END,
            },
        )

        graph.add_conditional_edges(
            "draft_day",
            route_after_draft,
            {
                "draft_day": "draft_day",
                "check": "check",
                "finish": END,
            },
        )

        graph.add_conditional_edges(
            "check",
            route_after_check,
            {
                "repair": "repair",
                "finish": END,
            },
        )

        graph.add_edge("repair", "check")

        graph.add_conditional_edges(
            "read_edit",
            route_after_read_edit,
            {
                "prepare_edit": "prepare_edit",
                "finish": END,
            },
        )

        for node in ("prepare_edit", "plan_edit_day"):
            graph.add_conditional_edges(
                node,
                route_edit_days,
                {
                    "plan_edit_day": "plan_edit_day",
                    "check_edit": "check_edit",
                    "finish": END,
                },
            )

        graph.add_conditional_edges(
            "check_edit",
            route_after_check_edit,
            {
                "repair_edit": "repair_edit",
                "finish_edit": "finish_edit",
            },
        )

        graph.add_conditional_edges(
            "repair_edit",
            route_after_repair_edit,
            {
                "check_edit": "check_edit",
                "finish": END,
            },
        )

        graph.add_edge("finish_edit", END)

        return graph.compile(checkpointer=checkpointer)

    async def _understand(self, state: TripState) -> dict[str, Any]:
        """Read the request, and set the question about what is missing, or None.

        An AIMessage in the conversation means we have already asked once.
        If the model fails, set the failure and keep the record of the call.
        """
        already_asked = any(isinstance(message, AIMessage) for message in state["conversation"])

        try:
            result = await self._reader.read(state["conversation"], state["request"])
        except ModelCallError as error:
            return {
                "failure": make_failure("understand", error, self._now()),
                "calls": [error.record],
            }

        request = merge_reading(state["request"], result.value)
        question = self._questions.find_missing(
            request, already_asked, must_name_need(state["request"], result.value)
        )

        return {"request": request, "question": question, "calls": [result.record]}

    async def _ask(
        self, state: TripState
    ) -> Command[Literal["understand", "ask", "find_location"]]:
        """Wait for a DetailsReply.

        Text: add our question and the answer to the conversation, then understand.
        Skipped: find the location, or ask again for only the required details if some are missing.
        """
        question = state["question"]

        reply = interrupt(
            Question(kind="details", text=question),
            response_schema=DetailsReply,
        )

        if reply.text is not None:
            return Command(
                goto="understand",
                update={"conversation": [AIMessage(question), HumanMessage(reply.text)]},
            )

        if self._questions.can_skip(state["request"]):
            return Command(goto="find_location")

        required_question = self._questions.find_missing(
            state["request"],
            already_asked=True,
        )

        return Command(goto="ask", update={"question": required_question})

    async def _find_location(self, state: TripState) -> dict[str, Any]:
        """Look up the destination and set the question that confirms it.

        If it fails, the location is None and the question is the error, so the user can enter
        another place.
        """
        try:
            location = await self._place_source.find_location(state["request"].destination)
        except TravelDataError as error:
            return {
                "location": None,
                "question": str(error),
            }
        return {
            "location": location,
            "question": self._questions.write_confirmation(
                state["request"],
                location,
            ),
        }

    async def _confirm(
        self, state: TripState
    ) -> Command[Literal["understand", "confirm", "find_location", "get_travel_data"]]:
        """Wait for a PlaceReply, or a DetailsReply that corrects anything.

        Correction: add it to the conversation and understand again, which leads back here.
        New destination: put it in the request and find it.
        Confirmed: get the travel data, or ask again if there is no location to confirm.
        """
        question = state["question"]
        reply = interrupt(
            Question(kind="place", text=question),
            response_schema=DetailsReply | PlaceReply,
        )
        if isinstance(reply, DetailsReply):
            if reply.text is None:
                return Command(goto="confirm")
            return Command(
                goto="understand",
                update={
                    "location": None,
                    "question": None,
                    "conversation": [AIMessage(question), HumanMessage(reply.text)],
                },
            )

        if reply.new_destination is not None:
            request = state["request"].model_copy(update={"destination": reply.new_destination})

            return Command(
                goto="find_location",
                update={
                    "request": request,
                    "location": None,
                    "question": None,
                    # Without this, reading the conversation again would bring the old place back.
                    "conversation": [AIMessage(question), HumanMessage(reply.new_destination)],
                },
            )

        if state["location"] is None:
            return Command(goto="confirm")

        # Cleared, because a question after get_travel_data means that no places were found.
        return Command(goto="get_travel_data", update={"question": None})

    async def _get_travel_data(self, state: TripState) -> dict[str, Any]:
        """Get the places and the forecast.

        No places: set the location to None and ask for another place. No forecast is needed then.
        Place search fails: set the failure.
        Weather fails: plan anyway with an empty forecast, and the checks will warn.
        """
        location = state["location"]

        try:
            places = await self._place_source.find_places(
                location,
                state["request"].diet,
            )
        except TravelDataError as error:
            return {"failure": TripFailure(message=str(error), step="get_travel_data")}

        if not places:
            return {
                "location": None,
                "question": (
                    f"No places were found in {location.full_name}. "
                    "Please enter another destination."
                ),
            }

        try:
            forecast_by_date = await self._weather_source.get_forecast(
                location,
                state["request"].start_date,
                state["request"].days,
            )
            forecast = [weather for weather in forecast_by_date.values() if weather is not None]
        except TravelDataError:
            logger.warning("No forecast, so the trip is planned without it")
            forecast = []

        return {
            "places": {place.id: place for place in places},
            "forecast": forecast,
        }

    async def _draft_day(self, state: TripState) -> dict[str, Any]:
        """Draft the next day only, so that every finished day is saved.

        If the model fails, set the failure, and keep the days and the record of the call.
        """
        day_number = len(state["days"]) + 1
        context = self._make_context(state)

        try:
            planned = await self._planner.draft(day_number, context)
        except ModelCallError as error:
            return {
                "failure": make_failure("draft_day", error, self._now()),
                "calls": [error.record],
            }

        return {
            "days": [*state["days"], planned.day],
            "calls": planned.calls,
        }

    async def _check(self, state: TripState) -> dict[str, Any]:
        """Run the checks. The errors of the first run, without warnings, go in first_errors."""
        problems = self._checker.check(self._make_context(state))
        log_check(problems)

        updates: dict[str, Any] = {
            "problems": problems,
        }

        if state["first_errors"] is None:
            updates["first_errors"] = [
                problem for problem in problems if problem.severity == "error"
            ]

        return updates

    async def _repair(self, state: TripState) -> dict[str, Any]:
        """Run one round of repairs, with at most the day repairs that are left for this trip."""
        day_repair_calls = sum(1 for call in state["calls"] if call.answer_type == "DayRepair")

        remaining = MAX_DAY_REPAIRS - day_repair_calls

        result = await self._repairer.repair(
            self._make_context(state),
            state["problems"],
            max_days=remaining,
        )

        # A failed repair continues with the check, which costs nothing and knows the limits.
        failure = result.failure and make_failure("check", result.failure, self._now())

        return {
            "days": result.days,
            "repairs": state["repairs"] + 1,
            "last_repair_helped": result.helped,
            "calls": result.calls,
            "failure": failure,
        }

    def _make_context(self, state: TripState) -> PlanContext:
        return make_context(read_version(state), state)
