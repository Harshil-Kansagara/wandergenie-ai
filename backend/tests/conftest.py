import pytest

from app.core.config import Settings

DATABASE_URL = "postgresql://user:not-a-real-password@localhost:5432/unused"


@pytest.fixture
def settings() -> Settings:
    # _env_file=None keeps the developer's own .env out of the tests.
    return Settings(_env_file=None, app_env="local", database_url=DATABASE_URL)
