from datetime import datetime
from typing import Literal

from pydantic import BaseModel

ErrorCode = Literal[
    "not_found",
    "busy",
    "limit_reached",
    "planner_busy",
    "not_possible",
    "unreadable",
    "unavailable",
    "unexpected",
    # Only in a normal answer.
    "invalid",
    "too_large",
]


class ErrorView(BaseModel):
    """An error for the user, the same in a normal answer and in a stream."""

    code: ErrorCode
    message: str
    # None if we do not know when to try again.
    retry_at: datetime | None = None
