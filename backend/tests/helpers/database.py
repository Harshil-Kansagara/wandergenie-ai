"""A place in the real test database."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr


@contextmanager
def make_schema(url: str) -> Iterator[SecretStr]:
    """An empty part of the test database, which is removed afterwards."""
    schema = f"test_{uuid4().hex}"
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(f"CREATE SCHEMA {schema}")
        try:
            yield SecretStr(make_conninfo(url, options=f"-c search_path={schema}"))
        finally:
            connection.execute(f"DROP SCHEMA {schema} CASCADE")
