from collections.abc import Generator
from contextlib import contextmanager

from app.services.errors import PlannerBusyError


class RunSlots:
    """Limits how many trips are planned at the same time, in this process only.

    The model has a limit for each minute, so many runs at once would all have to wait.
    """

    def __init__(self, limit: int | None) -> None:
        """limit: None for no limit."""
        self._limit = limit
        self._used = 0

    @contextmanager
    def take(self) -> Generator[None]:
        """Take a place until the block ends. Raises PlannerBusyError if none is free."""
        if self._limit is not None and self._used >= self._limit:
            raise PlannerBusyError(
                "The planner is busy with other trips. Please try again in a minute. "
                "Your saved trips can still be opened."
            )
        self._used += 1
        try:
            yield
        finally:
            self._used -= 1
