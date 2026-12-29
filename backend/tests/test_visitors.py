from datetime import UTC, datetime
from ipaddress import ip_network

import pytest
from pydantic import SecretStr

from app.services.visitor_address import VisitorAddress
from app.services.visitor_hasher import VisitorHasher

KEY = SecretStr("not-a-real-key-but-32-characters")
TODAY = datetime(2027, 1, 3, 12, tzinfo=UTC)
PROXY = "10.0.0.5"
address = VisitorAddress([ip_network("10.0.0.0/24"), ip_network("fd00::/8")])


@pytest.mark.parametrize(
    ("peer", "forwarded", "expected"),
    [
        ("203.0.113.7", [], "203.0.113.7"),
        # Anyone can send this header, so only our own proxies are believed.
        ("203.0.113.7", ["198.51.100.1"], "203.0.113.7"),
        (PROXY, ["198.51.100.1"], "198.51.100.1"),
        # The visitor wrote the first one, and our proxy added the last one.
        (PROXY, ["1.1.1.1, 198.51.100.1"], "198.51.100.1"),
        (PROXY, ["1.1.1.1", "198.51.100.1"], "198.51.100.1"),
        # Two of our proxies in a row.
        (PROXY, ["198.51.100.1, 10.0.0.6"], "198.51.100.1"),
        (PROXY, [], PROXY),
        (PROXY, ["not an address"], PROXY),
        (PROXY, ["198.51.100.1, unknown"], PROXY),
        # The same visitor, in the two ways of writing an IPv4 address.
        ("::ffff:203.0.113.7", [], "203.0.113.7"),
        ("::ffff:10.0.0.5", ["198.51.100.1"], "198.51.100.1"),
        ("fd00::1", ["198.51.100.1"], "198.51.100.1"),
        # One home gets the whole /64 and can use a new address for every request.
        ("2001:db8:1:2:3:4:5:6", [], "2001:db8:1:2::"),
        ("2001:db8:1:2:9:9:9:9", [], "2001:db8:1:2::"),
        ("2001:db8:1:3::1", [], "2001:db8:1:3::"),
        (None, [], "unknown"),
        ("testclient", ["198.51.100.1"], "unknown"),
    ],
)
def test_address_of_the_visitor(peer: str | None, forwarded: list[str], expected: str) -> None:
    assert address.find(peer, forwarded) == expected


def test_hash_hides_the_address_and_changes_every_day() -> None:
    now = [TODAY]
    hasher = VisitorHasher(KEY, now=lambda: now[0])
    first = hasher.hash("203.0.113.7")
    assert first == hasher.hash("203.0.113.7")
    assert first != hasher.hash("203.0.113.8")
    assert (len(first), "203.0" in first) == (64, False)
    now[0] = TODAY.replace(day=4)
    assert hasher.hash("203.0.113.7") != first


def test_hash_needs_the_key() -> None:
    """Without it, every IPv4 address could be tried."""
    other = SecretStr("another-key-that-is-32-characters")
    hashes = {VisitorHasher(key, lambda: TODAY).hash("203.0.113.7") for key in (KEY, other)}
    assert len(hashes) == 2


@pytest.mark.parametrize("key", [None, SecretStr(""), SecretStr("too-short")])
def test_missing_or_short_key_says_what_to_do(key: SecretStr | None) -> None:
    with pytest.raises(ValueError, match="VISITOR_KEY") as caught:
        VisitorHasher(key, lambda: TODAY)
    assert "too-short" not in str(caught.value)
