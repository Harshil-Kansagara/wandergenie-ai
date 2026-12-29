from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed, validated configuration for the whole service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: Literal["local"] = "local"
    port: int = 8080
    log_level: str = "INFO"
    database_url: SecretStr

    # The provider and the model, such as groq:openai/gpt-oss-120b. PROFILES lists them all.
    model: str = "fake"
    # How long MODEL=fake waits before each answer.
    sample_seconds: float = 1
    groq_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    ollama_base_url: str = "http://localhost:11434"

    geoapify_api_key: SecretStr | None = None

    redis_url: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
