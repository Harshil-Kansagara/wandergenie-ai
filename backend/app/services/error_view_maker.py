import logging
import traceback
from pathlib import Path

from app.agent.errors import (
    CannotEditError,
    CannotResumeError,
    TripBusyError,
    TripNotFoundError,
    UnexpectedReplyError,
    UnreadableTripError,
)
from app.models.error_view import ErrorView
from app.services.errors import LimitReachedError, PlannerBusyError
from app.storage.errors import DatabaseError

APP_FOLDER = Path(__file__).parents[1]

logger = logging.getLogger(__name__)


def make_error_view(error: Exception) -> ErrorView:
    """Turn an error into what the user may see. An unknown one says nothing about its cause."""
    match error:
        case TripNotFoundError():
            return ErrorView(code="not_found", message=str(error))
        case TripBusyError():
            return ErrorView(code="busy", message=str(error))
        case UnexpectedReplyError() | CannotEditError() | CannotResumeError():
            return ErrorView(code="not_possible", message=str(error))
        case LimitReachedError():
            return ErrorView(code="limit_reached", message=str(error), retry_at=error.retry_at)
        case PlannerBusyError():
            return ErrorView(code="planner_busy", message=str(error), retry_at=error.retry_at)
        case UnreadableTripError():
            return ErrorView(code="unreadable", message="This trip cannot be opened any more.")
        case DatabaseError():
            message = "Trips are not available right now. Please try again later."
            return ErrorView(code="unavailable", message=message)
        case _:
            message = "Something went wrong. Please try again later."
            return ErrorView(code="unexpected", message=message)


def log_error(error: Exception) -> None:
    """Log what the developer must know. Leave out the text, unless it is our own."""
    if isinstance(error, DatabaseError):
        logger.error("Database error: %s", error)
        return
    # The text can contain the user's words, and a traceback would show it.
    fields = {"error": type(error).__name__, "place": find_place(error)}
    logger.error("Unexpected error", extra={"fields": fields})


def find_place(error: Exception) -> str:
    """Return the last place in our own code, such as "trip_agent.py:120"."""
    for frame in reversed(traceback.extract_tb(error.__traceback__)):
        if Path(frame.filename).is_relative_to(APP_FOLDER):
            return f"{Path(frame.filename).name}:{frame.lineno}"
    return "unknown"
