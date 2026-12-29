from enum import StrEnum


class UsageKind(StrEnum):
    """What the daily limits count."""

    TRIP = "trip"
    CHANGE = "change"
