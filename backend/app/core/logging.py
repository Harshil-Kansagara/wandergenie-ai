import logging
import re
import sys

from app.core.config import Settings

# At DEBUG these write whole prompts and answers, and at INFO every URL.
QUIET_LOGGERS = ("httpx", "httpx2", "httpcore", "groq", "openai", "ollama", "langsmith")
# Its warnings name the database server and user. We write our own errors.
SILENT_LOGGERS = ("psycopg",)

# "%2D" is another way to write "-" in an address.
TRIP_ID = re.compile(
    r"([0-9a-f]{8})(?:(?:-|%2D)[0-9a-f]{4}){3}(?:-|%2D)[0-9a-f]{12}", re.IGNORECASE
)


class LocalFormatter(logging.Formatter):
    """Readable single-line format for the terminal, with any structured fields appended.

    It shortens every trip ID, because a whole one is enough to open the trip.
    """

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            line += "  " + " ".join(f"{k}={v}" for k, v in fields.items())
        return TRIP_ID.sub(r"\1...", line)


class LoggingConfigurator:
    """Configures the root logger and sends uvicorn logs through it."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def configure(self) -> None:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(LocalFormatter())
        root = logging.getLogger()
        root.handlers[:] = [handler]
        root.setLevel(self._settings.log_level)
        for name in ("uvicorn", "uvicorn.error"):
            uv_logger = logging.getLogger(name)
            uv_logger.handlers.clear()
            uv_logger.propagate = True
        # It writes whole addresses, with the trip ID. AccessLog replaces it.
        access_logger = logging.getLogger("uvicorn.access")
        access_logger.handlers.clear()
        access_logger.propagate = False
        access_logger.disabled = True
        for name in QUIET_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)
        for name in SILENT_LOGGERS:
            logging.getLogger(name).setLevel(logging.CRITICAL)
