"""Edits that repair one day of a plan, so that a test can look at the locked days."""

from collections.abc import Callable
from dataclasses import dataclass, field

from app.agent.state import TripState
from tests.helpers.trip_data import DRY, WET, TripWorld, day, day_with, edit, understood
from tests.helpers.trip_runs import change, finish, make_agent, read


@dataclass(frozen=True)
class EditCase:
    """make_world: a new world for each run, because the fake model uses up its answers."""

    name: str
    make_world: Callable[[], TripWorld]
    # The number that a day had before the edit, by its number after it. Only when days moved.
    old_numbers: dict[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class EditResult:
    before: TripState
    after: TripState
    # The numbers after the edit.
    locked_days: set[int]


def run_edit(case: EditCase) -> EditResult:
    """Plan a trip and change it."""
    agent = make_agent(case.make_world())
    trip_id = finish(agent)
    before = read(agent, trip_id).state
    steps = change(agent, trip_id)
    [locked] = {
        frozenset(step.changes["edit"].locked_days) for step in steps if step.node == "check_edit"
    }
    return EditResult(before, read(agent, trip_id).state, set(locked))


CASES = [
    EditCase(
        "one day is planned again",
        lambda: TripWorld(
            understand=[understood(days=3)],
            drafts=[day(1), day(2), day(3)],
            edits=[edit("days", days=[2], wish="other museums")],
            new_days=[day(9)],
        ),
    ),
    EditCase(
        "the new diet does not suit day 2",
        lambda: TripWorld(
            drafts=[day(1), day_with("2a", "2b", "2c", "lunch", "grill")],
            edits=[edit("diet", add_diet=["vegan"])],
            repairs=[day_with("2a", "2b", "2c", "lunch", "green")],
        ),
    ),
    EditCase(
        "the new dates bring rain on day 2",
        lambda: TripWorld(
            drafts=[day(1), day_with("beach", "2a", "2b", "lunch", "dinner")],
            edits=[edit("start_date", change_by=1)],
            repairs=[day(2)],
            rain=[DRY, DRY, WET],
        ),
    ),
    EditCase(
        "day 2 is removed, and day 4 moves to a day with rain",
        lambda: TripWorld(
            understand=[understood(days=4)],
            drafts=[day(1), day(2), day(3), day_with("beach", "4a", "4b", "lunch", "dinner")],
            edits=[edit("length", days=[2])],
            repairs=[day(4)],
            rain=[DRY, DRY, WET, DRY],
        ),
        old_numbers={1: 1, 2: 3, 3: 4},
    ),
    EditCase(
        # The museums on day 1 cost the most too, so only the lock protects it from the budget.
        "the new day 3 has an error, and the trip is now over the budget",
        lambda: TripWorld(
            # Food alone is ₹3,600. With less, it is only a warning, and nothing is repaired.
            understand=[understood(budget_inr=3650)],
            drafts=[day(1), day(2), day(3, errors=1)],
            edits=[edit("length", total_days=3)],
            repairs=[day(3), day_with("beach", "9a", "9b", "lunch", "dinner")],
            rain=[DRY, DRY, DRY],
        ),
    ),
]
