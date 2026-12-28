from enum import StrEnum


class TripStatus(StrEnum):
    """What a list of trips shows. There is no "running", because a crash would never end it."""

    UNFINISHED = "unfinished"  # it stopped halfway, or it is still running
    WAITING = "waiting"  # for an answer of the user
    FINISHED = "finished"
