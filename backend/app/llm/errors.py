from app.enums.failure_reason import FailureReason
from app.llm.call_record import CallRecord


class ModelCallError(Exception):
    """The model gave no usable answer. The only error that leaves app/llm after startup.

    The message is always our own text, because a provider's message can contain the prompt, the
    answer or part of the key.
    """

    def __init__(self, message: str, reason: FailureReason, record: CallRecord) -> None:
        super().__init__(message)
        self.reason = reason
        self.record = record
