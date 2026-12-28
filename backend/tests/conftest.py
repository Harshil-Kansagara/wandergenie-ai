import os

import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import Settings

DATABASE_URL = "postgresql://user:not-a-real-password@localhost:5432/unused"


class ServerSettings(BaseSettings):
    """Real servers for the tests that need one, from .env or, in CI, environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    test_database_url: SecretStr | None = None
    redis_url: SecretStr | None = None


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """The real test database. Without one, the test is skipped, but in CI it fails."""
    url = ServerSettings().test_database_url
    if url:
        return url.get_secret_value()
    if os.environ.get("CI"):
        pytest.fail("TEST_DATABASE_URL is not set")
    pytest.skip("TEST_DATABASE_URL is not set")


@pytest.fixture
def settings() -> Settings:
    # _env_file=None keeps the developer's own .env out of the tests.
    return Settings(_env_file=None, app_env="local", database_url=DATABASE_URL)
