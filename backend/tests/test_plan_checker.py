from typing import ClassVar, Literal

from app.checks.plan_check import PlanCheck
from app.checks.plan_checker import PlanChecker
from app.checks.plan_context import PlanContext
from app.models.plan import Problem
from tests.helpers.plan_data import make_context

CONTEXT = make_context([], places=[])


class FakeCheck(PlanCheck):
    """Reports fixed problems, and remembers the context it was given."""

    name = "fake"

    def __init__(self, *problems: Problem) -> None:
        self.problems = list(problems)
        self.seen: list[PlanContext] = []

    def find_problems(self, context: PlanContext) -> list[Problem]:
        self.seen.append(context)
        return self.problems


class HoursCheck(FakeCheck):
    grouped_warning: ClassVar[str | None] = "Check opening hours for {count} places"


def problem(
    *place_ids: str, day: int | None = 1, severity: Literal["error", "warning"] = "warning"
) -> Problem:
    return Problem(
        day=day,
        check="fake",
        message=f"Problem with {place_ids}",
        severity=severity,
        place_ids=list(place_ids),
    )


def test_every_check_gets_the_context_and_order_is_kept() -> None:
    first, second = FakeCheck(problem("a")), FakeCheck(problem("b"))
    assert PlanChecker([first, second]).check(CONTEXT) == [problem("a"), problem("b")]
    assert first.seen == second.seen == [CONTEXT]


def test_plan_without_problems_gives_an_empty_list() -> None:
    assert PlanChecker([FakeCheck(), HoursCheck()]).check(CONTEXT) == []


def test_warnings_are_grouped_and_keep_every_place_id() -> None:
    check = HoursCheck(problem("a", day=1), problem("b", day=2), problem("c", day=2))
    [grouped] = PlanChecker([check]).check(CONTEXT)
    assert grouped == Problem(
        day=None,
        check="fake",
        message="Check opening hours for 3 places",
        severity="warning",
        place_ids=["a", "b", "c"],
    )


def test_group_from_one_day_keeps_the_day() -> None:
    [grouped] = PlanChecker([HoursCheck(problem("a", day=2), problem("b", day=2))]).check(CONTEXT)
    assert grouped.day == 2


def test_place_is_counted_once() -> None:
    check = HoursCheck(problem("a", day=1), problem("b", day=1), problem("a", day=3))
    [grouped] = PlanChecker([check]).check(CONTEXT)
    assert grouped.message == "Check opening hours for 2 places"
    assert grouped.place_ids == ["a", "b"]


def test_warnings_about_a_single_place_are_not_grouped() -> None:
    warnings = [problem("a", day=1), problem("a", day=3)]
    assert PlanChecker([HoursCheck(*warnings)]).check(CONTEXT) == warnings


def test_errors_are_never_grouped() -> None:
    errors = [problem("a", severity="error"), problem("b", severity="error")]
    result = PlanChecker([HoursCheck(*errors, problem("c"), problem("d"))]).check(CONTEXT)
    assert result[:2] == errors
    assert result[2].place_ids == ["c", "d"]
    assert len(result) == 3


def test_warnings_about_the_trip_or_two_places_stay_separate() -> None:
    trip, travel = problem(day=None), problem("a", "b")
    result = PlanChecker([HoursCheck(trip, problem("c"), travel, problem("d"))]).check(CONTEXT)
    assert result[:2] == [trip, travel]
    assert result[2].place_ids == ["c", "d"]


def test_check_without_a_group_message_is_not_grouped() -> None:
    warnings = [problem("a"), problem("b")]
    assert PlanChecker([FakeCheck(*warnings)]).check(CONTEXT) == warnings


def test_different_checks_are_grouped_separately() -> None:
    checks = [HoursCheck(problem("a"), problem("b")), HoursCheck(problem("a"), problem("b"))]
    assert len(PlanChecker(checks).check(CONTEXT)) == 2
