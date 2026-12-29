import math

from app.agent.food_needs import list_needs
from app.agent.state import TripState
from app.agent.trip_agent import SavedTrip, TripStep
from app.agent.trip_title import write_title
from app.checks.cost_estimator import CostEstimator
from app.checks.plan_context import PlanContext
from app.models.plan import DayPlan, Problem, Stop
from app.models.trip_view import (
    AnswerKind,
    CostView,
    DayView,
    DetailsView,
    ProblemView,
    QuestionView,
    StepView,
    StoppedView,
    StopView,
    TripView,
)

CREDITS = [
    "Powered by Geoapify. © OpenStreetMap contributors.",
    "Weather data by Open-Meteo.com.",
]


class TripViewMaker:
    """Turns a trip and its steps into what the user may see. Everything else stays here."""

    def __init__(self, estimator: CostEstimator) -> None:
        self._estimator = estimator

    def make_trip(self, saved: SavedTrip, is_running: bool) -> TripView:
        state = saved.state
        request, location = state["request"], state["location"]
        in_plan = {stop.place_id for day in state["days"] for stop in day.stops}
        return TripView(
            trip_id=saved.trip_id,
            title=write_title(request),
            status=saved.status,
            is_running=is_running,
            question=self._make_question(saved),
            details=DetailsView(
                destination=location.full_name if location else request.destination,
                start_date=request.start_date,
                days=request.days,
                travellers=request.travellers,
                budget_inr=request.budget_inr,
            ),
            food_needs=list_needs(request) or (None if request.diet is None else []),
            days=[self._make_day(n, day, state) for n, day in enumerate(state["days"], start=1)],
            problems=[self._make_problem(problem, in_plan) for problem in state["problems"]],
            notes=state["edit_notes"],
            cost=self.make_cost(state),
            stopped=None if is_running else self._make_stopped(saved),
            can_undo=self._can_undo(saved),
            credits=CREDITS,
        )

    def make_step(self, step: TripStep) -> StepView | None:
        """Say what one step did, or return None if the user does not need to know."""
        changes = step.changes
        if changes.get("failure"):
            return None  # shown with the trip
        match step.node:
            case "understand":
                return StepView(name="request_read", text="Read your request")
            case "find_location" if changes["location"]:
                text = f"Found {changes['location'].full_name}"
                return StepView(name="place_found", text=text)
            case "get_travel_data" if "places" in changes:
                text = (
                    f"Found {len(changes['places'])} places, "
                    f"and the weather for {len(changes['forecast'])} days"
                )
                return StepView(name="travel_data_found", text=text)
            case "draft_day":
                number = len(changes["days"])
                return StepView(name="day_planned", text=f"Planned day {number}", day=number)
            case "check":
                return self._make_check(changes["problems"])
            case "repair":
                helped = changes["last_repair_helped"]
                text = "Repaired the plan" if helped else "No better plan found"
                return StepView(name="plan_repaired", text=text)
            case "read_edit" if changes["edit"]:
                return StepView(name="change_read", text="Read your change")
            case "plan_edit_day":
                is_again = changes["edit"].last_problem is not None
                text = "The new day was not good enough, so we try once more"
                return StepView(name="day_planned", text=text if is_again else "Planned a day")
            case "check_edit":
                return self._make_check(changes["edit"].plan.problems)
            case "repair_edit":
                return StepView(name="plan_repaired", text="Tried to repair a day")
            case "finish_edit" if "days" in changes:
                return StepView(name="plan_changed", text="Changed your plan")
        return None

    def make_cost(self, state: TripState) -> CostView | None:
        """Return None if there is no plan, or if a price or the group size is unknown."""
        request, location = state["request"], state["location"]
        if not state["days"] or location is None:
            return None
        context = PlanContext(request, location, state["days"], state["places"], weather={})
        exact = self._estimator.total(context)
        if exact is None:
            return None
        total, budget = math.ceil(exact), request.budget_inr
        is_over = budget is not None and total > budget
        share = f" of your ₹{budget:,}" if budget and not is_over else ""
        text = (
            f"Estimated cost: about ₹{total:,}{share} for food, entry fees and local travel, "
            "without flights and hotels."
        )
        if is_over:
            text += f" That is ₹{total - budget:,} over your budget of ₹{budget:,}."
        return CostView(total_inr=total, budget_inr=budget, text=text)

    def _make_question(self, saved: SavedTrip) -> QuestionView | None:
        question = saved.question
        if question is None:
            return None
        answers: list[AnswerKind] = ["text"]
        if question.kind == "details":
            answers.append("skip")
        elif saved.state["location"]:
            answers.append("confirm")
        return QuestionView(
            id=saved.question_id, kind=question.kind, text=question.text, answers=answers
        )

    def _make_day(self, number: int, day: DayPlan, state: TripState) -> DayView:
        weather = next((w for w in state["forecast"] if w.date == day.date), None)
        stops = [self._make_stop(stop, state) for stop in day.stops]
        return DayView(number=number, date=day.date, weather=weather, stops=stops)

    def _make_stop(self, stop: Stop, state: TripState) -> StopView:
        place = state["places"].get(stop.place_id)
        return StopView(
            place_id=stop.place_id,
            name=place.name if place else "Unknown place",
            kind=place.kind if place else None,
            latitude=place.latitude if place else None,
            longitude=place.longitude if place else None,
            start=f"{stop.start:%H:%M}",
            end=f"{stop.end:%H:%M}",
            reason=stop.reason,
        )

    def _make_problem(self, problem: Problem, in_plan: set[str]) -> ProblemView:
        return ProblemView(
            severity=problem.severity,
            day=problem.day,
            text=problem.message,
            place_ids=[id_ for id_ in problem.place_ids if id_ in in_plan],
        )

    def _make_check(self, problems: list[Problem]) -> StepView:
        errors = [problem for problem in problems if problem.severity == "error"]
        noun = "error" if len(errors) == 1 else "errors"
        return StepView(
            name="plan_checked",
            text=f"Checked the plan: {len(errors) or 'no'} {noun}",
            # An error is always about a stop of the plan that was checked.
            problems=[self._make_problem(error, set(error.place_ids)) for error in errors],
        )

    def _make_stopped(self, saved: SavedTrip) -> StoppedView | None:
        if not saved.is_unfinished:
            return None
        start = (
            "The change stopped halfway, and your plan is still the same"
            if saved.state["edit"]
            else "Planning stopped early"
        )
        failure = saved.state["failure"]
        if failure is None:  # the connection was lost, or the server stopped
            return StoppedView(message=f"{start}. You can continue it.", retry_at=None)
        return StoppedView(message=f"{start}: {failure.message}", retry_at=failure.retry_at)

    def _can_undo(self, saved: SavedTrip) -> bool:
        """The same rules as TripAgent.undo, so that the page never offers what is refused."""
        if saved.question is not None:
            return False
        if saved.is_unfinished:
            return saved.state["edit"] is not None  # cancels the change
        return saved.state["previous"] is not None
