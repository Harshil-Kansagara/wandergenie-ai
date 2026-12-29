"""What is the same for every endpoint: errors, the size of a request, CORS and the logs."""

import logging
from collections.abc import Callable, Iterator
from typing import Annotated

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, StringConstraints

from app.api.api_app import MAX_BODY_BYTES, create_api
from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.storage.errors import NOT_SET_UP, DatabaseError

PAGE = {"Origin": "http://localhost:4200"}
TRIP_ID = "0b5c1a52-6f0e-4c39-9d0a-3f1f5a1d2c7e"
WORDS = "my-private-words"


class Body(BaseModel):
    text: Annotated[str, StringConstraints(min_length=1, max_length=5)]


def make_app(settings: Settings) -> FastAPI:
    app = create_api(settings)

    @app.get("/things/{thing_id}")
    def read(thing_id: str) -> str:
        return thing_id

    @app.post("/things")
    def add(body: Body) -> str:
        return body.text

    @app.get("/broken")
    def fail() -> None:
        raise RuntimeError(f"SELECT {WORDS}")

    @app.get("/no-database")
    def fail_to_read() -> None:
        raise DatabaseError(NOT_SET_UP)

    return app


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(make_app(settings))


@pytest.fixture
def start_logs(settings: Settings) -> Iterator[Callable[[], None]]:
    """Call it inside the test, so that capsys gets the logs as they are in the terminal."""
    root = logging.getLogger()
    before = root.handlers[:], root.level
    yield LoggingConfigurator(settings).configure
    root.handlers[:] = before[0]
    root.setLevel(before[1])


# Errors


def test_unexpected_error_shows_nothing_but_the_page_can_read_it(
    client: TestClient, start_logs: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    start_logs()
    response = client.get("/broken", headers=PAGE)
    assert (response.status_code, response.json()["code"]) == (500, "unexpected")
    assert WORDS not in response.text
    # Without this header, the browser reports a CORS error instead.
    assert response.headers["access-control-allow-origin"] == PAGE["Origin"]
    logs = capsys.readouterr().out
    assert "RuntimeError" in logs
    assert WORDS not in logs
    assert "Traceback" not in logs


def test_database_that_is_not_set_up(
    client: TestClient, start_logs: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    start_logs()
    response = client.get("/no-database")
    assert (response.status_code, response.json()["code"]) == (503, "unavailable")
    assert "setup" not in response.text
    assert NOT_SET_UP in capsys.readouterr().out  # the developer needs it


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"text": WORDS}, "Please use at most 5 characters."),
        ({"text": ""}, "Please write something first."),
        ({"words": WORDS}, "This request is not valid."),
    ],
)
def test_wrong_input_is_explained_but_never_repeated(
    client: TestClient, body: dict[str, str], message: str
) -> None:
    response = client.post("/things", json=body)
    assert response.status_code == 422
    assert response.json() == {"code": "invalid", "message": message, "retry_at": None}


def test_broken_json(client: TestClient) -> None:
    response = client.post(
        "/things", content=f"{{{WORDS}", headers={"Content-Type": "application/json"}
    )
    assert (response.status_code, response.json()["code"]) == (422, "invalid")
    assert WORDS not in response.text


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [("GET", "/nothing", 404, "not_found"), ("PUT", "/things", 405, "invalid")],
)
def test_wrong_address(client: TestClient, method: str, path: str, status: int, code: str) -> None:
    response = client.request(method, path)
    assert (response.status_code, response.json()["code"]) == (status, code)


def test_large_body_is_refused(client: TestClient) -> None:
    large = b"x" * (MAX_BODY_BYTES + 1)
    json = {**PAGE, "Content-Type": "application/json"}
    # The second one does not say its size first.
    for content in (large, iter([large[:10_000], large[10_000:]])):
        response = client.post("/things", content=content, headers=json)
        assert (response.status_code, response.json()["code"]) == (413, "too_large")
        assert "access-control-allow-origin" in response.headers


# CORS


def test_only_our_page_may_use_the_api(client: TestClient) -> None:
    def ask(origin: str) -> str | None:
        headers = {
            "Origin": origin,
            "Access-Control-Request-Method": "DELETE",
            "Access-Control-Request-Headers": "content-type",
        }
        response = client.options("/things/1", headers=headers)
        return response.headers.get("access-control-allow-origin")

    assert ask(PAGE["Origin"]) == PAGE["Origin"]
    assert ask("https://example.com") is None


# The logs


@pytest.mark.parametrize("trip_id", [TRIP_ID, TRIP_ID.replace("-", "%2D"), TRIP_ID.upper()])
def test_request_is_logged_without_the_trip_id(
    client: TestClient,
    start_logs: Callable[[], None],
    capsys: pytest.CaptureFixture[str],
    trip_id: str,
) -> None:
    start_logs()
    client.get(f"/things/{trip_id}")
    client.get(f"/nothing/{trip_id}")
    logs = capsys.readouterr().out
    assert "method=GET route=/things/{thing_id} status=200" in logs
    assert "route=unknown status=404" in logs
    assert TRIP_ID[:8] not in logs.lower()


def test_every_log_line_has_only_the_start_of_a_trip_id(
    start_logs: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    start_logs()
    logger = logging.getLogger("some.library")
    try:
        raise RuntimeError(TRIP_ID)
    except RuntimeError:
        logger.exception("GET /api/trips/%s", TRIP_ID.replace("-", "%2D"))
    logger.warning("Trip", extra={"fields": {"trip": TRIP_ID}})
    logs = capsys.readouterr().out
    assert logs.count("0b5c1a52...") == 3
    assert "3f1f5a1d2c7e" not in logs


def test_access_log_of_uvicorn_is_off(
    start_logs: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    start_logs()
    logging.getLogger("uvicorn.access").info("GET /api/trips/something")
    logging.getLogger("uvicorn.error").info("Application startup complete.")
    logs = capsys.readouterr().out
    assert "something" not in logs
    assert "startup complete" in logs
    # uvicorn asks this, and then does not even prepare the line.
    assert not logging.getLogger("uvicorn.access").hasHandlers()
