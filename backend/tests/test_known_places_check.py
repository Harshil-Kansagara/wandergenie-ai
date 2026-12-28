from app.checks.known_places_check import KnownPlacesCheck
from tests.helpers.plan_data import make_context, make_place, make_stop

FORT = make_place("way/1", name="Aguada Fort")
BEACH = make_place("node/2", name="Baga Beach")


def test_places_from_the_list_are_fine() -> None:
    context = make_context([make_stop("way/1")], [make_stop("node/2")], places=[FORT, BEACH])
    assert KnownPlacesCheck().find_problems(context) == []


def test_place_that_is_not_in_the_list_is_an_error() -> None:
    context = make_context(
        [make_stop("way/1")],
        [make_stop("node/2"), make_stop("node/99", "12:00", "13:00")],
        places=[FORT, BEACH],
    )
    [problem] = KnownPlacesCheck().find_problems(context)
    assert problem.severity == "error"
    assert problem.check == "known_places"
    assert problem.day == 2
    assert problem.place_ids == ["node/99"]
    # An unknown place has no name, so the message shows its ID.
    assert "node/99" in problem.message


def test_every_unknown_stop_is_reported_with_its_own_day() -> None:
    context = make_context(
        [make_stop("node/98"), make_stop("node/99", "12:00", "13:00")],
        [make_stop("way/1")],
        [make_stop("node/99")],
        places=[FORT],
    )
    problems = KnownPlacesCheck().find_problems(context)
    assert [(problem.day, problem.place_ids) for problem in problems] == [
        (1, ["node/98"]),
        (1, ["node/99"]),
        (3, ["node/99"]),
    ]


def test_id_must_match_exactly() -> None:
    # OpenStreetMap numbers nodes and ways separately, so node/1 is a different place.
    context = make_context([make_stop("node/1")], places=[FORT])
    [problem] = KnownPlacesCheck().find_problems(context)
    assert problem.place_ids == ["node/1"]
