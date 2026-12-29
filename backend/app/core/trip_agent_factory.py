from datetime import UTC, date, datetime

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver

from app.agent.day_planner import DayPlanner
from app.agent.day_prompt_writer import DayPromptWriter
from app.agent.edit_reader import EditReader
from app.agent.edit_rules import EditRules
from app.agent.edit_steps import EditSteps
from app.agent.place_picker import PlacePicker
from app.agent.plan_changer import PlanChanger
from app.agent.plan_repairer import PlanRepairer
from app.agent.request_reader import RequestReader
from app.agent.trip_agent import TripAgent
from app.agent.trip_graph import TripGraph
from app.agent.trip_questions import TripQuestions
from app.agent.wish_rules import WishRules
from app.checks.budget_check import BudgetCheck
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import COSTS
from app.checks.diet_check import DietCheck
from app.checks.known_places_check import KnownPlacesCheck
from app.checks.opening_hours_check import OpeningHoursCheck
from app.checks.opening_hours_reader import OpeningHoursReader
from app.checks.plan_checker import PlanChecker
from app.checks.stop_count_check import StopCountCheck
from app.checks.travel_time_check import TravelTimeCheck
from app.checks.weather_check import WeatherCheck
from app.core.cache import Cache, CacheFactory
from app.core.config import Settings
from app.llm.chat_model_factory import ChatModelFactory
from app.llm.model_client import ModelClient
from app.llm.structured_model import StructuredModel
from app.sample.goa import GOA, PLACES, SampleWeatherSource
from app.storage.trip_store import TripStore
from app.travel.place_mapper import PlaceMapper
from app.travel.place_ranker import PlaceRanker
from app.travel.place_source import GeoapifyPlaceSource, InMemoryPlaceSource, PlaceSource
from app.travel.weather_source import OpenMeteoWeatherSource, WeatherSource

HTTP_TIMEOUT_SECONDS = 20  # a search with 500 places can be slow


class TripAgentFactory:
    """Creates and connects everything that plans a trip, for the API and the scripts.

    With MODEL=fake it only knows the sample trip to Goa, and needs no key or network.
    """

    def __init__(self, settings: Settings, cache: Cache | None = None) -> None:
        """cache: chosen from the settings if not given.

        Raises ValueError if MODEL is not allowed or its key is missing.
        """
        factory = ChatModelFactory(settings)
        self.model = StructuredModel(
            ModelClient(factory.create(), factory.profile), factory.profile
        )
        self._cache = cache or CacheFactory(settings).create()
        # One client for all outside services, so that connections are reused.
        self._http_client = httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_SECONDS, headers={"User-Agent": "WanderGenie-AI"}
        )
        self.place_source: PlaceSource
        self.weather_source: WeatherSource
        if settings.model == "fake":
            self.place_source = InMemoryPlaceSource({"goa": GOA}, {GOA.place_id: PLACES})
            self.weather_source = SampleWeatherSource()
        else:
            self.place_source = GeoapifyPlaceSource(
                self._http_client,
                self._cache,
                PlaceMapper(),
                PlaceRanker(),
                settings.geoapify_api_key,
            )
            self.weather_source = OpenMeteoWeatherSource(self._http_client, self._cache)

    async def close(self) -> None:
        await self._http_client.aclose()
        await self._cache.close()

    def create(self, checkpointer: BaseCheckpointSaver, store: TripStore) -> TripAgent:
        estimator, hours_reader = CostEstimator(COSTS), OpeningHoursReader()
        checker = self._create_checker(estimator, hours_reader)
        planner = DayPlanner(
            self.model, PlacePicker(hours_reader, estimator), DayPromptWriter(estimator)
        )
        repairer = PlanRepairer(planner, checker, estimator)
        edit_steps = EditSteps(
            reader=EditReader(self.model, date.today),
            rules=EditRules(date.today),
            changer=PlanChanger(self.place_source, self.weather_source),
            planner=planner,
            wish_rules=WishRules(checker, estimator),
            checker=checker,
            repairer=repairer,
            now=lambda: datetime.now(UTC),
        )
        graph = TripGraph(
            reader=RequestReader(self.model, today=date.today),
            questions=TripQuestions(date.today, estimator),
            place_source=self.place_source,
            weather_source=self.weather_source,
            planner=planner,
            checker=checker,
            repairer=repairer,
            edit_steps=edit_steps,
            now=lambda: datetime.now(UTC),
        )
        return TripAgent(graph, checkpointer, store)

    def _create_checker(
        self, estimator: CostEstimator, hours_reader: OpeningHoursReader
    ) -> PlanChecker:
        return PlanChecker(
            [
                KnownPlacesCheck(),
                StopCountCheck(),
                OpeningHoursCheck(hours_reader),
                DietCheck(),
                TravelTimeCheck(),
                WeatherCheck(),
                BudgetCheck(estimator),
            ]
        )
