"""The whole app with MODEL=fake, on the real PostgreSQL."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from pydantic import SecretStr

from app.core.application import WanderGenieApplication
from app.core.cache import Cache
from app.core.config import Settings
from app.storage.database import Database
from app.storage.errors import UNREACHABLE
from tests.helpers.api import confirm, read_events
from tests.helpers.late_server import open_late_server

WEEKEND = {"text": "A weekend in Goa for 2 vegetarians"}


@asynccontextmanager
async def open_app(settings: Settings, url: SecretStr) -> AsyncIterator[AsyncClient]:
    """Start the app as a server does, and stop it afterwards."""
    settings = settings.model_copy(update={"database_url": url})
    app = WanderGenieApplication(settings, AsyncMock(spec=Cache)).build()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


def run(work: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(work(), loop_factory=asyncio.SelectorEventLoop)


def test_trip_is_planned_and_still_there_after_a_restart(
    settings: Settings, database_url: SecretStr
) -> None:
    async def work() -> None:
        async with open_app(settings, database_url) as client:
            trip = read_events(await client.post("/api/trips", json=WEEKEND))[-1][1]
            trip_id = trip["trip_id"]
            body = {"question_id": trip["question"]["id"], "answer": {"kind": "skip"}}
            trip = read_events(await client.post(f"/api/trips/{trip_id}/reply", json=body))[-1][1]

        async with open_app(settings, database_url) as client:
            events = read_events(await confirm(client, trip_id, trip["question"]["id"]))
            assert events[-1][0] == "plan"
            assert len(events[-1][1]["days"]) == 2

        async with open_app(settings, database_url) as client:
            assert (await client.get(f"/api/trips/{trip_id}")).json() == events[-1][1]
            assert (await client.delete(f"/api/trips/{trip_id}")).status_code == 204
            # PostgreSQL refuses this character, but it is only an unknown trip.
            assert (await client.get("/api/trips/a%00b")).status_code == 404

    run(work)


def find_server(url: SecretStr) -> tuple[str, int]:
    parts = conninfo_to_dict(url.get_secret_value())
    return str(parts.get("host", "127.0.0.1")), int(parts.get("port", 5432))


def change_server(url: SecretStr, port: int) -> SecretStr:
    return SecretStr(make_conninfo(url.get_secret_value(), host="127.0.0.1", port=port))


def test_app_starts_without_postgresql_and_connects_by_itself(
    settings: Settings,
    database_url: SecretStr,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("app.storage.database.SECONDS_TO_CONNECT", 1)

    async def work() -> None:
        async with open_late_server(*find_server(database_url)) as server:
            late = change_server(database_url, server.port)
            async with open_app(settings, late) as client:

                async def start() -> int:
                    return (await client.post("/api/trips", json=WEEKEND)).status_code

                async def wait_until_up() -> None:
                    async with asyncio.timeout(10):
                        while await start() != 200:
                            pass

                response = await client.post("/api/trips", json=WEEKEND)
                assert (response.status_code, response.json()["code"]) == (503, "unavailable")
                await server.open()
                await wait_until_up()

                await server.close()  # an outage while the app is running
                assert await start() == 503
                await server.open()
                await wait_until_up()

    run(work)
    logs = capsys.readouterr().out
    assert UNREACHABLE in logs
    assert "psycopg" not in logs  # its own lines name the server and the user


def test_lost_connection_is_replaced_before_it_is_used(database_url: SecretStr) -> None:
    """PostgreSQL was restarted while nobody used the app. The first user must not notice it."""

    async def work() -> None:
        async with open_late_server(*find_server(database_url)) as server:
            await server.open()
            async with Database(change_server(database_url, server.port)) as database:
                store = database.create_trip_store()
                await store.check()
                await server.close()
                await server.open()
                await store.check()

    run(work)


def test_app_without_the_tables_says_only_that_it_is_not_available(
    settings: Settings, test_database_url: str
) -> None:
    empty = SecretStr(make_conninfo(test_database_url, options="-c search_path=nothing_here"))

    async def work() -> None:
        async with open_app(settings, empty) as client:
            response = await client.post("/api/trips", json=WEEKEND)
            assert (response.status_code, response.json()["code"]) == (503, "unavailable")

    run(work)


def test_real_model_has_limits_and_the_sample_has_none(
    settings: Settings, database_url: SecretStr
) -> None:
    """The limit is 0, so nothing reaches the model or the network."""
    real = {
        "model": "groq:openai/gpt-oss-120b",
        "groq_api_key": SecretStr("not-a-real-key"),
        "visitor_key": SecretStr("not-a-real-key-but-32-characters"),
        "trips_per_visitor_per_day": 0,
    }

    async def work() -> None:
        async with open_app(settings.model_copy(update=real), database_url) as client:
            response = await client.post("/api/trips", json=WEEKEND)
            assert (response.status_code, response.json()["code"]) == (429, "limit_reached")
        no_trips = settings.model_copy(update={"trips_per_visitor_per_day": 0})
        async with open_app(no_trips, database_url) as client:
            read_events(await client.post("/api/trips", json=WEEKEND))

    run(work)
    with psycopg.connect(database_url.get_secret_value()) as connection:
        [(addresses,)] = connection.execute(
            "SELECT count(*) FROM daily_usage WHERE visitor LIKE '%127.0.0.1%'"
        ).fetchall()
    assert addresses == 0
