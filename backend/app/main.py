import uvicorn

from app.core.application import WanderGenieApplication
from app.core.config import get_settings

SECONDS_TO_STOP = 10

app = WanderGenieApplication(get_settings()).build()


def run() -> None:
    """Start the server: uv run wandergenie. To reload after each change, use fastapi dev."""
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=get_settings().port,
        loop="asyncio:SelectorEventLoop",
        log_config=None,
        access_log=False,
        proxy_headers=False,
        timeout_graceful_shutdown=SECONDS_TO_STOP,
    )
