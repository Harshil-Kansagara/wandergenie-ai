import pytest

from app.core.application import WanderGenieApplication
from app.core.config import Settings
from tests.helpers.api import open_server


def get_health(settings: Settings, monkeypatch: pytest.MonkeyPatch, database_up: bool):
    monkeypatch.setattr("app.api.health.is_database_up", lambda _url: database_up)
    with open_server(WanderGenieApplication(settings).build()) as client:
        return client.get("/api/health")


def test_health_is_ok_when_database_is_up(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = get_health(settings, monkeypatch, database_up=True)
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["service"], body["env"]) == ("ok", "wandergenie", "local")


def test_health_is_503_when_database_is_down(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = get_health(settings, monkeypatch, database_up=False)
    assert response.status_code == 503
    assert response.json()["status"] != "ok"
