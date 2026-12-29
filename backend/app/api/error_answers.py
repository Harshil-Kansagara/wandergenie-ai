"""Every error reaches the browser as an ErrorView, and never with details of the server."""

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.models.error_view import ErrorCode, ErrorView
from app.services.error_view_maker import log_error, make_error_view

STATUSES: dict[ErrorCode, int] = {
    "not_found": 404,
    "busy": 409,
    "not_possible": 409,
    "limit_reached": 429,
    "planner_busy": 503,
    "unavailable": 503,
    "unreadable": 500,
    "unexpected": 500,
}
# The developer must look at these. The others are normal.
LOGGED: set[ErrorCode] = {"unavailable", "unreadable", "unexpected"}


class ErrorMiddleware:
    """Answers the errors that no endpoint handled.

    It must be inside CORSMiddleware, or the browser hides the answer from our page. FastAPI's own
    place for this is outside of it, and also logs the text of the error.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        has_started = False

        async def send_and_remember(message: Message) -> None:
            nonlocal has_started
            has_started = True
            await send(message)

        try:
            await self._app(scope, receive, send_and_remember)
        except Exception as error:
            view = make_error_view(error)
            if view.code in LOGGED:
                log_error(error)
            if not has_started:  # otherwise the server closes the connection
                await make_answer(view, STATUSES[view.code])(scope, receive, send)


async def answer_invalid(_: Request, error: RequestValidationError) -> JSONResponse:
    return make_answer(ErrorView(code="invalid", message=explain(error)), 422)


async def answer_http_error(_: Request, error: HTTPException) -> JSONResponse:
    """For errors that FastAPI finds itself, such as an unknown address."""
    match error.status_code:
        case 404:
            view = ErrorView(code="not_found", message="There is nothing at this address.")
        case 413:
            view = ErrorView(code="too_large", message="This text is too long.")
        case _:
            view = ErrorView(code="invalid", message="This request is not valid.")
    return make_answer(view, error.status_code)


def explain(error: RequestValidationError) -> str:
    """Pydantic's own text repeats what the user typed, so write our own."""
    first = error.errors()[0]
    match first["type"]:
        case "string_too_long":
            return f"Please use at most {first['ctx']['max_length']} characters."
        case "string_too_short":
            return "Please write something first."
        case _:
            return "This request is not valid."


def make_answer(view: ErrorView, status: int) -> JSONResponse:
    return JSONResponse(view.model_dump(mode="json"), status)
