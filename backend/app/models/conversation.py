from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

# Empty text is rejected, so that nobody skips or confirms by accident.
Words = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Question(BaseModel):
    """What the user sees while the graph waits. The kind says which reply it needs."""

    kind: Literal["details", "place"]
    text: str


class DetailsReply(BaseModel):
    """The answer to a "details" question, or a correction of anything at a "place" question."""

    # None means the user skips the question. A "place" question cannot be skipped.
    text: Words | None


class PlaceReply(BaseModel):
    """The answer to a "place" question."""

    # None means the place that was found is right.
    new_destination: Words | None
