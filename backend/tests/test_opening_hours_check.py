from datetime import date, time

from app.checks.opening_hours_check import OpeningHoursCheck
from app.checks.opening_hours_reader import HoursStatus, OpeningHoursReader
from app.models.place import Place
from tests.helpers.plan_data import START, make_context, make_place, make_stop

MUSEUM = make_place("museum", name="Goa State Museum", opening_hours="09:00-17:00")
FORT = make_place("fort", name="Aguada Fort")
CAFE = make_place("cafe", name="Cafe Bodega", kind="cafe", opening_hours="24/7")


class FakeReader(OpeningHoursReader):
    """Gives fixed answers, and remembers the visits."""

    def __init__(self, **answers: HoursStatus) -> None:
        self.answers = answers
        self.visits: list[tuple[str, date, time, time]] = []

    def status(self, place: Place, day: date, start: time, end: time) -> HoursStatus:
        self.visits.append((place.id, day, start, end))
        return self.answers[place.id]


def test_open_place_is_fine() -> None:
    context = make_context([make_stop("museum")], places=[MUSEUM])
    assert OpeningHoursCheck(FakeReader(museum="open")).find_problems(context) == []


def test_closed_place_is_an_error() -> None:
    context = make_context([], [make_stop("museum", "18:00", "19:00")], places=[MUSEUM])
    [problem] = OpeningHoursCheck(FakeReader(museum="closed")).find_problems(context)
    assert problem.severity == "error"
    assert problem.check == "opening_hours"
    assert problem.day == 2
    assert problem.place_ids == ["museum"]
    assert "Goa State Museum" in problem.message
    assert "09:00-17:00" in problem.message


def test_unknown_hours_are_a_warning() -> None:
    context = make_context([], [make_stop("fort")], places=[FORT])
    [problem] = OpeningHoursCheck(FakeReader(fort="unknown")).find_problems(context)
    assert problem.severity == "warning"
    assert problem.check == "opening_hours"
    assert problem.day == 2
    assert problem.place_ids == ["fort"]
    assert "Aguada Fort" in problem.message


def test_every_stop_is_checked_on_its_own_date_and_time() -> None:
    reader = FakeReader(museum="closed", fort="unknown", cafe="open")
    context = make_context(
        [make_stop("museum", "09:00", "10:00"), make_stop("cafe", "12:00", "13:00")],
        [make_stop("fort", "15:00", "16:30")],
        places=[MUSEUM, FORT, CAFE],
    )
    problems = OpeningHoursCheck(reader).find_problems(context)
    assert [(p.day, p.severity, p.place_ids) for p in problems] == [
        (1, "error", ["museum"]),
        (2, "warning", ["fort"]),
    ]
    assert reader.visits == [
        ("museum", START, time(9), time(10)),
        ("cafe", START, time(12), time(13)),
        ("fort", date(2027, 1, 5), time(15), time(16, 30)),
    ]


def test_unknown_place_is_left_to_the_known_places_check() -> None:
    context = make_context([make_stop("node/99")], places=[])
    assert OpeningHoursCheck(FakeReader()).find_problems(context) == []
