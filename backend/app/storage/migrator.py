from pathlib import Path

import psycopg
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from app.storage.errors import clear_errors

PROJECT_FILE = Path(__file__).parents[2] / "pyproject.toml"
SECONDS_TO_CONNECT = 5


def create_engine(url: SecretStr) -> sa.Engine:
    """Connect with psycopg itself, so that every kind of PostgreSQL URL works unchanged."""

    def connect() -> psycopg.Connection:
        # Here and not around the migration, because SQLAlchemy would wrap the error first.
        with clear_errors():
            return psycopg.connect(url.get_secret_value(), connect_timeout=SECONDS_TO_CONNECT)

    return sa.create_engine("postgresql+psycopg://", creator=connect, poolclass=sa.NullPool)


class Migrator:
    """Runs Alembic's migrations, which create and change our own tables."""

    def __init__(self, url: SecretStr) -> None:
        # migrations/env.py reads the URL from here, so that it is never in a file.
        self._config = Config(toml_file=PROJECT_FILE, attributes={"url": url})

    def upgrade(self) -> None:
        """Run the migrations that are new. Raises DatabaseError if PostgreSQL is down."""
        command.upgrade(self._config, "head")

    def downgrade(self) -> None:
        """Undo every migration, which deletes our tables."""
        command.downgrade(self._config, "base")

    def check(self) -> None:
        """Raise an error of Alembic if tables.py and the database are different."""
        command.check(self._config)
