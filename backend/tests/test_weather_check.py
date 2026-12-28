import pytest

from app.checks.weather_check import WeatherCheck
from app.models.plan import Problem, Stop
from tests.helpers.plan_data import make_context, make_place, make_stop, make_weather

BEACH = make_place("beach", name="Baga Beach", kind="beach", indoor=False)
MUSEUM = make_place("museum", name="Goa State Museum", kind="museum", indoor=True)
# We do not know if a fort is indoors.
FORT = make_place("fort", name="Aguada Fort", kind="fort", indoor=None)

WET, DRY = 35.0, 0.0


def check(*days: list[Stop], rain: list[float | None]) -> list[Problem]:
    context = make_context(*days, places=[BEACH, MUSEUM, FORT], weather=make_weather(*rain))
    return WeatherCheck().find_problems(context)


def test_every_kind_of_stop_is_fine_on_a_dry_day() -> None:
    stops = [make_stop("beach"), make_stop("museum"), make_stop("fort")]
    assert check(stops, [], rain=[DRY, WET]) == []


def test_indoor_stop_is_fine_on_a_wet_day() -> None:
    assert check([make_stop("museum")], [], rain=[WET, DRY]) == []


def test_outdoor_stop_on_a_wet_day_is_an_error_when_another_day_is_not_wet() -> None:
    [problem] = check([], [make_stop("beach")], rain=[DRY, WET])
    assert problem.severity == "error"
    assert problem.check == "weather"
    assert problem.day == 2
    assert problem.place_ids == ["beach"]
    assert "Baga Beach" in problem.message


@pytest.mark.parametrize(
    ("rain_mm", "is_wet"),
    [pytest.param(19.9, False, id="just under"), pytest.param(20, True, id="exactly 20 mm")],
)
def test_day_is_wet_from_20_mm(rain_mm: float, is_wet: bool) -> None:
    assert bool(check([make_stop("beach")], [], rain=[rain_mm, DRY])) == is_wet


@pytest.mark.parametrize(
    "other_day",
    [
        pytest.param(WET, id="the same rain"),
        pytest.param(25.0, id="less rain, but still wet"),
    ],
)
def test_outdoor_stop_is_a_warning_when_every_day_is_wet(other_day: float) -> None:
    [problem] = check([make_stop("beach")], [], rain=[WET, other_day])
    assert problem.severity == "warning"
    assert problem.check == "weather"
    assert problem.day == 1
    assert problem.place_ids == ["beach"]
    assert "Baga Beach" in problem.message


def test_dry_day_that_is_not_planned_yet_counts() -> None:
    [problem] = check([make_stop("beach")], rain=[WET, DRY])
    assert problem.severity == "error"


def test_day_without_a_forecast_does_not_count_as_a_dry_day() -> None:
    problems = check([make_stop("beach")], [], rain=[WET, None])
    [stop_problem] = [problem for problem in problems if problem.place_ids]
    assert stop_problem.severity == "warning"


@pytest.mark.parametrize("other_day", [DRY, WET])
def test_stop_that_may_be_outdoors_is_a_warning_on_a_wet_day(other_day: float) -> None:
    [problem] = check([make_stop("fort")], [], rain=[WET, other_day])
    assert problem.severity == "warning"
    assert problem.check == "weather"
    assert problem.day == 1
    assert problem.place_ids == ["fort"]
    assert "Aguada Fort" in problem.message


def test_days_without_a_forecast_are_one_warning_for_the_trip() -> None:
    [problem] = check([make_stop("beach")], [make_stop("beach")], [], rain=[DRY, None, None])
    assert problem.severity == "warning"
    assert problem.check == "weather"
    assert problem.day is None
    assert problem.place_ids == []
    assert "2, 3" in problem.message


def test_date_missing_from_the_weather_has_no_forecast() -> None:
    [problem] = check([], [make_stop("beach")], rain=[DRY])
    assert problem.severity == "warning"
    assert problem.day is None
    assert "2" in problem.message


def test_every_stop_on_a_wet_day_is_checked() -> None:
    problems = check(
        [
            make_stop("beach"),
            make_stop("museum", "12:00", "13:00"),
            make_stop("fort", "14:00", "15:00"),
        ],
        [make_stop("beach")],
        [],
        rain=[WET, WET, DRY],
    )
    assert [(p.day, p.severity, p.place_ids) for p in problems] == [
        (1, "error", ["beach"]),
        (1, "warning", ["fort"]),
        (2, "error", ["beach"]),
    ]


def test_unknown_place_is_left_to_the_known_places_check() -> None:
    assert check([make_stop("node/99")], [], rain=[WET, DRY]) == []
