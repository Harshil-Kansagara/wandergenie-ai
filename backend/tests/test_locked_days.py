from typing import Any

import pytest

from app.agent.locked_days import choose_locked_days
from app.models.edit import EditRequest
from app.models.plan import Problem
from tests.helpers.agent_data import make_problem

OTHER_KINDS = ["budget", "diet", "start_date", "length"]
TRIP_ERROR = make_problem("error", day=None)


def lock(kind: str, *problems: Problem, day_count: int = 4, **values: Any) -> set[int]:
    return choose_locked_days(EditRequest(kind=kind, **values), list(problems), day_count)


# A change to some days


@pytest.mark.parametrize(
    ("days", "expected"),
    [([2], {1, 3, 4}), ([1, 4], {2, 3}), ([1, 2, 3, 4], set())],
)
def test_only_the_named_days_can_change(days: list[int], expected: set[int]) -> None:
    assert lock("days", days=days) == expected


def test_errors_do_not_unlock_other_days() -> None:
    problems = [make_problem("error", day=3), TRIP_ERROR]

    assert lock("days", *problems, days=[2]) == {1, 3, 4}


# Any other change


@pytest.mark.parametrize("kind", OTHER_KINDS)
def test_only_days_with_errors_can_change(kind: str) -> None:
    problems = [
        make_problem("error", day=1),
        make_problem("error", day=3),
        make_problem("error", day=3),
        make_problem("warning", day=4),
    ]

    assert lock(kind, *problems) == {2, 4}


@pytest.mark.parametrize("kind", OTHER_KINDS)
def test_without_errors_every_day_is_locked(kind: str) -> None:
    assert lock(kind) == {1, 2, 3, 4}


def test_removed_days_do_not_unlock_the_days_that_are_left() -> None:
    # Here "days" are the days that were removed. Day 2 is now the old day 3.
    assert lock("length", days=[2], day_count=3) == {1, 2, 3}


# An error about the whole trip


@pytest.mark.parametrize("problems", [[TRIP_ERROR], [make_problem("error", day=2), TRIP_ERROR]])
def test_a_new_budget_that_is_too_low_unlocks_every_day(problems: list[Problem]) -> None:
    assert lock("budget", *problems) == set()


def test_a_warning_about_the_budget_unlocks_nothing() -> None:
    assert lock("budget", make_problem("warning", day=None)) == {1, 2, 3, 4}


@pytest.mark.parametrize("kind", ["diet", "start_date", "length"])
def test_other_changes_do_not_unlock_days_for_the_budget(kind: str) -> None:
    assert lock(kind, make_problem("error", day=2), TRIP_ERROR) == {1, 3, 4}
