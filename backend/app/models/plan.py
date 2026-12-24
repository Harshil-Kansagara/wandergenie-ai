from datetime import date, time
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Stop(BaseModel):
    """One visit, as chosen by the model.

    It has no name or price, because the model could invent them. Unknown fields are rejected,
    so an invented price is an error and not silently dropped.
    """

    model_config = ConfigDict(extra="forbid")

    place_id: str
    start: time
    end: time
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


class Problem(BaseModel):
    """Something a check found."""

    # Required, so a check must say None when it means the whole trip.
    day: int | None = Field(ge=1)
    check: str
    message: str
    severity: Literal["error", "warning"]
