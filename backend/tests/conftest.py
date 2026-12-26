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


@pytest.fixture
def settings() -> Settings:
    # _env_file=None keeps the developer's own .env out of the tests.
    return Settings(_env_file=None, app_env="local", database_url=DATABASE_URL)
