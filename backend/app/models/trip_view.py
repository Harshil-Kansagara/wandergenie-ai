"""What the browser gets. Only these types leave the API, never the state of a trip."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from app.enums.trip_status import TripStatus
from app.models.daily_weather import DailyWeather

AnswerKind = Literal["text", "skip", "confirm"]
StepName = Literal[
    "request_read",
    "place_found",
    "travel_data_found",
    "day_planned",
    "plan_checked",
    "plan_repaired",
    "change_read",
    "plan_changed",
]


class QuestionView(BaseModel):
    """What the user must answer before the trip continues."""

    # Sent back with the answer, so that it cannot answer a later question.
    id: str
    kind: Literal["details", "place"]
    text: str
    # Which kinds of answer the page can offer.
    answers: list[AnswerKind]


class DetailsView(BaseModel):
    """The trip as we understood it. None means not stated."""

    destination: str | None
    start_date: date | None
    days: int | None
    travellers: int | None
    budget_inr: int | None


class StopView(BaseModel):
    """One visit, with everything for the list and the map."""

    place_id: str
    name: str
    # These three are None for a place that the model invented and no repair could replace.
    kind: str | None
    latitude: float | None
    longitude: float | None
    # Local times, such as "09:00".
    start: str
    end: str
    # Written by the model, so show it as plain text and never as HTML.
    reason: str


class DayView(BaseModel):
    """One day of the plan. The first day is number 1."""

    number: int
    date: date
    # None when there is no forecast yet.
    weather: DailyWeather | None
    stops: list[StopView]


class ProblemView(BaseModel):
    """Something a check found."""

    severity: Literal["error", "warning"]
    # None when it is about the whole trip.
    day: int | None
    text: str
    # Only places that are in the plan.
    place_ids: list[str]


class CostView(BaseModel):
    """The estimate, without flights and hotels."""

    total_inr: int
    budget_inr: int | None
    text: str


class StoppedView(BaseModel):
    """Why planning or a change stopped halfway. Resume continues it."""

    message: str
    # None if the service did not say when to try again.
    retry_at: datetime | None


class TripView(BaseModel):
    """One trip, as the page shows it."""

    trip_id: str
    title: str
    status: TripStatus
    # An action is running now, so any other one is refused.
    is_running: bool
    question: QuestionView | None
    details: DetailsView
    # None means not stated. An empty list means that the group has none.
    food_needs: list[str] | None
    days: list[DayView]
    problems: list[ProblemView]
    # About the last change.
    notes: list[str]
    # None if a price or the group size is unknown.
    cost: CostView | None
    stopped: StoppedView | None
    can_undo: bool
    credits: list[str]


class ListedTripView(BaseModel):
    """One trip in the list of the browser."""

    id: str
    title: str
    status: TripStatus
    updated_at: datetime


class StartedView(BaseModel):
    """The first event of every stream. The page saves the ID, to open the trip again."""

    trip_id: str


class StepView(BaseModel):
    """One step that has just finished."""

    name: StepName
    text: str
    day: int | None = None
    # The errors of a check. Warnings are shown with the plan.
    problems: list[ProblemView] = []
