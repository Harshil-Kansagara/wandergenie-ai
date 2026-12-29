from datetime import UTC, datetime

import pytest

from app.services.error_view_maker import make_error_view
from app.services.errors import LimitReachedError, PlannerBusyError

MIDNIGHT = datetime(2027, 1, 4, tzinfo=UTC)


@pytest.mark.parametrize(
    ("error", "code", "retry_at"),
    [
        (LimitReachedError("At most 3.", retry_at=MIDNIGHT), "limit_reached", MIDNIGHT),
        (PlannerBusyError("At most 3.", retry_at=MIDNIGHT), "planner_busy", MIDNIGHT),
        (PlannerBusyError("At most 3."), "planner_busy", None),
    ],
)
def test_limit_says_when_to_try_again(
    error: Exception, code: str, retry_at: datetime | None
) -> None:
    view = make_error_view(error)
    assert (view.code, view.message, view.retry_at) == (code, "At most 3.", retry_at)
