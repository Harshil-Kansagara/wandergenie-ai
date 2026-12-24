import uvicorn

from app.core.application import WanderGenieApplication
from app.core.config import get_settings

app = WanderGenieApplication(get_settings()).build()


def run() -> None:
    settings = get_settings()
    uvicorn.run("app.main:app", host="127.0.0.1", port=settings.port, reload=True)
