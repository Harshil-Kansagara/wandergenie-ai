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

    def __init__(self, url: SecretStr) -> None:
        self._pool = AsyncConnectionPool(
            url.get_secret_value(),
            min_size=1,
            max_size=MAX_CONNECTIONS,
            timeout=SECONDS_TO_CONNECT,
            open=False,  # it can only be opened while an event loop is running
            # LangGraph's checkpointer needs these three.
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
        )

    async def __aenter__(self) -> Self:
        """Connect. Raises DatabaseError if PostgreSQL cannot be reached."""
        self._check_event_loop()
        try:
            with clear_errors():
                await self._pool.open(wait=True, timeout=SECONDS_TO_CONNECT)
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

    async def create_checkpointer(self, serializer: SerializerProtocol) -> TripCheckpointer:
        """Raises DatabaseError if a table is missing, also our own, before anything is planned."""
        with clear_errors():
            async with self._pool.connection() as connection:
                await connection.execute("SELECT 1 FROM checkpoint_migrations LIMIT 1")
                await connection.execute("SELECT 1 FROM trips LIMIT 1")
                await connection.execute("SELECT 1 FROM daily_usage LIMIT 1")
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
