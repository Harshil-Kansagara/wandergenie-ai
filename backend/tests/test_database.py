from app.core.database import is_database_up


def test_running_database_is_up(test_database_url: str) -> None:
    # A plain bool keeps the password out of the failure output.
    is_up = is_database_up(test_database_url)
    assert is_up


def test_unreachable_database_is_not_up() -> None:
    # Port 1 has no server. Using the IP address avoids trying IPv6 as well.
    assert not is_database_up("postgresql://user:unused@127.0.0.1:1/unused")
