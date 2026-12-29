from datetime import datetime
from typing import Literal

from pydantic import BaseModel

# The steps where a run can begin: a new trip at the first one, an edit at "read_edit", and a trip
# that stopped at any.
StartStep = Literal[
    "understand",
    "get_travel_data",
    "draft_day",
    "check",
    "read_edit",
    "plan_edit_day",
    "repair_edit",
]


class TripFailure(BaseModel):
    """Why planning stopped early, and where to continue."""

    message: str  # for the user
    step: StartStep
    # A time and not a number of minutes, so that it is still true when the trip is opened later.
    # None if the service did not say how long to wait.
    retry_at: datetime | None = None
