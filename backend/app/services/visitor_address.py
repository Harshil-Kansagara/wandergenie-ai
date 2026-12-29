from collections.abc import Sequence
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)

VISITOR_BITS = 64  # of an IPv6 address
UNKNOWN = "unknown"


class VisitorAddress:
    """Finds the address that the daily limits count."""

    def __init__(self, trusted_proxies: Sequence[IPv4Network | IPv6Network]) -> None:
        self._proxies = trusted_proxies

    def find(self, peer: str | None, forwarded: list[str]) -> str:
        """Return the address of the visitor. For IPv6 only the start, because one home has it all.

        peer: who opened the connection. forwarded: every X-Forwarded-For header, in order. Anyone
        can send that header, so it is only read if the connection comes from our own proxy.
        """
        address = read_address(peer or "")
        if address is None:
            return UNKNOWN  # all of them share one limit

        # Each proxy adds the address it saw at the end, so we read from there, and stop at the
        # first one that is not our proxy. The visitor could have written the rest.
        for text in reversed(",".join(forwarded).split(",")):
            if not any(address in network for network in self._proxies):
                break
            earlier = read_address(text)
            if earlier is None:
                break
            address = earlier
        return shorten(address)


def read_address(text: str) -> IPv4Address | IPv6Address | None:
    try:
        address = ip_address(text.strip())
    except ValueError:
        return None
    # An IPv4 address can also be written as IPv6, such as ::ffff:203.0.113.7.
    return getattr(address, "ipv4_mapped", None) or address


def shorten(address: IPv4Address | IPv6Address) -> str:
    if isinstance(address, IPv4Address):
        return str(address)
    return str(ip_network((address, VISITOR_BITS), strict=False).network_address)
