"""Runs the three real packages. Only the network below them is replaced."""

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import httpx2
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.logging import LoggingConfigurator
from app.enums.failure_reason import FailureReason
from app.llm.chat_model_factory import ChatModelFactory
from app.llm.errors import ModelCallError
from app.llm.model_client import ModelAnswer, ModelClient
from app.models.call_record import CallRecord
from app.models.plan import DayPlan
from tests.helpers.llm_data import QUESTION, VALID, make_record

KEY = "sk-not-a-real-key"
GROQ = "groq:openai/gpt-oss-120b"
OPENAI = "openai:gpt-6-luna"
OLLAMA = "ollama:qwen3.5:2b"
ALL = [GROQ, OPENAI, OLLAMA]
CLOUD = [GROQ, OPENAI]


class FakeProvider:
    """Answers every request with the same status and body, and remembers the requests."""

    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status = status
        self.body = body or {}
        self.requests: list[dict[str, Any]] = []
        self.keys: list[str | None] = []

    def replace_network(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for package in (httpx, httpx2):  # the OpenAI package uses httpx2
            monkeypatch.setattr(
                package.AsyncHTTPTransport, "handle_async_request", self._answer_with(package)
            )

    def _answer_with(self, package: Any) -> Callable:
        async def answer(_: Any, request: Any) -> Any:
            self.requests.append(json.loads(await request.aread()))
            self.keys.append(request.headers.get("authorization"))
            return package.Response(self.status, json=self.body, request=request)

        return answer


def answer_body(model: str, text: str | None, finish: str = "stop", **message: Any) -> dict:
    if model == OLLAMA:
        return {
            "model": "qwen3.5:2b",
            "message": {"role": "assistant", "content": text},
            "done": True,
            "done_reason": finish,
            "prompt_eval_count": 100,
            "eval_count": 20,
        }
    return {
        "id": "1",
        "object": "chat.completion",
        "created": 1,
        "model": "a-model",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish,
                "message": {"role": "assistant", "content": text, **message},
            }
        ],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "completion_tokens_details": {"reasoning_tokens": 8},
        },
    }


@pytest.fixture
def ask(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Callable[[str, FakeProvider], tuple[ModelAnswer, CallRecord]]:
    def run(model: str, provider: FakeProvider) -> tuple[ModelAnswer, CallRecord]:
        provider.replace_network(monkeypatch)
        monkeypatch.setattr("app.llm.model_client.SECONDS_BEFORE_RETRY", (0, 0))
        keys = {"groq_api_key": SecretStr(KEY), "openai_api_key": SecretStr(KEY)}
        factory = ChatModelFactory(settings.model_copy(update={"model": model, **keys}))
        record = make_record()
        client = ModelClient(factory.create(), factory.profile)
        return asyncio.run(client.send([QUESTION], DayPlan, record)), record

    return run


@pytest.mark.parametrize("model", ALL)
def test_answer_and_tokens_are_read(ask, model: str) -> None:
    answer, record = ask(model, FakeProvider(body=answer_body(model, VALID)))
    assert answer == ModelAnswer(VALID)
    assert (record.input_tokens, record.output_tokens) == (100, 20)
    assert record.reasoning_tokens == (None if model == OLLAMA else 8)


@pytest.mark.parametrize("model", CLOUD)
def test_strict_mode_and_our_settings_are_sent(ask, model: str) -> None:
    provider = FakeProvider(body=answer_body(model, VALID))
    ask(model, provider)
    sent = provider.requests[0]
    assert sent["model"] == model.partition(":")[2]
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["response_format"]["json_schema"]["strict"] is True
    assert sent["reasoning_effort"] == "low"
    assert sent["max_tokens" if model == GROQ else "max_completion_tokens"] == 3000
    assert sent.get("temperature") == (0.5 if model == GROQ else None)


def test_schema_and_limits_are_sent_to_ollama(ask) -> None:
    provider = FakeProvider(body=answer_body(OLLAMA, VALID))
    ask(OLLAMA, provider)
    sent = provider.requests[0]
    assert sent["format"]["required"] == ["date", "stops"]
    assert sent["think"] is False
    assert sent["options"]["num_predict"] == 3000
    assert sent["options"]["num_ctx"] == 8192


@pytest.mark.parametrize("model", ALL)
def test_answer_that_was_cut_off_is_bad_even_if_valid(ask, model: str) -> None:
    answer, record = ask(model, FakeProvider(body=answer_body(model, VALID, finish="length")))
    assert answer == ModelAnswer(VALID, cut_off=True)
    assert (record.input_tokens, record.output_tokens) == (100, 20)
    assert record.answers == 1


@pytest.mark.parametrize(
    ("details", "text"),
    [({"failed_generation": '{"date"'}, '{"date"'), ({"failed_generation": ""}, ""), ({}, "")],
)
def test_answer_that_groq_rejects_is_returned(ask, details: dict[str, str], text: str) -> None:
    error = {"message": "Failed to validate JSON", "code": "json_validate_failed", **details}
    answer, record = ask(GROQ, FakeProvider(400, {"error": error}))
    assert answer == ModelAnswer(text)
    assert (record.requests, record.answers) == (1, 1)
    assert record.input_tokens is None


def test_refusal_is_not_tried_again_but_counted(ask) -> None:
    provider = FakeProvider(body=answer_body(OPENAI, None, refusal="No."))
    with pytest.raises(ModelCallError) as caught:
        ask(OPENAI, provider)
    assert caught.value.reason == FailureReason.REFUSED
    assert caught.value.record.output_tokens == 20
    assert len(provider.requests) == 1


@pytest.mark.parametrize("model", ALL)
@pytest.mark.parametrize(
    ("status", "reason", "requests"),
    [
        (400, FailureReason.REJECTED, 1),
        (401, FailureReason.WRONG_KEY, 1),
        (404, FailureReason.UNKNOWN_MODEL, 1),
        (413, FailureReason.TOO_LARGE, 1),
        (429, FailureReason.RATE_LIMIT, 3),
        (500, FailureReason.SERVER_ERROR, 3),
    ],
)
def test_same_problem_has_the_same_reason_everywhere(
    ask, model: str, status: int, reason: FailureReason, requests: int
) -> None:
    provider = FakeProvider(status, {"error": {"message": f"Bad: {KEY}", "code": "other"}})
    if model == OLLAMA:
        provider.body = {"error": f"Bad: {KEY}"}
    with pytest.raises(ModelCallError) as caught:
        ask(model, provider)
    assert caught.value.reason == reason
    assert KEY not in str(caught.value)
    # Also shows that the packages do not try again themselves.
    assert len(provider.requests) == requests


@pytest.mark.parametrize("model", ALL)
def test_no_connection(ask, model: str, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider()

    def fail(package: Any) -> Callable:
        async def answer(_: Any, request: Any) -> None:
            raise package.ConnectError("down", request=request)

        return answer

    monkeypatch.setattr(provider, "_answer_with", fail)
    with pytest.raises(ModelCallError) as caught:
        ask(model, provider)
    assert caught.value.reason == FailureReason.CONNECTION
    assert caught.value.record.requests == 3


@pytest.mark.parametrize("model", ALL)
def test_nothing_private_is_logged_even_at_debug(
    ask, model: str, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    LoggingConfigurator(settings.model_copy(update={"log_level": "DEBUG"})).configure()
    try:
        provider = FakeProvider(body=answer_body(model, VALID))
        ask(model, provider)
        logging.getLogger("test").debug("the logs are on")
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)

    logs = capsys.readouterr().out
    assert "the logs are on" in logs
    assert model == OLLAMA or provider.keys == [f"Bearer {KEY}"]  # so the key was really used
    for private in (KEY, str(QUESTION.content), "Quiet early", "https://"):
        assert private not in logs
