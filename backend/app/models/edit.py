from datetime import date

from pydantic import BaseModel, Field

from app.enums.edit_kind import EditKind
from app.models.food_change import FoodChange
from app.models.plan_version import PlanVersion


class PlanChange(BaseModel):
    """Everything in a change except the food needs."""

    kind: EditKind
    # The days to change, or to remove when the trip gets shorter.
    days: list[int] = Field(default_factory=list)

    wish: str | None = None
    cheaper: bool = False
    # The numbers of stops in the prompt.
    avoid_stops: list[int] = Field(default_factory=list)
    more_of: list[str] = Field(default_factory=list)

    budget_inr: int | None = None
    start_date: date | None = None
    total_days: int | None = None
    # A number of days. Code calculates the new date or length, because the model can be wrong.
    change_by: int | None = Field(default=None, ge=-366, le=366)


# The docstring is sent to the model as part of the JSON schema. The fields of the last base come
# first, so the model decides the kind before anything else.
class EditRequest(FoodChange, PlanChange):
    """The change the user asks for. Use null for everything they did not say."""


class Edit(BaseModel):
    """A change that is not finished yet. The plan of the trip stays as it was until then."""

    words: str
    # None until the model has read the words.
    request: EditRequest | None = None

    # The copy that is changed. None until the change is prepared.
    plan: PlanVersion | None = None
    # Chosen once, and never changed by this edit. None until then.
    locked_days: set[int] | None = None
    # To plan again, or new days.
    days_to_plan: list[int] = Field(default_factory=list)
    # Why the last answer for the first of these days was not good enough.
    last_problem: str | None = None
    repairs: int = 0
    # A repair did not help, so another day is tried.
    failed_days: set[int] = Field(default_factory=set)
