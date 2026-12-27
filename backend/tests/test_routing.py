from typing import Any

import pytest

from app.agent.routing import MAX_DAY_REPAIRS, MAX_REPAIRS, route_after_check
from tests.agent_data import make_calls, make_problem, make_state

ERROR = make_problem("error")
WARNING = make_problem("warning")


def test_plan_without_problems_is_finished() -> None:
    assert route_after_check(make_state()) == "finish"


def test_warnings_never_cause_a_repair() -> None:
    assert route_after_check(make_state(problems=[WARNING, WARNING])) == "finish"


def test_error_is_repaired_before_any_round() -> None:
    assert route_after_check(make_state(problems=[ERROR])) == "repair"


def test_error_after_a_warning_is_repaired() -> None:
    assert route_after_check(make_state(problems=[WARNING, ERROR])) == "repair"


def test_error_about_the_whole_trip_is_repaired() -> None:
    assert route_after_check(make_state(problems=[make_problem("error", day=None)])) == "repair"


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"repairs": MAX_REPAIRS - 1}, id="one round left"),
        pytest.param({"calls": make_calls("DayRepair", MAX_DAY_REPAIRS - 1)}, id="one day left"),
        pytest.param({"calls": make_calls("DayDraft", 14)}, id="drafts are not repairs"),
    ],
)
def test_error_is_repaired_while_tries_are_left(changes: dict[str, Any]) -> None:
    state = make_state(**{"problems": [ERROR], "last_repair_helped": True} | changes)
    assert route_after_check(state) == "repair"


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"repairs": MAX_REPAIRS}, id="no rounds left"),
        pytest.param({"calls": make_calls("DayRepair", MAX_DAY_REPAIRS)}, id="no days left"),
        # A round adds several calls, so the number can be passed without being hit exactly.
        pytest.param({"calls": make_calls("DayRepair", MAX_DAY_REPAIRS + 1)}, id="over the limit"),
        pytest.param({"last_repair_helped": False}, id="last round did not help"),
        pytest.param({"failure": "The daily limit is reached."}, id="planning failed"),
    ],
)
def test_plan_with_an_error_is_finished(changes: dict[str, Any]) -> None:
    state = make_state(**{"problems": [ERROR], "repairs": 1, "last_repair_helped": True} | changes)
    assert route_after_check(state) == "finish"
