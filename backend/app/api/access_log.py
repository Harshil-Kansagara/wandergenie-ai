import logging
from time import monotonic

from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)


class AccessLog:
    """Logs each request, instead of uvicorn.

    It writes the address as "/api/trips/{trip_id}", because a trip ID is enough to open a trip.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        started = monotonic()
        status: int | None = None  # stays None if the browser left before the answer

        async def send_and_remember(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self._app(scope, receive, send_and_remember)
        finally:
            fields = {
                "method": scope["method"],
                # The router adds the route. What the browser typed is never logged.
                "route": getattr(scope.get("route"), "path_format", "unknown"),
                "status": status,
                "seconds": round(monotonic() - started, 1),
            }
            logger.info("Request", extra={"fields": fields})
