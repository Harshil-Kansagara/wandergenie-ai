"""Reads the errors of the three provider packages. Nothing else needs to know their types."""

from dataclasses import dataclass
from typing import Any

import groq
import httpx
import openai
from langchain_core.exceptions import ContextOverflowError, ModelRefusalError
from langchain_core.messages.ai import UsageMetadata

from app.enums.failure_reason import FailureReason

TIMEOUTS = (TimeoutError, httpx.TimeoutException, groq.APITimeoutError, openai.APITimeoutError)
NO_CONNECTION = (
    ConnectionError,
    httpx.TransportError,
    groq.APIConnectionError,
    openai.APIConnectionError,
)


@dataclass(frozen=True)
class Failure:
    """Why a request failed, in our own words."""

    reason: FailureReason
    message: str
    can_retry: bool = False
    # How long the provider asked us to wait, if it did.
    retry_after: float | None = None


@dataclass(frozen=True)
class RejectedAnswer:
    """An answer that a package or provider reported as an error."""

    text: str
    cut_off: bool = False
    usage: UsageMetadata | None = None


def read_rejected_answer(error: Exception) -> RejectedAnswer | None:
    """Return the answer inside the error, or None if the request itself failed."""
    if isinstance(error, openai.LengthFinishReasonError):
        completion = error.completion
        return RejectedAnswer(
            text=completion.choices[0].message.content or "",
            cut_off=True,
            usage=_read_openai_usage(completion.usage),
        )
    if isinstance(error, groq.BadRequestError):
        details = _read_details(error)
        if details.get("code") == "json_validate_failed":
            return RejectedAnswer(text=str(details.get("failed_generation") or ""))
    return None


def read_failure(error: Exception, provider: str) -> Failure:
    """Explain an error without its message, which can contain the prompt, answer or key."""
    if isinstance(error, TIMEOUTS):
        return Failure(FailureReason.TIMEOUT, f"{provider} took too long to answer.", True)
    if isinstance(error, NO_CONNECTION):
        return Failure(FailureReason.CONNECTION, f"Could not connect to {provider}.", True)
    if isinstance(error, ModelRefusalError):
        return Failure(FailureReason.REFUSED, "The model refused to answer.")
    if isinstance(error, ContextOverflowError):
        return _too_large(provider)

    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        return _read_status(status, error, provider)
    return Failure(FailureReason.UNEXPECTED, f"Unexpected {type(error).__name__} from {provider}.")


def _read_status(status: int, error: Exception, provider: str) -> Failure:
    if status in (401, 403):
        return Failure(FailureReason.WRONG_KEY, f"{provider} did not accept the key.")
    if status == 404:
        return Failure(
            FailureReason.UNKNOWN_MODEL,
            f"{provider} does not have this model. With Ollama, download it first.",
        )
    if status == 413:
        return _too_large(provider)
    if status == 429:
        return Failure(
            FailureReason.RATE_LIMIT,
            f"The request or token limit of {provider} is reached. Try again later.",
            can_retry=True,
            retry_after=_read_retry_after(error),
        )
    if status >= 500:
        return Failure(
            FailureReason.SERVER_ERROR,
            f"{provider} has a problem (status {status}). Try again later.",
            can_retry=True,
            retry_after=_read_retry_after(error),
        )
    return Failure(FailureReason.REJECTED, f"{provider} rejected the request (status {status}).")


def _too_large(provider: str) -> Failure:
    return Failure(
        FailureReason.TOO_LARGE,
        f"The request is too large for this model or for your {provider} plan. Send fewer places.",
    )


def _read_retry_after(error: Exception) -> float | None:
    response = getattr(error, "response", None)
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (AttributeError, KeyError, ValueError):  # none given, or a date instead of seconds
        return None


def _read_details(error: groq.APIStatusError) -> dict[str, Any]:
    body = error.body if isinstance(error.body, dict) else {}
    details = body.get("error")
    return details if isinstance(details, dict) else {}


def _read_openai_usage(usage: Any) -> UsageMetadata | None:
    if usage is None:
        return None
    details = usage.completion_tokens_details
    reasoning = details.reasoning_tokens if details else None
    return UsageMetadata(
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
        output_token_details={} if reasoning is None else {"reasoning": reasoning},
    )
