from abc import ABC, abstractmethod
from datetime import UTC, datetime

from psycopg.rows import DictRow
from psycopg_pool import AsyncConnectionPool

from app.enums.trip_status import TripStatus
from app.models.trip_summary import TripSummary
from app.storage.errors import clear_errors


class TripStore(ABC):
    """The list of trips. It has only what a list shows."""

    @abstractmethod
    async def check(self) -> None:
        """Raise DatabaseError if no trip can be saved now."""

    @abstractmethod
    async def add(self, trip_id: str, title: str) -> None:
        """Add a new trip. It is unfinished."""

    @abstractmethod
    async def update(self, trip_id: str, title: str, status: TripStatus) -> None:
        """Change a trip. A deleted trip does not come back."""

    @abstractmethod
    async def find(self, trip_ids: list[str]) -> list[TripSummary]:
        """Return the trips with these IDs, the last changed first. Unknown IDs are left out.

        There is no method for all trips: without a login, that would show the trips of others.
        """

    @abstractmethod
    async def delete(self, trip_id: str) -> bool:
        """Return False if there is no such trip."""


class PostgresTripStore(TripStore):
    """Keeps the list in the trips table. Raises DatabaseError if PostgreSQL fails."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def check(self) -> None:
        await self._run("SELECT 1 FROM trips LIMIT 1")

    async def add(self, trip_id: str, title: str) -> None:
        await self._run(
            "INSERT INTO trips (id, title, status, created_at, updated_at) "
            "VALUES (%s, %s, %s, now(), now())",
            trip_id,
            title,
            TripStatus.UNFINISHED,
        )

    async def update(self, trip_id: str, title: str, status: TripStatus) -> None:
        await self._run(
            "UPDATE trips SET title = %s, status = %s, updated_at = now() WHERE id = %s",
            title,
            status,
            trip_id,
        )

    async def find(self, trip_ids: list[str]) -> list[TripSummary]:
        rows = await self._run(
            "SELECT id, title, status, created_at, updated_at FROM trips "
            "WHERE id = ANY(%s) ORDER BY updated_at DESC",
            trip_ids,
        )
        return [TripSummary(**row) for row in rows]

    async def delete(self, trip_id: str) -> bool:
        return bool(await self._run("DELETE FROM trips WHERE id = %s RETURNING id", trip_id))

    async def _run(self, query: str, *values: str | list[str]) -> list[DictRow]:
        """Return the rows, if the query gives any."""
        with clear_errors():
            async with self._pool.connection() as connection:
                cursor = await connection.execute(query, values)
                return await cursor.fetchall() if cursor.description else []


class InMemoryTripStore(TripStore):
    """For tests, and for the script without PostgreSQL."""

    def __init__(self) -> None:
        self._trips: dict[str, TripSummary] = {}

    async def check(self) -> None:
        """Memory always works."""

    async def add(self, trip_id: str, title: str) -> None:
        now = datetime.now(UTC)
        self._trips[trip_id] = TripSummary(
            id=trip_id, title=title, status=TripStatus.UNFINISHED, created_at=now, updated_at=now
        )

    async def update(self, trip_id: str, title: str, status: TripStatus) -> None:
        if trip := self._trips.pop(trip_id, None):
            changes = {"title": title, "status": status, "updated_at": datetime.now(UTC)}
            self._trips[trip_id] = trip.model_copy(update=changes)  # now the last one

    async def find(self, trip_ids: list[str]) -> list[TripSummary]:
        return [trip for id_, trip in reversed(self._trips.items()) if id_ in trip_ids]

    async def delete(self, trip_id: str) -> bool:
        return self._trips.pop(trip_id, None) is not None
