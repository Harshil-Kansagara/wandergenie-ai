import importlib
from unittest.mock import Mock

import pytest

from app.core.config import get_settings
from tests.conftest import DATABASE_URL


def test_run_starts_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("PORT", "8123")
    start_server = Mock()
    monkeypatch.setattr("uvicorn.run", start_server)
    get_settings.cache_clear()
    try:
        importlib.import_module("app.main").run()
    finally:
        get_settings.cache_clear()

    assert start_server.call_args.args == ("app.main:app",)
    assert start_server.call_args.kwargs["port"] == 8123
