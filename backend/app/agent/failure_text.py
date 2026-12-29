import math
from datetime import datetime, timedelta

from app.llm.errors import ModelCallError
from app.models.trip_failure import StartStep, TripFailure


def make_failure(step: StartStep, error: ModelCallError, now: datetime) -> TripFailure:
    """Say where to continue, and when if the provider asked us to wait."""
    wait = error.retry_after
    retry_at = None if wait is None else now + timedelta(seconds=wait)
    return TripFailure(message=str(error), step=step, retry_at=retry_at)


def write_failure(failure: TripFailure, now: datetime, is_saved: bool) -> str:
    """Say why planning stopped, and when to try again if the service told us.

    is_saved: False if the trip is lost when the program ends, so nobody can continue it later.
    """
    if failure.retry_at is None:
        return failure.message
    action = "continue" if is_saved else "start again"
    return f"{failure.message} You can {action} {_write_wait(failure.retry_at, now)}."


def _write_wait(retry_at: datetime, now: datetime) -> str:
    minutes = math.ceil((retry_at - now).total_seconds() / 60)
    if minutes <= 0:
        return "now"
    if minutes == 1:
        return "in about 1 minute"
    return (
        f"in about {minutes} minutes"
        if minutes < 120
        else f"in about {math.ceil(minutes / 60)} hours"
    )
