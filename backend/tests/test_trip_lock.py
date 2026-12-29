import asyncio

import pytest

from app.agent.errors import TripBusyError
from app.services.trip_lock import TripLock


@pytest.fixture
def lock() -> TripLock:
    return TripLock()


def test_trip_is_held_only_inside_the_block(lock: TripLock) -> None:
    assert not lock.is_held("goa")
    with lock.hold("goa"):
        assert lock.is_held("goa")
    assert not lock.is_held("goa")


def test_second_action_is_refused_with_a_message_for_the_user(lock: TripLock) -> None:
    with lock.hold("goa"), pytest.raises(TripBusyError, match="[a-z]") as caught, lock.hold("goa"):
        pytest.fail("two actions hold the same trip")
    assert "goa" not in str(caught.value)  # the ID is enough to open the trip


def test_refused_action_does_not_free_the_trip(lock: TripLock) -> None:
    with lock.hold("goa"):
        for _ in range(2):
            with pytest.raises(TripBusyError), lock.hold("goa"):
                pass
        assert lock.is_held("goa")
    assert not lock.is_held("goa")


def test_other_trips_are_free(lock: TripLock) -> None:
    with lock.hold("goa"), lock.hold("jaipur"):
        assert lock.is_held("goa")
        assert lock.is_held("jaipur")


def test_trip_can_be_held_again_afterwards(lock: TripLock) -> None:
    for _ in range(2):
        with lock.hold("goa"):
            assert lock.is_held("goa")


def test_error_frees_the_trip_and_is_not_hidden(lock: TripLock) -> None:
    with pytest.raises(ValueError, match="no places"), lock.hold("goa"):
        raise ValueError("no places")
    assert not lock.is_held("goa")


def test_cancelled_action_frees_the_trip(lock: TripLock) -> None:
    async def plan() -> None:
        with lock.hold("goa"):
            await asyncio.sleep(60)

    async def cancel() -> None:
        action = asyncio.create_task(plan())
        await asyncio.sleep(0)  # let it start
        assert lock.is_held("goa")
        action.cancel()
        with pytest.raises(asyncio.CancelledError):
            await action

    asyncio.run(cancel())
    assert not lock.is_held("goa")


def test_only_one_of_two_actions_at_the_same_time_runs(lock: TripLock) -> None:
    ran: list[int] = []

    async def act(number: int) -> None:
        with lock.hold("goa"):
            await asyncio.sleep(0)
            ran.append(number)

    async def act_twice() -> list[BaseException | None]:
        return await asyncio.gather(act(1), act(2), return_exceptions=True)

    first, second = asyncio.run(act_twice())
    assert (first, type(second)) == (None, TripBusyError)
    assert ran == [1]


def test_nothing_is_remembered_about_old_trips(lock: TripLock) -> None:
    """Otherwise a server that runs for months would keep every trip in memory."""
    before = repr(vars(lock))
    with lock.hold("goa"):
        pass
    assert repr(vars(lock)) == before
