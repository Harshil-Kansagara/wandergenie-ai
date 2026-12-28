import pytest

from app.checks.distance import road_km, travel_minutes
from tests.helpers.plan_data import make_place


def test_same_place_is_no_distance() -> None:
    assert road_km(make_place("a"), make_place("b")) == 0


def test_distance_is_longer_than_a_straight_line() -> None:
    # One degree of latitude is about 111.2 km everywhere.
    south, north = make_place("a", latitude=15), make_place("b", latitude=16)
    assert road_km(south, north) == pytest.approx(111.2 * 1.2, rel=0.01)
    assert road_km(north, south) == pytest.approx(road_km(south, north))


def test_degrees_of_longitude_are_shorter_far_from_the_equator() -> None:
    # At 60 degrees north, a degree of longitude is half as long as at the equator.
    west = make_place("a", latitude=60, longitude=10)
    east = make_place("b", latitude=60, longitude=11)
    assert road_km(west, east) == pytest.approx(55.6 * 1.2, rel=0.01)


@pytest.mark.parametrize(
    ("km", "minutes"),
    [
        pytest.param(0, 0, id="no travel"),
        pytest.param(5, 12, id="city speed"),
        pytest.param(10, 24, id="end of the city part"),
        pytest.param(60, 84, id="24 minutes in the city, then 50 km at 50 km/h"),
    ],
)
def test_travel_time_uses_two_speeds(km: float, minutes: float) -> None:
    assert travel_minutes(km) == pytest.approx(minutes)
