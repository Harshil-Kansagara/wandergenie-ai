import asyncio

import pytest
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from app.llm.structured_model import StructuredModel


class Gate:
    """Holds the model at one kind of answer, so that a test can act in the middle of a step."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, answer_type: type[BaseModel]) -> None:
        self.reached = asyncio.Event()
        self.is_open = asyncio.Event()
        ask = StructuredModel.ask

        async def wait_and_ask(
            model: StructuredModel, messages: list[BaseMessage], asked: type[BaseModel]
        ) -> object:
            if asked is answer_type:
                self.reached.set()
                await self.is_open.wait()
            return await ask(model, messages, asked)

        monkeypatch.setattr(StructuredModel, "ask", wait_and_ask)
