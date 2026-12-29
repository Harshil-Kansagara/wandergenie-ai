import asyncio
from typing import Any

from app.agent.day_planner import PlannedDay
from app.agent.plan_repairer import PlanRepairer, RepairRound
from app.checks.budget_check import BudgetCheck
from app.checks.cost_estimator import CostEstimator
from app.checks.country_costs import CountryCosts
from app.checks.known_places_check import KnownPlacesCheck
from app.checks.plan_checker import PlanChecker
from app.checks.plan_context import PlanContext
from app.enums.failure_reason import FailureReason
from app.llm.errors import ModelCallError
from app.models.call_record import CallRecord
from app.models.plan import DayPlan, Problem
from tests.helpers.agent_data import make_calls
from tests.helpers.plan_data import make_context, make_place, make_stop

PRICES = CountryCosts(
    food_per_person_day=100, car_per_km=10, entry=50, free_kinds=frozenset({"beach"})
)
ESTIMATOR = CostEstimator({"India": PRICES})
CHECKER = PlanChecker([KnownPlacesCheck(), BudgetCheck(ESTIMATOR)])
PLACES = [make_place(f"paid{number}") for number in range(6)] + [
    make_place(f"free{number}", kind="beach") for number in range(6)
]
LIMIT = ModelCallError(
    "The limit is reached.",
    FailureReason.RATE_LIMIT,
    CallRecord(provider="fake", model="fake", answer_type="DayRepair"),
    retry_after=840,
)


class FakePlanner:
    """Gives a prepared day for each day number, or raises an error."""

    def __init__(self, answers: dict[int, list[str] | ModelCallError]) -> None:
        self._answers = answers
        self.asked: list[tuple[int, list[str]]] = []

    async def repair(
        self, day_number: int, problems: list[Problem], context: PlanContext
    ) -> PlannedDay:
        self.asked.append((day_number, [problem.check for problem in problems]))
        answer = self._answers[day_number]
        if isinstance(answer, ModelCallError):
            raise answer
        day = DayPlan(
            date=context.days[day_number - 1].date, stops=[make_stop(id_) for id_ in answer]
        )
        return PlannedDay(day, make_calls("DayRepair", 1))


def run(
    planner: FakePlanner, *days: list[str], max_days: int = 9, **request: Any
) -> tuple[RepairRound, PlanContext]:
    """ "bad" is a place that does not exist, so it is an error."""
    context = make_context(
        *[[make_stop(id_) for id_ in day] for day in days], places=PLACES, **request
    )
    repairer = PlanRepairer(planner, CHECKER, ESTIMATOR)
    return asyncio.run(repairer.repair(context, CHECKER.check(context), max_days)), context


def ids(result: RepairRound) -> list[list[str]]:
    return [[stop.place_id for stop in day.stops] for day in result.days]


def test_only_days_with_errors_are_repaired() -> None:
    planner = FakePlanner({2: ["free1"]})
    result, context = run(planner, ["free0"], ["bad"], ["free2"])
    assert ids(result) == [["free0"], ["free1"], ["free2"]]
    assert planner.asked == [(2, ["known_places"])]
    assert result.days[0] is context.days[0]
    assert (result.helped, result.failure, len(result.calls)) == (True, None, 1)


def test_worse_or_equal_day_is_not_kept() -> None:
    planner = FakePlanner({1: ["bad", "worse"], 2: ["still bad"]})
    result, context = run(planner, ["bad"], ["bad"])
    assert result.days == context.days
    assert result.helped is False
    assert len(result.calls) == 2


def test_better_day_is_kept_even_if_an_error_is_left() -> None:
    result, _ = run(FakePlanner({1: ["free0", "bad"]}), ["bad", "worse"])
    assert ids(result) == [["free0", "bad"]]
    assert result.helped is True


def test_days_with_the_most_errors_come_first() -> None:
    planner = FakePlanner({number: ["free0"] for number in range(1, 5)})
    run(planner, ["bad"], ["bad", "worse"], ["free1"], ["bad"], max_days=2)
    assert [day for day, _ in planner.asked] == [2, 1]


def test_nothing_is_asked_when_no_day_repairs_are_left() -> None:
    planner = FakePlanner({})
    result, context = run(planner, ["bad"], max_days=0)
    assert (result.days, result.helped, planner.asked) == (context.days, False, [])


# The budget. Two people pay 200 a day for food and 100 for a paid sight.


def test_budget_error_repairs_the_most_expensive_day() -> None:
    planner = FakePlanner({2: ["free1", "free2"]})
    result, _ = run(planner, ["paid0"], ["paid1", "paid2"], budget_inr=500, travellers=2)
    assert planner.asked == [(2, ["budget"])]
    assert ids(result) == [["paid0"], ["free1", "free2"]]
    assert result.helped is True


def test_cheaper_day_is_kept_while_the_budget_is_still_too_small() -> None:
    planner = FakePlanner({1: ["paid0", "paid1", "free0"]})
    result, _ = run(planner, ["paid0", "paid1", "paid2"], budget_inr=250, travellers=2)
    assert ids(result) == [["paid0", "paid1", "free0"]]
    assert result.helped is True


def test_budget_error_is_not_exchanged_for_another_error() -> None:
    result, context = run(
        FakePlanner({1: ["bad"]}), ["paid0", "paid1"], budget_inr=250, travellers=2
    )
    assert result.days == context.days


# Failures


def test_failure_keeps_the_days_repaired_before_it() -> None:
    planner = FakePlanner({1: ["free0"], 2: LIMIT, 3: ["free2"]})
    result, _ = run(planner, ["bad"], ["bad"], ["bad"])
    assert ids(result) == [["free0"], ["bad"], ["bad"]]
    assert result.helped is True
    assert result.failure is LIMIT
    assert result.calls[-1] is LIMIT.record
    assert len(result.calls) == 2
    assert [day for day, _ in planner.asked] == [1, 2]


def repair_without(planner: FakePlanner, skip_days: set[int], **request: Any) -> RepairRound:
    context = make_context(
        [make_stop("paid0"), make_stop("paid1")],
        [make_stop("bad"), make_stop("paid2")],
        [make_stop("bad")],
        places=PLACES,
        **request,
    )
    repairer = PlanRepairer(planner, CHECKER, ESTIMATOR)
    problems = CHECKER.check(context)
    return asyncio.run(repairer.repair(context, problems, max_days=9, skip_days=skip_days))


def test_skipped_day_is_not_repaired() -> None:
    planner = FakePlanner({3: ["free1"]})
    result = repair_without(planner, {1, 2})
    assert planner.asked == [(3, ["known_places"])]
    assert (result.helped, result.tried) == (True, [3])


def test_budget_goes_to_the_most_expensive_day_that_may_change() -> None:
    planner = FakePlanner({2: ["free1"], 3: ["free2"]})
    # Food is 600 and three visits are 300, so 700 is more than 20% too low.
    repair_without(planner, {1}, travellers=2, budget_inr=700)
    assert planner.asked[0] == (2, ["known_places", "budget"])


def test_nothing_is_repaired_when_every_day_is_skipped() -> None:
    result = repair_without(FakePlanner({}), {1, 2, 3}, travellers=2, budget_inr=700)
    assert (result.helped, result.calls, result.tried) == (False, [], [])
