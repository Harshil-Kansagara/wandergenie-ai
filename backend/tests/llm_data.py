"""Helpers for the tests of app/llm."""

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.messages.ai import UsageMetadata

from app.llm.fake_chat_model import FakeChatModel
from app.llm.model_client import ModelClient
from app.llm.model_profile import ModelProfile
from app.models.call_record import CallRecord

FAKE = ModelProfile("fake", "fake")
QUESTION = HumanMessage("Plan Monday in Goa")

STOP = '{"place_id": "fort", "start": "09:00", "end": "10:00", "reason": "Quiet early"}'
VALID = f'{{"date": "2027-01-04", "stops": [{STOP}]}}'
# Fits the schema, but the stop ends before it starts.
WRONG_TIMES = VALID.replace("10:00", "08:00")


def make_answer(
    text: str, tokens: tuple[int, int] = (100, 20), finish_reason: str = "stop"
) -> AIMessage:
    """tokens: input and output."""
    usage = UsageMetadata(input_tokens=tokens[0], output_tokens=tokens[1], total_tokens=sum(tokens))
    return AIMessage(text, usage_metadata=usage, response_metadata={"finish_reason": finish_reason})


def make_model(*answers: str | AIMessage | Exception) -> FakeChatModel:
    """Give these answers when a DayPlan is asked for."""
    return FakeChatModel(answers={"DayPlan": list(answers)})


def make_client(model: FakeChatModel, profile: ModelProfile = FAKE) -> ModelClient:
    return ModelClient(model, profile)


def make_record() -> CallRecord:
    return CallRecord(provider="fake", model="fake", answer_type="DayPlan")
