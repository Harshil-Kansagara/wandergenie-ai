import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from httpx import AsyncClient

from app.agent.trip_agent import create_trip_id
from app.api.trips import TripController
from app.core.config import Settings
from app.models.plan import DayDraft
from tests.helpers.api import PROXY, VISITORS, confirm, open_api, read_events, start_trip
from tests.helpers.gate import Gate
from tests.helpers.trip_data import edit, understood
from tests.helpers.trip_service import Service

Work = Callable[[AsyncClient], Awaitable[None]]


def run(settings: Settings, service: Service, work: Work, peer: str = "203.0.113.7") -> None:
    async def with_client() -> None:
        async with open_api(settings, service, peer) as client:
            await work(client)

    asyncio.run(with_client())


# From the first request to the last


def test_whole_life_of_a_trip(settings: Settings) -> None:
    async def work(client: AsyncClient) -> None:
        trip_id, question_id = await start_trip(client)
        events = read_events(await confirm(client, trip_id, question_id))
        assert [name for name, _ in events] == ["started", *["step"] * 4, "plan"]
        assert events[0][1] == {"trip_id": trip_id}
        plan = events[-1][1]
        assert (len(plan["days"]), plan["can_undo"]) == (2, False)
        assert (await client.get(f"/api/trips/{trip_id}")).json() == plan

        events = read_events(
            await client.post(f"/api/trips/{trip_id}/edit", json={"text": "80000 rupees"})
        )
        assert events[-1][1]["details"]["budget_inr"] == 80_000
        undone = await client.post(f"/api/trips/{trip_id}/undo")
        assert undone.json()["details"] == plan["details"]

        listed = (await client.post("/api/trips/list", json={"trip_ids": [trip_id]})).json()
        assert [set(trip) for trip in listed] == [{"id", "title", "status", "updated_at"}]
        deleted = await client.delete(f"/api/trips/{trip_id}")
        assert (deleted.status_code, deleted.content) == (204, b"")
        assert (await client.get(f"/api/trips/{trip_id}")).status_code == 404

    run(settings, Service(edits=[edit("budget", budget_inr=80_000)]), work)


def test_each_kind_of_answer(settings: Settings) -> None:
    """The user skips the question about the budget, and then gives it at the next question."""
    service = Service(understand=[understood(budget_inr=None), understood()])

    async def work(client: AsyncClient) -> None:
        trip_id, question_id = await start_trip(client)
        for answer, budget in (
            ({"kind": "skip"}, None),
            ({"kind": "text", "text": "90000"}, 90_000),
        ):
            body = {"question_id": question_id, "answer": answer}
            response = await client.post(f"/api/trips/{trip_id}/reply", json=body)
            name, trip = read_events(response)[-1]
            assert (name, trip["question"]["kind"]) == ("question", "place")
            assert trip["details"]["budget_inr"] == budget
            question_id = trip["question"]["id"]

    run(settings, service, work)


# Errors come before the stream


@pytest.mark.parametrize(
    "trip_id", [create_trip_id(), create_trip_id().upper(), "nothing", "a%00b", "%F0%9F%98%80"]
)
def test_unknown_or_invalid_trip(settings: Settings, trip_id: str) -> None:
    async def work(client: AsyncClient) -> None:
        body = {"question_id": "q", "answer": {"kind": "confirm"}}
        for method, path, json_body in (
            ("GET", "", None),
            ("DELETE", "", None),
            ("POST", "/undo", None),
            ("POST", "/resume", None),
            ("POST", "/reply", body),
            ("POST", "/edit", {"text": "cheaper"}),
        ):
            response = await client.request(method, f"/api/trips/{trip_id}{path}", json=json_body)
            assert (response.status_code, response.json()["code"]) == (404, "not_found"), path

    run(settings, Service(), work)


def test_action_that_is_not_possible(settings: Settings) -> None:
    async def work(client: AsyncClient) -> None:
        trip_id, question_id = await start_trip(client)
        for response in (
            await client.post(f"/api/trips/{trip_id}/edit", json={"text": "cheaper"}),
            await client.post(f"/api/trips/{trip_id}/resume"),
            await client.post(f"/api/trips/{trip_id}/undo"),
            await confirm(client, trip_id, "an-old-question"),
        ):
            assert (response.status_code, response.json()["code"]) == (409, "not_possible")
        assert read_events(await confirm(client, trip_id, question_id))[-1][0] == "plan"

    run(settings, Service(), work)


def test_trip_can_be_read_but_not_changed_while_it_is_planned(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def work(client: AsyncClient) -> None:
        gate = Gate(monkeypatch, DayDraft)
        trip_id, question_id = await start_trip(client)
        planning = asyncio.create_task(confirm(client, trip_id, question_id))
        await gate.reached.wait()
        assert (await client.get(f"/api/trips/{trip_id}")).json()["is_running"] is True
        for response in (
            await client.delete(f"/api/trips/{trip_id}"),
            await client.post(f"/api/trips/{trip_id}/undo"),
            await client.post(f"/api/trips/{trip_id}/resume"),
        ):
            assert (response.status_code, response.json()["code"]) == (409, "busy")
        gate.is_open.set()
        assert read_events(await planning)[-1][0] == "plan"

    run(settings, Service(), work)


def test_reached_limit_says_when_to_try_again(settings: Settings) -> None:
    service = Service()
    service.limits.is_reached = True

    async def work(client: AsyncClient) -> None:
        response = await client.post("/api/trips", json={"text": "2 days in Goa"})
        assert (response.status_code, response.json()["code"]) == (429, "limit_reached")
        assert response.json()["retry_at"] is not None

    run(settings, service, work)


def test_too_many_trips_at_once(settings: Settings) -> None:
    async def work(client: AsyncClient) -> None:
        response = await client.post("/api/trips", json={"text": "2 days in Goa"})
        assert (response.status_code, response.json()["code"]) == (503, "planner_busy")

    run(settings, Service(slots=0), work)


# What the browser sends


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("", {"text": "x" * 1001}),
        ("", {"text": "   "}),
        ("/{id}/edit", {"text": "x" * 501}),
        ("/{id}/reply", {"question_id": "q", "answer": {"kind": "text", "text": "x" * 501}}),
        ("/{id}/reply", {"question_id": "q", "answer": {"kind": "text", "text": ""}}),
        ("/{id}/reply", {"question_id": "q", "answer": {"kind": "secret"}}),
        ("/list", {"trip_ids": ["x"] * 51}),
    ],
)
def test_wrong_input(settings: Settings, path: str, body: dict[str, Any]) -> None:
    service = Service()

    async def work(client: AsyncClient) -> None:
        path_with_id = path.replace("{id}", create_trip_id())
        response = await client.post(f"/api/trips{path_with_id}", json=body)
        assert (response.status_code, response.json()["code"]) == (422, "invalid")
        assert "secret" not in response.text

    run(settings, service, work)
    assert service.limits.counted == []


def test_longest_text_is_allowed(settings: Settings) -> None:
    async def work(client: AsyncClient) -> None:
        read_events(await client.post("/api/trips", json={"text": "₹" * 1000}))

    run(settings, Service(), work)


def test_list_leaves_out_what_it_does_not_know(settings: Settings) -> None:
    async def work(client: AsyncClient) -> None:
        first, _ = await start_trip(client)
        second, _ = await start_trip(client)
        await start_trip(client)  # not asked for, so not returned
        ids = [first, second, create_trip_id(), "not an ID", "\x00"]
        response = await client.post("/api/trips/list", json={"trip_ids": ids})
        assert [trip["id"] for trip in response.json()] == [second, first]
        assert (await client.get("/api/trips")).status_code == 405  # never all trips

    run(settings, Service(understand=[understood()] * 3), work)


def test_visitor_is_counted_by_a_hash_of_the_real_address(settings: Settings) -> None:
    service = Service(understand=[understood()] * 2)

    async def work(client: AsyncClient) -> None:
        for forwarded in ("198.51.100.1", "198.51.100.2"):
            headers = {"X-Forwarded-For": forwarded}
            await client.post("/api/trips", json={"text": "2 days in Goa"}, headers=headers)

    run(settings, service, work, peer=PROXY)
    visitors = {visitor for _, visitor in service.limits.counted}
    assert {len(visitor) for visitor in visitors} == {64}
    assert len(visitors) == 2


# When the browser leaves


def test_browser_that_leaves_stops_the_trip_after_the_step(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Speaks to the app like a server does, because the client cannot leave early."""

    async def work(client: AsyncClient) -> None:
        gate = Gate(monkeypatch, DayDraft)
        trip_id, question_id = await start_trip(client)
        body = json.dumps({"question_id": question_id, "answer": {"kind": "confirm"}}).encode()
        messages = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive() -> dict[str, Any]:
            if messages:
                return messages.pop()
            await gate.reached.wait()
            return {"type": "http.disconnect"}

        async def send(_: dict[str, Any]) -> None:
            pass

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": f"/api/trips/{trip_id}/reply",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "client": ("203.0.113.7", 50_000),
            "server": ("test", 80),
        }
        async with asyncio.timeout(5):
            await client._transport.app(scope, receive, send)
        assert service.lock.is_held(trip_id)  # the step is not lost
        gate.is_open.set()
        await service.wait_until_free(trip_id)
        assert service.drafts() == 1
        trip = (await client.get(f"/api/trips/{trip_id}")).json()
        assert (trip["status"], trip["is_running"], len(trip["days"])) == ("unfinished", False, 1)

        events = read_events(await client.post(f"/api/trips/{trip_id}/resume"))
        assert events[-1][0] == "plan"
        assert service.drafts() == 2

    service = Service()
    run(settings, service, work)


def test_streams_and_answers_are_described_for_the_page() -> None:
    """The names are shown in /docs."""
    controller = TripController(Service().runs, VISITORS)
    assert [route.name for route in controller.router.routes] == [
        "start",
        "reply",
        "edit",
        "resume",
        "find",
        "read",
        "undo",
        "delete",
    ]
