import asyncio
from typing import Self

from langgraph.checkpoint.serde.base import SerializerProtocol
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr

from app.storage.errors import clear_errors
from app.storage.trip_checkpointer import TripCheckpointer
from app.storage.trip_store import PostgresTripStore
from app.storage.usage_store import UsageStore

MAX_CONNECTIONS = 5
SECONDS_TO_CONNECT = 5


class Database:
    """The connections to PostgreSQL. Use it with "async with".

    On Windows, psycopg needs asyncio.run(..., loop_factory=asyncio.SelectorEventLoop).
    """

    def __init__(self, url: SecretStr, must_connect: bool = True) -> None:
        """must_connect: False to start without PostgreSQL, and connect when it is there."""
        self._must_connect = must_connect
        self._pool = AsyncConnectionPool(
            url.get_secret_value(),
            min_size=1,
            max_size=MAX_CONNECTIONS,
            timeout=SECONDS_TO_CONNECT,
            # Then the pool gives up, and the next request makes it try again. The default is five
            # minutes with longer and longer breaks, so it would notice PostgreSQL much too late.
            reconnect_timeout=SECONDS_TO_CONNECT,
            # Replaces a connection that was lost while nobody used it.
            check=AsyncConnectionPool.check_connection,
            open=False,  # it can only be opened while an event loop is running
            # LangGraph's checkpointer needs these three.
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
        )

    async def __aenter__(self) -> Self:
        """Connect. Raises DatabaseError if it must connect, but PostgreSQL cannot be reached."""
        self._check_event_loop()
        try:
            with clear_errors():
                await self._pool.open(wait=self._must_connect, timeout=SECONDS_TO_CONNECT)
        except BaseException:
            await self._pool.close()  # or it keeps trying to connect
            raise
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._pool.close()

    async def create_checkpoint_tables(self, serializer: SerializerProtocol) -> None:
        """Create or update LangGraph's tables. Nothing happens if they are up to date."""
        with clear_errors():
            await TripCheckpointer(self._pool, serde=serializer).setup()

    async def check_tables(self) -> None:
        """Raise DatabaseError if a table is missing."""
        with clear_errors():
            async with self._pool.connection() as connection:
                await connection.execute("SELECT 1 FROM checkpoint_migrations LIMIT 1")
                await connection.execute("SELECT 1 FROM trips LIMIT 1")
                await connection.execute("SELECT 1 FROM daily_usage LIMIT 1")

    def create_checkpointer(self, serializer: SerializerProtocol) -> TripCheckpointer:
        return TripCheckpointer(self._pool, serde=serializer)

    def create_trip_store(self) -> PostgresTripStore:
        return PostgresTripStore(self._pool)

    def create_usage_store(self) -> UsageStore:
        return UsageStore(self._pool)

    def _check_event_loop(self) -> None:
        """Without this, the wrong loop looks like a database that is down."""
        proactor = getattr(asyncio, "ProactorEventLoop", None)  # only on Windows
        if proactor and isinstance(asyncio.get_running_loop(), proactor):
            raise RuntimeError("PostgreSQL needs loop_factory=asyncio.SelectorEventLoop.")
