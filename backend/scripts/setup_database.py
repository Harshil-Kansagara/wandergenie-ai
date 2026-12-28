"""Create or update the tables in the database of DATABASE_URL. It is safe to run again.

Run from backend/: uv run python -m scripts.setup_database
"""

import asyncio
import sys

from pydantic import SecretStr

from app.agent.serializer import make_serializer
from app.core.config import get_settings
from app.core.logging import LoggingConfigurator
from app.storage.database import Database
from app.storage.errors import DatabaseError


async def set_up(url: SecretStr) -> None:
    async with Database(url) as database:
        await database.create_tables(make_serializer())


def main() -> None:
    settings = get_settings()
    LoggingConfigurator(settings).configure()
    try:
        asyncio.run(set_up(settings.database_url), loop_factory=asyncio.SelectorEventLoop)
    except DatabaseError as error:
        sys.exit(f"Error: {error}")
    print("The database is ready.")


if __name__ == "__main__":
    main()
