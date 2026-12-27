from dataclasses import dataclass

# Our estimates. Reasoning tokens count too, so it is well above the size of one day of a plan. It
# is also small enough for Groq's limit of 8,000 tokens a minute.
MAX_OUTPUT_TOKENS = 3000

# Ollama cuts off the start of a prompt that does not fit, without an error, so its small default is
# not enough. A larger one may not fit in 4 GB of GPU memory.
OLLAMA_CONTEXT_TOKENS = 8192


@dataclass(frozen=True)
class ModelProfile:
    """One model we allow, and how to call it. None means the setting is not sent."""

    provider: str
    name: str

    # 0.5 is the lowest value Groq recommends. Lower values repeat the same answer more often.
    temperature: float | None = None
    # Low, because code checks the plan and reasoning uses up the token limit.
    reasoning_effort: str | None = None

    request_seconds: float = 60
    ask_seconds: float = 3 * 60  # for all tries together, including waiting
    retries_timeouts: bool = True


PROFILES = (
    ModelProfile("fake", "fake"),
    ModelProfile("groq", "openai/gpt-oss-120b", temperature=0.5, reasoning_effort="low"),
    ModelProfile("groq", "openai/gpt-oss-20b", temperature=0.5, reasoning_effort="low"),
    # OpenAI's page for this model does not list temperature, so it is not sent.
    ModelProfile("openai", "gpt-6-luna", reasoning_effort="low"),
    # A local model that was too slow once will be too slow again.
    ModelProfile(
        "ollama",
        "qwen3.5:2b",
        temperature=0.5,
        request_seconds=300,
        ask_seconds=10 * 60,
        retries_timeouts=False,
    ),
)


def find_profile(setting: str) -> ModelProfile:
    """Return the profile for a MODEL setting such as "groq:openai/gpt-oss-120b" or "fake".

    Raises ValueError if we do not allow it.
    """
    provider, _, name = setting.partition(":")  # only the first colon: "ollama:qwen3.5:2b"
    for profile in PROFILES:
        if profile.provider == provider and profile.name == (name or provider):
            return profile

    allowed = ", ".join(["fake", *(f"{p.provider}:{p.name}" for p in PROFILES[1:])])
    raise ValueError(f"MODEL={setting} is not allowed. Use one of: {allowed}")
