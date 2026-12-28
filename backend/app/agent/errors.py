class TripNotFoundError(Exception):
    """There is no trip with this ID."""


class UnexpectedReplyError(Exception):
    """The trip is not waiting for this reply. The message may be shown to the user."""
