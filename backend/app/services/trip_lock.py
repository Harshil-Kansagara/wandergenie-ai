from collections.abc import Generator
from contextlib import contextmanager

from app.agent.errors import TripBusyError


class TripLock:
    """Allows one action at a time for each trip, in this process only."""

    def __init__(self) -> None:
        self._held: set[str] = set()

    @contextmanager
    def hold(self, trip_id: str) -> Generator[None]:
        """Hold the trip until the block ends, also after an error or a cancel.

        Never waits. Raises TripBusyError if another action holds the trip, and that action keeps
        it. Remembers nothing about the trip afterwards.
        """
        if trip_id in self._held:
            raise TripBusyError("This trip is busy. Please wait a moment.")

        self._held.add(trip_id)

        try:
            yield
        finally:
            self._held.remove(trip_id)

    def is_held(self, trip_id: str) -> bool:
        """Tell whether an action is running for this trip."""
        return trip_id in self._held
