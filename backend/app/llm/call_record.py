from dataclasses import dataclass

from langchain_core.messages.ai import UsageMetadata
from pydantic import BaseModel

from app.enums.failure_reason import FailureReason


class CallRecord(BaseModel):
    """What one ask cost, over all its tries. It never contains a prompt, an answer or a key."""

    provider: str
    model: str
    answer_type: str

    # None when the provider gave no numbers. Groq gives none for an answer it rejects itself, so
    # the real use can be higher.
    input_tokens: int | None = None
    output_tokens: int | None = None
    # Already part of output_tokens.
    reasoning_tokens: int | None = None

    seconds: float = 0  # spent on requests
    waited_seconds: float = 0  # spent waiting to try again
    requests: int = 0
    answers: int = 0
    failure_reason: FailureReason | None = None

    def add_tokens(self, usage: UsageMetadata | None) -> None:
        if usage is None:
            return
        self.input_tokens = (self.input_tokens or 0) + usage["input_tokens"]
        self.output_tokens = (self.output_tokens or 0) + usage["output_tokens"]
        reasoning = usage.get("output_token_details", {}).get("reasoning")
        if reasoning is not None:
            self.reasoning_tokens = (self.reasoning_tokens or 0) + reasoning


@dataclass(frozen=True)
class ModelResult[T: BaseModel]:
    """A valid answer, and what it cost."""

    value: T
    record: CallRecord
