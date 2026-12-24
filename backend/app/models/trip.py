from datetime import date

from pydantic import BaseModel, Field

from app.enums.diet import Diet
from app.enums.pace import Pace


class TripRequest(BaseModel):
    """What the user asked for.

    None means the user did not say, so the agent can ask instead of guessing.
    """

    destination: str | None = None
    start_date: date | None = None
    days: int | None = Field(default=None, ge=1)
    travellers: int = Field(default=1, ge=1)
    budget_inr: int | None = Field(default=None, gt=0)
    diet: Diet | None = None
    interests: list[str] = Field(default_factory=list)
    pace: Pace = Pace.NORMAL
