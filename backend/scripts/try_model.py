"""Send one real request to the model in MODEL, and show the answer and what it cost.

Run from backend/: uv run python -m scripts.try_model
"""

import asyncio
import sys
from datetime import date

import httpx
from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import get_settings
from app.core.logging import LoggingConfigurator
from app.llm.chat_model_factory import ChatModelFactory
from app.llm.errors import ModelCallError
from app.llm.model_client import ModelClient
from app.llm.structured_model import StructuredModel
from app.models.trip import TripRequest

REQUEST = "3 days in Goa for 2 people, vegetarian"
LIMIT_HEADERS = "x-ratelimit-"


async def try_model() -> None:
    settings = get_settings()
    LoggingConfigurator(settings).configure()
    limits: dict[str, str] = {}

    async def save_limits(response: httpx.Response) -> None:
        limits.update({k: v for k, v in response.headers.items() if k.startswith(LIMIT_HEADERS)})

    async with httpx.AsyncClient(event_hooks={"response": [save_limits]}) as http_client:
        factory = ChatModelFactory(settings, http_client)
        client = ModelClient(factory.create(), factory.profile)
        model = StructuredModel(client, factory.profile)
        instructions = (
            f"Today is {date.today()}. Read the trip request. Use null for what is not stated."
        )
        try:
            result = await model.ask(
                [SystemMessage(instructions), HumanMessage(REQUEST)], TripRequest
            )
            print(f"\n{REQUEST}\n{result.value.model_dump_json(indent=2)}")
            record = result.record
        except ModelCallError as error:
            print(f"\nFailed: {error}")
            record = error.record

    print(f"\n{record.model_dump_json(indent=2)}\n")
    for name, value in sorted(limits.items()):
        print(f"{name.removeprefix(LIMIT_HEADERS)}: {value}")
    if not limits:
        print("The answer had no token limits. Only Groq sends them.")


def main() -> None:
    try:
        asyncio.run(try_model())
    except ValueError as error:  # MODEL is not allowed, or its key is missing
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
