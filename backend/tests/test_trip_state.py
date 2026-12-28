from typing import Any, get_type_hints

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, StateGraph

from app.agent.state import TripState
from app.models.daily_weather import DailyWeather
from tests.helpers.agent_data import make_calls, make_failure, make_problem, make_state


def run_one_node(start: TripState, update: dict[str, Any]) -> dict[str, Any]:
    """Return the state after a node that returns this update."""
    graph = StateGraph(TripState)
    graph.add_node("node", lambda _: update)
    graph.add_edge(START, "node")
    graph.add_edge("node", END)
    return graph.compile().invoke(start)


def test_state_has_exactly_the_agreed_fields() -> None:
    assert get_type_hints(TripState).keys() == make_state().keys()


def test_forecast_is_a_list() -> None:
    assert get_type_hints(TripState)["forecast"] == list[DailyWeather]


@pytest.mark.parametrize(
    ("field", "old", "new"),
    [
        ("conversation", [HumanMessage("3 days in Goa")], [AIMessage("When do you leave?")]),
        ("calls", make_calls("TripRequest", 1), make_calls("DayDraft", 1)),
    ],
)
def test_new_items_are_added(field: str, old: list[Any], new: list[Any]) -> None:
    assert run_one_node(make_state(**{field: old}), {field: new})[field] == old + new


@pytest.mark.parametrize(
    ("field", "old", "new"),
    [
        ("problems", [make_problem("error")], []),
        ("days", ["old day"], ["new day"]),
        ("repairs", 1, 2),
        ("last_repair_helped", True, False),
        ("question", "Is it Jaipur?", None),
    ],
)
def test_new_value_replaces_the_old_one(field: str, old: Any, new: Any) -> None:
    assert run_one_node(make_state(**{field: old}), {field: new})[field] == new


def test_other_fields_do_not_change() -> None:
    start = make_state(repairs=1, calls=make_calls("DayDraft", 3))
    change = {"failure": make_failure()}
    assert run_one_node(start, change) == start | change
