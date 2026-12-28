import logging
import sys

from app.core.config import Settings

# At DEBUG these write whole prompts and answers, and at INFO every URL.
QUIET_LOGGERS = ("httpx", "httpx2", "httpcore", "groq", "openai", "ollama", "langsmith")
# Its warnings name the database server and user. We write our own errors.
SILENT_LOGGERS = ("psycopg",)


class LocalFormatter(logging.Formatter):
    """Readable single-line format for the terminal, with any structured fields appended."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            line += "  " + " ".join(f"{k}={v}" for k, v in fields.items())
        return line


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
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            uv_logger = logging.getLogger(name)
            uv_logger.handlers.clear()
            uv_logger.propagate = True
        for name in QUIET_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)
        for name in SILENT_LOGGERS:
            logging.getLogger(name).setLevel(logging.CRITICAL)
