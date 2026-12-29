import operator
from typing import Annotated, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph import add_messages

from app.models.call_record import CallRecord
from app.models.daily_weather import DailyWeather
from app.models.edit import Edit
from app.models.location import Location
from app.models.place import Place
from app.models.plan import DayPlan, Problem
from app.models.plan_version import PlanVersion
from app.models.trip import TripRequest
from app.models.trip_failure import StartStep, TripFailure


class TripState(TypedDict):
    """Everything the graph knows about one trip. LangGraph saves it after every step.

    Trips that were saved earlier must still load: give a new field a default in saved_state.py,
    and in our own types.

    A node returns only the fields it changes. A new value replaces the old one, except in
    conversation and calls, where new items are added to the end.
    """

    # Where the next run begins. Only TripAgent changes it.
    start_at: StartStep

    conversation: Annotated[list[BaseMessage], add_messages]
    question: str | None
    request: TripRequest
    location: Location | None

    places: dict[str, Place]
    forecast: list[DailyWeather]

    days: list[DayPlan]
    problems: list[Problem]
    first_errors: list[Problem] | None
    # The IDs of places the user does not want. They are never offered again.
    unwanted: set[str]

    repairs: int
    last_repair_helped: bool | None

    calls: Annotated[list[CallRecord], operator.add]
    failure: TripFailure | None

    # The change the user asked for, until it is finished or refused.
    edit: Edit | None
    # What the user should know about the last change.
    edit_notes: list[str]
    # The plan before the last change, for undo.
    previous: PlanVersion | None
