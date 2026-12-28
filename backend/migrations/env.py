"""Alembic runs this for every command."""

from alembic import context

from app.core.config import get_settings
from app.storage.migrator import create_engine
from app.storage.tables import METADATA


def is_ours(name: str | None, type_: str, _: object) -> bool:
    """Skip LangGraph's tables. Otherwise Alembic wants to delete them."""
    return type_ != "table" or name in METADATA.tables


# From Migrator, or from .env when the alembic command is used.
url = context.config.attributes.get("url") or get_settings().database_url

with create_engine(url).connect() as connection:
    context.configure(connection=connection, target_metadata=METADATA, include_name=is_ours)
    with context.begin_transaction():
        context.run_migrations()
