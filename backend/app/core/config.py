from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network
from typing import Literal

from pydantic import Field, SecretStr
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

    # The addresses of our web page. A browser lets no other page use the API.
    cors_origins: list[str] = ["http://localhost:4200"]

    # These protect the daily limits of the model and of Geoapify. MODEL=fake has no limits.
    trips_per_visitor_per_day: int = Field(default=3, ge=0)
    changes_per_visitor_per_day: int = Field(default=15, ge=0)
    trips_per_day: int = Field(default=8, ge=0)
    changes_per_day: int = Field(default=20, ge=0)
    runs_at_once: int = Field(default=2, ge=0)

    # Hides the addresses of the visitors.
    visitor_key: SecretStr | None = None
    # Our own proxies. Only they are believed when they say who the visitor is.
    trusted_proxies: list[IPv4Network | IPv6Network] = []


@lru_cache
def get_settings() -> Settings:
    return Settings()
