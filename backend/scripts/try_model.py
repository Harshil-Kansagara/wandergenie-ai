"""Send one real trip request to the model in MODEL, and show the answer and what it cost.

Run from backend/: uv run python -m scripts.try_model "A weekend in Jaipur, one of us is Jain"
"""

import asyncio
import sys
from datetime import date

import httpx
from langchain_core.messages import HumanMessage

from app.agent.request_reader import RequestReader, merge_reading
from app.agent.trip_questions import TripQuestions
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.core.config import get_settings
from app.core.logging import LoggingConfigurator
from app.llm.chat_model_factory import ChatModelFactory
from app.llm.errors import ModelCallError
from app.llm.model_client import ModelClient
from app.llm.structured_model import StructuredModel
from app.models.trip import TripRequest

REQUEST = "3 days in Goa for 2 people, vegetarian"
LIMIT_HEADERS = "x-ratelimit-"


async def try_model(words: str) -> None:
    settings = get_settings()
    LoggingConfigurator(settings).configure()
    limits: dict[str, str] = {}

    async def save_limits(response: httpx.Response) -> None:
        limits.update({k: v for k, v in response.headers.items() if k.startswith(LIMIT_HEADERS)})

    async with httpx.AsyncClient(event_hooks={"response": [save_limits]}) as http_client:
        factory = ChatModelFactory(settings, http_client)
        client = ModelClient(factory.create(), factory.profile)
        reader = RequestReader(StructuredModel(client, factory.profile), today=date.today)
        try:
            result = await reader.read([HumanMessage(words)], TripRequest())
            print(f"\n{words}\n{result.value.model_dump_json(indent=2)}")
            questions = TripQuestions(date.today, CostEstimator(COSTS))
            question = questions.find_missing(
                merge_reading(TripRequest(), result.value), already_asked=False
            )
            print(f"\nWe would ask:\n{question or 'nothing'}")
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
        asyncio.run(try_model(" ".join(sys.argv[1:]) or REQUEST))
    except ValueError as error:  # MODEL is not allowed, or its key is missing
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
