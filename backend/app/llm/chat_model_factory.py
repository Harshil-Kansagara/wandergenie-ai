import httpx
from langchain_core.language_models import BaseChatModel
from langchain_groq import ChatGroq
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from app.core.config import Settings
from app.llm.fake_chat_model import FakeChatModel
from app.llm.model_profile import MAX_OUTPUT_TOKENS, OLLAMA_CONTEXT_TOKENS, find_profile

# What MODEL=fake answers, for each type.
FAKE_ANSWERS = {
    "TripReading": [
        '{"destination": "Goa", "start_date": null, "days": 3, "travellers": 2,'
        ' "budget_inr": null, "add_diet": ["vegetarian"], "interests": null, "pace": null}'
    ]
}


class ChatModelFactory:
    """Chooses the model from the settings.

    The packages' own retries are off, because they hide the number of tries. ModelClient sets the
    timeout and tries again.
    """

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        """http_client: only for Groq. Lets the caller read the response headers.

        Raises ValueError if MODEL is not allowed.
        """
        self._settings = settings
        self._http_client = http_client
        self.profile = find_profile(settings.model)

    def create(self) -> BaseChatModel:
        """Raises ValueError if the chosen provider needs a key and has none."""
        match self.profile.provider:
            case "groq":
                return self._create_groq()
            case "openai":
                return self._create_openai()
            case "ollama":
                return self._create_ollama()
            case _:
                return FakeChatModel(answers=FAKE_ANSWERS)

    def _create_groq(self) -> ChatGroq:
        return ChatGroq(
            model=self.profile.name,
            api_key=self._require_key(self._settings.groq_api_key, "GROQ_API_KEY"),
            temperature=self.profile.temperature,
            reasoning_effort=self.profile.reasoning_effort,
            max_tokens=MAX_OUTPUT_TOKENS,
            max_retries=0,
            http_async_client=self._http_client,
        )

    def _create_openai(self) -> ChatOpenAI:
        return ChatOpenAI(
            model=self.profile.name,
            api_key=self._require_key(self._settings.openai_api_key, "OPENAI_API_KEY"),
            temperature=self.profile.temperature,
            reasoning_effort=self.profile.reasoning_effort,
            max_completion_tokens=MAX_OUTPUT_TOKENS,
            max_retries=0,
        )

    def _create_ollama(self) -> ChatOllama:
        return ChatOllama(
            model=self.profile.name,
            base_url=self._settings.ollama_base_url,
            temperature=self.profile.temperature,
            reasoning=False,  # thinking first is too slow on a small GPU
            num_predict=MAX_OUTPUT_TOKENS,
            num_ctx=OLLAMA_CONTEXT_TOKENS,
        )

    def _require_key(self, key: SecretStr | None, name: str) -> SecretStr:
        if not key:  # also true for an empty line in .env
            raise ValueError(f"MODEL={self._settings.model} needs {name} in .env")
        return key
