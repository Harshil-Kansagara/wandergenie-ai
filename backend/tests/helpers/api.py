"""The API in memory, without a server, for tests that run in one event loop."""

import asyncio
import json
from ipaddress import ip_network
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr

from app.api.api_app import create_api
from app.api.trips import TripController
from app.api.visitor_reader import VisitorReader
from app.core.config import Settings
from app.services.visitor_address import VisitorAddress
from app.services.visitor_hasher import VisitorHasher
from tests.helpers.trip_data import NOW
from tests.helpers.trip_service import Service

PROXY = "10.0.0.5"
VISITORS = VisitorReader(
    VisitorAddress([ip_network("10.0.0.0/24")]),
    VisitorHasher(SecretStr("not-a-real-key-but-32-characters"), now=lambda: NOW),
)


def open_server(app: FastAPI) -> TestClient:
    """Return a client that also starts and stops the app. Use it with "with"."""
    # psycopg does not work with the default event loop of Windows.
    return TestClient(app, backend_options={"loop_factory": asyncio.SelectorEventLoop})


def open_api(settings: Settings, service: Service, peer: str = "203.0.113.7") -> AsyncClient:
    """Return a client for the API of this service. Use it with "async with".

    peer: the address that sends the requests.
    """
    app = create_api(settings)
    app.include_router(TripController(service.runs, VISITORS).router)
    transport = ASGITransport(app=app, client=(peer, 50_000))
    return AsyncClient(transport=transport, base_url="http://test")


def read_events(response: Response) -> list[tuple[str, Any]]:
    """Return the name and the data of each event in a stream."""
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


async def start_trip(client: AsyncClient) -> tuple[str, str]:
    """Run a new trip until its question. Return the ID of the trip and of the question."""
    events = read_events(await client.post("/api/trips", json={"text": "2 days in Goa"}))
    trip = events[-1][1]
    return trip["trip_id"], trip["question"]["id"]


async def confirm(client: AsyncClient, trip_id: str, question_id: str) -> Response:
    """Answer that the place is right, so that the trip is planned."""
    body = {"question_id": question_id, "answer": {"kind": "confirm"}}
    return await client.post(f"/api/trips/{trip_id}/reply", json=body)
