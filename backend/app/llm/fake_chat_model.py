from collections.abc import Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import Field, InstanceOf


def bind_answer_type(model: BaseChatModel, schema: dict[str, Any]) -> Runnable:
    """Tell a fake model which type is asked for.

    Returns the same fields as a real model with include_raw=True.
    """
    return model.bind(answer_type=schema["title"]) | RunnableLambda(
        lambda raw: {"raw": raw, "parsed": None, "parsing_error": None}
    )


class FakeChatModel(BaseChatModel):
    """Gives prepared answers. It needs no key and no network.

    answers: for each type name, the answers in order. The last one is repeated. An answer is the
    text, an AIMessage to set the tokens or finish reason too, or an error to raise.
    """

    # InstanceOf, because Pydantic would try to turn an error into an AIMessage.
    answers: dict[str, list[str | InstanceOf[AIMessage] | Exception]]
    # The messages of each request, so that tests can look at them.
    requests: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake"

    def with_structured_output(self, schema: dict[str, Any], **_: Any) -> Runnable:
        return bind_answer_type(self, schema)

    def _generate(
        self, messages: Sequence[BaseMessage], *_: Any, answer_type: str, **__: Any
    ) -> ChatResult:
        self.requests.append(list(messages))
        answers = self.answers[answer_type]
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        message = AIMessage(answer) if isinstance(answer, str) else answer
        return ChatResult(generations=[ChatGeneration(message=message)])
