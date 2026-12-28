import math

from app.enums.failure_reason import FailureReason
from app.models.call_record import CallRecord


class ModelCallError(Exception):
    """The model gave no usable answer. The only error that leaves app/llm after startup.

    The message is always our own text, because a provider's message can contain the prompt, the
    answer or part of the key.
    """

    def __init__(
        self,
        message: str,
        reason: FailureReason,
        record: CallRecord,
        retry_after: float | None = None,
    ) -> None:
        """retry_after: the seconds the provider asked us to wait, if it did."""
        super().__init__(message)
        self.reason = reason
        self.record = record
        self.retry_after = retry_after

    @property
    def user_message(self) -> str:
        """Return the message, and how long to wait if it is more than a minute."""
        if self.retry_after is None or self.retry_after <= 60:
            return str(self)
        minutes = math.ceil(self.retry_after / 60)
        wait = f"{minutes} minutes" if minutes < 120 else f"{math.ceil(minutes / 60)} hours"
        return f"{self} You can continue in about {wait}."
