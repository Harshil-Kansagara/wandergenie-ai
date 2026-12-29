class TripNotFoundError(Exception):
    """There is no trip with this ID."""

    def __init__(self) -> None:
        super().__init__("This trip was not found.")


class UnreadableTripError(Exception):
    """The trip exists, but its data does not fit our types. The message may be shown."""


class UnexpectedReplyError(Exception):
    """The trip is not waiting for this reply. The message may be shown to the user."""


class CannotEditError(Exception):
    """The trip is not finished, or there is nothing to change or undo. The message may be shown."""


class CannotResumeError(Exception):
    """The trip did not stop halfway. The message may be shown to the user."""


class TripBusyError(Exception):
    """Another action is running for this trip. The message may be shown to the user."""
