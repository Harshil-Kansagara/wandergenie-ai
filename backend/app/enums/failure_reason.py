from enum import StrEnum


class FailureReason(StrEnum):
    """Why a model gave no usable answer."""

    TIMEOUT = "timeout"
    CONNECTION = "connection"
    RATE_LIMIT = "rate_limit"
    SERVER_ERROR = "server_error"
    TIME_LIMIT = "time_limit"  # the whole ask took too long, with all its tries

    WRONG_KEY = "wrong_key"
    UNKNOWN_MODEL = "unknown_model"
    TOO_LARGE = "too_large"
    REJECTED = "rejected"  # the provider did not accept the request, such as its schema
    REFUSED = "refused"  # the model did not want to answer

    INVALID_ANSWER = "invalid_answer"  # it does not fit the type
    CUT_OFF = "cut_off"  # it reached the maximum output tokens

    UNEXPECTED = "unexpected"
