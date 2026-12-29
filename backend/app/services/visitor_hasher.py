import hashlib
import hmac
from collections.abc import Callable
from datetime import datetime

from pydantic import SecretStr

MIN_KEY_LENGTH = 32


class VisitorHasher:
    """Hides the address of a visitor. The hash is different every day, so nobody can be followed.

    It needs a key, because there are so few IPv4 addresses that all of them could be tried.
    """

    def __init__(self, key: SecretStr | None, now: Callable[[], datetime]) -> None:
        """now: the time in UTC. Raises ValueError if the key is missing or too short."""
        if key is None or len(key.get_secret_value()) < MIN_KEY_LENGTH:
            raise ValueError(f"VISITOR_KEY in .env needs at least {MIN_KEY_LENGTH} characters")
        self._key = key
        self._now = now

    def hash(self, address: str) -> str:
        message = f"{self._now().date()} {address}".encode()
        return hmac.new(self._key.get_secret_value().encode(), message, hashlib.sha256).hexdigest()
