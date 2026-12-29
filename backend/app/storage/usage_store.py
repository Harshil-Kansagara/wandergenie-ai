from datetime import date

import psycopg
from psycopg_pool import AsyncConnectionPool

from app.enums.usage_kind import UsageKind
from app.storage.errors import clear_errors

EVERYONE = "everyone"  # never a visitor, because those are hashes


class UsageStore:
    """Counts what was used each day. Raises DatabaseError if PostgreSQL fails."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool
        self._cleaned: date | None = None

    async def count(
        self, day: date, kind: UsageKind, visitor: str, for_visitor: int, for_everyone: int
    ) -> bool:
        """Add one for the visitor and for everyone. Return False if a limit is reached.

        One statement does all of it, so two requests can never both get the last place: the table
        does not allow more than the limit, and then neither of the two rows changes.
        """
        with clear_errors():
            async with self._pool.connection() as connection:
                try:
                    # Everyone first in each request, so that two of them cannot block each other.
                    await connection.execute(
                        "INSERT INTO daily_usage (day, kind, visitor, used, allowed) "
                        "VALUES (%(day)s, %(kind)s, %(everyone)s, 1, %(for_everyone)s), "
                        "(%(day)s, %(kind)s, %(visitor)s, 1, %(for_visitor)s) "
                        "ON CONFLICT (day, kind, visitor) DO UPDATE "
                        "SET used = daily_usage.used + 1, allowed = EXCLUDED.allowed",
                        {
                            "day": day,
                            "kind": kind,
                            "everyone": EVERYONE,
                            "visitor": visitor,
                            "for_everyone": for_everyone,
                            "for_visitor": for_visitor,
                        },
                    )
                except psycopg.errors.CheckViolation:
                    return False
                if self._cleaned != day:
                    await connection.execute("DELETE FROM daily_usage WHERE day < %s", [day])
                    self._cleaned = day
        return True

    async def read(self, day: date, kind: UsageKind, visitor: str) -> int:
        """Return how often it was used."""
        with clear_errors():
            async with self._pool.connection() as connection:
                cursor = await connection.execute(
                    "SELECT used FROM daily_usage WHERE day = %s AND kind = %s AND visitor = %s",
                    [day, kind, visitor],
                )
                row = await cursor.fetchone()
        return row["used"] if row else 0
