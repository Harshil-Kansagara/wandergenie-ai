import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.llm.answer_schema import parse_answer
from app.llm.chat_model_factory import FAKE_ANSWERS, ChatModelFactory
from app.llm.fake_chat_model import FakeChatModel
from app.llm.model_profile import PROFILES, find_profile
from app.models.trip_reading import TripReading

KEY = SecretStr("not-a-real-key")


def with_model(settings: Settings, model: str, **keys: SecretStr) -> Settings:
    return settings.model_copy(update={"model": model, **keys})


def test_fake_is_the_default_and_needs_no_key(settings: Settings) -> None:
    assert isinstance(ChatModelFactory(settings).create(), FakeChatModel)


def test_fake_answer_is_valid() -> None:
    assert parse_answer(FAKE_ANSWERS["TripReading"][0], TripReading).destination == "Goa"


def test_model_is_split_at_the_first_colon() -> None:
    profile = find_profile("ollama:qwen3.5:2b")
    assert (profile.provider, profile.name) == ("ollama", "qwen3.5:2b")


@pytest.mark.parametrize(
    "model",
    ["", "groq", "groq:", "gemini:flash", "groq:llama-3.3-70b-versatile", "openai/gpt-oss-120b"],
)
def test_model_that_is_not_allowed_names_the_allowed_ones(settings: Settings, model: str) -> None:
    with pytest.raises(ValueError, match="groq:openai/gpt-oss-120b, groq:openai/gpt-oss-20b"):
        ChatModelFactory(with_model(settings, model))


@pytest.mark.parametrize(
    ("model", "name"),
    [("groq:openai/gpt-oss-120b", "GROQ_API_KEY"), ("openai:gpt-6-luna", "OPENAI_API_KEY")],
)
@pytest.mark.parametrize("empty", [None, SecretStr("")])
def test_missing_key_is_named(
    settings: Settings, model: str, name: str, empty: SecretStr | None
) -> None:
    other = "openai_api_key" if name == "GROQ_API_KEY" else "groq_api_key"
    chosen = with_model(settings, model, **{name.lower(): empty, other: KEY})
    with pytest.raises(ValueError, match=name):
        ChatModelFactory(chosen).create()


@pytest.mark.parametrize("profile", PROFILES, ids=lambda profile: profile.name)
def test_only_the_chosen_provider_needs_a_key(settings: Settings, profile) -> None:
    key = {f"{profile.provider}_api_key": KEY} if profile.provider in ("groq", "openai") else {}
    model = f"{profile.provider}:{profile.name}"
    assert "not-a-real-key" not in repr(
        ChatModelFactory(with_model(settings, model, **key)).create()
    )
