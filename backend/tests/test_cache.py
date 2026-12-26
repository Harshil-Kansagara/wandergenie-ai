import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.cache import Cache, CacheFactory, DiskCache, RedisCache, cache_key
from app.core.config import Settings
from tests.conftest import ServerSettings

HOUR = timedelta(hours=1)
REDIS_URL = ServerSettings().redis_url
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="REDIS_URL is not set")


@asynccontextmanager
async def open_cache(name: str, folder: Path) -> AsyncIterator[Cache]:
    if name == "disk":
        yield DiskCache(folder)
        return
    assert REDIS_URL is not None
    async with Redis.from_url(
        REDIS_URL.get_secret_value(),
        decode_responses=True,
        socket_connect_timeout=2,
        retry=Retry(NoBackoff(), 0),
    ) as client:
        try:
            await client.ping()
            is_running = True
        except (RedisConnectionError, RedisTimeoutError):
            is_running = False
        if not is_running:  # outside the except block, because the error can contain the address
            pytest.fail("Redis is not running. Start it, or remove REDIS_URL.", pytrace=False)
        yield RedisCache(client)


# Every test below runs against both classes.
both_caches = pytest.mark.parametrize("name", ["disk", pytest.param("redis", marks=needs_redis)])


@both_caches
def test_saved_text_is_returned(name: str, tmp_path: Path) -> None:
    async def run() -> None:
        async with open_cache(name, tmp_path) as cache:
            key = cache_key("test", uuid4().hex)
            assert await cache.get(key) is None
            await cache.set(key, "Café गोवा", HOUR)
            assert await cache.get(key) == "Café गोवा"
            await cache.set(key, "newer", HOUR)
            assert await cache.get(key) == "newer"

    asyncio.run(run())


@both_caches
def test_expired_text_is_not_returned(name: str, tmp_path: Path) -> None:
    async def run() -> None:
        async with open_cache(name, tmp_path) as cache:
            key = cache_key("test", uuid4().hex)
            await cache.set(key, "old", timedelta(seconds=1))
            await asyncio.sleep(1.1)
            assert await cache.get(key) is None

    asyncio.run(run())


def test_disk_cache_survives_a_restart(tmp_path: Path) -> None:
    folder = tmp_path / "new" / "folder"
    asyncio.run(DiskCache(folder).set("wandergenie:v2:test:a", "saved", HOUR))
    assert asyncio.run(DiskCache(folder).get("wandergenie:v2:test:a")) == "saved"
    assert len(list(folder.iterdir())) == 1  # no temporary file is left


def test_damaged_file_counts_as_missing(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    asyncio.run(cache.set("key", "saved", HOUR))
    for file in tmp_path.iterdir():
        file.write_text("{half a fi", encoding="utf-8")
    assert asyncio.run(cache.get("key")) is None


def test_redis_down_is_a_miss_with_one_warning(caplog: pytest.LogCaptureFixture) -> None:
    async def run() -> None:
        async with Redis.from_url(
            "redis://:not-a-real-password@127.0.0.1:1",  # nothing listens on port 1
            decode_responses=True,
            socket_connect_timeout=0.2,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            cache = RedisCache(client)
            assert await cache.get("key") is None
            await cache.set("key", "value", HOUR)
            assert await cache.get("key") is None

    with caplog.at_level(logging.WARNING):
        asyncio.run(run())
    assert len(caplog.records) == 1
    assert "not-a-real-password" not in caplog.text


class FlakyRedis:
    """Raises each given error in turn. None means that the call works."""

    def __init__(self, *errors: Exception | None) -> None:
        self._errors = list(errors)
        self.calls = 0

    async def set(self, *_: Any, **__: Any) -> None:
        self.calls += 1
        error = self._errors.pop(0)
        if error:
            raise error

    async def get(self, key: str) -> str:
        await self.set()
        return "saved"


class Clock:
    """A clock that only moves when a test moves it."""

    def __init__(self) -> None:
        self.seconds = 1000.0

    def __call__(self) -> float:
        return self.seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr("app.core.cache.monotonic", clock)
    return clock


def test_redis_is_skipped_for_30_seconds_after_a_failure(clock: Clock) -> None:
    redis = FlakyRedis(RedisConnectionError(), None)
    cache = RedisCache(cast(Redis, redis))
    assert asyncio.run(cache.get("key")) is None
    clock.seconds += 29
    assert asyncio.run(cache.get("key")) is None
    asyncio.run(cache.set("key", "value", HOUR))
    assert redis.calls == 1

    clock.seconds += 1
    assert asyncio.run(cache.get("key")) == "saved"
    assert redis.calls == 2


def test_redis_that_is_still_down_is_skipped_again_without_a_new_warning(
    clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    redis = FlakyRedis(RedisConnectionError(), RedisConnectionError())
    cache = RedisCache(cast(Redis, redis))
    asyncio.run(cache.get("key"))
    clock.seconds += 30
    asyncio.run(cache.get("key"))
    asyncio.run(cache.get("key"))
    assert redis.calls == 2
    assert len(caplog.records) == 1


def test_second_redis_outage_is_logged_again(
    clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    down = RedisConnectionError()
    cache = RedisCache(cast(Redis, FlakyRedis(down, None, down)))
    for _ in range(3):
        asyncio.run(cache.set("key", "value", HOUR))
        clock.seconds += 30
    assert len(caplog.records) == 2


def test_other_errors_are_not_reported_as_redis_down() -> None:
    cache = RedisCache(cast(Redis, FlakyRedis(TypeError("a bug"))))
    with pytest.raises(TypeError):
        asyncio.run(cache.set("key", "value", HOUR))


def test_disk_problem_is_only_a_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    not_a_folder = tmp_path / "file"
    not_a_folder.write_text("", encoding="utf-8")
    asyncio.run(DiskCache(not_a_folder).set("key", "value", HOUR))
    assert len(caplog.records) == 1


def test_cache_key_is_stable_and_different_for_different_parts() -> None:
    key = cache_key("places", "ab", "c")
    assert key.startswith("wandergenie:v2:places:")
    assert key == cache_key("places", "ab", "c")
    others = {
        cache_key("places", "a", "bc"),
        cache_key("places", "ab"),
        cache_key("weather", "ab", "c"),
    }
    assert key not in others
    assert len(others) == 3


@pytest.mark.parametrize(
    ("redis_url", "expected"),
    [(None, DiskCache), ("", DiskCache), ("redis://localhost:6379", RedisCache)],
)
def test_factory_chooses_the_cache(
    settings: Settings, redis_url: str | None, expected: type[Cache]
) -> None:
    changed = Settings.model_validate({**settings.model_dump(), "redis_url": redis_url})
    assert isinstance(CacheFactory(changed).create(), expected)
