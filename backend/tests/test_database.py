import pytest

from app.core.database import is_database_up
from tests.conftest import ServerSettings


def test_running_database_is_up() -> None:
    url = ServerSettings().test_database_url
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    # A plain bool keeps the password out of the failure output.
    is_up = is_database_up(url.get_secret_value())
    assert is_up


def test_unreachable_database_is_not_up() -> None:
    # Port 1 has no server. Using the IP address avoids trying IPv6 as well.
    assert not is_database_up("postgresql://user:unused@127.0.0.1:1/unused")
