from collections.abc import Callable
from datetime import date, timedelta

from app.agent.food_needs import write_needs
from app.agent.prompts import write_date
from app.checks.cost_estimator import CostEstimator
from app.models.location import Location
from app.models.trip import TripRequest


class TripQuestions:
    """Decides what to ask the user before planning. It uses no model."""

    def __init__(self, today: Callable[[], date], estimator: CostEstimator) -> None:
        self._today = today
        self._estimator = estimator

    def find_missing(
        self, request: TripRequest, already_asked: bool, must_name_need: bool = False
    ) -> str | None:
        """Return one question about everything that is missing, or None if nothing is.

        already_asked: True after the first question. Optional details are asked for only once.
        must_name_need: a food need is gone, but the user did not say which one.
        """
        required = self._required(request, already_asked)
        optional = [] if already_asked else self._optional(request)

        parts: list[str] = []
        if required:
            parts.append(self._list("To plan your trip, please tell me:", required))
        if optional:
            parts.append(self._list("Optional, but it makes the plan better:", optional))
        if must_name_need:
            parts.append(
                f"We know these food needs: {write_needs(request)}. "
                "Which of them no longer applies?"
            )
        return "\n\n".join(parts) or None

    def can_skip(self, request: TripRequest) -> bool:
        """Say if the trip can be planned without another answer."""
        return not self._required(request, already_asked=True)

    def write_confirmation(self, request: TripRequest, location: Location) -> str:
        """Ask if the place, the date and the food needs are right, before any planning is paid for.

        Starts with a warning if the budget can never be enough.
        """
        days = "1 day" if request.days == 1 else f"{request.days} days"
        start = write_date(request.date_of(1))
        # The map can know a place by another name, such as Udhagamandalam for Ooty.
        typed = (request.destination or "").strip()
        if typed.casefold() not in location.full_name.casefold():
            place = f'We found "{typed}" as {location.full_name}. {days}'
        else:
            place = f"{location.full_name}, {days}"
        return (
            f"{self._warn_about_budget(request, location)}{place} from {start}. "
            f"Food needs: {write_needs(request)}. Is this right?"
        )

    def _warn_about_budget(self, request: TripRequest, location: Location) -> str:
        """Return an empty text if food fits the budget, or if we cannot know."""
        budget = request.budget_inr
        food = self._estimator.food_for(request, location, request.days)
        if budget is None or food is None or food <= budget:
            return ""
        return (
            f"Food alone costs about ₹{food:,} (estimated), which is more than your budget of "
            f"₹{budget:,}. We can still plan the trip, but it will cost more than that.\n\n"
        )

    def _required(self, request: TripRequest, already_asked: bool) -> list[str]:
        missing: list[str] = []
        if not (request.destination or "").strip():
            missing.append("where you want to go")

        start = request.start_date
        example = self._today() + timedelta(days=7)
        needed = f"today or later, such as {example.day} {example:%B %Y}"
        if start is None:
            # The first answer had no date that we could use, so say what we need.
            missing.append(f"the start date, {needed}" if already_asked else "the start date")
        elif start < self._today():
            missing.append(
                f"a new start date, {needed}, because {start.day} {start:%B %Y} is in the past",
            )

        if request.days is None:
            missing.append("how many days (1 to 14)")
        return missing

    def _optional(self, request: TripRequest) -> list[str]:
        missing: list[str] = []
        if request.travellers is None:
            missing.append("the number of travellers")
        if request.budget_inr is None:
            missing.append("your budget in rupees for the whole group, without flights and hotels")
        if request.diet is None and not request.other_diet:
            missing.append("any food needs, such as vegetarian, halal or an allergy")
        return missing

    def _list(self, title: str, items: list[str]) -> str:
        return "\n".join([title, *(f"- {item}" for item in items)])
