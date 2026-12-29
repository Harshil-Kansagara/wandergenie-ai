from datetime import date

from pydantic import BaseModel, Field

from app.enums.pace import Pace


class TripDetails(BaseModel):
    """What the user asked for, except the food needs.

    None means the user did not say, so the agent can ask instead of guessing.
    """

    destination: str | None = None
    start_date: date | None = None
    days: int | None = Field(default=None, ge=1, le=14)
    travellers: int | None = Field(default=None, ge=1)
    budget_inr: int | None = Field(default=None, gt=0)
    interests: list[str] = Field(default_factory=list)
    pace: Pace = Pace.NORMAL
