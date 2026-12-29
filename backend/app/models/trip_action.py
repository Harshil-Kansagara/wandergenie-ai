"""What the browser sends."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.models.conversation import DetailsReply, PlaceReply

MAX_REQUEST_LENGTH = 1000
MAX_ANSWER_LENGTH = 500
MAX_LISTED_TRIPS = 50

RequestText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_REQUEST_LENGTH)
]
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ANSWER_LENGTH)
]


class NewTrip(BaseModel):
    text: RequestText


class TripChange(BaseModel):
    text: ShortText


class TextAnswer(BaseModel):
    kind: Literal["text"]
    text: ShortText


class SkipAnswer(BaseModel):
    kind: Literal["skip"]


class ConfirmAnswer(BaseModel):
    kind: Literal["confirm"]


class TripAnswer(BaseModel):
    """The answer to the question with this ID."""

    question_id: str
    answer: Annotated[TextAnswer | SkipAnswer | ConfirmAnswer, Field(discriminator="kind")]

    def to_reply(self) -> DetailsReply | PlaceReply:
        match self.answer:
            case TextAnswer(text=text):
                return DetailsReply(text=text)
            case SkipAnswer():
                return DetailsReply(text=None)
            case ConfirmAnswer():
                return PlaceReply(new_destination=None)


class TripIds(BaseModel):
    """The trips that the browser remembers."""

    trip_ids: Annotated[list[str], Field(max_length=MAX_LISTED_TRIPS)]
