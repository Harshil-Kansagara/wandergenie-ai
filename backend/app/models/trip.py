from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.enums.diet import Diet
from app.enums.pace import Pace


class TripRequest(BaseModel):
    """What the user asked for.

    None means the user did not say, so the agent can ask instead of guessing.
    """

    destination: str | None = None
    start_date: date | None = None
    days: int | None = Field(default=None, ge=1, le=14)
    travellers: int | None = Field(default=None, ge=1)
    budget_inr: int | None = Field(default=None, gt=0)
    # None means not stated. An empty set means the group has no restrictions.
    diet: set[Diet] | None = None
    # Every other food need, such as "Jain" or "nut allergy". We cannot check them.
    other_diet: list[str] = Field(default_factory=list)
    interests: list[str] = Field(default_factory=list)
    pace: Pace = Pace.NORMAL

    @field_validator("other_diet", mode="before")
    @classmethod
    def _read_old_text(cls, value: Any) -> Any:
        """Trips saved by an earlier version have one text or None here."""
        if value is None:
            return []
        if isinstance(value, str):
            return [value] if value.strip() else []
        return value

    def date_of(self, day_number: int) -> date:
        """Return the date of a day of the trip. The first day is day 1."""
        if self.start_date is None:
            raise ValueError("The trip has no start date yet")
        return self.start_date + timedelta(days=day_number - 1)
