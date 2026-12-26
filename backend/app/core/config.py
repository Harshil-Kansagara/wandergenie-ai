from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed, validated configuration for the whole service."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["local"] = "local"
    port: int = 8080
    log_level: str = "INFO"
    database_url: SecretStr

    geoapify_api_key: SecretStr | None = None

    redis_url: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
