from collections.abc import Callable
from datetime import date, timedelta

from app.agent.food_needs import change_needs, write_needs
from app.agent.prompts import write_date
from app.agent.stop_numbers import number_stops
from app.enums.edit_kind import EditKind
from app.models.edit import EditRequest
from app.models.plan import DayPlan
from app.models.trip import TripRequest

MAX_DAYS = 14
WHAT_CAN_CHANGE = (
    "You can change some days of the plan, the budget, the food needs, the start date or the "
    'number of days. For example: "make day 2 cheaper".'
)


class EditRules:
    """Decides if a change is possible. It uses no model."""

    def __init__(self, today: Callable[[], date]) -> None:
        self._today = today

    def complete(self, edit: EditRequest, trip: TripRequest, days: list[DayPlan]) -> EditRequest:
        """Fill in what follows from the user's words, such as the date for "a day later".

        trip and days: as they are now. What is still missing afterwards must be asked for.
        """
        changes = {"days": sorted(set(edit.days))}
        match edit.kind:
            case EditKind.DAYS if not edit.days:
                changes["days"] = self._find_days(edit.avoid_stops, days)
            case EditKind.START_DATE if edit.start_date is None and edit.change_by:
                changes["start_date"] = trip.start_date + timedelta(days=edit.change_by)
            case EditKind.LENGTH:
                changes |= self._complete_length(edit, trip)
        return edit.model_copy(update=changes)

    def find_problem(self, edit: EditRequest, trip: TripRequest, days: list[DayPlan]) -> str | None:
        """Explain why a completed change is not possible, or return None if it is."""
        match edit.kind:
            case EditKind.DAYS:
                return self._check_days(edit, days)
            case EditKind.BUDGET:
                return self._check_budget(edit.budget_inr, trip)
            case EditKind.DIET:
                return self._check_needs(edit, trip)
            case EditKind.START_DATE:
                return self._check_start(edit.start_date, trip)
            case EditKind.LENGTH:
                return self._check_length(edit, trip)
            case EditKind.DESTINATION:
                return "This plan is only for one destination. Please start a new trip."
            case EditKind.SEVERAL:
                return "Please ask for one change at a time."
            case EditKind.NONE:
                return WHAT_CAN_CHANGE

    def _find_days(self, stop_numbers: list[int], days: list[DayPlan]) -> list[int]:
        """Return the days with these stops: "not the museum" also says which day."""
        numbers = number_stops(days)
        return [
            day_number
            for day_number, day in enumerate(days, start=1)
            if any(numbers[stop.place_id] in stop_numbers for stop in day.stops)
        ]

    def _complete_length(self, edit: EditRequest, trip: TripRequest) -> dict[str, object]:
        """Return the new number of days, and which days to remove."""
        removed = sorted(set(edit.days))
        total = edit.total_days
        if total is None and edit.change_by:
            total = trip.days + edit.change_by
        elif total is None and removed:
            total = trip.days - len(removed)

        if total is not None and total >= trip.days:
            removed = []  # new days always come after the last one
        elif total is not None and not removed:
            removed = list(range(max(total, 0) + 1, trip.days + 1))
        return {"total_days": total, "days": removed}

    def _check_days(self, edit: EditRequest, days: list[DayPlan]) -> str | None:
        if any(number not in number_stops(days).values() for number in edit.avoid_stops):
            return "That stop is not in the plan. Please use its name from the plan."
        if not edit.days:
            return 'Which day should change? For example: "more museums on day 2".'
        if problem := self._find_missing_day(edit.days, len(days)):
            return problem
        if not (edit.wish or edit.cheaper or edit.avoid_stops or edit.more_of):
            return self._ask_change_or_remove(edit.days)
        return None

    def _ask_change_or_remove(self, numbers: list[int]) -> str:
        """The user named a day, but not what to do with it."""
        if len(numbers) == 1:
            return f"Do you want to change day {numbers[0]} or remove it?"
        *first, last = numbers
        days = f"{', '.join(map(str, first))} and {last}"
        return f"Do you want to change days {days} or remove them?"

    def _find_missing_day(self, numbers: list[int], count: int) -> str | None:
        missing = [str(number) for number in numbers if not 1 <= number <= count]
        if not missing:
            return None
        length = "1 day" if count == 1 else f"{count} days"
        return f"This trip has {length}, so there is no day {' or '.join(missing)}."

    def _check_budget(self, budget: int | None, trip: TripRequest) -> str | None:
        if budget is None or budget <= 0:
            return "Please tell me the new total budget in rupees, such as 20000."
        if budget == trip.budget_inr:
            return f"The budget is already ₹{budget:,}."
        return None

    def _check_needs(self, edit: EditRequest, trip: TripRequest) -> str | None:
        if any(not 1 <= number <= len(trip.other_diet) for number in edit.remove_other_diet):
            return f"We do not know that food need. Your needs are: {write_needs(trip)}."
        if change_needs(trip, edit) == trip:
            return "Your food needs are already like that. Please say what is different."
        return None

    def _check_start(self, start: date | None, trip: TripRequest) -> str | None:
        if start is None:
            example = write_date(self._today() + timedelta(days=7))
            return f"Please tell me the new start date, such as {example}."
        if start < self._today():
            return f"{write_date(start)} is in the past. Please choose today or a later date."
        if start == trip.start_date:
            return f"The trip already starts on {write_date(start)}."
        return None

    def _check_length(self, edit: EditRequest, trip: TripRequest) -> str | None:
        if edit.total_days is None:
            return f"How many days should the trip have? It can be 1 to {MAX_DAYS}."
        if problem := self._find_missing_day(edit.days, trip.days):
            return problem
        if not 1 <= edit.total_days <= MAX_DAYS:
            return f"A trip can have 1 to {MAX_DAYS} days."
        if edit.total_days == trip.days:
            return f"The trip already has {trip.days} days."
        if edit.total_days < trip.days and len(edit.days) != trip.days - edit.total_days:
            return "Please say only the new number of days, or only which days to remove."
        return None
