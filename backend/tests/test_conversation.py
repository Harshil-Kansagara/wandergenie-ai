import pytest
from pydantic import BaseModel, ValidationError

from app.models.conversation import DetailsReply, PlaceReply

REPLIES = [(DetailsReply, "text"), (PlaceReply, "new_destination")]


@pytest.mark.parametrize(("reply", "field"), REPLIES)
def test_words_and_none_are_accepted(reply: type[BaseModel], field: str) -> None:
    assert getattr(reply(**{field: " Goa "}), field) == "Goa"
    assert getattr(reply(**{field: None}), field) is None


@pytest.mark.parametrize(("reply", "field"), REPLIES)
@pytest.mark.parametrize("empty", ["", "  "])
def test_empty_text_is_not_a_skip(reply: type[BaseModel], field: str, empty: str) -> None:
    with pytest.raises(ValidationError):
        reply(**{field: empty})


@pytest.mark.parametrize("reply", [DetailsReply, PlaceReply])
def test_reply_must_be_stated(reply: type[BaseModel]) -> None:
    with pytest.raises(ValidationError):
        reply()
