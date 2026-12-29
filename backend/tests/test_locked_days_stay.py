from datetime import time

import pytest

from app.models.place import Place
from app.models.plan import DayPlan
from tests.helpers.edit_cases import CASES, EditCase, run_edit


def fixed_parts(day: DayPlan, places: dict[str, Place]) -> list[tuple[str, time, time, str | None]]:
    """Return what must stay the same. The reason of a meal may follow new food needs."""
    return [
        (
            stop.place_id,
            stop.start,
            stop.end,
            None if places[stop.place_id].serves_food else stop.reason,
        )
        for stop in day.stops
    ]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_locked_days_did_not_change(case: EditCase) -> None:
    """An edit may repair other days, but a locked day keeps its stops.

    Its date and its number may change, when the trip moves or a day is removed.
    """
    result = run_edit(case)
    places = result.after["places"]

    # Without these, the test would also pass when nothing is locked or nothing was changed.
    assert result.locked_days
    assert result.before["days"] != result.after["days"]

    for new_number in result.locked_days:
        old_number = case.old_numbers.get(new_number, new_number)
        before = result.before["days"][old_number - 1]
        after = result.after["days"][new_number - 1]

        assert fixed_parts(before, places) == fixed_parts(after, places), (
            f"Locked day {new_number} (previously day {old_number}) had its stops changed"
        )
