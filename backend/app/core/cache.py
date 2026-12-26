import hashlib
import json
import logging
import os
import tempfile
from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic

from redis.asyncio import Redis, RedisError

from app.core.config import Settings

CACHE_FOLDER = Path(__file__).parents[2] / ".cache"
SECONDS_BEFORE_RETRY = 30  # after a failed Redis call, which can take a second

logger = logging.getLogger(__name__)


def cache_key(group: str, *parts: str) -> str:
    """Build a key such as "wandergenie:v2:places:<hash>".

    Raise the version when a saved model changes, so that older entries are not used.

    parts: everything that changes the answer, but never a secret.
    """
    hasher = hashlib.sha256()

    for part in parts:
        encoded = part.encode("utf-8")
        hasher.update(len(encoded).to_bytes(8, byteorder="big"))
        hasher.update(encoded)

    digest = hasher.hexdigest()
    return f"wandergenie:v2:{group}:{digest}"


class Cache(ABC):
    """Keeps text for a limited time. Any part of the app can use it."""

    @abstractmethod
    async def get(self, key: str) -> str | None:
        """Return the saved text, or None if it is missing or has expired."""

    @abstractmethod
    async def set(self, key: str, value: str, ttl: timedelta) -> None:
        """Save the text and replace any older one. It expires after ttl."""

    @abstractmethod
    async def close(self) -> None:
        """Release connections when the app stops."""


class RedisCache(Cache):
    """Keeps text in Redis. If Redis is down, it acts like an empty cache.

    After a failed call, Redis is skipped for a while, so that the app does not wait every time.
    """

    def __init__(self, client: Redis) -> None:
        """client: must use decode_responses=True, so that get returns text."""
        self._client = client
        self._is_down = False
        self._retry_at = 0.0

    async def get(self, key: str) -> str | None:
        if self._is_skipped():
            return None
        try:
            value = await self._client.get(key)
        except RedisError:
            self._mark_down()
            return None
        self._is_down = False
        return value

    async def set(self, key: str, value: str, ttl: timedelta) -> None:
        if self._is_skipped():
            return
        try:
            await self._client.set(key, value, ex=ttl)
        except RedisError:
            self._mark_down()
        else:
            self._is_down = False

    async def close(self) -> None:
        await self._client.aclose()

    def _is_skipped(self) -> bool:
        return self._is_down and monotonic() < self._retry_at

    def _mark_down(self) -> None:
        """Log one warning per outage. Leave out the error, which can contain the address."""
        self._retry_at = monotonic() + SECONDS_BEFORE_RETRY
        if not self._is_down:
            logger.warning("Redis is unavailable, so the cache is skipped until it is back.")
            self._is_down = True


class DiskCache(Cache):
    """Keeps each text in its own JSON file, with its expiry time. Needs no Redis."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def _path_for(self, key: str) -> Path:
        """Hash the key, because Windows does not allow ":" in file names."""
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self._folder / f"{digest}.json"

    async def get(self, key: str) -> str | None:
        path = self._path_for(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            value = data["value"]
            expires_at = datetime.fromisoformat(data["expires_at"])
            if not isinstance(value, str):
                return None

            if expires_at.tzinfo is None:
                return None

            if datetime.now(UTC) >= expires_at:
                path.unlink(missing_ok=True)
                return None

            return value
        except (OSError, ValueError, TypeError, KeyError):  # missing or damaged
            return None

    async def set(self, key: str, value: str, ttl: timedelta) -> None:
        data = {"value": value, "expires_at": (datetime.now(UTC) + ttl).isoformat()}
        try:
            self._write(self._path_for(key), json.dumps(data, ensure_ascii=False))
        except OSError as error:
            logger.warning("Could not save to the disk cache: %s", error.strerror)

    async def close(self) -> None:
        """Nothing to release."""

    def _write(self, path: Path, text: str) -> None:
        """Write a temporary file, then rename it, so a crash never leaves half a file."""
        self._folder.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".tmp", dir=self._folder, delete=False
            ) as temp_file:
                temp_path = Path(temp_file.name)
                temp_file.write(text)
            os.replace(temp_path, path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


class CacheFactory:
    """Chooses the cache from the settings."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def create(self) -> Cache:
        """Return a RedisCache if redis_url is set, otherwise a DiskCache."""
        redis_url = self._settings.redis_url
        if not redis_url:  # also true for an empty REDIS_URL= line
            return DiskCache(CACHE_FOLDER)

        # Short timeouts and no retries, so that Redis never slows the app much when it is down.
        client = Redis.from_url(
            redis_url.get_secret_value(),
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
            retry=None,
        )
        return RedisCache(client)
