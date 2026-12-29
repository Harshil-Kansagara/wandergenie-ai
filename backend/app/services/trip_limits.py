from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta

from app.core.config import Settings
from app.enums.usage_kind import UsageKind
from app.services.errors import LimitReachedError, PlannerBusyError
from app.storage.usage_store import UsageStore

STILL_OPEN = "Your saved trips can still be opened."


class TripLimits(ABC):
    @abstractmethod
    async def count(self, kind: UsageKind, visitor: str) -> None:
        """Count one action. If a limit is reached, count nothing and raise an error.

        LimitReachedError is about the visitor, and PlannerBusyError about all visitors together.
        """


class NoLimits(TripLimits):
    """For MODEL=fake, which costs nothing."""

    async def count(self, kind: UsageKind, visitor: str) -> None:
        pass


class DailyLimits(TripLimits):
    """Protects the daily limits of our model and map services. A day ends at midnight UTC."""

    def __init__(self, settings: Settings, store: UsageStore, now: Callable[[], datetime]) -> None:
        """now: the time in UTC."""
        self._store = store
        self._now = now
        # For one visitor, and for all visitors together.
        self._limits = {
            UsageKind.TRIP: (settings.trips_per_visitor_per_day, settings.trips_per_day),
            UsageKind.CHANGE: (settings.changes_per_visitor_per_day, settings.changes_per_day),
        }

    async def count(self, kind: UsageKind, visitor: str) -> None:
        now = self._now()
        for_visitor, for_everyone = self._limits[kind]
        if await self._store.count(now.date(), kind, visitor, for_visitor, for_everyone):
            return

        tomorrow = datetime.combine(now.date() + timedelta(days=1), time(), UTC)
        # Only to choose the message. The action is already refused.
        if await self._store.read(now.date(), kind, visitor) >= for_visitor:
            message = f"You can make at most {for_visitor} {kind}s a day. {STILL_OPEN}"
            raise LimitReachedError(message, retry_at=tomorrow)
        message = f"The daily limit for all visitors is reached. {STILL_OPEN}"
        raise PlannerBusyError(message, retry_at=tomorrow)
