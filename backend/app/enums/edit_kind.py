from enum import StrEnum


class EditKind(StrEnum):
    """What the user wants to change in a finished plan."""

    DAYS = "days"
    BUDGET = "budget"
    DIET = "diet"
    START_DATE = "start_date"
    LENGTH = "length"

    # These cannot be done. The user gets an explanation.
    DESTINATION = "destination"
    SEVERAL = "several"
    NONE = "none"
