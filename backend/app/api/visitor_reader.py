from fastapi import Request

from app.services.visitor_address import VisitorAddress
from app.services.visitor_hasher import VisitorHasher


class VisitorReader:
    """Tells who sent a request, only as a hash."""

    def __init__(self, address: VisitorAddress, hasher: VisitorHasher) -> None:
        self._address = address
        self._hasher = hasher

    def read(self, request: Request) -> str:
        peer = request.client.host if request.client else None
        forwarded = request.headers.getlist("x-forwarded-for")
        return self._hasher.hash(self._address.find(peer, forwarded))
