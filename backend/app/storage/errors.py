from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

UNREACHABLE = "The database cannot be reached. Check that PostgreSQL is running, and DATABASE_URL."
NOT_SET_UP = (
    "The database tables are missing or too old. Run: uv run python -m scripts.setup_database"
)


class DatabaseError(Exception):
    """PostgreSQL failed. The message is our own, and may be shown to the user."""


@contextmanager
def clear_errors() -> Iterator[None]:
    """Turn an error of psycopg into our own, because its text names the server and the user."""
    try:
        yield
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        raise DatabaseError(NOT_SET_UP) from None
    except (psycopg.OperationalError, psycopg.InterfaceError):
        raise DatabaseError(UNREACHABLE) from None
    except psycopg.Error as error:
        message = f"The database could not do this ({type(error).__name__})."
        raise DatabaseError(message) from None
