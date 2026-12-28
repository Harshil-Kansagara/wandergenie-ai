import pytest

from app.checks.rain import has_dry_day, is_wet
from tests.helpers.plan_data import make_weather

WET, DRY = 35.0, 0.0


@pytest.mark.parametrize(("rain_mm", "expected"), [(19.9, False), (20, True), (35, True)])
def test_day_is_wet_from_20_mm(rain_mm: float, expected: bool) -> None:
    [weather] = make_weather(rain_mm).values()
    assert is_wet(weather) == expected


def test_day_without_a_forecast_is_not_wet() -> None:
    assert not is_wet(None)


@pytest.mark.parametrize(
    ("rain", "expected"),
    [
        ([WET, DRY], True),
        ([WET, WET], False),
        ([WET, None], False),  # no forecast is not a dry day
        ([], False),
    ],
)
def test_dry_day_needs_a_forecast(rain: list[float | None], expected: bool) -> None:
    assert has_dry_day(make_weather(*rain).values()) == expected
