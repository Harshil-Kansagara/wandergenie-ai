from datetime import date, time
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def drop_timezone(value: time) -> time:
    return value.replace(tzinfo=None)


# Models may add a timezone, because the JSON schema says "format: time". Trip times are always
# local to the destination, so the clock time is kept and the timezone dropped.
LocalTime = Annotated[time, AfterValidator(drop_timezone)]


# The docstring is sent to the model as part of the JSON schema, so it is written as an instruction.
# There is no name or price here, because the model could invent them. Unknown fields are rejected,
# so an invented price is an error and not silently dropped.
class Stop(BaseModel):
    """One visit. Use only a place_id from the list you were given."""

    model_config = ConfigDict(extra="forbid")

    place_id: str
    start: LocalTime
    end: LocalTime
    reason: str

    @model_validator(mode="after")
    def validate_time_range(self) -> Self:
        if self.end <= self.start:
            raise ValueError("Stop end time must be after start time")
        return self


class DayPlan(BaseModel):
    """One day of the trip."""

    date: date
    stops: list[Stop]


class DayDraft(BaseModel):
    """The stops of one day."""

    stops: list[Stop]


# A type of its own, so that the call records show what repairs cost.
class DayRepair(DayDraft):
    """All the stops of the repaired day."""


class DayEdit(DayDraft):
    """All the stops of the changed day."""


class Problem(BaseModel):
    """Something a check found."""

    # Required, so a check must say None when it means the whole trip.
    day: int | None = Field(ge=1)
    check: str
    message: str
    severity: Literal["error", "warning"]
    # The places it is about. Empty when it is about the whole trip.
    place_ids: list[str] = Field(default_factory=list)
