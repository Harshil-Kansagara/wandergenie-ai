from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.types import Lifespan

from app.api.access_log import AccessLog
from app.api.body_limit import BodyLimit
from app.api.error_answers import ErrorMiddleware, answer_http_error, answer_invalid
from app.core.config import Settings

MAX_BODY_BYTES = 16 * 1024


def create_api(settings: Settings, lifespan: Lifespan[FastAPI] | None = None) -> FastAPI:
    """Return an API without endpoints. It has everything that is the same for all of them."""
    return FastAPI(
        title="WanderGenie",
        version="0.1.0",
        lifespan=lifespan,
        exception_handlers={
            RequestValidationError: answer_invalid,
            HTTPException: answer_http_error,
        },
        # The first one is the outermost.
        middleware=[
            Middleware(AccessLog),
            Middleware(
                CORSMiddleware,
                allow_origins=settings.cors_origins,
                allow_methods=["GET", "POST", "DELETE"],
                allow_headers=["Content-Type"],
            ),
            Middleware(ErrorMiddleware),
            Middleware(BodyLimit, max_bytes=MAX_BODY_BYTES),
        ],
    )
