from fastapi import APIRouter, Response, status

from app.core.config import Settings
from app.core.database import is_database_up
from app.models.health_status import HealthStatus


class HealthController:
    """Exposes GET /api/health"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.router = APIRouter(prefix="/api", tags=["health"])
        self.router.add_api_route("/health", self.health, methods=["GET"])

    def health(self, response: Response) -> HealthStatus:
        database_up = is_database_up(self._settings.database_url.get_secret_value())
        if not database_up:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthStatus(
            status="ok" if database_up else "unavailable",
            service="wandergenie",
            env=self._settings.app_env,
        )
