from datetime import date, time

import pytest

from app.checks.opening_hours_reader import OpeningHoursReader
from tests.helpers.plan_data import make_place

MONDAY = date(2027, 1, 4)
FRIDAY, SATURDAY, SUNDAY = date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 10)
JULY = date(2027, 7, 5)  # also a Monday


def read(hours: str | None, start: str, end: str, day: date = MONDAY) -> str:
    place = make_place("place", opening_hours=hours)  # near Goa
    return OpeningHoursReader().status(
        place, day, time.fromisoformat(start), time.fromisoformat(end)
    )


@pytest.mark.parametrize(
    ("start", "end", "status"),
    [
        pytest.param("10:00", "11:00", "open", id="during opening hours"),
        pytest.param("09:00", "17:00", "open", id="exactly the opening hours"),
        pytest.param("08:30", "10:00", "closed", id="starts too early"),
        pytest.param("16:00", "17:30", "closed", id="ends too late"),
        pytest.param("18:00", "19:00", "closed", id="after closing"),
    ],
)
def test_place_must_be_open_for_the_whole_visit(start: str, end: str, status: str) -> None:
    assert read("09:00-17:00", start, end) == status


def test_lunch_break_during_the_visit_is_closed() -> None:
    assert read("09:00-12:00,14:00-18:00", "11:00", "15:00") == "closed"


@pytest.mark.parametrize(
    ("hours", "day", "status"),
    [
        ("24/7", SUNDAY, "open"),
        ("Mo-Fr 09:00-17:00", MONDAY, "open"),
        ("Mo-Fr 09:00-17:00", SUNDAY, "closed"),
        ("Mo-Su 09:00-17:00; Mo off", MONDAY, "closed"),
        ("Apr-Oct 09:00-18:00; Nov-Mar 14:00-16:00", JULY, "open"),
        ("Apr-Oct 09:00-18:00; Nov-Mar 14:00-16:00", MONDAY, "closed"),
    ],
)
def test_day_and_season_count(hours: str, day: date, status: str) -> None:
    assert read(hours, "10:00", "11:00", day) == status


def test_friday_night_continues_on_saturday() -> None:
    assert read("Fr 18:00-02:00", "23:00", "23:45", FRIDAY) == "open"
    assert read("Fr 18:00-02:00", "00:30", "01:30", SATURDAY) == "open"
    assert read("Fr 18:00-02:00", "01:30", "02:30", SATURDAY) == "closed"


def test_sunset_is_the_real_one_at_the_place() -> None:
    # In Goa the sun sets at about 18:16 in early January. Without coordinates it would be 19:00.
    assert read("sunrise-sunset", "17:00", "18:00") == "open"
    assert read("sunrise-sunset", "18:00", "18:45") == "closed"


@pytest.mark.parametrize("hours", [None, "", "   ", "10am-5pm", "daily", "unknown"])
def test_missing_or_unreadable_hours_are_unknown(hours: str | None) -> None:
    assert read(hours, "10:00", "11:00") == "unknown"


# Holidays, which we do not know


@pytest.mark.parametrize("holidays", ["PH off", "SH off", "PH closed", "PH,SH off", "Su,PH off"])
def test_holidays_that_are_off(holidays: str) -> None:
    hours = f"Mo-Sa 09:00-17:00; {holidays}"
    assert read(hours, "10:00", "11:00") == "unknown"
    assert read(hours, "18:00", "19:00") == "closed"
    assert read(hours, "10:00", "11:00", SUNDAY) == "closed"


@pytest.mark.parametrize("hours", ["Mo-Fr 09:00-17:00; PH 10:00-14:00", "Mo-Su,PH 09:00-17:00"])
def test_holidays_with_opening_times_are_always_unknown(hours: str) -> None:
    assert read(hours, "10:00", "11:00") == "unknown"
    assert read(hours, "18:00", "19:00") == "unknown"


# Open ends, comments and fallback rules


@pytest.mark.parametrize("hours", ["PH off", "Mo off", "Mo off; PH off", "Su,PH closed"])
def test_hours_that_only_say_when_it_is_off_are_unknown(hours: str) -> None:
    # Probably open at other times, but the opening times are missing.
    assert read(hours, "10:00", "11:00") == "unknown"


@pytest.mark.parametrize("hours", ["off", "closed"])
def test_place_that_is_always_off_is_closed(hours: str) -> None:
    assert read(hours, "10:00", "11:00") == "closed"


def test_open_end() -> None:
    assert read("10:00+", "08:00", "09:00") == "closed"
    assert read("10:00+", "11:00", "12:00") == "unknown"
    assert read("10:00-14:00+", "15:00", "16:00") == "unknown"


def test_comment_is_unknown_but_closed_stays_closed() -> None:
    hours = 'Mo-Fr 09:00-17:00 "by appointment"'
    assert read(hours, "10:00", "11:00") == "unknown"
    assert read(hours, "18:00", "19:00") == "closed"
    assert read('"by appointment"', "10:00", "11:00") == "unknown"
    assert read('off "renovation"', "10:00", "11:00") == "closed"


def test_fallback_rule_is_unknown() -> None:
    assert read('Mo-Fr 09:00-17:00 || "on request"', "18:00", "19:00") == "unknown"


@pytest.mark.parametrize(
    "hours", ["10:00+", 'Mo-Fr 10:00-17:00 "by appointment"', "10:00-17:00; PH off"]
)
def test_closed_part_wins_over_an_unknown_part(hours: str) -> None:
    assert read(hours, "09:30", "11:00") == "closed"
