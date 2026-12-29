from datetime import datetime


class LimitReachedError(Exception):
    """The visitor used up a daily limit. The message may be shown to the user."""

    def __init__(self, message: str, retry_at: datetime) -> None:
        super().__init__(message)
        self.retry_at = retry_at


class PlannerBusyError(Exception):
    """All visitors together need too much. The message may be shown to the user."""

    def __init__(self, message: str, retry_at: datetime | None = None) -> None:
        """retry_at: None if a place can be free at any moment."""
        super().__init__(message)
        self.retry_at = retry_at
