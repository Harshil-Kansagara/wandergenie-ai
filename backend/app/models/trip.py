from datetime import date, timedelta
from typing import Any

from pydantic import Field, field_validator

from app.enums.diet import Diet
from app.models.trip_details import TripDetails


class TripRequest(TripDetails):
    """Everything the user asked for."""

    # None means not stated. An empty set means the group has no restrictions.
    diet: set[Diet] | None = None
    # Every other food need, such as "Jain" or "nut allergy". We cannot check them.
    other_diet: list[str] = Field(default_factory=list)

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
