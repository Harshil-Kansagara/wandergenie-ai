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
    days: int | None = Field(default=None, ge=1, le=14)
    travellers: int | None = Field(default=None, ge=1)
    budget_inr: int | None = Field(default=None, gt=0)
    # None means not stated. An empty set means the group has no restrictions.
    diet: set[Diet] | None = None
    # Any other food need, in a few words, such as "Jain" or "nut allergy". We cannot check it.
    other_diet: str | None = None
    interests: list[str] = Field(default_factory=list)
    pace: Pace = Pace.NORMAL
