from ipaddress import ip_network
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from tests.conftest import DATABASE_URL


def test_database_url_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_database_password_is_not_printed(settings: Settings) -> None:
    assert "not-a-real-password" not in repr(settings)


def test_unknown_environment_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="lcoal", database_url=DATABASE_URL)


def test_settings_for_later_steps_are_allowed_in_env_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(f"DATABASE_URL={DATABASE_URL}\nGROQ_API_KEY=\n", encoding="utf-8")
    assert Settings(_env_file=env_file).database_url.get_secret_value() == DATABASE_URL


@pytest.mark.parametrize(
    ("lines", "field"),
    [
        # Pydantic would show every other setting when one is missing.
        ("GROQ_API_KEY=not-a-key", "database_url"),
        (f"DATABASE_URL={DATABASE_URL}\nPORT=not-a-key", "port"),
    ],
)
def test_error_names_the_setting_but_shows_no_value(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, lines: str, field: str
) -> None:
    for name in ("DATABASE_URL", "GROQ_API_KEY", "PORT"):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(lines, encoding="utf-8")
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=env_file)
    assert field in str(caught.value)
    assert "not-a-key" not in str(caught.value)


def test_proxies_are_read_as_networks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUSTED_PROXIES", '["10.0.0.0/8", "fd00::/8"]')
    settings = Settings(_env_file=None, database_url="postgresql://localhost/test")
    assert settings.trusted_proxies == [ip_network("10.0.0.0/8"), ip_network("fd00::/8")]


def test_limit_cannot_be_negative() -> None:
    with pytest.raises(ValidationError, match="trips_per_day"):
        Settings(_env_file=None, database_url="postgresql://localhost/test", trips_per_day=-1)
