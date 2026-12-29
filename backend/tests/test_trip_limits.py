import asyncio
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import pytest

from app.core.config import Settings
from app.enums.usage_kind import UsageKind
from app.services.errors import LimitReachedError, PlannerBusyError
from app.services.run_slots import RunSlots
from app.services.trip_limits import DailyLimits, NoLimits
from app.storage.usage_store import UsageStore

NOW = datetime(2027, 1, 3, 22, 30, tzinfo=UTC)
MIDNIGHT = datetime(2027, 1, 4, tzinfo=UTC)


@pytest.fixture
def store() -> AsyncMock:
    store = AsyncMock(spec=UsageStore)
    store.count.return_value = True
    return store


@pytest.fixture
def limits(settings: Settings, store: AsyncMock) -> DailyLimits:
    return DailyLimits(settings, store, now=lambda: NOW)


def test_each_kind_has_its_own_limits(limits: DailyLimits, store: AsyncMock) -> None:
    asyncio.run(limits.count(UsageKind.TRIP, "anna"))
    asyncio.run(limits.count(UsageKind.CHANGE, "anna"))
    today = date(2027, 1, 3)
    assert [call.args for call in store.count.await_args_list] == [
        (today, "trip", "anna", 3, 8),
        (today, "change", "anna", 15, 20),
    ]


@pytest.mark.parametrize(
    ("kind", "text"),
    [(UsageKind.TRIP, "at most 3 trips a day"), (UsageKind.CHANGE, "at most 15 changes a day")],
)
def test_visitor_is_told_their_own_limit(
    limits: DailyLimits, store: AsyncMock, kind: UsageKind, text: str
) -> None:
    store.count.return_value = False
    store.read.return_value = 15
    with pytest.raises(LimitReachedError, match=text) as caught:
        asyncio.run(limits.count(kind, "anna"))
    assert "saved trips can still be opened" in str(caught.value)
    assert caught.value.retry_at == MIDNIGHT


def test_limit_of_everyone_is_not_the_fault_of_the_visitor(
    limits: DailyLimits, store: AsyncMock
) -> None:
    store.count.return_value = False
    store.read.return_value = 1
    with pytest.raises(PlannerBusyError, match="all visitors") as caught:
        asyncio.run(limits.count(UsageKind.TRIP, "anna"))
    assert "saved trips can still be opened" in str(caught.value)
    assert caught.value.retry_at == MIDNIGHT


def test_sample_has_no_limits() -> None:
    for _ in range(100):
        asyncio.run(NoLimits().count(UsageKind.TRIP, "anna"))


# Runs at the same time


def test_only_so_many_runs_at_once() -> None:
    slots = RunSlots(2)
    with slots.take():
        with slots.take():
            with pytest.raises(PlannerBusyError, match="saved trips") as caught, slots.take():
                pytest.fail("a third run")
            assert caught.value.retry_at is None
        with slots.take():  # the refused one did not free or use a place
            pass


def test_place_is_free_again_after_an_error() -> None:
    slots = RunSlots(1)
    with pytest.raises(ValueError), slots.take():
        raise ValueError
    with slots.take():
        pass


def test_no_limit_for_runs_at_once() -> None:
    slots = RunSlots(None)
    with slots.take(), slots.take(), slots.take():
        pass
