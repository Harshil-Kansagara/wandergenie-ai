import asyncio
import importlib
import logging
from collections.abc import Callable
from unittest.mock import Mock

import pytest
from uvicorn import Config

from app.core.config import get_settings
from tests.conftest import DATABASE_URL


@pytest.fixture
def configure(monkeypatch: pytest.MonkeyPatch) -> Callable[[], Config]:
    """Return what uvicorn makes of our options, without starting the server.

    Call it inside the test, because pytest adds its own log handlers when the test begins.
    """
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("MODEL", "fake")
    monkeypatch.setenv("PORT", "8123")
    start_server = Mock()
    monkeypatch.setattr("uvicorn.run", start_server)
    get_settings.cache_clear()
    try:
        importlib.import_module("app.main").run()
    finally:
        get_settings.cache_clear()
    return lambda: Config(*start_server.call_args.args, **start_server.call_args.kwargs)


def test_server_uses_the_port_and_a_loop_that_works_with_postgresql(
    configure: Callable[[], Config],
) -> None:
    config = configure()
    assert (config.app, config.port) == ("app.main:app", 8123)
    assert config.get_loop_factory() is asyncio.SelectorEventLoop


def test_uvicorn_does_not_write_addresses(
    configure: Callable[[], Config],
) -> None:
    """The app is loaded before uvicorn sets up its logs, so uvicorn could undo our setup."""
    configure()
    assert not logging.getLogger("uvicorn.access").hasHandlers()


def test_uvicorn_does_not_change_the_address_of_the_visitor(
    configure: Callable[[], Config],
) -> None:
    assert configure().proxy_headers is False
