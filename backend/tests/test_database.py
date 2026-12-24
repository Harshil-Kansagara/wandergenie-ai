import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.database import is_database_up


class DatabaseTestSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    test_database_url: str | None = None


def test_running_database_is_up() -> None:
    url = DatabaseTestSettings().test_database_url
    if url is None:
        pytest.skip("TEST_DATABASE_URL is not set")
    # A plain bool keeps the password out of the failure output.
    is_up = is_database_up(url)
    assert is_up


def test_unreachable_database_is_not_up() -> None:
    # Port 1 has no server. Using the IP address avoids trying IPv6 as well.
    assert not is_database_up("postgresql://user:unused@127.0.0.1:1/unused")
